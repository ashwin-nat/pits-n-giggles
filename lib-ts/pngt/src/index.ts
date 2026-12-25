// Reads .pngt lap telemetry files, versions 1 to 3. Format: lib/pngt/SPEC.md. Mirrors lib/pngt's read API.

import {
  CONTENT_LAP_TELEMETRY,
  DRIVERS_ENTRY,
  MANIFEST_ENTRY,
  SESSION_ENTRY,
  ENVIRONMENT_TELEMETRY_ENTRY,
  decodeText,
  isMetadataEntry,
  isObject,
  lapEntry,
  lapsEntry,
  message,
  readEntries,
  readHeader,
  readJson,
  toDriver,
  toLapRow,
  toSession,
  type Contents,
  type Driver,
  type LapRow,
  type Session,
  type ZipEntries,
} from "./archive.js";
import {
  LapDecodeError,
  buildManifest,
  decodeLapKey,
  decodeEnvironmentTelemetry,
  listsKey,
  openLapNpz,
  type LapNpz,
  type Manifest,
  type Sensor,
} from "./encoding.js";
import {
  CorruptedEnvironmentTelemetryError,
  CorruptedTelemetryError,
  DriverNotFoundError,
  EntryTooLargeError,
  InvalidManifestError,
  LapNotFoundError,
  MalformedSessionError,
  SectionNotPresentError,
} from "./errors.js";

export type { Contents, Driver, Session, SessionBest, SessionLaps, Track } from "./archive.js";
export type { Manifest, Sensor, SensorType } from "./encoding.js";
export {
  CorruptedEnvironmentTelemetryError,
  CorruptedTelemetryError,
  DriverNotFoundError,
  EntryTooLargeError,
  InvalidHeaderError,
  InvalidManifestError,
  LapNotFoundError,
  MalformedSessionError,
  NotAZipFileError,
  PngtError,
  SectionNotPresentError,
  UnsupportedFormatError,
  UnsupportedVersionError,
} from "./errors.js";

/** What open() reads: a File or other Blob, or the file's bytes. */
export type PngtInput = Blob | ArrayBuffer | ArrayBufferView;

export interface OpenOptions {
  /** Names the file in error messages. Defaults to a File's name. */
  readonly name?: string;
}

/**
 * A file's drivers.json. Iterates in file order; get(i) is the driver with driver_index i, and `player`
 * the recording player, null when the file doesn't say.
 */
class Drivers implements Iterable<Driver> {
  readonly #byIndex: Map<number, Driver>;
  readonly #playerIndex: number | null;
  readonly #path: string;

  constructor(drivers: Driver[], playerIndex: number | null, path: string) {
    this.#byIndex = new Map(drivers.map((d) => [d.driver_index, d]));
    this.#playerIndex = playerIndex;
    this.#path = path;
  }

  /**
   * The driver with a driver_index.
   *
   * @param driverIndex - The `driver_index` to look up.
   * @returns The driver's drivers.json entry.
   * @throws {@link DriverNotFoundError} if the file doesn't list the index.
   */
  get(driverIndex: number): Driver {
    const driver = this.#byIndex.get(driverIndex);
    if (driver === undefined) {
      throw new DriverNotFoundError(this.#path, driverIndex, [...this.#byIndex.keys()]);
    }
    return driver;
  }

  /**
   * Whether the file lists a driver_index.
   *
   * @param driverIndex - The `driver_index` to look up.
   * @returns true if the file lists the driver, with or without telemetry.
   */
  has(driverIndex: number): boolean {
    return this.#byIndex.has(driverIndex);
  }

  get size(): number {
    return this.#byIndex.size;
  }

  get player(): Driver | null {
    return this.#playerIndex === null ? null : this.#byIndex.get(this.#playerIndex) ?? null;
  }

  [Symbol.iterator](): Iterator<Driver> {
    return this.#byIndex.values();
  }
}

interface LapTelemetrySection {
  session: Session;
  drivers: Drivers;
  manifest: Manifest;
  /** By driver_index, only the laps with telemetry. */
  laps: Map<number, readonly LapRow[]>;
}

/** What a Lap reads its telemetry from. */
interface LapSource {
  readonly path: string;
  readonly driverIndex: number;
  readonly manifest: Manifest;
  readonly bytes: Uint8Array;
}

/**
 * One lap with telemetry, from PngtFile.lap() or laps(): its laps.json fields, and getSensor() for its arrays.
 * Every lap holds every key of PngtFile.sensors, plus lap_distance, lap_time_ms and, in files from version 3 on,
 * frame_id. Each lap() or laps() call returns new Laps, so decoded arrays live as long as the Lap does.
 */
class Lap {
  declare readonly lap_number: number;
  declare readonly lap_time_ms: number | null;
  declare readonly valid: boolean;
  declare readonly tyre_compound: string;
  declare readonly tyre_laps: number;
  declare readonly pit_in_lap: boolean | null;
  declare readonly pit_out_lap: boolean | null;
  declare readonly ers_harvest_limit_j: number | null;
  declare readonly sector_ends_ms: readonly [number, number] | null;
  declare readonly num_points: number;
  declare readonly is_good: boolean;
  declare readonly start_distance_m: number | null;
  declare readonly end_distance_m: number | null;
  declare readonly max_gap_m: number | null;
  declare readonly standing_start: boolean | null;
  declare readonly overtake_active: boolean | null;
  readonly #source: LapSource;
  readonly #arrays = new Map<string, Float32Array>();
  #npz: LapNpz | null = null;

  constructor(row: LapRow, source: LapSource) {
    Object.assign(this, row);
    this.#source = source;
    Object.freeze(this);
  }

  /**
   * One sensor's samples for this lap.
   *
   * The first call reads the lap from the file. Each key is decoded once, and later calls return the same
   * array. That array is a shared cache, so don't write to it.
   *
   * @param key - A key of {@link PngtFile.sensors}, or `lap_distance`, `lap_time_ms` or `frame_id`.
   * @returns A Float32Array of `num_points` samples, NaN where a sample has no value, or null for a key the
   * file doesn't hold, such as `frame_id` in a file before version 3.
   * @throws {@link CorruptedTelemetryError} if the lap doesn't decode.
   * @throws {@link EntryTooLargeError} if the lap's entry declares more than 256 MiB decompressed.
   */
  getSensor(key: string): Float32Array | null {
    const cached = this.#arrays.get(key);
    if (cached !== undefined) {
      return cached;
    }
    const { path, driverIndex, manifest } = this.#source;
    if (!listsKey(manifest, key)) {
      return null;
    }
    try {
      this.#npz ??= openLapNpz(this.#readEntry(), manifest);
      const array = decodeLapKey(this.#npz, manifest, key);
      this.#arrays.set(key, array);
      return array;
    } catch (err) {
      if (err instanceof LapDecodeError) {
        throw new CorruptedTelemetryError(path, driverIndex, this.lap_number, err.message);
      }
      throw err;
    }
  }

  #readEntry(): Uint8Array {
    const { path, driverIndex, bytes } = this.#source;
    const entry = lapEntry(driverIndex, this.lap_number);
    let raw: Uint8Array | undefined;
    try {
      raw = readEntries(bytes, (name) => name === entry, path)[entry];
    } catch (err) {
      if (err instanceof EntryTooLargeError) {
        throw err;
      }
      throw new CorruptedTelemetryError(path, driverIndex, this.lap_number, `unreadable entry: ${message(err)}`);
    }
    if (raw === undefined) {
      throw new LapDecodeError(`${entry} is missing`);
    }
    return raw;
  }
}

/**
 * The samples of the environment sensors, from {@link PngtFile.environmentTelemetry}: getSensor() for each key of
 * {@link PngtFile.environmentSensors}, plus frame_id. A file without environment sensors returns null for every key.
 */
class EnvironmentTelemetry {
  readonly #path: string;
  readonly #bytes: Uint8Array;
  readonly #manifest: Manifest;
  #arrays: Record<string, Float32Array> | null = null;

  constructor(path: string, bytes: Uint8Array, manifest: Manifest) {
    this.#path = path;
    this.#bytes = bytes;
    this.#manifest = manifest;
  }

  /**
   * One environment sensor's samples. A sample holds until the next one, so the value at a lap sample is that of
   * the last environment sample at or before its frame_id.
   *
   * The first call reads and decodes every environment sensor, and later calls return the same arrays. They are a
   * shared cache, so don't write to them.
   *
   * @param key - A key of {@link PngtFile.environmentSensors}, or `frame_id`.
   * @returns A Float32Array, the same length for every key, NaN where a sample has no value, or null for a key
   * the file doesn't hold: every key in a file without environment sensors.
   * @throws {@link CorruptedEnvironmentTelemetryError} if environment_telemetry.npz is missing or doesn't decode.
   * @throws {@link EntryTooLargeError} if environment_telemetry.npz declares more than 256 MiB decompressed.
   */
  getSensor(key: string): Float32Array | null {
    this.#arrays ??= this.#read();
    return Object.hasOwn(this.#arrays, key) ? this.#arrays[key]! : null;
  }

  #read(): Record<string, Float32Array> {
    if (Object.keys(this.#manifest.environment_sensors).length === 0) {
      return {};
    }
    let raw: Uint8Array | undefined;
    try {
      const entries = readEntries(this.#bytes, (name) => name === ENVIRONMENT_TELEMETRY_ENTRY, this.#path);
      raw = entries[ENVIRONMENT_TELEMETRY_ENTRY];
    } catch (err) {
      if (err instanceof EntryTooLargeError) {
        throw err;
      }
      throw new CorruptedEnvironmentTelemetryError(this.#path, `unreadable entry: ${message(err)}`);
    }
    if (raw === undefined) {
      throw new CorruptedEnvironmentTelemetryError(this.#path, `${ENVIRONMENT_TELEMETRY_ENTRY} is missing`);
    }
    try {
      return decodeEnvironmentTelemetry(raw, this.#manifest);
    } catch (err) {
      if (err instanceof LapDecodeError) {
        throw new CorruptedEnvironmentTelemetryError(this.#path, err.message);
      }
      throw err;
    }
  }
}

/**
 * An open .pngt file, from open(). The header, metadata and every driver's laps are read and checked on
 * open; a lap's telemetry is read on its first getSensor(). The whole file is held in memory, so nothing
 * needs closing.
 *
 * A file without lap telemetry opens too: `session`, `drivers`, `sensors`, `environmentSensors`,
 * `environmentTelemetry`, `manifest`, lap(), laps() and the is*Available() checks then throw
 * SectionNotPresentError.
 */
class PngtFile {
  readonly name: string;
  readonly version: number;
  readonly contents: Contents;
  readonly #bytes: Uint8Array;
  readonly #lapTelemetry: LapTelemetrySection | null;
  /** By driver_index, for drivers with telemetry: the lap source and the rows by lap_number. */
  readonly #rows = new Map<number, { source: LapSource; byNumber: Map<number, LapRow> }>();
  #environmentTelemetry: EnvironmentTelemetry | null = null;

  constructor(bytes: Uint8Array, name: string) {
    const header = readHeader(bytes, name);
    this.name = name;
    this.version = header.version;
    this.contents = header.contents;
    this.#bytes = bytes;
    this.#lapTelemetry = header.contents.lap_telemetry ? readLapTelemetry(bytes, name, header.version) : null;
    for (const [driverIndex, rows] of this.#lapTelemetry?.laps ?? []) {
      const source = { path: name, driverIndex, manifest: this.#lapTelemetry!.manifest, bytes };
      if (rows.length > 0) {
        this.#rows.set(driverIndex, { source, byNumber: new Map(rows.map((row) => [row.lap_number, row])) });
      }
    }
  }

  get session(): Session {
    return this.#section().session;
  }

  get drivers(): Drivers {
    return this.#section().drivers;
  }

  /**
   * The file's sensors by key, in manifest order. Every lap holds all of them, plus lap_distance, lap_time_ms and,
   * in files from version 3 on, frame_id.
   */
  get sensors(): Readonly<Record<string, Sensor>> {
    return this.#section().manifest.sensors;
  }

  /**
   * The environment sensors by key, in manifest order: ones that belong to no driver or lap, such as the
   * weather. Empty when the file has none. {@link PngtFile.environmentTelemetry} holds their samples.
   */
  get environmentSensors(): Readonly<Record<string, Sensor>> {
    return this.#section().manifest.environment_sensors;
  }

  /**
   * The samples of the environment sensors, read on the first getSensor(). There even when the file has no
   * environment sensors, giving null for every key then.
   *
   * @throws {@link SectionNotPresentError} if the file holds no lap telemetry.
   */
  get environmentTelemetry(): EnvironmentTelemetry {
    const { manifest } = this.#section();
    this.#environmentTelemetry ??= new EnvironmentTelemetry(this.name, this.#bytes, manifest);
    return this.#environmentTelemetry;
  }

  /** The parsed manifest: the format version, the sensors and the environment sensors. */
  get manifest(): Manifest {
    return this.#section().manifest;
  }

  /**
   * Whether the file holds telemetry for the driver.
   *
   * @param driver - The driver, as a `driver_index` or a {@link Driver} from {@link PngtFile.drivers}.
   * @returns false for a driver the file doesn't list, or whose telemetry is restricted and not stored.
   * @throws {@link SectionNotPresentError} if the file holds no lap telemetry.
   */
  isDriverAvailable(driver: number | Driver): boolean {
    this.#section();
    return this.#rows.has(driverIndexOf(driver));
  }

  /**
   * Whether {@link PngtFile.lap} would return this lap.
   *
   * @param driver - The driver, as a `driver_index` or a {@link Driver} from {@link PngtFile.drivers}.
   * @param lap - The lap's `lap_number`, from 1.
   * @returns true if the file holds telemetry for the lap.
   * @throws {@link SectionNotPresentError} if the file holds no lap telemetry.
   */
  isLapAvailable(driver: number | Driver, lap: number): boolean {
    this.#section();
    return this.#rows.get(driverIndexOf(driver))?.byNumber.has(lap) ?? false;
  }

  /**
   * One lap, by driver_index or driver and lap_number, as a new {@link Lap}.
   * {@link PngtFile.isLapAvailable} checks first.
   *
   * @param driver - The driver, as a `driver_index` or a {@link Driver} from {@link PngtFile.drivers}.
   * @param lap - The lap's `lap_number`, from 1.
   * @returns The lap, as a new {@link Lap} on every call, so its decoded arrays live as long as you keep it.
   * @throws {@link SectionNotPresentError} if the file holds no lap telemetry.
   * @throws {@link DriverNotFoundError} if the file doesn't list the driver.
   * @throws {@link LapNotFoundError} if the file holds no telemetry for the lap. Its `available` lists the
   * laps it does.
   */
  lap(driver: number | Driver, lap: number): Lap {
    const driverIndex = this.#listed(driver);
    const rows = this.#rows.get(driverIndex);
    const row = rows?.byNumber.get(lap);
    if (rows === undefined || row === undefined) {
      throw new LapNotFoundError(this.name, driverIndex, lap, [...(rows?.byNumber.keys() ?? [])]);
    }
    return new Lap(row, rows.source);
  }

  /**
   * A driver's laps with telemetry, in laps.json order.
   *
   * @param driver - The driver, as a `driver_index` or a {@link Driver} from {@link PngtFile.drivers}.
   * @returns A new {@link Lap} per lap on every call. Empty for a driver with no telemetry (restricted).
   * @throws {@link SectionNotPresentError} if the file holds no lap telemetry.
   * @throws {@link DriverNotFoundError} if the file doesn't list the driver.
   */
  laps(driver: number | Driver): Lap[] {
    const rows = this.#rows.get(this.#listed(driver));
    return rows === undefined ? [] : [...rows.byNumber.values()].map((row) => new Lap(row, rows.source));
  }

  /**
   * The session data section as stored, parsed. Its contents are the caller's to check.
   *
   * @returns The section's JSON object, or null when the file has none.
   * @throws {@link MalformedSessionError} if the section is missing, or isn't a JSON object.
   * @throws {@link EntryTooLargeError} if the section's entry declares more than 256 MiB decompressed.
   */
  sessionData(): Record<string, unknown> | null {
    const text = this.sessionDataText();
    if (text === null) {
      return null;
    }
    const entry = this.contents.session_data;
    let data: unknown;
    try {
      data = JSON.parse(text);
    } catch (err) {
      throw new MalformedSessionError(this.name, `${entry} is not valid JSON: ${message(err)}`);
    }
    if (!isObject(data)) {
      throw new MalformedSessionError(this.name, `${entry} is not a JSON object`);
    }
    return data;
  }

  /**
   * The session data section's text as stored. For a parser that keeps integers above 2^53 exact, which
   * `JSON.parse` rounds.
   *
   * @returns The section's text, or null when the file has none.
   * @throws {@link MalformedSessionError} if the section is missing or unreadable.
   * @throws {@link EntryTooLargeError} if the section's entry declares more than 256 MiB decompressed.
   */
  sessionDataText(): string | null {
    const entry = this.contents.session_data;
    if (entry === null) {
      return null;
    }
    let bytes: Uint8Array | undefined;
    try {
      bytes = readEntries(this.#bytes, (name) => name === entry, this.name)[entry];
    } catch (err) {
      if (err instanceof EntryTooLargeError) {
        throw err;
      }
      throw new MalformedSessionError(this.name, `${entry} is unreadable: ${message(err)}`);
    }
    if (bytes === undefined) {
      throw new MalformedSessionError(this.name, `${entry} is missing`);
    }
    return decodeText(bytes);
  }

  #section(): LapTelemetrySection {
    if (this.#lapTelemetry === null) {
      throw new SectionNotPresentError(this.name, CONTENT_LAP_TELEMETRY);
    }
    return this.#lapTelemetry;
  }

  #listed(driver: number | Driver): number {
    const driverIndex = driverIndexOf(driver);
    if (!this.#section().drivers.has(driverIndex)) {
      throw new DriverNotFoundError(this.name, driverIndex, [...this.#rows.keys()]);
    }
    return driverIndex;
  }
}

export type { Drivers, Lap, PngtFile, EnvironmentTelemetry };

/**
 * Opens a .pngt file, checking its header and metadata. The whole file is held in memory. Rejects if the
 * file can't be read as pngt.
 *
 * @param input - A File or other Blob, or the file's bytes.
 * @param options - How to name the file in error messages.
 * @returns The open {@link PngtFile}.
 * @throws `TypeError` if the input isn't a Blob, an ArrayBuffer or a typed array.
 * @throws {@link NotAZipFileError} if the file isn't a ZIP archive.
 * @throws {@link InvalidHeaderError} if header.json is missing or invalid.
 * @throws {@link UnsupportedFormatError} if header.json names a format other than pngt.
 * @throws {@link UnsupportedVersionError} if this reader doesn't read the file's version.
 * @throws {@link InvalidManifestError} if manifest.json is missing or invalid.
 * @throws {@link MalformedSessionError} if the session, driver or lap metadata is missing or invalid.
 * @throws {@link EntryTooLargeError} if a metadata entry declares more than 256 MiB decompressed.
 */
export async function open(input: PngtInput, options: OpenOptions = {}): Promise<PngtFile> {
  const name = options.name ?? (isBlob(input) && "name" in input && typeof input.name === "string" && input.name
    ? input.name : "<pngt file>");
  return new PngtFile(await toBytes(input), name);
}

function readLapTelemetry(bytes: Uint8Array, path: string, version: number): LapTelemetrySection {
  let entries: ZipEntries;
  const names = new Set<string>();
  try {
    entries = readEntries(bytes, (name) => { names.add(name); return isMetadataEntry(name); }, path);
  } catch (err) {
    if (err instanceof EntryTooLargeError) {
      throw err;
    }
    throw new MalformedSessionError(path, `unreadable metadata entry: ${message(err)}`);
  }
  const sessionJson = readJson(entries, SESSION_ENTRY, path);
  const session = toSession(sessionJson.raw, sessionJson.text, path);

  const driversRaw = readJson(entries, DRIVERS_ENTRY, path).raw;
  const driverList = isObject(driversRaw) ? driversRaw.drivers ?? [] : undefined;
  if (!Array.isArray(driverList)) {
    throw new MalformedSessionError(path, `${DRIVERS_ENTRY} has no 'drivers' list`);
  }
  const drivers = new Drivers(driverList.map((d) => toDriver(d, path)), session.player_index, path);

  const manifest = buildManifest(readManifestJson(entries, path), version, path);

  const laps = new Map<number, readonly LapRow[]>();
  for (const driver of drivers) {
    const entry = lapsEntry(driver.driver_index);
    if (entries[entry] === undefined) {
      continue; // a restricted driver has no folder
    }
    const lapsRaw = readJson(entries, entry, path).raw;
    const lapList = isObject(lapsRaw) ? lapsRaw.laps ?? [] : undefined;
    if (!Array.isArray(lapList)) {
      throw new MalformedSessionError(path, `${entry} has no 'laps' list`);
    }
    const rows = lapList.map((lap) => toLapRow(lap, path, version >= 2));
    laps.set(driver.driver_index, rows.filter((row) => names.has(lapEntry(driver.driver_index, row.lap_number))));
  }
  return { session, drivers, manifest, laps };
}

function readManifestJson(entries: ZipEntries, path: string): unknown {
  const bytes = entries[MANIFEST_ENTRY];
  if (bytes === undefined) {
    throw new InvalidManifestError(path, `${MANIFEST_ENTRY} is missing`);
  }
  try {
    return JSON.parse(decodeText(bytes));
  } catch (err) {
    throw new InvalidManifestError(path, `${MANIFEST_ENTRY} is not valid JSON: ${message(err)}`);
  }
}

function driverIndexOf(driver: number | Driver): number {
  return typeof driver === "number" ? driver : driver.driver_index;
}

function isBlob(input: unknown): input is Blob {
  return typeof Blob !== "undefined" && input instanceof Blob;
}

async function toBytes(input: PngtInput): Promise<Uint8Array> {
  if (isBlob(input)) {
    return new Uint8Array(await input.arrayBuffer());
  }
  if (input instanceof ArrayBuffer) {
    return new Uint8Array(input);
  }
  if (ArrayBuffer.isView(input)) {
    return new Uint8Array(input.buffer, input.byteOffset, input.byteLength);
  }
  throw new TypeError("open() takes a Blob, an ArrayBuffer or a Uint8Array");
}

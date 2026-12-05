// Reads .pngt lap telemetry files, v1 and v2. Format: lib/pngt/SPEC.md. Mirrors lib/pngt's read API.

import {
  CONTENT_LAP_TELEMETRY,
  DRIVERS_ENTRY,
  MANIFEST_ENTRY,
  SESSION_ENTRY,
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
  toLap,
  toSession,
  type Contents,
  type Driver,
  type Lap,
  type Session,
  type ZipEntries,
} from "./archive.js";
import {
  LapDecodeError,
  buildManifest,
  decodeLapNpz,
  wantedKeys,
  type DecodeOptions,
  type LapArrays,
  type Manifest,
  type Sensor,
} from "./encoding.js";
import {
  CorruptedTelemetryError,
  DriverNotFoundError,
  EntryTooLargeError,
  InvalidManifestError,
  MalformedSessionError,
  SectionNotPresentError,
} from "./errors.js";

export { LAP_DISTANCE, LAP_TIME_MS } from "./archive.js";
export type { Contents, Driver, Lap, Session, SessionBest, Track } from "./archive.js";
export { decodeLap, parseManifest } from "./encoding.js";
export type { DecodeOptions, LapArrays, Manifest, Sensor, SensorType } from "./encoding.js";
export {
  CorruptedTelemetryError,
  DriverNotFoundError,
  EntryTooLargeError,
  InvalidHeaderError,
  InvalidManifestError,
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

  /** Throws DriverNotFoundError for an index the file doesn't list. */
  get(driverIndex: number): Driver {
    const driver = this.#byIndex.get(driverIndex);
    if (driver === undefined) {
      throw new DriverNotFoundError(this.#path, driverIndex);
    }
    return driver;
  }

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
  laps: Map<number, readonly Lap[]>;
}

/**
 * An open .pngt file, from open(). The header, metadata and every driver's laps are read and checked on
 * open; lap telemetry is decoded on each readLap(). Any of them rejects with EntryTooLargeError for an
 * entry that declares more than 256 MiB decompressed.
 *
 * A file without lap telemetry opens too: `session`, `drivers`, `sensors`, `manifest`, laps() and
 * readLap() then throw SectionNotPresentError.
 */
class PngtFile {
  readonly name: string;
  readonly version: number;
  readonly contents: Contents;
  readonly #bytes: Uint8Array;
  readonly #lapTelemetry: LapTelemetrySection | null;

  constructor(bytes: Uint8Array, name: string) {
    const header = readHeader(bytes, name);
    this.name = name;
    this.version = header.version;
    this.contents = header.contents;
    this.#bytes = bytes;
    this.#lapTelemetry = header.contents.lap_telemetry ? readLapTelemetry(bytes, name, header.version) : null;
  }

  get session(): Session {
    return this.#section().session;
  }

  get drivers(): Drivers {
    return this.#section().drivers;
  }

  /** The file's sensors by key, in manifest order. A lap holds some or all of them. */
  get sensors(): Readonly<Record<string, Sensor>> {
    return this.#section().manifest.sensors;
  }

  /** The parsed manifest, for decodeLap() on this file's lap bytes. */
  get manifest(): Manifest {
    return this.#section().manifest;
  }

  /**
   * A driver's laps, by driver_index or driver. [] for a driver with no telemetry (restricted). Throws
   * DriverNotFoundError for a driver the file doesn't list.
   */
  laps(driver: number | Driver): Lap[] {
    const section = this.#section();
    const driverIndex = typeof driver === "number" ? driver : driver.driver_index;
    if (!section.drivers.has(driverIndex)) {
      throw new DriverNotFoundError(this.name, driverIndex);
    }
    return [...(section.laps.get(driverIndex) ?? [])];
  }

  /**
   * One lap's arrays, decoded to float32, as decodeLap() returns them. `options.sensors` limits which
   * sensors are decoded. Rejects with DriverNotFoundError when the lap has no telemetry, and
   * CorruptedTelemetryError when its bytes don't decode.
   */
  async readLap(driver: number | Driver, lap: number | Lap, options: DecodeOptions = {}): Promise<LapArrays> {
    const section = this.#section();
    const wanted = wantedKeys(options.sensors);
    const driverIndex = typeof driver === "number" ? driver : driver.driver_index;
    const lapNumber = typeof lap === "number" ? lap : lap.lap_number;
    const entry = lapEntry(driverIndex, lapNumber);
    let raw: Uint8Array | undefined;
    try {
      raw = readEntries(this.#bytes, (name) => name === entry, this.name)[entry];
    } catch (err) {
      if (err instanceof EntryTooLargeError) {
        throw err;
      }
      throw new CorruptedTelemetryError(this.name, driverIndex, lapNumber, `unreadable entry: ${message(err)}`);
    }
    if (raw === undefined) {
      throw new DriverNotFoundError(this.name, driverIndex);
    }
    try {
      return decodeLapNpz(raw, section.manifest, wanted);
    } catch (err) {
      if (err instanceof LapDecodeError) {
        throw new CorruptedTelemetryError(this.name, driverIndex, lapNumber, err.message);
      }
      throw err;
    }
  }

  /**
   * The session data section as stored, parsed, or null when the file has none. Its contents are the
   * caller's to check. Rejects with MalformedSessionError if it is missing or not a JSON object.
   */
  async sessionData(): Promise<Record<string, unknown> | null> {
    const text = await this.sessionDataText();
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
   * The session data section's text as stored, or null when the file has none. For a parser that keeps
   * integers above 2^53 exact, which JSON.parse rounds. Rejects with MalformedSessionError if it is missing.
   */
  async sessionDataText(): Promise<string | null> {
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
}

export type { Drivers, PngtFile };

/**
 * Opens a .pngt file, checking its header and metadata. The whole file is held in memory. Rejects with
 * NotAZipFileError, InvalidHeaderError, UnsupportedFormatError, UnsupportedVersionError,
 * InvalidManifestError or MalformedSessionError.
 */
export async function open(input: PngtInput, options: OpenOptions = {}): Promise<PngtFile> {
  const name = options.name ?? (isBlob(input) && "name" in input && typeof input.name === "string" && input.name
    ? input.name : "<pngt file>");
  return new PngtFile(await toBytes(input), name);
}

function readLapTelemetry(bytes: Uint8Array, path: string, version: number): LapTelemetrySection {
  let entries: ZipEntries;
  try {
    entries = readEntries(bytes, isMetadataEntry, path);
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

  const laps = new Map<number, readonly Lap[]>();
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
    laps.set(driver.driver_index, Object.freeze(lapList.map((lap) => toLap(lap, path, version >= 2))));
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

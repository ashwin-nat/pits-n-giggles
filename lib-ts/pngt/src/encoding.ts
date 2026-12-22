// manifest.json and lap decoding, as lib/pngt/reader.py does. Format: lib/pngt/SPEC.md.

import { unzipSync } from "fflate";
import { parse as parseNpy, type NpyArray } from "npyjs";
import {
  MAX_ENTRY_BYTES,
  READABLE_VERSIONS,
  REQUIRED_COLUMNS,
  isObject,
  isReadableVersion,
  message,
} from "./archive.js";
import { InvalidManifestError, UnsupportedVersionError } from "./errors.js";

export type SensorType = "continuous" | "discrete";

/** A manifest.json sensor entry. */
export interface Sensor {
  readonly key: string;
  readonly label: string;
  /** Empty string when unitless. */
  readonly unit: string;
  readonly type: SensorType;
  /** false asks viewers to leave the sensor out of their sensor list. */
  readonly should_display: boolean;
  /** The sensor's known fixed [min, max], a display hint. */
  readonly range: readonly [number, number] | null;
}

interface Encoding {
  readonly scale: number;
  readonly order: number;
}

/** A file's manifest.json, parsed: the format version and the sensors. */
export class Manifest {
  readonly version: number;
  /** The file's sensors by key, in manifest order. Every lap holds all of them. */
  readonly sensors: Readonly<Record<string, Sensor>>;

  constructor(version: number, sensors: Sensor[], encodings: Map<string, Encoding>) {
    this.version = version;
    this.sensors = Object.freeze(Object.fromEntries(sensors.map((s) => [s.key, s])));
    ENCODINGS.set(this, encodings);
    Object.freeze(this);
  }
}

/** A lap's bytes that don't decode. Callers turn it into a CorruptedTelemetryError. */
export class LapDecodeError extends Error {}

// Kept off the Manifest so callers never see scale or order
const ENCODINGS = new WeakMap<Manifest, Map<string, Encoding>>();
const DEFAULT_ENCODING: Encoding = Object.freeze({ scale: 1, order: 0 });
// npyjs drops the byte order character and throws on big-endian, so "i2" is "<i2"
const LAP_DTYPES: Record<number, readonly string[]> = { 1: ["f4"], 2: ["i1", "i2", "i4"], 3: ["i1", "i2", "i4"] };
const NAN_INDEX_DTYPE = "u4";
const INT32_MAX = 2 ** 31 - 1;
const MANDATORY_CHANNELS = "mandatory_channels";
const NAN_SUFFIX = ".nan";
const SENSOR_TYPES: readonly string[] = ["continuous", "discrete"];

/** A lap's .npz, its array names checked against the manifest. */
export interface LapNpz {
  readonly bytes: Uint8Array;
  readonly names: ReadonlySet<string>;
}

/** Whether a lap of this file holds `key`: a manifest sensor, or one of the file's mandatory columns. */
export function listsKey(manifest: Manifest, key: string): boolean {
  return ENCODINGS.get(manifest)!.has(key);
}

/** Lists a lap's .npz without inflating it. Throws LapDecodeError. */
export function openLapNpz(bytes: Uint8Array, manifest: Manifest): LapNpz {
  const names = new Set<string>();
  try {
    unzipSync(bytes, { filter: ({ name }) => { names.add(name); return false; } });
  } catch (err) {
    throw new LapDecodeError(`not a readable .npz: ${message(err)}`);
  }
  for (const name of names) {
    const key = name.slice(0, -".npy".length);
    const isNanIndex = key.endsWith(NAN_SUFFIX) && names.has(`${key.slice(0, -NAN_SUFFIX.length)}.npy`);
    if (name.endsWith(".npy") && !isNanIndex && !listsKey(manifest, key)) {
      throw new LapDecodeError(`'${key}' has no manifest entry`);
    }
  }
  return { bytes, names };
}

/** One array of a lap, decoded to float32 with NaN restored. `key` is one listsKey() accepts. Throws LapDecodeError. */
export function decodeLapKey(npz: LapNpz, manifest: Manifest, key: string): Float32Array {
  const name = `${key}.npy`;
  const nanName = `${key}${NAN_SUFFIX}.npy`;
  if (!npz.names.has(name)) {
    throw new LapDecodeError(`the lap has no '${key}' array`);
  }
  let entries: Record<string, Uint8Array>;
  try {
    entries = unzipSync(npz.bytes, {
      filter: ({ name: entry, originalSize }) => {
        const read = entry === name || entry === nanName;
        if (read && originalSize > MAX_ENTRY_BYTES) {
          throw new LapDecodeError(`${entry} declares ${originalSize} bytes, above the ${MAX_ENTRY_BYTES}-byte limit`);
        }
        return read;
      },
    });
  } catch (err) {
    throw err instanceof LapDecodeError ? err : new LapDecodeError(`not a readable .npz: ${message(err)}`);
  }
  const allowed = LAP_DTYPES[manifest.version] ?? [];
  const stored = readNpy(entries, name);
  if (!allowed.includes(stored.dtype) || stored.shape.length !== 1 || stored.fortranOrder) {
    throw new LapDecodeError(`'${key}' is stored as ${stored.dtype} (${stored.shape.join(", ")}); version ` +
      `${manifest.version} allows 1-D ${allowed.join(", ")}`);
  }
  const decoded = decodeArray(storedValues(stored, name), ENCODINGS.get(manifest)!.get(key)!);
  if (npz.names.has(nanName)) {
    const indices = readNpy(entries, nanName);
    if (indices.dtype !== NAN_INDEX_DTYPE || storedValues(indices, nanName).some((i) => i >= decoded.length)) {
      throw new LapDecodeError(`${nanName} is not uint32 indices into '${key}'`);
    }
    storedValues(indices, nanName).forEach((i) => { decoded[i] = NaN; });
  }
  return decoded;
}

/** manifest.json, with each array's encoding: from the manifest from v2 on, the identity in v1. */
export function buildManifest(raw: unknown, version: unknown, path: string): Manifest {
  if (!isReadableVersion(version)) {
    throw new UnsupportedVersionError(path, version, READABLE_VERSIONS);
  }
  const sensorsRaw = isObject(raw) ? raw.sensors ?? {} : undefined;
  if (!isObject(raw) || !isObject(sensorsRaw)) {
    throw new InvalidManifestError(path, "not a JSON object with a 'sensors' object");
  }
  const encoded = version >= 2;
  const channels = raw[MANDATORY_CHANNELS];
  if (encoded && !isObject(channels)) {
    throw new InvalidManifestError(path, `'${MANDATORY_CHANNELS}' is missing`);
  }

  const encodings = new Map<string, Encoding>();
  if (encoded && isObject(channels)) {
    for (const key of new Set([...REQUIRED_COLUMNS, ...Object.keys(channels)])) {
      const channel = Object.hasOwn(channels, key) ? channels[key] : undefined;
      encodings.set(key, parseEncoding(isObject(channel) ? channel.encoding : undefined, key, path));
    }
  } else {
    REQUIRED_COLUMNS.forEach((key) => encodings.set(key, DEFAULT_ENCODING));
  }
  const sensors = Object.entries(sensorsRaw).map(([key, meta]) => {
    const sensor = toSensor(key, meta, path);
    const encoding = encoded ? parseEncoding(isObject(meta) ? meta.encoding : undefined, key, path) : DEFAULT_ENCODING;
    checkSensor(sensor, encoding, path);
    encodings.set(key, encoding);
    return sensor;
  });
  return new Manifest(version, sensors, encodings);
}

function toSensor(key: string, meta: unknown, path: string): Sensor {
  if (!isObject(meta)) {
    throw new InvalidManifestError(path, `sensor '${key}' is not a JSON object`);
  }
  for (const required of ["label", "unit", "type"]) {
    if (!Object.hasOwn(meta, required)) {
      throw new InvalidManifestError(path, `sensor '${key}' is missing required field '${required}'`);
    }
  }
  if (!SENSOR_TYPES.includes(meta.type as string)) {
    throw new InvalidManifestError(path, `sensor '${key}' has invalid type ${JSON.stringify(meta.type)}`);
  }
  const range = Object.hasOwn(meta, "range") ? meta.range : null;
  if (range !== null && !(Array.isArray(range) && range.length === 2 && range.every((v) => typeof v === "number"))) {
    throw new InvalidManifestError(path, `sensor '${key}' has invalid range ${JSON.stringify(range)}`);
  }
  return Object.freeze({
    key,
    label: meta.label as string,
    unit: meta.unit as string,
    type: meta.type as SensorType,
    should_display: (Object.hasOwn(meta, "should_display") ? meta.should_display : true) as boolean,
    range: range === null ? null : Object.freeze([range[0], range[1]] as [number, number]),
  });
}

function checkSensor(sensor: Sensor, encoding: Encoding, path: string): void {
  const { key, range, type } = sensor;
  if (range !== null && range[0] >= range[1]) {
    throw new InvalidManifestError(path, `sensor '${key}' range [${range}] is not [min, max] with min < max`);
  }
  if (range !== null && Math.max(Math.abs(range[0]), Math.abs(range[1])) / encoding.scale > INT32_MAX >> encoding.order) {
    throw new InvalidManifestError(path, `sensor '${key}' range [${range}] does not fit in int32 at its encoding`);
  }
  if (type === "discrete" && (encoding.scale !== 1 || encoding.order !== 0)) {
    throw new InvalidManifestError(path, `discrete sensor '${key}' must be stored with scale 1, order 0`);
  }
}

function parseEncoding(raw: unknown, key: string, path: string): Encoding {
  if (!isObject(raw)) {
    throw new InvalidManifestError(path, `'${key}' has no 'encoding'`);
  }
  const { scale, order } = raw;
  if (typeof scale !== "number" || !Number.isFinite(scale) || scale <= 0) {
    throw new InvalidManifestError(path, `'${key}' has invalid scale ${JSON.stringify(scale)}`);
  }
  if (order !== 0 && order !== 1 && order !== 2) {
    throw new InvalidManifestError(path, `'${key}' has invalid order ${JSON.stringify(order)}`);
  }
  return Object.freeze({ scale, order });
}

/** `order` running sums, then times scale, as float32. Sums of int32 values stay exact in float64 to 2^53. */
function decodeArray(stored: ArrayLike<number>, { scale, order }: Encoding): Float32Array {
  const decoded = new Float32Array(stored.length);
  let first = 0;
  let second = 0;
  for (let i = 0; i < stored.length; i++) {
    let value = stored[i] as number;
    if (order >= 1) {
      first += value;
      value = first;
    }
    if (order >= 2) {
      second += value;
      value = second;
    }
    decoded[i] = value * scale;
  }
  return decoded;
}

function readNpy(entries: Record<string, Uint8Array>, name: string): NpyArray {
  const bytes = entries[name];
  if (bytes === undefined) {
    throw new LapDecodeError(`${name} was not read`);
  }
  // parse() views the rest of the buffer it gets, so it gets this entry alone
  const whole = bytes.byteOffset === 0 && bytes.byteLength === bytes.buffer.byteLength;
  const buffer = (whole ? bytes.buffer : bytes.slice().buffer) as ArrayBuffer;
  try {
    return parseNpy(buffer);
  } catch (err) {
    throw new LapDecodeError(`${name}: ${message(err)}`);
  }
}

/** The array's values as its header's shape counts them. Only for a dtype already checked to be numeric. */
function storedValues(stored: NpyArray, name: string): Int8Array | Int16Array | Int32Array | Uint32Array | Float32Array {
  const data = stored.data as Int8Array | Int16Array | Int32Array | Uint32Array | Float32Array;
  const count = stored.shape.reduce((a, b) => a * b, 1);
  if (data.length < count) {
    throw new LapDecodeError(`${name} holds ${data.length} values, its header says ${count}`);
  }
  return data.subarray(0, count);
}

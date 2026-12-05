// manifest.json and lap decoding, v1 and v2, as lib/pngt/reader.py does. Format: lib/pngt/SPEC.md.

import { unzipSync } from "fflate";
import { parse as parseNpy, type NpyArray } from "npyjs";
import {
  MANDATORY_TELEMETRY_KEYS,
  MANIFEST_ENTRY,
  MAX_ENTRY_BYTES,
  READABLE_VERSIONS,
  decodeText,
  isObject,
  isReadableVersion,
  message,
} from "./archive.js";
import { CorruptedTelemetryError, InvalidManifestError, UnsupportedVersionError } from "./errors.js";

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

/** One lap's arrays by key, decoded to float32, NaN where a sample is missing. */
export type LapArrays = Record<string, Float32Array>;

export interface DecodeOptions {
  /** Sensor keys to decode; lap_distance and lap_time_ms always come back. Keys a lap lacks are ignored. */
  readonly sensors?: readonly string[];
}

interface Encoding {
  readonly scale: number;
  readonly order: number;
}

/** A file's manifest.json, parsed: what decodeLap() needs to decode that file's laps. */
export class Manifest {
  readonly version: number;
  /** The file's sensors by key, in manifest order. A lap holds some or all of them. */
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
const LAP_DTYPES: Record<number, readonly string[]> = { 1: ["f4"], 2: ["i1", "i2", "i4"] };
const NAN_INDEX_DTYPE = "u4";
const INT32_MAX = 2 ** 31 - 1;
const MANDATORY_CHANNELS = "mandatory_channels";
const NAN_SUFFIX = ".nan";
const LAP_BYTES = "lap bytes";
const SENSOR_TYPES: readonly string[] = ["continuous", "discrete"];

/**
 * A manifest.json held away from its file, for decodeLap(). `version` is the file's header version.
 * Throws UnsupportedVersionError and InvalidManifestError.
 */
export function parseManifest(manifestJson: string | Uint8Array, version: number): Manifest {
  let raw: unknown;
  try {
    raw = JSON.parse(typeof manifestJson === "string" ? manifestJson : decodeText(manifestJson));
  } catch (err) {
    throw new InvalidManifestError(MANIFEST_ENTRY, `not valid JSON: ${message(err)}`);
  }
  return buildManifest(raw, version, MANIFEST_ENTRY);
}

/**
 * Decodes one lap's .npz bytes, v1 or v2, into float32 arrays by key with NaN restored: lap_distance,
 * lap_time_ms and each sensor the lap holds, or only those of `options.sensors` it holds. `manifest` is
 * the file's, from PngtFile.manifest or parseManifest(). Throws CorruptedTelemetryError when the bytes
 * are not a readable lap .npz, or hold an array the manifest doesn't list or in a dtype its version
 * doesn't allow.
 */
export function decodeLap(bytes: Uint8Array | ArrayBuffer, manifest: Manifest, options: DecodeOptions = {}): LapArrays {
  const wanted = wantedKeys(options.sensors);
  try {
    return decodeLapNpz(bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes), manifest, wanted);
  } catch (err) {
    if (err instanceof LapDecodeError) {
      throw new CorruptedTelemetryError(LAP_BYTES, null, null, err.message);
    }
    throw err;
  }
}

/** The keys a lap read decodes, or null for all. Throws TypeError for a lone key. */
export function wantedKeys(sensors: readonly string[] | undefined): Set<string> | null {
  if (sensors === undefined || sensors === null) {
    return null;
  }
  if (typeof sensors === "string") {
    throw new TypeError("sensors is a list of sensor keys, not a single key");
  }
  return new Set([...MANDATORY_TELEMETRY_KEYS, ...sensors]);
}

/** decodeLap() without the error wrapping. Throws LapDecodeError. */
export function decodeLapNpz(bytes: Uint8Array, manifest: Manifest, wanted: Set<string> | null): LapArrays {
  const encodings = ENCODINGS.get(manifest);
  if (encodings === undefined) {
    throw new TypeError("manifest is not one parseManifest() or PngtFile.manifest returned");
  }
  const allowed = LAP_DTYPES[manifest.version] ?? [];
  const names: string[] = [];
  let entries: Record<string, Uint8Array>;
  try {
    entries = unzipSync(bytes, {
      filter: ({ name, originalSize }) => {
        names.push(name);
        const key = name.slice(0, -".npy".length);
        const read = wanted === null || wanted.has(key) ||
          (key.endsWith(NAN_SUFFIX) && wanted.has(key.slice(0, -NAN_SUFFIX.length)));
        if (read && originalSize > MAX_ENTRY_BYTES) {
          throw new LapDecodeError(`${name} declares ${originalSize} bytes, above the ${MAX_ENTRY_BYTES}-byte limit`);
        }
        return read;
      },
    });
  } catch (err) {
    throw new LapDecodeError(`not a readable .npz: ${message(err)}`);
  }

  const present = new Set(names);
  const arrays: [string, Float32Array][] = [];
  for (const name of names) {
    if (!name.endsWith(".npy")) {
      continue;
    }
    const key = name.slice(0, -".npy".length);
    if (key.endsWith(NAN_SUFFIX) && present.has(`${key.slice(0, -NAN_SUFFIX.length)}.npy`)) {
      continue;
    }
    const encoding = encodings.get(key);
    if (encoding === undefined) {
      throw new LapDecodeError(`'${key}' has no manifest entry`);
    }
    if (wanted !== null && !wanted.has(key)) {
      continue;
    }
    const stored = readNpy(entries, name);
    if (!allowed.includes(stored.dtype) || stored.shape.length !== 1 || stored.fortranOrder) {
      throw new LapDecodeError(`'${key}' is stored as ${stored.dtype} (${stored.shape.join(", ")}); version ` +
        `${manifest.version} allows 1-D ${allowed.join(", ")}`);
    }
    const decoded = decodeArray(storedValues(stored, name), encoding);
    const nanName = `${key}${NAN_SUFFIX}.npy`;
    if (present.has(nanName)) {
      const indices = readNpy(entries, nanName);
      if (indices.dtype !== NAN_INDEX_DTYPE || storedValues(indices, nanName).some((i) => i >= decoded.length)) {
        throw new LapDecodeError(`${nanName} is not uint32 indices into '${key}'`);
      }
      storedValues(indices, nanName).forEach((i) => { decoded[i] = NaN; });
    }
    arrays.push([key, decoded]);
  }
  return Object.fromEntries(arrays);
}

/** manifest.json, with each array's encoding: from the manifest in v2, the identity in v1. */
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
  for (const key of MANDATORY_TELEMETRY_KEYS) {
    const channel = isObject(channels) ? channels[key] : undefined;
    encodings.set(key, encoded ? parseEncoding(isObject(channel) ? channel.encoding : undefined, key, path)
      : DEFAULT_ENCODING);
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

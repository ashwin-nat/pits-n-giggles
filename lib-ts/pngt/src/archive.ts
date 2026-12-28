// The .pngt container: zip entries, header.json, and the session, driver and lap metadata normalised as
// lib/pngt/reader.py does. Format: lib/pngt/SPEC.md.

import { unzipSync } from "fflate";
import {
  EntryTooLargeError,
  InvalidHeaderError,
  MalformedSessionError,
  NotAZipFileError,
  UnsupportedFormatError,
  UnsupportedVersionError,
} from "./errors.js";

// The columns every file has, whatever its version: lap distance in metres, elapsed lap time in milliseconds.
// A file's manifest lists any others, such as frame_id from version 3 on
export const REQUIRED_COLUMNS: readonly string[] = ["lap_distance", "lap_time_ms"];

export const READABLE_VERSIONS: readonly number[] = [1, 2, 3];
export const CONTENT_LAP_TELEMETRY = "lap_telemetry";
export const CONTENT_SESSION_DATA = "session_data";
export const MANIFEST_ENTRY = "manifest.json";
export const SESSION_ENTRY = "session.json";
export const DRIVERS_ENTRY = "drivers.json";
export const ENVIRONMENT_TELEMETRY_ENTRY = "environment_telemetry.npz";
/** Largest decompressed size an entry may declare. fflate inflates no further than that, so this bounds a zip bomb. */
export const MAX_ENTRY_BYTES = 256 * 1024 * 1024;
const HEADER_ENTRY = "header.json";
const HEADER_FORMAT = "pngt";
const ZIP_MAGIC = [0x50, 0x4b, 0x03, 0x04]; // PK\x03\x04
const LAPS_ENTRY = /^drivers\/[^/]+\/laps\.json$/;

export type ZipEntries = Record<string, Uint8Array>;

/** Which sections the file holds, from header.json. */
export interface Contents {
  readonly lap_telemetry: boolean;
  /** The session data entry's name, or null when the file holds none. */
  readonly session_data: string | null;
}

export interface Track {
  readonly id: number;
  readonly name: string;
}

export interface SessionBest {
  readonly driver_index: number;
  readonly lap_number: number;
  readonly lap_time_ms: number;
}

/** session.json's `laps`: how many laps the file holds, over every driver, and the fastest valid one. */
export interface SessionLaps {
  readonly count: number;
  readonly session_best: SessionBest | null;
}

/** session.json. Optional fields a file lacks are null. */
export interface Session {
  /** An unsigned 64-bit integer, so a string: a JS number would round it. */
  readonly session_uid: string;
  readonly session_name: string;
  readonly session_type: string;
  readonly app_version: string;
  readonly game_year: number;
  readonly formula: string;
  readonly game_version: string;
  readonly timestamp: string;
  readonly track: Track;
  readonly track_length_m: number | null;
  readonly player_index: number | null;
  readonly sector_starts_m: readonly [number, number] | null;
  readonly ers_max_capacity_j: number | null;
  readonly laps: SessionLaps;
}

/** A drivers.json entry. */
export interface Driver {
  readonly driver_index: number;
  readonly name: string;
  readonly team: string;
  readonly car_number: number;
  readonly nationality: string | null;
  readonly platform: string | null;
  readonly is_telemetry_public: boolean;
}

/** A laps.json entry. Optional fields a file lacks are null; pit flags are null in version 1 files. */
export interface LapRow {
  readonly lap_number: number;
  readonly lap_time_ms: number | null;
  readonly valid: boolean;
  readonly tyre_compound: string;
  readonly tyre_laps: number;
  readonly pit_in_lap: boolean | null;
  readonly pit_out_lap: boolean | null;
  readonly ers_harvest_limit_j: number | null;
  readonly sector_ends_ms: readonly [number, number] | null;
  readonly num_points: number;
  readonly is_good: boolean;
  readonly start_distance_m: number | null;
  readonly end_distance_m: number | null;
  readonly max_gap_m: number | null;
  /** The lap started from rest on the grid; its coverage may begin anywhere past the line. */
  readonly standing_start: boolean | null;
  /** The car had overtake mode on this lap (2026 regulations). */
  readonly overtake_active: boolean | null;
}

const textDecoder = new TextDecoder("utf-8");

export function decodeText(bytes: Uint8Array): string {
  return textDecoder.decode(bytes);
}

export function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isReadableVersion(version: unknown): version is number {
  return typeof version === "number" && READABLE_VERSIONS.includes(version);
}

export function lapsEntry(driverIndex: number): string {
  return `drivers/${pad(driverIndex, 2)}/laps.json`;
}

export function lapEntry(driverIndex: number, lapNumber: number): string {
  return `drivers/${pad(driverIndex, 2)}/lap_${pad(lapNumber, 3)}.npz`;
}

/**
 * The entries `accept` names, inflating no others. Throws EntryTooLargeError for one that declares more
 * than MAX_ENTRY_BYTES, and fflate's error on a broken archive.
 */
export function readEntries(bytes: Uint8Array, accept: (name: string) => boolean, path: string): ZipEntries {
  return unzipSync(bytes, {
    filter: (file) => {
      if (!accept(file.name)) {
        return false;
      }
      if (file.originalSize > MAX_ENTRY_BYTES) {
        throw new EntryTooLargeError(path, file.name, file.originalSize, MAX_ENTRY_BYTES);
      }
      return true;
    },
  });
}

/** The entries open() reads up front: everything but the lap arrays and the session data. */
export function isMetadataEntry(name: string): boolean {
  return name === MANIFEST_ENTRY || name === SESSION_ENTRY || name === DRIVERS_ENTRY || LAPS_ENTRY.test(name);
}

/** Checks the zip, then header.json's format and version, and returns the version and contents. */
export function readHeader(bytes: Uint8Array, path: string): { version: number; contents: Contents } {
  if (bytes.length < ZIP_MAGIC.length || ZIP_MAGIC.some((b, i) => bytes[i] !== b)) {
    throw new NotAZipFileError(path);
  }
  let raw: Uint8Array | undefined;
  try {
    raw = readEntries(bytes, (name) => name === HEADER_ENTRY, path)[HEADER_ENTRY];
  } catch (err) {
    throw err instanceof EntryTooLargeError ? err : new NotAZipFileError(path);
  }
  if (raw === undefined) {
    throw new InvalidHeaderError(path, `${HEADER_ENTRY} is missing`);
  }
  let header: unknown;
  try {
    header = JSON.parse(decodeText(raw));
  } catch (err) {
    throw new InvalidHeaderError(path, `${HEADER_ENTRY} is not valid JSON: ${message(err)}`);
  }
  if (!isObject(header) || !Object.hasOwn(header, "format") || !Object.hasOwn(header, "version")) {
    throw new InvalidHeaderError(path, `${HEADER_ENTRY} is missing required keys 'format'/'version'`);
  }
  if (header.format !== HEADER_FORMAT) {
    throw new UnsupportedFormatError(path, header.format);
  }
  // A JSON true is not version 1
  if (!isReadableVersion(header.version)) {
    throw new UnsupportedVersionError(path, header.version, READABLE_VERSIONS);
  }
  return { version: header.version, contents: readContents(header.contents, path) };
}

/** A JSON entry, parsed, and its text. */
export function readJson(entries: ZipEntries, name: string, path: string): { raw: unknown; text: string } {
  const bytes = entries[name];
  if (bytes === undefined) {
    throw new MalformedSessionError(path, `${name} is missing`);
  }
  const text = decodeText(bytes);
  try {
    return { raw: JSON.parse(text), text };
  } catch (err) {
    throw new MalformedSessionError(path, `${name} is not valid JSON: ${message(err)}`);
  }
}

export function toSession(raw: unknown, text: string, path: string): Session {
  const where = SESSION_ENTRY;
  const session = object(raw, where, path);
  const track = object(field(session, "track", where, path), `${where} track`, path);
  const laps = object(field(session, "laps", where, path), `${where} laps`, path);
  const bestRaw = optional(laps, "session_best");
  const best = bestRaw === null ? null : object(bestRaw, `${where} session_best`, path);
  return deepFreeze({
    session_uid: sessionUid(field(session, "session_uid", where, path), text, path),
    session_name: field(session, "session_name", where, path) as string,
    session_type: field(session, "session_type", where, path) as string,
    app_version: field(session, "app_version", where, path) as string,
    game_year: field(session, "game_year", where, path) as number,
    formula: field(session, "formula", where, path) as string,
    game_version: field(session, "game_version", where, path) as string,
    timestamp: field(session, "timestamp", where, path) as string,
    track: {
      id: field(track, "id", where, path) as number,
      name: field(track, "name", where, path) as string,
    },
    track_length_m: optional(session, "track_length_m") as number | null,
    player_index: optional(session, "player_index") as number | null,
    sector_starts_m: copyPair(optional(session, "sector_starts_m")),
    ers_max_capacity_j: optional(session, "ers_max_capacity_j") as number | null,
    laps: {
      count: field(laps, "count", where, path) as number,
      session_best: best === null ? null : {
        driver_index: field(best, "driver_index", where, path) as number,
        lap_number: field(best, "lap_number", where, path) as number,
        lap_time_ms: field(best, "lap_time_ms", where, path) as number,
      },
    },
  });
}

export function toDriver(raw: unknown, path: string): Driver {
  const where = `${DRIVERS_ENTRY} entry`;
  const driver = object(raw, where, path);
  return Object.freeze({
    driver_index: field(driver, "driver_index", where, path) as number,
    name: field(driver, "name", where, path) as string,
    team: field(driver, "team", where, path) as string,
    car_number: field(driver, "car_number", where, path) as number,
    nationality: optional(driver, "nationality") as string | null,
    platform: optional(driver, "platform") as string | null,
    is_telemetry_public: field(driver, "is_telemetry_public", where, path) as boolean,
  });
}

/** `pitFlagsKnown` is false for version 1 files, whose pit flags are unreliable. */
export function toLapRow(raw: unknown, path: string, pitFlagsKnown: boolean): LapRow {
  const where = "laps.json entry";
  const lap = object(raw, where, path);
  return deepFreeze({
    lap_number: field(lap, "lap_number", where, path) as number,
    lap_time_ms: optional(lap, "lap_time_ms") as number | null,
    valid: Boolean(field(lap, "valid", where, path)), // 0/1 in most v1 files
    tyre_compound: field(lap, "tyre_compound", where, path) as string,
    tyre_laps: field(lap, "tyre_laps", where, path) as number,
    pit_in_lap: pitFlagsKnown ? field(lap, "pit_in_lap", where, path) as boolean : null,
    pit_out_lap: pitFlagsKnown ? field(lap, "pit_out_lap", where, path) as boolean : null,
    ers_harvest_limit_j: optional(lap, "ers_harvest_limit_j") as number | null,
    sector_ends_ms: copyPair(optional(lap, "sector_ends_ms")),
    num_points: field(lap, "num_points", where, path) as number,
    is_good: field(lap, "is_good", where, path) as boolean,
    start_distance_m: optional(lap, "start_distance_m") as number | null,
    end_distance_m: optional(lap, "end_distance_m") as number | null,
    max_gap_m: optional(lap, "max_gap_m") as number | null,
    standing_start: optional(lap, "standing_start") as boolean | null,
    overtake_active: optional(lap, "overtake_active") as boolean | null,
  });
}

export function message(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

function readContents(contents: unknown, path: string): Contents {
  // Absent in older files, which hold lap telemetry only
  if (contents === undefined || contents === null) {
    return { lap_telemetry: true, session_data: null };
  }
  if (!isObject(contents)) {
    throw new InvalidHeaderError(path, "'contents' is not an object");
  }
  const sessionData = contents[CONTENT_SESSION_DATA] ?? null;
  if (sessionData !== null && !(isObject(sessionData) && typeof sessionData.path === "string")) {
    throw new InvalidHeaderError(path, "'contents.session_data' has no 'path'");
  }
  return Object.freeze({
    // {} counts as present: test for null, not truthiness
    lap_telemetry: (contents[CONTENT_LAP_TELEMETRY] ?? null) !== null,
    session_data: sessionData === null ? null : sessionData.path as string,
  });
}

/** session_uid exceeds 2^53, so it comes from the JSON text, not the parsed number. */
function sessionUid(parsed: unknown, text: string, path: string): string {
  if (typeof parsed === "string") {
    return parsed;
  }
  if (typeof parsed !== "number") {
    throw new MalformedSessionError(path, `${SESSION_ENTRY} session_uid is not a number`);
  }
  const lexeme = topLevelLexeme(text, "session_uid");
  return lexeme !== undefined && /^-?\d+$/.test(lexeme) ? lexeme : String(parsed);
}

/** The number literal of a top-level member of valid JSON object text, as written. The last one wins, as in JSON.parse. */
function topLevelLexeme(text: string, key: string): string | undefined {
  let depth = 0;
  let expectKey = false;
  let found: string | undefined;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === '"') {
      const end = stringEnd(text, i);
      if (depth === 1 && expectKey) {
        expectKey = false;
        let j = text.indexOf(":", end) + 1;
        while (/\s/.test(text[j] ?? "")) j++;
        if (JSON.parse(text.slice(i, end + 1)) === key) {
          found = /^[-+0-9.eE]+/.exec(text.slice(j))?.[0];
        }
        i = j - 1;
      } else {
        i = end;
      }
    } else if (c === "{" || c === "[") {
      depth++;
      expectKey = depth === 1 && c === "{";
    } else if (c === "}" || c === "]") {
      depth--;
    } else if (c === "," && depth === 1) {
      expectKey = true;
    }
  }
  return found;
}

function stringEnd(text: string, start: number): number {
  let i = start + 1;
  while (i < text.length && text[i] !== '"') {
    i += text[i] === "\\" ? 2 : 1;
  }
  return i;
}

function object(value: unknown, where: string, path: string): Record<string, unknown> {
  if (!isObject(value)) {
    throw new MalformedSessionError(path, `${where} is not a JSON object`);
  }
  return value;
}

function field(raw: Record<string, unknown>, key: string, where: string, path: string): unknown {
  if (!Object.hasOwn(raw, key)) {
    throw new MalformedSessionError(path, `${where} missing required field '${key}'`);
  }
  return raw[key];
}

function optional(raw: Record<string, unknown>, key: string): unknown {
  return Object.hasOwn(raw, key) ? raw[key] ?? null : null;
}

function copyPair(value: unknown): readonly [number, number] | null {
  return value === null ? null : Array.isArray(value) ? [...value] as [number, number] : value as [number, number];
}

function deepFreeze<T>(value: T): T {
  if (typeof value === "object" && value !== null) {
    Object.values(value).forEach(deepFreeze);
    Object.freeze(value);
  }
  return value;
}

function pad(n: number, width: number): string {
  return String(n).padStart(width, "0");
}

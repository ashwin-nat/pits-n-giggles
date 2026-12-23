// The same class names as lib/pngt/exceptions.py. `name` is set by hand because the minified browser
// build renames classes.

/** Base class of every error this library throws for a file that breaks the format. */
export class PngtError extends Error {
  override name = "PngtError";
}

/** The input is not a ZIP archive. */
export class NotAZipFileError extends PngtError {
  override name = "NotAZipFileError";
  constructor(path: string) {
    super(`Not a valid ZIP file: ${path}`);
  }
}

/** header.json is missing, not JSON, or lacks `format` or `version`. */
export class InvalidHeaderError extends PngtError {
  override name = "InvalidHeaderError";
  constructor(path: string, reason: string) {
    super(`Invalid header.json in ${path}: ${reason}`);
  }
}

/** manifest.json is missing or not JSON, or a sensor or mandatory channel entry is invalid. */
export class InvalidManifestError extends PngtError {
  override name = "InvalidManifestError";
  constructor(path: string, reason: string) {
    super(`Invalid manifest.json in ${path}: ${reason}`);
  }
}

/** The ZIP's header.json names a format other than "pngt". */
export class UnsupportedFormatError extends PngtError {
  override name = "UnsupportedFormatError";
  constructor(path: string, actualFormat: unknown) {
    super(`Unsupported format ${repr(actualFormat)} in ${path} (expected 'pngt')`);
  }
}

/** The file's version is not one this reader reads. */
export class UnsupportedVersionError extends PngtError {
  override name = "UnsupportedVersionError";
  constructor(path: string, actualVersion: unknown, supportedVersions: readonly number[]) {
    super(`Unsupported pngt version ${repr(actualVersion)} in ${path} (supported: ${supportedVersions.join(", ")})`);
  }
}

/** session.json, drivers.json, a laps.json or the session data entry is missing, not JSON, or lacks a required field. */
export class MalformedSessionError extends PngtError {
  override name = "MalformedSessionError";
  constructor(path: string, reason: string) {
    super(`Malformed session data in ${path}: ${reason}`);
  }
}

/** A read needs a section (`lap_telemetry`, `session_data`) the file does not hold. */
export class SectionNotPresentError extends PngtError {
  override name = "SectionNotPresentError";
  readonly section: string;
  constructor(path: string, section: string) {
    super(`${path} has no ${section} section`);
    this.section = section;
  }
}

/** A ZIP entry declares a decompressed size above the reader's limit. */
export class EntryTooLargeError extends PngtError {
  override name = "EntryTooLargeError";
  constructor(path: string, entry: string, size: number, limit: number) {
    super(`${entry} in ${path} declares ${size} bytes, above the ${limit}-byte limit`);
  }
}

/**
 * The file doesn't list the driver. `available` is the driver indices with telemetry (from PngtFile.lap() and
 * laps()), or every listed one (from Drivers.get()).
 */
export class DriverNotFoundError extends PngtError {
  override name = "DriverNotFoundError";
  readonly driver_index: number;
  readonly available: readonly number[];
  constructor(path: string, driverIndex: number, available: readonly number[]) {
    super(`No driver_index ${driverIndex} in ${path} (available: [${available.join(", ")}])`);
    this.driver_index = driverIndex;
    this.available = available;
  }
}

/** The file holds no telemetry for the lap. `available` is the driver's lap numbers that it does. */
export class LapNotFoundError extends PngtError {
  override name = "LapNotFoundError";
  readonly driver_index: number;
  readonly lap: number;
  readonly available: readonly number[];
  constructor(path: string, driverIndex: number, lap: number, available: readonly number[]) {
    super(`No telemetry for driver_index ${driverIndex}, lap ${lap} in ${path} (available: [${available.join(", ")}])`);
    this.driver_index = driverIndex;
    this.lap = lap;
    this.available = available;
  }
}

/** A lap's bytes are not a readable lap .npz. */
export class CorruptedTelemetryError extends PngtError {
  override name = "CorruptedTelemetryError";
  constructor(path: string, driverIndex: number, lapNumber: number, reason: string) {
    super(`Corrupted telemetry for driver_index ${driverIndex}, lap ${lapNumber} in ${path}: ${reason}`);
  }
}

/** The manifest lists environment sensors, and environment_telemetry.npz is missing or doesn't decode. */
export class CorruptedEnvironmentTelemetryError extends PngtError {
  override name = "CorruptedEnvironmentTelemetryError";
  constructor(path: string, reason: string) {
    super(`Corrupted environment telemetry in ${path}: ${reason}`);
  }
}

function repr(value: unknown): string {
  return JSON.stringify(value) ?? String(value);
}

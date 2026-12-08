// Errors for what lap-analyzer reads itself: the server's lap arrays, and a dropped
// file with no lap recording. A dropped file's format errors come from pngt.

export class PngtError extends Error {}

export class NotAZipFileError extends PngtError {
  constructor(path: string) {
    super(`Not a valid ZIP file: ${path}`);
  }
}

export class MalformedSessionError extends PngtError {
  constructor(path: string, reason: string) {
    super(`Malformed session data in ${path}: ${reason}`);
  }
}

// The file is a valid .pngt, but holds only session data. Message is user-facing (shown on drop).
export class NoLapRecordingError extends PngtError {
  constructor(path: string) {
    super(`${path} has no lap recording (it only holds session data), so there is nothing to analyze.`);
  }
}

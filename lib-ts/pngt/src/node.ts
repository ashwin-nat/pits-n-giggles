// pngt for Node: the core API plus open() by path. The core entry stays free of node: imports for browsers.

import { readFile } from "node:fs/promises";
import { open as openInput, type PngtFile } from "./index.js";

export * from "./index.js";

// The errors are named by module: TypeDoc can't resolve a bare name that `export *` only re-exports
/**
 * Opens a .pngt file by path, checking its header and metadata. Rejects if the file can't be read.
 *
 * @param path - The file's path, or a file: URL.
 * @returns The open {@link PngtFile}.
 * @throws Node's file system errors, if the path can't be read.
 * @throws {@link "@pits_n_giggles/pngt".NotAZipFileError | NotAZipFileError} if the file isn't a ZIP archive.
 * @throws {@link "@pits_n_giggles/pngt".InvalidHeaderError | InvalidHeaderError} if header.json is missing or invalid.
 * @throws {@link "@pits_n_giggles/pngt".UnsupportedFormatError | UnsupportedFormatError} if header.json names a format other than pngt.
 * @throws {@link "@pits_n_giggles/pngt".UnsupportedVersionError | UnsupportedVersionError} if this reader doesn't read the file's version.
 * @throws {@link "@pits_n_giggles/pngt".InvalidManifestError | InvalidManifestError} if manifest.json is missing or invalid.
 * @throws {@link "@pits_n_giggles/pngt".MalformedSessionError | MalformedSessionError} if the session, driver or lap metadata is missing or invalid.
 * @throws {@link "@pits_n_giggles/pngt".EntryTooLargeError | EntryTooLargeError} if a metadata entry declares more than 256 MiB decompressed.
 */
export async function open(path: string | URL): Promise<PngtFile> {
  return openInput(await readFile(path), { name: String(path) });
}

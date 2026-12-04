// pngt for Node: the core API plus open() by path. The core entry stays free of node: imports for browsers.

import { readFile } from "node:fs/promises";
import { open as openInput, type PngtFile } from "./index.js";

export * from "./index.js";

/** Opens a .pngt file by path. Rejects with what open() from "pngt" rejects with, and Node's file errors. */
export async function open(path: string | URL): Promise<PngtFile> {
  return openInput(await readFile(path), { name: String(path) });
}

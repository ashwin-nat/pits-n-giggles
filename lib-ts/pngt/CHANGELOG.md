# pngt (npm) changelog

Releases of the `@pits_n_giggles/pngt` package on npm. Changes to the file format itself are in the
[format changelog](../../lib/pngt/CHANGELOG.md).

## 0.1.1

No changes to the library. The first version released from CI, through npm's staged publishing.

## 0.1.0

First release.

- Reads `.pngt` versions 1 and 2.
- `open(input)` takes a `Blob`, `ArrayBuffer` or `Uint8Array` and returns a `PngtFile`: `session`, `drivers`
  (with `.player`), `sensors`, `laps(driver)`, `readLap(driver, lap, { sensors })`, `sessionData()`,
  `sessionDataText()`. `@pits_n_giggles/pngt/node` adds opening by path.
- A lap reads as `Record<string, Float32Array>`, with NaN for missing samples.
- `parseManifest()` and `decodeLap()` decode lap bytes held away from their file.
- Refuses any ZIP entry that declares more than 256 MiB decompressed (`EntryTooLargeError`).
- ESM with type declarations, plus `dist/pngt.browser.js`, a single-file build for pages with no build step.
  Node 20.19+.

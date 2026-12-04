# lib-ts/pngt

The TypeScript reader for `.pngt` files, versions 1 and 2. It mirrors `lib/pngt`'s read API and passes the
same [sample data](../../tests/pngt_sample_data/README.md). The format is in [lib/pngt/SPEC.md](../../lib/pngt/SPEC.md).

It only parses: it does no interpolation, resampling or completeness checks. The core entry has no Node
imports, so it runs in browsers, workers and Node. Its dependencies are fflate (zip) and npyjs (`.npy`).

```ts
import { open, LAP_DISTANCE } from "pngt";          // or "pngt/node" to open by path

const f = await open(file);                         // Blob | ArrayBuffer | Uint8Array
const player = f.drivers.player!;
const best = f.laps(player).filter((lap) => lap.valid)
  .reduce((a, b) => (b.lap_time_ms! < a.lap_time_ms! ? b : a));
const arrays = await f.readLap(player, best, { sensors: ["speed"] });
arrays[LAP_DISTANCE];                               // Float32Array
arrays["speed"];                                    // Float32Array | undefined
```

Field names are the stored ones (`lap_number`, `should_display`). `session.session_uid` is a string, because
the value exceeds 2^53. For lap bytes served away from their file, use `parseManifest(manifestJson, version)`
and `decodeLap(bytes, manifest)`.

## Development

```bash
pnpm install
pnpm test        # node:test via tsx, over tests/pngt_sample_data/
pnpm typecheck
pnpm build       # dist/: ESM, .d.ts, and pngt.browser.js with fflate and npyjs inlined
```

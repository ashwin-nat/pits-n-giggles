# pngt

Reads `.pngt` lap telemetry files recorded by [Pits n' Giggles](https://www.pitsngiggles.com), versions 1
and 2. A lap comes back as a map of `Float32Array`s, one per sensor, keyed by sensor name. It runs in
browsers, workers and Node, and has two dependencies: fflate (zip) and npyjs (`.npy`).

```
npm install @pits_n_giggles/pngt
```

```ts
// "@pits_n_giggles/pngt/node" adds opening by path
import { open, LAP_DISTANCE } from "@pits_n_giggles/pngt";

const f = await open(file);                         // Blob | ArrayBuffer | Uint8Array
console.log(f.session.track.name, f.session.session_type);
console.log([...f.drivers].map((d) => d.name));     // f.drivers.get(5), f.drivers.player
console.log(Object.values(f.sensors).map((s) => `${s.key} (${s.unit})`));

const laps = f.laps(5);                             // driver 5's laps: lap_number, lap_time_ms, valid, ...
const arrays = await f.readLap(5, 12, { sensors: ["throttle"] });
arrays[LAP_DISTANCE];                               // Float32Array, metres
arrays["throttle"];                                 // Float32Array | undefined, in f.sensors["throttle"].unit

await f.sessionData();                              // the app's own session JSON, as stored
```

`f.sensors` lists the sensors a file holds, with label, unit and type. Which ones a file has depends on
the recording settings. Missing samples are NaN. The library only reads: interpolating, resampling, and
deciding whether a lap is complete enough are left to you.

Field names are the stored ones (`lap_number`, `should_display`). `session.session_uid` is a string,
because the value exceeds 2^53. For lap bytes served away from their file, use
`parseManifest(manifestJson, version)` and `decodeLap(bytes, manifest)`.

In a page with no build step, import the single-file build:

```html
<script type="module">
  import { open } from "https://cdn.jsdelivr.net/npm/@pits_n_giggles/pngt@0.1/dist/pngt.browser.js";
</script>
```

The [Python reader](https://pypi.org/project/pngt/) has the same API and passes the same sample files.

- Docs: <https://www.pitsngiggles.com/docs/pngt/>
- Format spec: [SPEC.md](https://github.com/ashwin-nat/pits-n-giggles/blob/pngt-js-v0.1.0/lib/pngt/SPEC.md)
- Changelog: [CHANGELOG.md](https://github.com/ashwin-nat/pits-n-giggles/blob/pngt-js-v0.1.0/lib-ts/pngt/CHANGELOG.md)
- Issues: <https://github.com/ashwin-nat/pits-n-giggles/issues/new?template=pngt.yml>

## Development

In the Pits n' Giggles repo, `lib-ts/pngt/`:

```bash
pnpm install
pnpm test        # node:test via tsx, over tests/pngt_sample_data/
pnpm typecheck
pnpm build       # dist/: ESM, .d.ts, and pngt.browser.js with fflate and npyjs inlined
```

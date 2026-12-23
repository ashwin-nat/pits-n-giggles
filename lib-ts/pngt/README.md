# pngt

Reads `.pngt` lap telemetry files recorded by [Pits n' Giggles](https://www.pitsngiggles.com), versions 1
to 3. Each lap's sensors read as `Float32Array`s, decoded on first use. It runs in
browsers, workers and Node, and has two dependencies: fflate (zip) and npyjs (`.npy`).

```
npm install @pits_n_giggles/pngt
```

```ts
// "@pits_n_giggles/pngt/node" adds opening by path
import { open } from "@pits_n_giggles/pngt";

const f = await open(file);                         // Blob | ArrayBuffer | Uint8Array; the only async call
console.log(f.session.track.name, f.session.session_type);
console.log([...f.drivers].map((d) => d.name));     // f.drivers.get(5), f.drivers.player
console.log(Object.values(f.sensors).map((s) => `${s.key} (${s.unit})`));

for (const lap of f.laps(5)) {                      // driver 5's laps with telemetry
  console.log(lap.lap_number, lap.lap_time_ms, lap.valid);
}

const lap = f.lap(5, 12);                           // throws LapNotFoundError, err.available == [1, 2, ...]
lap.getSensor("lap_distance");                      // Float32Array, metres, lap.num_points long
lap.getSensor("throttle");                          // Float32Array, in f.sensors["throttle"].unit
lap.getSensor("no.such.key");                       // null

f.sessionData();                                    // the app's own session JSON, as stored
f.environmentTelemetry.getSensor("track_temp");         // Float32Array, one sample per frame_id, or null
```

`f.sensors` lists the sensors a file holds, with label, unit and type. Which ones a file has depends on
the recording settings, but every lap holds all of them, plus `lap_distance` and `lap_time_ms`. Files from
version 3 on also hold `frame_id`, the sim's frame counter; `getSensor("frame_id")` is `null` before that.
Missing samples are NaN. `getSensor()` returns the same cached array on every call for that key, so don't write to it.
`f.isDriverAvailable(5)` and `f.isLapAvailable(5, 12)` check before you ask.
`f.environmentSensors` lists the environment sensors, such as weather and temperatures, and
`f.environmentTelemetry.getSensor(key)` returns their samples, with `getSensor("frame_id")` for when each was taken;
a file without any gives `{}` and `null`. The library
only reads: interpolating, resampling, and deciding whether a lap is complete enough are left to you.

Field names are the stored ones (`lap_number`, `should_display`). `session.session_uid` is a string,
because the value exceeds 2^53.

In a page with no build step, import the single-file build:

```html
<script type="module">
  import { open } from "https://cdn.jsdelivr.net/npm/@pits_n_giggles/pngt@0.4/dist/pngt.browser.js";
</script>
```

The [Python reader](https://pypi.org/project/pngt/) has the same API and passes the same sample files.

- Docs: <https://www.pitsngiggles.com/docs/pngt/>
- Format spec: [SPEC.md](https://github.com/ashwin-nat/pits-n-giggles/blob/pngt-js-v0.4.0/lib/pngt/SPEC.md)
- Changelog: [CHANGELOG.md](https://github.com/ashwin-nat/pits-n-giggles/blob/pngt-js-v0.4.0/lib-ts/pngt/CHANGELOG.md)
- Issues: <https://github.com/ashwin-nat/pits-n-giggles/issues/new?template=pngt.yml>

## Development

In the Pits n' Giggles repo, `lib-ts/pngt/`:

```bash
pnpm install
pnpm test        # node:test via tsx, over tests/pngt_sample_data/
pnpm typecheck
pnpm build       # dist/: ESM, .d.ts, and pngt.browser.js with fflate and npyjs inlined
```

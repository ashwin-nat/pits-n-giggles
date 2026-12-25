# pngt (npm) changelog

Releases of the `@pits_n_giggles/pngt` package on npm. Changes to the file format itself are in the
[format changelog](../../lib/pngt/CHANGELOG.md).

## 0.5.0

`Lap` and `LapRow` gain `overtake_active`: the car had overtake mode on this lap (2026 regulations). `null` when
unknown, and in files written before it.

## 0.4.0

`f.environmentSensors` and `f.environmentTelemetry.getSensor(key)`: environment samples, such as weather and
temperatures, keyed by `frame_id`. `{}` and `null` in files without them. Reading damaged environment telemetry throws
`CorruptedEnvironmentTelemetryError`.

## 0.3.1

Documentation only, the code is unchanged. In version 3 files `lap.getSensor("lap_time_ms")` can go back within a lap,
by up to a few seconds: F1 sometimes sets a car's lap timer back while it drives on.

## 0.3.0

- Reads `.pngt` version 3, which 0.2.3 and older refuse with `UnsupportedVersionError`.
- `lap.getSensor("frame_id")`: the sim's frame counter at each sample. `null` in version 1 and 2 files. Like
  `lap_distance` and `lap_time_ms`, it isn't in `f.sensors`.
- In version 3 files `lap.getSensor("lap_distance")` can repeat or go back, for a car standing still or going
  backwards. To plot against distance, skip the samples that aren't past the furthest one so far.

## 0.2.3

`Lap` and `LapRow` gain `standing_start`: the lap started from rest on the grid, so its coverage may begin
anywhere past the line. `null` in files written before it existed.

## 0.2.2

Documentation only: the doc comments of the public functions and methods describe every parameter, return
value and error. `Lap`'s declaration no longer says it implements `LapRow`, a type the package doesn't
export. Its properties are unchanged, and so is the code.

## 0.2.1

- Accepts fflate 0.8.3 again (`^0.8.3`). 0.2.0 required 0.8.4, released the same day, which projects that only
  install packages after a waiting period couldn't take yet. Both versions read every file alike, apart from
  the error for an entry declaring more than 1032 times its compressed size (see 0.2.0).

## 0.2.0

A lap is one object: its laps.json fields plus `getSensor(key)`, which decodes that sensor on first use.
Everything after `open()` is synchronous. Breaking:

| 0.1.1 | 0.2.0 |
|---|---|
| `await f.readLap(d, n, { sensors })`, a `LapArrays` record | `f.lap(d, n)`, then `lap.getSensor(key)` per key |
| `f.laps(d)`, laps.json rows, including rows without telemetry | `f.laps(d)`, `Lap` objects with telemetry only |
| `DriverNotFoundError` for a missing lap | `LapNotFoundError`, with `.driver_index`, `.lap` and `.available` |
| `sensors: []` meaning "just `lap_distance` and `lap_time_ms`" | `getSensor("lap_distance")`, `getSensor("lap_time_ms")` |
| `LapArrays`, `DecodeOptions` | gone |
| `decodeLap()`, `parseManifest()`, `LAP_DISTANCE`, `LAP_TIME_MS` | dropped |
| `sessionData()`, `sessionDataText()` async | sync |

Also:

- `f.isDriverAvailable(d)` and `f.isLapAvailable(d, n)`: whether the file holds telemetry for them.
- Every lap holds every sensor `f.sensors` lists, plus `lap_distance` and `lap_time_ms`. `getSensor()`
  returns a `Float32Array` of `lap.num_points`, or `null` for a key the manifest doesn't list.
- `DriverNotFoundError` carries `.driver_index` and `.available`: the drivers with telemetry from `lap()` and
  `laps()`, every listed driver from `f.drivers.get()`.
- `lap()` and `laps()` return a new `Lap` on every call, so a lap's decoded arrays live as long as the caller
  keeps it.
- `SessionLaps`, the type of `Session.laps`, is exported.
- Needs fflate 0.8.4, which fixes a hang in `unzipSync`. It refuses a deflated entry that declares more than
  1032 times its compressed size, so `open()` throws `NotAZipFileError` for one, where 0.1.1 threw
  `EntryTooLargeError`.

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

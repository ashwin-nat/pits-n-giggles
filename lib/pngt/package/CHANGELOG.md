# pngt (Python) changelog

Releases of the `pngt` package on PyPI. Changes to the file format itself are in the
[format changelog](../CHANGELOG.md).

## 0.6.0

`Lap` and `LapRow` gain `overtake_active`: the car had overtake mode on this lap (2026 regulations). `None` when
unknown, and in files written before it.

## 0.5.0

`f.environment_sensors` and `f.environment_telemetry.get_sensor(key)`: environment samples, such as weather and
temperatures, keyed by `frame_id`. `{}` and `None` in files without them. Reading damaged environment telemetry raises
`pngt.CorruptedEnvironmentTelemetryError`.

## 0.4.0

- Reads `.pngt` version 3, which 0.3.2 and older refuse with `UnsupportedVersionError`.
- `lap.get_sensor("frame_id")`: the sim's frame counter at each sample. `None` in version 1 and 2 files. Like
  `lap_distance` and `lap_time_ms`, it isn't in `f.sensors`.
- In version 3 files `lap.get_sensor("lap_distance")` can repeat or go back, for a car standing still or going
  backwards. To plot against distance, skip the samples that aren't past the furthest one so far.
- In version 3 files `lap.get_sensor("lap_time_ms")` can go back too, by up to a few seconds.

## 0.3.2

`Lap` gains `standing_start`: the lap started from rest on the grid, so its coverage may begin anywhere past
the line. `None` in files written before it existed.

## 0.3.1

Documentation only: the docstrings of the public functions and methods describe every parameter, return
value and error. No code changes.

## 0.3.0

A lap is one object: its laps.json fields plus `get_sensor(key)`, which decodes that sensor on first use.
Breaking:

| 0.2.0 | 0.3.0 |
|---|---|
| `f.read_lap(d, n, sensors=[...])`, a dict of arrays | `f.lap(d, n)`, then `lap.get_sensor(key)` per key |
| `f.laps(d)`, laps.json rows, including rows without telemetry | `f.laps(d)`, `Lap` objects with telemetry only |
| `DriverNotFoundError` for a missing lap | `LapNotFoundError`, with `.driver_index`, `.lap` and `.available` |
| `sensors=[]` meaning "just `lap_distance` and `lap_time_ms`" | `get_sensor("lap_distance")`, `get_sensor("lap_time_ms")` |
| `decode_lap()`, `parse_manifest()`, `LAP_DISTANCE`, `LAP_TIME_MS` | dropped |
| Reading a lap or `session_data()` after `close()` raised a zipfile error | `FileClosedError`, a `PngtError` |
| `ParsedSessionMetadata`, `ParsedDriver`, `TrackInfo`, `PngtContents`, `ParsedManifest`, `SensorConfig` | `Session`, `Driver`, `Track`, `Contents`, `Manifest`, `Sensor`, the TypeScript names |

Also:

- `f.is_driver_available(d)` and `f.is_lap_available(d, n)`: whether the file holds telemetry for them.
- Every lap holds every sensor `f.sensors` lists, plus `lap_distance` and `lap_time_ms`. `get_sensor()`
  returns a read-only float32 array of `lap.num_points`, or `None` for a key the manifest doesn't list.
- `DriverNotFoundError` carries `.driver_index` and `.available`: the drivers with telemetry from `lap()` and
  `laps()`, every listed driver from `f.drivers[i]`.
- `lap()` and `laps()` return a new `Lap` on every call, so a lap's decoded arrays live as long as the caller
  keeps it. Laps compare by identity.
- A lap entry that fails its zip CRC raises `CorruptedTelemetryError`, not `zipfile.BadZipFile`.

## 0.2.0

The field names now match the file and the TypeScript reader. Breaking:

- `session.laps_count` and `session.session_best` are `session.laps.count` and
  `session.laps.session_best`. `session.laps` is a new `SessionLaps`.
- `contents.has_lap_telemetry` and `contents.session_data_entry` are `contents.lap_telemetry` and
  `contents.session_data`.
- `parse_manifest().sensors` (and `PngtFile.manifest.sensors`) is a dict keyed by sensor key, in manifest
  order, like `PngtFile.sensors`. It was a list.
- `decode_lap()` raises `CorruptedTelemetryError` for bytes that don't decode. It raised `ValueError`;
  `CorruptedTelemetryError` is now also a `ValueError`, so `except ValueError` still catches it.

Also: `Lap` documents every field on itself, and the read-side docstrings no longer mention the writer.

## 0.1.0

First release.

- Reads `.pngt` versions 1 and 2.
- `pngt.open(path)` returns a `PngtFile`: `session`, `drivers` (with `.player`), `sensors`, `laps(driver)`,
  `read_lap(driver, lap, sensors=None)`, `session_data()`.
- A lap reads as `dict[str, numpy.ndarray]`, float32, with NaN for missing samples.
- `parse_manifest()` and `decode_lap()` decode lap bytes held away from their file.
- Refuses any ZIP entry that declares more than 256 MiB decompressed (`EntryTooLargeError`).
- Checks a lap array's `.npy` header against its data before allocating, so a header claiming a huge shape
  is a `CorruptedTelemetryError`, not a `MemoryError`.
- Python 3.10+, numpy 1.24+.

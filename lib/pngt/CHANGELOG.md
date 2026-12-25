# .pngt format changelog

Each section is a `header.json` `version`. Additive changes are listed under the
version they landed in; see the versioning policy in [README.md](README.md).

## Version 3

- Every lap holds `frame_id`, the sim's frame counter at each sample, next to `lap_distance` and `lap_time_ms`.
  It is not a sensor: its encoding is in `mandatory_channels`.
- `mandatory_channels` lists every such column of the file, `lap_distance` and `lap_time_ms` always among them.
  Readers take the columns from it and don't assume a fixed set, so a later column needs no version bump.
- `lap_distance` can repeat or go back within a lap: a car standing still or going backwards is recorded too. Up to
  version 2 those samples were left out, so it always increased. `frame_id` never goes back.
- `lap_time_ms` can go back within a lap: F1 sets a car's lap timer back by up to a few seconds, usually at a
  sector line and mostly online. Those samples were left out before, until the timer had caught up.
- Added later, optional: `environment_telemetry.npz`, samples of the environment sensors (weather, temperatures,
  safety car status) by `frame_id`, described by the manifest's new `environment_sensors` and `environment_channels`.
  Older version 3 files have neither, and readers that don't know them ignore both.
- Added later, optional: `laps.json` `overtake_active`, whether the car had overtake mode on the lap.

## Version 2

Everything the writer changed in this version bump. The format is described in [SPEC.md](SPEC.md).

- Every lap holds an array for every sensor the manifest lists, plus `lap_distance` and `lap_time_ms`,
  with NaN for a sample that has no value. The writer now refuses a lap without one. Version 1 files the
  app wrote already did, so readers rely on it for both versions.
- Lap arrays are integer encoded per sensor: `round(v / scale)`, differenced `order` times, stored in the
  narrowest of `|i1`, `<i2`, `<i4` per lap. Version 1 stored float32.
- Missing samples are listed in `<key>.nan.npy` (uint32 indices) inside the lap's `.npz`, which is
  ZIP-deflated. A value the encoding can't hold is stored as missing.
- `manifest.json`: each sensor gains a required `encoding` (`{"scale", "order"}`), and a new required
  `mandatory_channels` section holds the encodings of `lap_distance` and `lap_time_ms`.
- `laps.json`: `pit_in_lap` and `pit_out_lap` are recorded. Version 1 files hold `false` whatever
  happened, so readers report them as unknown there.
- `laps.json`: `valid` is always a boolean. Version 1 files may hold `0`/`1`.
- A file with session data only is written as version 2 too, though its content is the same as in version 1.
- `laps.json`: added `standing_start` (the lap started from rest on the grid: the start lights came on
  it). Optional, absent in older files and read as `None`. A standing start's coverage may begin anywhere
  past the line.

## Version 1

- `session.json`: added `player_index`, `sector_starts_m` (`[sector 2 start, sector 3 start]`, metres) and
  `ers_max_capacity_j`; `laps.json`: added `sector_ends_ms` (`[sector 1 end, sector 2 end]`, ms). All nullable, absent in older files.

- `session.json`: added `track_length_m` (metres, `null` when unknown). Absent in older
  files and read as `None`.

- `laps.json`: added `start_distance_m`, `end_distance_m`, `max_gap_m` (metres past the
  line covered by the lap's `lap_distance` samples; `null` when nothing was recorded past
  it). Absent in older files and read as `None`; consumers measure the lap instead.

- Initial format.
- `laps.json`: added `ers_harvest_limit_j` (joules, `null` outside F1). Absent in
  older (beta) files and read as `None`.

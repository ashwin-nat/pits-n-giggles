# pngt file format specification

Versions 1 to 3. Changes per version are in [CHANGELOG.md](CHANGELOG.md).

## Overview

A `.pngt` file holds one recorded sim racing session from pits-n-giggles: driver metadata, lap metadata and
per-lap telemetry, optionally with the app's own session summary. It is a single, self-identifying file
meant to be shared and read by other tools.

Principles:

- One file, self-contained and self-identifying.
- An immutable record, apart from three explicit edits (see [Edits after writing](#edits-after-writing)).
- The sensors present are listed in the file. Readers never assume a fixed set.
- Unknown JSON fields are ignored, so new optional fields need no version bump.
- Analysis, interpolation and comparison happen in the consumer, not the file.

## Container

A `.pngt` file is a ZIP archive.

| Entry | ZIP compression |
|---|---|
| JSON entries | `ZIP_DEFLATED` |
| Lap `.npz` entries, `environment_telemetry.npz` | `ZIP_STORED`. The `.npz` compresses its own arrays, and a stored entry can be read without inflating anything else |
| `session_data/*` | `ZIP_DEFLATED` |

```
header.json
manifest.json
session.json
drivers.json
drivers/
  00/
    laps.json
    lap_001.npz
    lap_002.npz
  16/
    laps.json
    lap_001.npz
environment_telemetry.npz           optional
session_data/<name>.json        optional
```

Driver folders use the two-digit driver index (`00`-`99`). Lap files use the three-digit lap number
(`lap_001.npz`). `manifest.json`, `session.json`, `drivers.json`, `drivers/` and `environment_telemetry.npz` make up the
**lap telemetry** section; `session_data/` is the **session data** section. A file holds either or both.

The filename is cosmetic and may be changed freely. Nothing reads it.

No entry, and no array inside a lap `.npz`, may declare more than 256 MiB (268,435,456 bytes)
decompressed. Readers check the declared size before inflating and refuse a larger entry, so a small
file can't exhaust memory. The largest real entries are a few MB.

## header.json

Identifies the file. Read it first, before any other entry.

```json
{
  "format": "pngt",
  "version": 3,
  "contents": {
    "lap_telemetry": {
      "session": "session.json",
      "sensor_manifest": "manifest.json",
      "drivers": "drivers.json",
      "drivers_dir": "drivers"
    },
    "session_data": { "path": "session_data/Race_Melbourne.json" }
  }
}
```

| Field | Description |
|---|---|
| `format` | Always `"pngt"` |
| `version` | Integer, `1`, `2` or `3` |
| `contents` | Which sections the file holds. Optional, see below |
| `contents.lap_telemetry` | Non-null when the file holds lap telemetry. The entry names it lists are always the fixed ones above; readers use the fixed names |
| `contents.session_data` | `{"path": "<entry name>"}` when the file holds session data, else `null` |

Files in the wild have four shapes of `contents`, and readers must accept all of them:

| Shape | Meaning |
|---|---|
| Absent | An older file: lap telemetry only |
| `"lap_telemetry": {}` | Lap telemetry. An empty object is present, not absent (it is truthy in JavaScript and falsy in Python, so test for `null`) |
| `"lap_telemetry": {...paths}` | Lap telemetry |
| `"lap_telemetry": null` | No lap telemetry: a session-data-only file |

### Opening a file

1. Check the ZIP magic bytes `PK\x03\x04`. Otherwise it is not a ZIP: reject.
2. Read `header.json`. Missing, invalid JSON, or without `format` and `version`: reject.
3. `format` must be `"pngt"`. Otherwise it is a ZIP but not a `.pngt`: reject.
4. `version` must be an integer this reader supports, `1`, `2` or `3`. A JSON `true` is not `1`. Reject
   anything else.
5. Read `contents` to learn which sections exist.

### Versions

The version increases only for a change an older reader can't handle: a removed, renamed or newly
required field, a changed meaning or unit, or a new archive layout or storage. A new optional field or a
new sensor is not a version change. Readers match the version exactly, so a reader for version N
must be widened to accept N+1.

| Version | Lap arrays | `frame_id` | Pit flags |
|---|---|---|---|
| 1 | float32 | No | Unreliable, see [Version 1 fields](#version-1-fields-to-treat-with-care) |
| 2 | Integer encoded per sensor, see [Lap telemetry](#lap-telemetry-drivers_nnlap_nnnnpz) | No | Recorded |
| 3 | As version 2 | In every lap | Recorded |

## manifest.json

The sensor registry: which sensors this file recorded, how to display them and, from version 2 on, how each
lap array is stored.

```json
{
  "mandatory_channels": {
    "lap_distance": { "encoding": { "scale": 0.01, "order": 2 } },
    "lap_time_ms": { "encoding": { "scale": 1, "order": 1 } },
    "frame_id": { "encoding": { "scale": 1, "order": 1 } }
  },
  "sensors": {
    "speed": {
      "label": "Speed", "unit": "km/h", "type": "continuous", "should_display": true,
      "encoding": { "scale": 1, "order": 1 }
    },
    "throttle": {
      "label": "Throttle", "unit": "%", "type": "continuous", "should_display": true,
      "encoding": { "scale": 0.1, "order": 1 }, "range": [0, 100]
    },
    "gear": {
      "label": "Gear", "unit": "", "type": "discrete", "should_display": true,
      "encoding": { "scale": 1, "order": 0 }
    }
  }
}
```

| Field | Version | Description |
|---|---|---|
| `mandatory_channels` | 2 and 3, required | The encodings of the columns every lap holds that are not sensors: `lap_distance`, `lap_time_ms` and, in version 3, `frame_id`. See below |
| `sensors.<key>.label` | all | Display name |
| `sensors.<key>.unit` | all | Unit for axis labels, e.g. `"km/h"`, `"%"`. Empty string when unitless |
| `sensors.<key>.type` | all | `"continuous"` or `"discrete"`, see below |
| `sensors.<key>.should_display` | all, optional | `false` asks viewers to leave the sensor out of their sensor list. The data is still in the file. Default `true` |
| `sensors.<key>.range` | all, optional | `[min, max]`, the sensor's known fixed range, e.g. `[0, 100]` for throttle. A display hint; recorded values are not clamped to it |
| `sensors.<key>.encoding` | 2 and 3, required | `{"scale", "order"}`, how the sensor's lap arrays are stored. `scale` is a number above 0, `order` is `0`, `1` or `2` |
| `environment_channels` | 3, optional | The encodings of the [environment telemetry](#environment-telemetry-environment_telemetrynpz)'s columns that are not sensors, as in `mandatory_channels`. Lists `frame_id` |
| `environment_sensors` | 3, optional | The environment sensors, which belong to no driver or lap, e.g. the weather. Entries as in `sensors`, `encoding` required. Present only when the file holds `environment_telemetry.npz` |

A version 2 or 3 manifest without `mandatory_channels`, or a sensor or mandatory channel without a valid
`encoding`, is invalid. A version 1 manifest has no encodings: every v1 array is float32 as stored.

`mandatory_channels` always lists `lap_distance` and `lap_time_ms`, and a file without them is invalid. Readers
take any other column from what the file lists, and must open a file that lacks one they know or has one they
don't. They must not list these columns among the sensors.

A manifest with `environment_sensors` and without a `environment_channels` that lists `frame_id` is invalid. `environment_sensors`
and `sensors` are separate: a lap holds no environment sensor, and a key may be in both.

### Sensor types

The `type` says what the samples are, not how to draw them:

| Type | Meaning |
|---|---|
| `continuous` | The quantity varies between samples. Examples: speed, throttle, tyre temperature |
| `discrete` | The value holds from one sample until the next. Examples: gear, surface type, ERS deploy mode |

How to resample or interpolate is the consumer's choice. Discrete sensors hold integer codes; what each
code means (e.g. surface type 1) is documented by the producer, not stored in the file.

### Sensor keys

Keys are dotted paths that encode grouping, e.g. `speed`, `tyre_wear.fl`, `tyre_temp.surface.fl`. Any
depth is valid. A key is also the array's name in each lap `.npz`.

Sensors that were not recorded are absent from the registry and from every lap. Producers add new
sensors over time, so readers must not fail on a key they don't recognise. The sensors Pits n' Giggles
records, and the meaning of each discrete sensor's values, are in [SENSORS.md](SENSORS.md).

## session.json

Session-level facts.

```json
{
  "session_uid": 11789870879129111320,
  "session_name": "Race",
  "session_type": "Race",
  "app_version": "5.0.0",
  "game_year": 25,
  "formula": "F1 Modern",
  "game_version": "1.5",
  "timestamp": "2026-12-02T22:12:51.943894+05:30",
  "track": { "id": 0, "name": "Melbourne" },
  "track_length_m": 5276,
  "player_index": 19,
  "sector_starts_m": [1757.05, 3178.6],
  "ers_max_capacity_j": 4000000.0,
  "laps": {
    "count": 1180,
    "session_best": { "driver_index": 3, "lap_number": 42, "lap_time_ms": 81337 }
  }
}
```

| Field | Description |
|---|---|
| `session_uid` | The sim's session identifier, an unsigned 64-bit integer. See below |
| `session_name` | Display name. The only field a rename changes |
| `session_type` | The sim's session type as a string, e.g. `"Race"`, `"Short Qualifying"`. Not a closed set |
| `app_version` | The pits-n-giggles version that wrote the file |
| `game_year` | The game's year as the sim reports it: two digits, e.g. `25` |
| `formula` | The series as the sim names it, e.g. `"F1 Modern"`. Not a closed set |
| `game_version` | The game build, e.g. `"1.5"` |
| `timestamp` | ISO 8601 with offset. When the file was written, not when the session started |
| `track.id` | The sim's own track ID. Reverse and short layouts have their own IDs |
| `track.name` | Track name as the sim gives it |
| `track_length_m` | Lap length in metres. Optional, `null` when unknown |
| `player_index` | Driver index of the player who recorded the session. Optional |
| `sector_starts_m` | `[sector 2 start, sector 3 start]` as lap distances in metres. Optional |
| `ers_max_capacity_j` | Battery capacity in joules. Optional, `null` outside F1 |
| `laps.count` | Laps recorded across all drivers, in-progress laps included. It counts `laps.json` rows, including rows with no telemetry |
| `laps.session_best` | The fastest valid timed lap across all drivers, or `null` if none |

Fields marked optional are absent in older files and read as `null`.

**`session_uid` is not unique.** Two players recording the same session produce two files with the same
value, so it must not be used as a primary key. It also exceeds 2^53 in practice, and often 2^63, so a
JavaScript reader must take it from the raw JSON text as a string rather than through `JSON.parse`.

## drivers.json

Every driver in the session, including those whose telemetry is restricted.

```json
{
  "drivers": [
    {
      "driver_index": 0, "name": "ALBON", "team": "Williams", "car_number": 23,
      "nationality": null, "platform": null, "is_telemetry_public": true
    },
    {
      "driver_index": 16, "name": "Player", "team": "Ferrari", "car_number": 16,
      "nationality": null, "platform": null, "is_telemetry_public": false
    }
  ]
}
```

| Field | Description |
|---|---|
| `driver_index` | The sim's index for the car, `0`-`99`. The driver's identifier in this file |
| `name` | Display name as the sim gives it |
| `team` | Team name as the sim gives it |
| `car_number` | Race number |
| `nationality` | Optional, `null` when unavailable |
| `platform` | Optional, `null` when unavailable |
| `is_telemetry_public` | `false` when the driver's telemetry is restricted |

A driver with `is_telemetry_public: false` has no `drivers/NN/` folder: no lap metadata and no laps.
That is not an error. Readers return no laps for them.

## drivers/NN/laps.json

One driver's laps, completed and in progress.

```json
{
  "laps": [
    {
      "lap_number": 12, "lap_time_ms": 81337, "valid": true,
      "tyre_compound": "Soft", "tyre_laps": 5,
      "pit_in_lap": false, "pit_out_lap": false,
      "ers_harvest_limit_j": 2000000.0, "sector_ends_ms": [27104, 55218],
      "num_points": 4487, "is_good": true,
      "start_distance_m": 0.4, "end_distance_m": 5275.8, "max_gap_m": 6.1,
      "standing_start": false, "overtake_active": true
    }
  ]
}
```

| Field | Description |
|---|---|
| `lap_number` | 1-based |
| `lap_time_ms` | Lap time in milliseconds, `null` for a lap that wasn't completed |
| `valid` | `false` when the lap was invalidated, e.g. for track limits |
| `tyre_compound` | As the sim names it, e.g. `"Soft"`. Not a closed set |
| `tyre_laps` | Laps on this tyre set at the start of the lap |
| `pit_in_lap` | The lap ended in the pit lane |
| `pit_out_lap` | The lap started in the pit lane |
| `ers_harvest_limit_j` | The lap's ERS harvest limit in joules. Optional, `null` outside F1 |
| `sector_ends_ms` | `[sector 1 end, sector 2 end]`, elapsed ms. Optional, `null` when the lap has no reliable splits |
| `num_points` | Samples in the lap's arrays |
| `is_good` | Marked "good". By default the driver's fastest valid timed lap; can be set later |
| `start_distance_m` | The first `lap_distance` sample at or past the line, in metres. Optional, `null` when no sample is past it |
| `end_distance_m` | The furthest `lap_distance` sample. Optional, `null` as above |
| `max_gap_m` | The largest step forward past the furthest distance reached so far, so going backwards adds no gap. Optional, `null` as above |
| `standing_start` | The lap started from rest on the grid: a race's lap 1, or a restart after a red flag. Optional, `null` in older files. See below |
| `overtake_active` | The car had overtake mode on this lap. Optional, `null` for cars not on the 2026 regulations, when it was not seen at the start of the lap, and in older files |

Invalid laps are included. An in-progress lap (the one the driver was on when the file was written) has
`lap_time_ms: null` and `valid: false`. An entry whose `lap_NNN.npz` is missing has no telemetry, and
readers leave it out of the driver's laps.

`is_good` means "fastest valid lap" or "marked by the user". It does not mean the trace is complete: use
the coverage fields, or measure `lap_distance`, for that.

A grid can sit past the line, so a standing start's first sample can be well past it with nothing missing.
Its first metres are driven on the next lap instead. The writer marks a lap as a standing start when the
game's start lights or lights out event came while the car was on it. A grid is at most a few hundred
metres past the line, so a standing start whose first sample is further on is still missing its opening:
Pits n' Giggles' judges allow it 500 m.

## Lap telemetry: drivers/NN/lap_NNN.npz

One lap's samples, as a standard NumPy `.npz`: a ZIP of `.npy` files, one 1-D array per name. Every
array in a lap has the same length, `num_points`.

| Array | Meaning |
|---|---|
| `lap_distance` | Metres from the start line, as the sim reports it. Always present. Can be negative before the line, e.g. at the start of a race |
| `lap_time_ms` | Elapsed time in the lap, in milliseconds. Always present |
| `frame_id` | The sim's frame counter. Always present from version 3 on, absent before. See below |
| `<sensor key>` | One per sensor the manifest lists. Always present |

Samples are in the order they were driven, so `frame_id` never goes back within a lap. `lap_time_ms` can: F1 sets a
car's lap timer back by up to a few seconds, usually at a sector line and mostly online. The car drives on normally
through it.
`lap_distance` can repeat or go back, for a car standing still or going backwards. To plot against distance, skip
the samples that aren't past the furthest one so far. Version 1 and 2 files hold only increasing distances.
Every lap holds an array for every mandatory channel and every sensor the manifest lists, so the manifest is
the list of keys for every lap. A version 1 manifest has no mandatory channels: its laps hold `lap_distance` and
`lap_time_ms` besides the sensors. A sample with no value is NaN; producers must not leave an array out instead.
An array whose name the manifest doesn't list makes the lap invalid, as does a `.npy` holding fewer bytes than its
header's shape and dtype need. Readers check that before allocating the array.

NaN is the only missing value. A stored `-1` is a real value (e.g. reverse gear), never a sentinel.

`frame_id` is the same for every car in a frame, so it lines up samples of different drivers, and samples with
the events in Pits n' Giggles' session data. It never goes back, not even when the player uses a flashback: the
frames driven before the flashback are missing from the lap, and the samples after it carry higher ones. It
starts again when the session is restarted. A frame may have no sample of a car, and a flashback removes those it undoes.

### Version 1

Every array is little-endian float32 (`<f4`), stored as is. NaN marks a missing sample. Any other dtype
makes the lap invalid.

### Versions 2 and 3

Each array is stored as integers, by its encoding in the manifest:

1. Missing samples are filled with the previous sample's value (0 before the first real sample).
2. Each value becomes `round(value / scale)`.
3. That is differenced `order` times: each element minus the previous, with the first element unchanged.
4. The result is stored in the narrowest of `|i1`, `<i2` and `<i4` that holds every element. The width
   can differ between laps; the `.npy` header says which one an array uses.

When an array had missing samples, `<key>.nan.npy` holds their indices as little-endian uint32 (`<u4`),
in the same `.npz`. The lap's `.npz` is ZIP-deflated.

Decoding an array:

1. Take the stored integers exactly (64-bit integers, or any type exact past 2^53).
2. Apply a running sum `order` times.
3. Multiply by `scale` in 64-bit floating point.
4. Round to float32.
5. Set NaN at every index in `<key>.nan.npy`, if present.

Decoded values are within `scale / 2`, plus float32 rounding, of what the producer recorded. Steps 2 and
3 must not be done in float32: on a long lap that drifts past the bound (`lap_distance` by about 5 mm).

A version 2 or 3 lap is invalid if an array is stored as anything other than `|i1`, `<i2` or `<i4`, is not
1-D, or its `.nan.npy` is not uint32 indices within the array.

A value the encoding can't hold, infinite or past the int32 range once differenced, is stored as
missing.

A lap's bytes do not say how they are encoded: the manifest does. A reader that receives a lap's bytes
on their own (e.g. from a web API) needs the file's manifest too.

## Environment telemetry: environment_telemetry.npz

Optional. Samples of the sensors in the manifest's `environment_sensors`, which describe the conditions rather than a car:
weather, track temperature and the like. A standard `.npz` like a lap's, stored and decoded the same way, with one
array per key, all the same length:

| Array | Meaning |
|---|---|
| `frame_id` | The sim's frame counter at each sample, as in the laps. Never goes back |
| `<environment sensor key>` | One per key of `environment_sensors`. Always present |

`frame_id` lines the samples up with the laps' samples and the session data's events. A sample holds until the
next one, so the value at a lap sample is that of the last environment sample at or before its `frame_id`. Samples a
flashback undid are not in the file, as in the laps.

The file holds the entry exactly when the manifest lists `environment_sensors`. With them listed, a missing entry, an
array the manifest doesn't list, a missing array, or arrays of different lengths make the environment telemetry
invalid; the rest of the file is still readable.

## session_data/

An optional entry the producer owns, e.g. pits-n-giggles's own session summary as JSON. The format does
not describe its contents. Its name is given by `contents.session_data.path`.

## Edits after writing

A file is a record of the session. Three edits are allowed, each a rewrite of the archive by the
producer's library:

| Edit | What changes |
|---|---|
| Rename | `session.json` `session_name` |
| Mark a lap good | One lap's `is_good` becomes `true`. There is no unmark |
| Delete laps | The laps' entries in `laps.json` and their `.npz` files go. `laps.count` and `session_best` are recomputed. A driver left with no laps loses their folder but stays in `drivers.json`. No other lap becomes good |

No edit changes the environment telemetry.

## Version 1 fields to treat with care

Older files carry values that look meaningful but aren't:

| Field | In version 1 files | Readers |
|---|---|---|
| `pit_in_lap`, `pit_out_lap` | Almost always `false`, whatever happened | Report as unknown (`null`) |
| `valid` | Stored as `0`/`1` in most files, as a boolean in newer ones | Normalise to a boolean |
| `tyre_laps` | `69` in files written before tyre age was recorded | Pass through. Treat `69` across every lap as unknown |
| `is_good` | The fastest valid lap, which may be an incomplete trace | Check coverage before treating it as a reference lap |
| Optional fields | `track_length_m`, `player_index`, `sector_starts_m`, `ers_max_capacity_j`, `ers_harvest_limit_j`, `sector_ends_ms` and the coverage fields are absent in older files | Read as `null` |

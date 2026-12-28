# .pngt sample data

Small synthetic `.pngt` files that every reader of the format must agree on: `lib/pngt` runs them in
`tests/tests_pngt_sample_data.py`, and `lib-ts/pngt` in `lib-ts/pngt/tests/sampleData.test.ts`. The lap analyzer also
runs them through its data providers, in `apps/lap-analyzer/src/providers/providers.test.ts`. The format is described in
[lib/pngt/SPEC.md](../../lib/pngt/SPEC.md).

Each case is `<case>.pngt` with `<case>.json` beside it.

Version 1 and 2 cases are frozen: the library no longer writes those versions, so nothing can rebuild them. Don't
edit or delete them. They are what shows that every reader still opens older files.

Version 3 cases, and `reject_future_version`, come from `generate.py`. Don't edit them by hand: change the script
and run it. It writes its own cases only, and a run without changes is byte-identical.

```
poetry run python tests/pngt_sample_data/generate.py
```

Their expected values come from each case's source data and the spec's decoding rule, not from reading the file
back. When the format moves on to another version, commit the version 3 files as they are, drop their cases from
the script, and point `reject_future_version` at the next unused version.

## Readable cases

```json
{
  "description": "What the case covers",
  "contents": { "lap_telemetry": true, "session_data": "session_data/sample.json" },
  "session_data": { "...": "the entry's JSON, or null" },
  "version": 3,
  "session": { "session_uid": "8723641095837261824", "...": "session.json, normalised" },
  "sensors": { "speed": { "label": "Speed", "unit": "u", "type": "continuous", "should_display": true, "range": null } },
  "drivers": [ { "driver_index": 0, "...": "drivers.json, normalised" } ],
  "laps": { "0": [ { "lap_number": 1, "...": "laps.json, normalised" } ], "5": [] },
  "telemetry": {
    "0/1": {
      "lap_distance": { "values": [0.5, 31.75], "written": [0.5, 31.75], "bound": 0.005 },
      "speed": { "values": [null, 181.5] }
    }
  },
  "environment_sensors": { "weather": { "label": "Weather", "...": "as in sensors" } },
  "environment_telemetry": {
    "frame_id": { "values": [990, 1020], "written": [990, 1020], "bound": 0.5 },
    "weather": { "values": [0, 1], "written": [0, 1], "bound": 0.5 }
  }
}
```

A file without lap telemetry has only `description`, `contents` and `session_data`. Reading its session
must fail with `SectionNotPresentError`, as must reading session data from a file without any.

Normalised means what a reader returns, not what the file stores:

- Every field the spec lists is present. Optional ones a file lacks are `null`.
- A field or array a reader returns that the `.json` doesn't mention must be `null`, and a test must fail on any
  other value. That covers what was added to the format after a frozen case was written, such as `frame_id`.
- `session_uid` is a string, exact past 2^53.
- `valid` is a boolean.
- `pit_in_lap` and `pit_out_lap` are `null` in version 1 files.
- A sensor's `should_display` defaults to `true`, its `range` to `null`. Encodings are not part of what a
  reader returns.
- `laps` has an entry for every driver, listing only the laps with a lap file; a driver without a
  folder has `[]`.

`telemetry` is keyed `"<driver_index>/<lap_number>"`, one entry per lap file. Each lap lists exactly the
arrays a reader must return: every sensor in `sensors`, plus the file's columns that aren't sensors. Those are
`lap_distance` and `lap_time_ms`, `frame_id` in version 3 files, and `later_column` in `v3_unknown_hidden_column`.
`values` are float32 values, written as the shortest decimal that rounds back to them, with `null` for NaN: round
each to float32 and compare exactly. Arrays from version 2 on also carry
`written`, the float32 values the producer recorded, and `bound`, half the encoding's scale; `values` are
within `bound` of `written`, plus float32 rounding. `same_lap_v1` and `same_lap_v2` hold the same lap.

`environment_sensors` and `environment_telemetry` are left out of a case whose file has none: a reader then returns no
environment sensors, and no array for any environment telemetry key, `frame_id` included. `environment_telemetry` lists
`frame_id` and every environment sensor, in the same shape as a lap's arrays.

## Rejected cases

```json
{ "description": "...", "error": "CorruptedTelemetryError", "at": "lap", "lap": "0/1" }
```

`error` is the error class name, shared by every reader. `at` is `"open"` when opening the file must
fail (header, manifest, or session, driver and lap metadata), `"lap"` when the file opens and only
reading the arrays of the lap named by `lap` fails, or `"environment_telemetry"` when only reading the session
telemetry fails.

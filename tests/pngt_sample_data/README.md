# .pngt sample data

Small synthetic `.pngt` files that every reader of the format must agree on: `lib/pngt` runs them in
`tests/tests_pngt_sample_data.py`, and `lib-ts/pngt` in `lib-ts/pngt/tests/sampleData.test.ts`. The format is described
in [lib/pngt/SPEC.md](../../lib/pngt/SPEC.md).

Each case is `<case>.pngt` with `<case>.json` beside it. Don't edit either by hand: change
`generate.py` and rebuild them all.

```
poetry run python tests/pngt_sample_data/generate.py
```

A rebuild without changes is byte-identical. Expected values come from each case's source data and the
spec's decoding rule, not from reading the file back.

## Readable cases

```json
{
  "description": "What the case covers",
  "contents": { "lap_telemetry": true, "session_data": "session_data/sample.json" },
  "session_data": { "...": "the entry's JSON, or null" },
  "version": 2,
  "session": { "session_uid": "8723641095837261824", "...": "session.json, normalised" },
  "sensors": { "speed": { "label": "Speed", "unit": "u", "type": "continuous", "should_display": true, "range": null } },
  "drivers": [ { "driver_index": 0, "...": "drivers.json, normalised" } ],
  "laps": { "0": [ { "lap_number": 1, "...": "laps.json, normalised" } ], "5": [] },
  "telemetry": {
    "0/1": {
      "lap_distance": { "values": [0.5, 31.75], "written": [0.5, 31.75], "bound": 0.005 },
      "speed": { "values": [null, 181.5] }
    }
  }
}
```

A file without lap telemetry has only `description`, `contents` and `session_data`. Reading its session
must fail with `SectionNotPresentError`, as must reading session data from a file without any.

Normalised means what a reader returns, not what the file stores:

- Every field the spec lists is present. Optional ones a file lacks are `null`.
- `session_uid` is a string, exact past 2^53.
- `valid` is a boolean.
- `pit_in_lap` and `pit_out_lap` are `null` in version 1 files.
- A sensor's `should_display` defaults to `true`, its `range` to `null`. Encodings are not part of what a
  reader returns.
- `laps` has an entry for every driver, listing only the laps with a lap file; a driver without a
  folder has `[]`.

`telemetry` is keyed `"<driver_index>/<lap_number>"`, one entry per lap file. Each lap lists exactly the
arrays a reader must return: every sensor in `sensors`, plus `lap_distance` and `lap_time_ms`. `values` are float32 values, written as the shortest decimal that rounds back
to them, with `null` for NaN: round each to float32 and compare exactly. Version 2 arrays also carry
`written`, the float32 values the producer recorded, and `bound`, half the encoding's scale; `values` are
within `bound` of `written`, plus float32 rounding. `same_lap_v1` and `same_lap_v2` hold the same lap.

## Rejected cases

```json
{ "description": "...", "error": "CorruptedTelemetryError", "at": "lap", "lap": "0/1" }
```

`error` is the error class name, shared by every reader. `at` is `"open"` when opening the file must
fail (header, manifest, or session, driver and lap metadata), or `"lap"` when the file opens and only
reading the arrays of the lap named by `lap` fails.

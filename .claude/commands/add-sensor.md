---
description: Add a recordable lap analyzer sensor (config toggle, snapshot field, manifest entry), optionally wired to a packet field
allowed-tools: Read, Glob, Grep, Edit, Write, Bash, AskUserQuestion
---

Add one or more lap analyzer sensors end-to-end. A sensor is the user-facing toggle in the launcher's Lap Analyzer page plus the manifest entry and per-sample array written to `.pngt` files.

> The launcher settings page and the lap-analyzer frontend are both built from metadata (`sensor_field` annotations and the `.pngt` manifest). Neither needs editing for a new sensor.

---

## Step 1 — Gather info

Read `lib/config/schema/lap_analyzer.py` and `apps/backend/state_mgmt_layer/data_per_driver/telemetry_recorder/telemetry_recorder.py` first, so you can offer the existing groups/presets as choices and spot key collisions.

Ask the user (use `AskUserQuestion` for the enumerable ones, plain questions for the free-text ones) for anything not already given. Batch all sensors into one round of questions.

**Required**

| Info | Where it goes | Notes |
|---|---|---|
| Field name | schema field, `TelemetrySnapshot` field, `F1_SENSORS` dict key | snake_case, must match in all three places |
| Label | `sensor_field(label=...)` | shown in the launcher; also becomes the manifest label |
| Group | `SensorGroup` | existing member, or a new one (then optionally a `SENSOR_GROUP_INFO` tooltip) |
| Restricted | `sensor_field(restricted=...)` | `True` if other cars send zeros when their telemetry is set to Restricted (ERS, tyre wear, damage, fuel, etc.) |
| Presets | `sensor_field(presets=...)` | any of the `SensorPreset` members. `ALL` must always be included. In `DEFAULT` means on by default |
| Manifest key | `SensorConfig(key=...)` | dotted keys form groups in the frontend tree (`tyre_wear.fl` -> Tyre Wear > FL). **On-disk format: never rename once shipped** |
| Unit | `SensorConfig(unit=...)` | `""` for unitless |
| Type | `SensorType` | `CONTINUOUS` (interpolated) or `DISCRETE` (stepped: gear, modes, flags) |
| Encoding | `SensorConfig(encoding=SensorEncoding(scale=..., order=...))` | Required. Proposed by you, not asked for: see **Choosing the encoding** below. A `DISCRETE` sensor must use scale 1, order 0 |

**Optional**

| Info | Notes |
|---|---|
| Range | `(min, max)` with min < max; a viewer axis hint, not enforced |
| Hidden | `SensorConfig(should_display=False)`: recorded and stored, but left out of the lap analyzer UI (for data used by other features, e.g. world position). Default is shown, so omit it unless asked |
| Tooltip | `sensor_field(info=...)` |
| Source | packet + field to read it from, plus any transform (e.g. `m_throttle * 100`). Ask whether to hook it up now. If not, the snapshot field stays `None` and the sensor records NaN until wired |

If the user wants it wired, resolve the source in this order and put the chosen expression in the plan:

1. **Tracked by `DataPerDriver` or one of its sub-containers.** Use that tracking. Search `apps/backend/state_mgmt_layer/data_per_driver/` for the datapoint first: `m_lap_info`, `m_tyre_info`, `m_car_info`, `m_pit_info`, `m_driver_info`, etc. Example: tyre wear reads `self.m_tyre_info.tyre_wear.latest`, not the raw damage packet.
2. **Otherwise, in `self.m_packet_copies`.** Read it off the stored packet (`m_packet_car_telemetry`, `m_packet_car_status`, ...), after verifying the field exists in `lib/f1_types/`. Example: throttle reads `car_telemetry_pkt.m_throttle`.
3. **Neither.** Stop and ask the user explicitly how to handle it: add new tracking, derive it from other values, leave it unwired, or something else. Do not invent tracking or reach into other drivers' or session state on your own.

### Choosing the encoding

`.pngt` v2 stores each sensor as `round(v / scale)`, differenced `order` times, in the narrowest of int8/int16/int32 that holds the lap. The worst error is `scale / 2`, so the scale is a precision decision, and it is fixed per sensor in code and recorded in the file's manifest. A value must fit int32 max halved once per order (`max_steps`) at the scale, or it is saved as NaN and printed to stdout, which the launcher logs, so check the range too.

**Scale.** If the source is a whole number (an integer packet field, an enum `.value`, a count), use `1`: lossless. Otherwise use the largest power of ten no viewer would notice, given the unit (0.1 for a percentage, 0.01 m for a distance). If a consumer differentiates the value (velocity from position), go finer: world position uses 0.001. Check that `max(|range|) / scale` fits in int32.

**Order.** From the signal's shape: `0` for discrete values (gear, modes, flags; `SensorConfig` enforces scale 1, order 0), `1` for steps and ramps (pedals, speed, timers), `2` for smooth physical motion (position, heading, distance).

**Measure it if a recording has the sensor.** The estimator suggests a scale and picks the order that deflates smallest:

```bash
poetry run python -m apps.dev_tools.pngt_sensor_encoding <recording.pngt> --sensor <manifest-key> --candidates
```

Its scale is a starting point, from the typical change between samples (`--steps-per-change`, default 20). Use the rules above to accept or override it, and `--scale <key>=<value>` to see the cost of the value you pick. A sensor that is new or not yet wired has no recording, so propose from the rules, mark it **unmeasured** in the plan and report, and suggest re-running the estimator once a recording exists.

---

## Step 2 — Present plan for approval

Show one table covering every sensor with all the info above, plus the source expression (or "not wired") and the encoding (scale, order, measured or unmeasured). Wait for explicit approval.

---

## Step 3 — Implement

Read each file before editing. Keep the field order consistent across the three files, grouped under the same section comments.

### 3a. Config toggle — `lib/config/schema/lap_analyzer.py`

- New group: add the `SensorGroup` member, and a `SENSOR_GROUP_INFO` entry if a tooltip was given.
- Add the field to `LapAnalyzerSensorSettings` under its group comment:

```python
    oil_temp: bool = sensor_field(
        label="Oil Temperature", group=SensorGroup.CAR_STATE, restricted=False,
        presets={SensorPreset.ADVANCED, SensorPreset.ALL},
        info="Engine oil temperature in °C")
```

The default is derived from the presets (on iff `DEFAULT` is included); do not pass one.

### 3b. Snapshot field — `TelemetrySnapshot` in `telemetry_recorder.py`

```python
    oil_temp: Optional[float] = None
```

Use `Optional[int]` for discrete/ordered values (store `.value` of an enum, never the enum itself).

### 3c. Manifest entry — `F1_SENSORS` in `telemetry_recorder.py`

```python
    "oil_temp": RecordedSensor(
        config=SensorConfig(
            key="engine.oil_temp",
            label=_label("oil_temp"),
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="oil_temp"),
```

`encoding` is the approved one from Step 2. Always use `_label(field)`; never hardcode the label. Pass `should_display=False` only for a sensor the user wants hidden from the UI. `field` names the `TelemetrySnapshot` attribute from 3b; the recorder reads it directly, so a derived value (a unit conversion, a percentage) gets its own snapshot field, computed in 3d.

### 3d. (Optional) Wire the source — `CarData.addTelemetrySnapshot` in `apps/backend/state_mgmt_layer/data_per_driver/data_per_driver.py`

Add the kwarg to the `TelemetrySnapshot(...)` call, using the source resolved in Step 1. Either way, a source that isn't available yet must yield `None`, never raise:

```python
            # 1. tracked: read the container, guard for "nothing tracked yet"
            tyre_wear_fl=tyre_wear.fl_tyre_wear if tyre_wear else None,
            # 2. packet copy: guard for the packet not having arrived
            oil_temp=(car_telemetry_pkt.m_engineTemperature if car_telemetry_pkt else None),
```

If the container value or packet copy isn't already pulled into a local at the top of the method, add it there. Derived values that reuse a local (like `ers_store_energy_perc` from `ers_store_energy_j`) compute from the local, not a second lookup. Skip this step if the user chose not to wire it.

### 3e. Sensor catalogue — `lib/pngt/SENSORS.md`

The published libraries' docs list every sensor from this file. Regenerate it; `tests/tests_pngt.py` fails while it is stale. A discrete sensor whose values have names needs a value table in `scripts/pngt_sensor_catalogue.py` too.

```bash
poetry run python scripts/pngt_sensor_catalogue.py
```

---

## Step 4 — Verify

```bash
poetry run pytest tests/tests_config/tests_lap_analyzer_settings.py tests/tests_lap_telemetry_export.py -n 0 -q
poetry run pylint --rcfile scripts/.pylintrc lib/config/schema/lap_analyzer.py apps/backend/state_mgmt_layer/data_per_driver/telemetry_recorder/telemetry_recorder.py
```

The existing tests already enforce schema <-> `F1_SENSORS` key parity, unique manifest keys, label parity and complete annotations. Do **not** add tests for preset membership (presets are a UI construct). If the sensor joined `DEFAULT`, update `DEFAULT_KEYS` in `tests/tests_lap_telemetry_export.py` (it holds manifest keys, not field names).

If Step 3d wired the source, it touched `apps/backend`, so also run the session state harness:

```bash
poetry run pytest tests/tests_session_state/ -q
```

`SENSOR_SOURCES` in `tests/tests_session_state/tests_lap_boundaries.py` checks the wiring for a few sensors, one or more per source packet: each row sends that packet through the real handler and expects the recorded value. Add a row only if the new sensor reads a packet with no row yet, or could be swapped with a field already in the table without anything failing (same packet, same kind of value, as the motion x, y, z and yaw rows). A packet `PlayerCar` can't send yet needs a `PlayerCar` method in `harness.py` first. Don't add a row per sensor.

Do not edit `png_config.json`; missing keys are filled with the Pydantic default on startup.

---

## Step 5 — Report

| Field | Label | Group | Restricted | Presets | Key | Unit | Type | Range | Source | Scale | Order |
|---|---|---|---|---|---|---|---|---|---|---|---|

List anything left unwired, and any encoding marked unmeasured, so they are visible as follow-up. Do not commit; present the diff for review.

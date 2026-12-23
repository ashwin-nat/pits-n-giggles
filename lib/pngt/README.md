
# lib/pngt/

Read/write library for the `.pngt` session file format — a ZIP-based container that
holds one recorded F1 sim session's driver metadata and per-lap telemetry, for the
Telemetry Visualizer feature.

Format-agnostic: it has zero embedded knowledge of what sensors exist.
`write_session()` takes whatever `Sensor` list it's given and serializes it; it
never hardcodes a real F1 sensor key (`speed`, `tyre_temp.fl`, etc). The F1 sensor
catalog and the concrete snapshot type it reads from both live in
`apps/backend/state_mgmt_layer/data_per_driver` — see `RecordedSensor` below.

## On-disk layout

The full format, versions 1 to 3, is in [SPEC.md](SPEC.md). A `.pngt` file is a ZIP archive:

```
header.json                      # {"format": "pngt", "version": 3, "contents": {...}} -- format identity + which sections exist
manifest.json                    # sensor registry: {"mandatory_channels": {...}, "sensors": {key: {label, unit, type, should_display, encoding, range?}, ...}}
                                 # plus optional "environment_channels"/"environment_sensors" for environment_telemetry.npz
session.json                     # session facts: track, timestamp, laps count/best, track length, player index,
                                 # sector starts, ERS capacity (all nullable; see CHANGELOG.md)
drivers.json                     # all drivers, including Restricted ones
drivers/{driver_index:02d}/
    laps.json                    # this driver's lap metadata (completed + in-progress), incl. distance coverage and sector ends
    lap_{lap_number:03d}.npz     # this lap's telemetry arrays
environment_telemetry.npz            # optional: environment samples (weather, temperatures, ...) keyed by frame_id
```

`write_session(..., session_data=SessionDataEntry(name, payload))` adds one opaque,
caller-owned entry as `session_data/<file_name>` (e.g. `session_data/<stem>.json`) and lists it in `header.json`'s
`contents` next to `lap_telemetry`. `contents` always names both sections (`lap_telemetry` lists its entry paths for completeness; readers use the fixed names), with `null` for
one the file does not hold (a file with no `contents` is an older lap-telemetry-only one).
`write_session_data_only()` writes a container of just `header.json`
plus that entry (no `lap_telemetry`), for a save where lap recording is off. Both write
to a `.tmp` and `os.replace` it into place.

A driver with `is_telemetry_public == False` appears in `drivers.json` but has
**no** `drivers/{idx}/` folder at all — `PngtFile.laps()` returns `[]` for one,
not an error. Every lap holds an array for every manifest sensor plus `lap_distance`,
`lap_time_ms` and `frame_id` (version 1 and 2 files have no `frame_id`); `write_session()` refuses a lap that
lacks one. JSON entries are `ZIP_DEFLATED`; `.npz` entries are `ZIP_STORED`
(numpy's own compression, if any, lives inside the `.npz`, so double-compressing
would just waste CPU). In a version 1 file every array in a lap's `.npz` is
`float32`; from version 2 on each is stored by its sensor's `encoding` as integers, with
NaN positions in `<key>.nan.npy`. Readers return float32 either way, and `NaN`
is the only missing value. The library writes the newest version only, and reads all of them.

## Structure

| File | Purpose |
|---|---|
| `dto.py` | Input dataclasses (`SessionMetadata`, `DriverRecord`, `LapMetadata`, `CompletedLap`, `DriverExportData`, `Sensor` + `SensorType`, `DeleteLapsResult`, `MarkLapGoodResult`) carrying only caller-filled fields, plus the read-side subclasses (`Session`, `Driver`, `LapRow`) that add the fields `write_session()` derives |
| `archive.py` | `header.json` validation (`validate_pngt_zip`), shared JSON read/write helpers, archive rebuild, and `recompute_totals()` (laps count + session best), used by both `writer.py` and `mutate.py` |
| `writer.py` | `write_session()` — validates, derives `laps` (count, session best)/`is_telemetry_public`/`num_points`/`is_good`, then writes the ZIP |
| `reader.py` | `open()` -> `PngtFile`, the read API, and `Lap` (a `LapRow` plus `get_sensor()`). The older one-call functions (`read_session()`, `read_driver_laps()`, `read_lap_telemetry()`, ...) open the file each call. Lap reads and `mutate.py` raise `SectionNotPresentError` on a file with no lap telemetry |
| `mutate.py` | `delete_laps()` / `mark_lap_good()` / `rename_session()` — in-place archive rebuilds |
| `recorder.py` | `BaseTelemetrySnapshot` (mandatory `lap_distance`/`lap_time_ms`/`frame_id`), `RecordedSensor` (a sensor's manifest entry + the snapshot field it reads), `DriverTelemetryRecorder` (accumulation, lap rollover, flashback rollback, export; lap events are reported by the caller), and `BaseEnvironmentSnapshot` + `EnvironmentTelemetryRecorder` for environment samples |
| `exceptions.py` | `PngtError` base and its subclasses — one per failure mode |

## Usage

```python
from lib.pngt import (
    SessionMetadata, Track, Sensor, SensorType, SensorEncoding,
    DriverRecord, DriverExportData, CompletedLap, LapMetadata,
    write_session, delete_laps, mark_lap_good, rename_session,
)

session = SessionMetadata(
    session_uid=1234567890123456789, session_name="Spa GP", session_type="race",
    app_version="4.4.0", game_year=2025, formula="F1", game_version="1.24",
    timestamp="2026-08-27T14:32:00Z",
    track=Track(id=10, name="Circuit de Spa-Francorchamps"),  # id = the sim's own TrackID
)
sensors = [Sensor(key="speed", label="Speed", unit="km/h", type=SensorType.CONTINUOUS,
                  encoding=SensorEncoding(scale=0.1, order=1))]
drivers = [DriverRecord(driver_index=0, name="Driver 1", team="Red Bull Racing",
                         car_number=1, nationality="NL", platform="Steam")]
lap = CompletedLap(
    metadata=LapMetadata(lap_number=1, lap_time_ms=105812, valid=True, tyre_compound="Soft",
                          tyre_laps=1, pit_in_lap=False, pit_out_lap=False, ers_harvest_limit_j=None),
    telemetry={"lap_distance": [0.0, 100.0, 200.0], "lap_time_ms": [0.0, 900.0, 1800.0],
               "frame_id": [0, 54, 108], "speed": [100.0, 150.0, 200.0]},
)
dest = write_session("session.pngt", session, sensors, drivers,
                      {0: DriverExportData(driver_index=0, completed_laps=[lap])})

rename_session(dest, "Spa GP (renamed)")    # in-place, session_uid untouched
mark_lap_good(dest, 0, 1)                   # in-place, idempotent
delete_laps(dest, 0, [1])                   # in-place, full archive rebuild
```

### Reading

`open()` checks the header and reads every metadata entry once; a lap reads its `.npz` on its first `get_sensor()`
and decodes each key once. It parses and reads, nothing more: interpolation, resampling and whether a lap is complete are the caller's.

```python
import lib.pngt as pngt

with pngt.open("race.pngt") as f:
    f.sensors["speed"].unit                         # sensors by key, in manifest order
    player = f.drivers.player                       # or f.drivers[3], by driver_index; None if unknown
    best = min((lap for lap in f.laps(player) if lap.valid), key=lambda lap: lap.lap_time_ms)
    speed = best.get_sensor("speed")                # read-only float32, NaN where missing
    f.lap(3, 12)                                    # LapNotFoundError(.available) when not stored
    f.session_data()                                # the session_data JSON, or None
    f.environment_sensors                               # environment sensors by key; {} when the file has none
    f.environment_telemetry.get_sensor("track_temp")   # read-only float32 by frame_id; None if the file lacks it
```

`laps()` and `lap()` list only laps with a `.npz`. A `Lap` read for the first time after `close()` raises
`FileClosedError`. A file without lap telemetry opens too; its lap-telemetry parts raise `SectionNotPresentError`.
The app's discovery cache and web API keep `LapRow`s, which carry no file.

### Recording live telemetry

`DriverTelemetryRecorder` accumulates one driver's telemetry over a session and
produces a `DriverExportData` ready for `write_session()`. It never names a real
sensor — that comes entirely from the `RecordedSensor` list it's constructed with:

```python
from lib.pngt import BaseTelemetrySnapshot, RecordedSensor, DriverTelemetryRecorder

@dataclass(slots=True)
class TelemetrySnapshot(BaseTelemetrySnapshot):
    speed: float | None = None
    gear: int | None = None

SENSORS = (
    RecordedSensor(Sensor("speed", "Speed", "km/h", SensorType.CONTINUOUS, SensorEncoding(0.1, 1)), field="speed"),
    RecordedSensor(Sensor("gear", "Gear", "", SensorType.DISCRETE, SensorEncoding(1, 0)), field="gear"),
)

recorder = DriverTelemetryRecorder(driver_index=0, sensors=SENSORS)
recorder.update(TelemetrySnapshot(lap_distance=12.3, lap_time_ms=450, frame_id=27, speed=201.4, gear=6),
                lap_number=1)
recorder.on_lap_change(LapMetadata(lap_number=1, lap_time_ms=None, valid=False,
                                    tyre_compound="Soft", tyre_laps=1, pit_in_lap=False, pit_out_lap=False,
                                    ers_harvest_limit_j=None))
export = recorder.export()  # -> DriverExportData
```

A sensor's `field` holding `None` means "unavailable this packet" — stored as
`NaN`, never raised. Samples are held as float32 until written. The real F1 catalog (`F1_SENSORS`) lives next to the real
`TelemetrySnapshot` in `apps/backend/state_mgmt_layer/data_per_driver`, not here.

`export()` hands out each telemetry column as a read-only float32 array, without copying. numpy refuses to make
one writeable again, so a consumer can't change what a later export returns. `CompletedLap` compares by value,
column by column, with `NaN` equal to `NaN`.

### Recording environment telemetry

`EnvironmentTelemetryRecorder` keeps environment samples that belong to no lap, keyed by `frame_id` alone. Its
`export()` gives a `EnvironmentTelemetryData` for `write_session(..., environment_telemetry=...)`, or `None` before any update:

```python
from lib.pngt import BaseEnvironmentSnapshot, EnvironmentTelemetryRecorder

@dataclass(slots=True)
class EnvironmentSnapshot(BaseEnvironmentSnapshot):
    track_temp: int | None = None

session_rec = EnvironmentTelemetryRecorder((
    RecordedSensor(Sensor("track_temp", "Track Temperature", "°C", SensorType.CONTINUOUS, SensorEncoding(1, 1)),
                   field="track_temp"),
))
session_rec.update(EnvironmentSnapshot(frame_id=990, timeline_frame=990, track_temp=31))
# A rewind: timeline_frame went back, so the samples at or past it are dropped first
session_rec.update(EnvironmentSnapshot(frame_id=1020, timeline_frame=960, track_temp=30))
dest = write_session("session.pngt", session, sensors, drivers, driver_data, session_rec.export())
```

The F1 environment sensors (`F1_ENVIRONMENT_SENSORS`) sit beside `F1_SENSORS`.

## Notes

- **`sensors` is a top-level parameter, not nested in `SessionMetadata`.** It maps
  to its own `manifest.json` entry, distinct from `session.json`: `write_session(dest,
  session, sensors, drivers, driver_data)`, and `read_session()` returns them as
  `ParsedSession.sensors`.
- **`should_display=False` hides a sensor from viewers, not from the file.** It is always
  written to the manifest, defaults to true when absent on read, and the data is still
  recorded; the lap analyzer UI and web API just leave it out of the sensor list.
- **Input types carry only what the caller fills; `write_session()` derives and
  persists the rest.** `SessionMetadata` has no `laps` (`SessionLaps`),
  `DriverRecord` has no `is_telemetry_public`, `LapMetadata` has no `num_points`/
  `is_good` — those come back on the read side via `Session`/`Driver`/`LapRow`,
  which subclass the input types and add exactly those fields. A driver's `is_telemetry_public` is `driver_index in driver_data`, not a
  separate flag to keep in sync.
- **Only sensor `type` (`SensorType`: `CONTINUOUS`/`DISCRETE`) is validated against
  a closed set.** `session_type` and `tyre_compound` are caller-owned labels, passed
  through as plain strings — the format spec gives `tyre_compound` as illustrative
  examples, not an exhaustive list, keeping sim-specific domain knowledge out of
  this format-agnostic library.
- **Validation is split by where the invariant lives.** A check that only depends
  on one object's own fields raises `ValueError` straight from that object's
  `__post_init__` (`Sensor`'s `type`, `CompletedLap`'s telemetry array-length
  agreement, `DriverExportData`'s in-progress-lap constraint). `write_session()`
  itself only checks what spans two independently-constructed arguments: a
  duplicate sensor key, an unregistered or missing sensor key in a lap's telemetry, or a
  `driver_data` entry for a `driver_index` not in `drivers`.
- **Default-good-lap marking**: the fastest valid+timed lap (`valid=True`, minimum
  `lap_time_ms`) among a driver's `completed_laps` is always marked good at write
  time. Applies only to `completed_laps`, never to `in_progress_lap`. `delete_laps()`
  never auto-promotes a replacement good lap after a deletion — that's a fresh
  `write_session()` or `mark_lap_good()` call.
- Reading is forward-compatible by construction: unknown JSON fields are ignored
  (plain `dict` parsing, not a strict schema).
- **Bump `header.json`'s `version` only for changes an older reader can't handle**:
  removing, renaming or making a field required, changing a field's meaning or units,
  or changing the archive layout. A new field is not a bump; read it with a default
  so older files still load. Both readers match the version exactly, so a bump must
  also widen them to accept the old one. Every format change goes in
  [CHANGELOG.md](CHANGELOG.md).
- `write_session()` writes to a `.tmp` sibling and `os.replace()`s onto `dest_path`;
  every mutation in `mutate.py` follows the same atomic rebuild-then-replace pattern.

## Not in scope here

Config schema, the REST API, and the frontend live elsewhere in the app. The real
F1 sensor catalog and `TelemetrySnapshot` live in
`apps/backend/state_mgmt_layer/data_per_driver` — this package only reads, writes,
and mutates `.pngt` files given data the caller already has, and accumulates
telemetry into `DriverExportData` given a `RecordedSensor` list the caller supplies.

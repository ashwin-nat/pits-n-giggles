# pngt

Reads `.pngt` lap telemetry files recorded by [Pits n' Giggles](https://www.pitsngiggles.com), versions 1
to 3. Each lap's sensors read as numpy float32 arrays, decoded on first use.

```
pip install pngt
```

```python
import pngt

with pngt.open("race.pngt") as f:
    print(f.session.track.name, f.session.session_type)
    print([driver.name for driver in f.drivers])    # f.drivers[5], f.drivers.player
    print({key: sensor.unit for key, sensor in f.sensors.items()})

    for lap in f.laps(5):                           # driver 5's laps with telemetry
        print(lap.lap_number, lap.lap_time_ms, lap.valid)

    lap = f.lap(5, 12)                              # pngt.LapNotFoundError, e.available == [1, 2, ...]
    lap.get_sensor("lap_distance")                  # metres, float32, lap.num_points long
    lap.get_sensor("throttle")                      # in f.sensors["throttle"].unit
    lap.get_sensor("no.such.key")                   # None

    f.session_data()                                # the app's own session JSON, as stored
    f.environment_telemetry.get_sensor("track_temp")   # float32, one sample per frame_id, or None
```

`f.sensors` lists the sensors a file holds, with label, unit and type. Which ones a file has depends on
the recording settings, but every lap holds all of them, plus `lap_distance` and `lap_time_ms`. Files from
version 3 on also hold `frame_id`, the sim's frame counter; `get_sensor("frame_id")` is `None` before that.
Missing samples are NaN. `f.is_driver_available(5)` and `f.is_lap_available(5, 12)` check before you ask.
`f.environment_sensors` lists the environment sensors, such as weather and temperatures, and
`f.environment_telemetry.get_sensor(key)` returns their samples, with `get_sensor("frame_id")` for when each was
taken; a file without any gives `{}` and `None`. A lap
reads its telemetry on the first `get_sensor()`, which needs the file still open. The library only reads:
interpolating, resampling, and deciding whether a lap is complete enough are left to you.

The [TypeScript reader](https://www.npmjs.com/package/@pits_n_giggles/pngt) has the same API and passes the same sample files.

- Docs: <https://www.pitsngiggles.com/docs/pngt/>
- Format spec: [SPEC.md](https://github.com/ashwin-nat/pits-n-giggles/blob/pngt-py-v0.6.0/lib/pngt/SPEC.md)
- Changelog: [CHANGELOG.md](https://github.com/ashwin-nat/pits-n-giggles/blob/pngt-py-v0.6.0/lib/pngt/package/CHANGELOG.md)
- Issues: <https://github.com/ashwin-nat/pits-n-giggles/issues/new?template=pngt.yml>

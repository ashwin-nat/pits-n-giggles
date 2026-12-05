# pngt

Reads `.pngt` lap telemetry files recorded by [Pits n' Giggles](https://www.pitsngiggles.com), versions 1
and 2. A lap comes back as a dict of numpy float32 arrays, one per sensor, keyed by sensor name.

```
pip install pngt
```

```python
import pngt

with pngt.open("race.pngt") as f:
    print(f.session.track.name, f.session.session_type)
    print([driver.name for driver in f.drivers])    # f.drivers[5], f.drivers.player
    print({key: sensor.unit for key, sensor in f.sensors.items()})

    laps = f.laps(5)                                # driver 5's laps: lap_number, lap_time_ms, valid, ...
    arrays = f.read_lap(5, 12, sensors=["throttle"])
    arrays[pngt.LAP_DISTANCE]                       # metres, float32
    arrays["throttle"]                              # in f.sensors["throttle"].unit

    f.session_data()                                # the app's own session JSON, as stored
```

`f.sensors` lists the sensors a file holds, with label, unit and type. Which ones a file has depends on
the recording settings. Missing samples are NaN. The library only reads: interpolating, resampling, and
deciding whether a lap is complete enough are left to you.

The [TypeScript reader](https://github.com/ashwin-nat/pits-n-giggles/tree/pngt-py-v0.1.0/lib-ts/pngt) has the same API and passes the same sample files.

- Docs: <https://www.pitsngiggles.com/docs/pngt/>
- Format spec: [SPEC.md](https://github.com/ashwin-nat/pits-n-giggles/blob/pngt-py-v0.1.0/lib/pngt/SPEC.md)
- Changelog: [CHANGELOG.md](https://github.com/ashwin-nat/pits-n-giggles/blob/pngt-py-v0.1.0/lib/pngt/package/CHANGELOG.md)
- Issues: <https://github.com/ashwin-nat/pits-n-giggles/issues/new?template=pngt.yml>

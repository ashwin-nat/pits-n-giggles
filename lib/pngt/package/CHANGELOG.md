# pngt (Python) changelog

Releases of the `pngt` package on PyPI. Changes to the file format itself are in the
[format changelog](../CHANGELOG.md).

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

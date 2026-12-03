# Tests

Dependencies are managed with Poetry.

## Running the Suite

From the repository root:

```bash
poetry run pytest tests/
```

Parallel-safe tests run across all CPU cores automatically. Serial tests (IPC, sockets,
process management) are funnelled to a single worker. No flags needed.

To force single-process (useful when debugging a specific failure):

```bash
poetry run pytest tests/ -n 0
```

## Running a Subset

```bash
# Single file
poetry run pytest tests/tests_version.py

# By name pattern (class, method, or keyword)
poetry run pytest tests/ -k "TestWatchDogTimerAsync"
poetry run pytest tests/ -k "test_initial_state_idle"

# Only the serial (IPC/socket/process) suites
poetry run pytest tests/ -m serial

# Only the parallel-safe suites
poetry run pytest tests/ -m "not serial"

# Live API tests (OpenF1 schema checks) — requires network, excluded from default run
poetry run pytest tests/tests_openf1/tests_openf1_integration.py -m openf1 -v -n 0
```

## Coverage Report (local)

```bash
poetry run pytest tests/ --cov --cov-config=scripts/.coveragerc_ut --cov-report=html:reports/coverage
start reports/coverage/index.html   # Windows
open reports/coverage/index.html    # macOS
```

What is measured is set in `scripts/.coveragerc_ut`: `lib/`, plus the backend's
`state_mgmt_layer/` (without `intf/`) and `telemetry_layer/`, which `tests_session_state/` drives. Pass
a bare `--cov`. `--cov=<path>` replaces the config's `source` list rather than adding to it.

Alongside `index.html`, coverage.py also writes `function_index.html` and
`class_index.html` — the same data grouped per function and per class, which is the
quicker way to find an untested method on a class that is otherwise well covered.

Worst-covered modules as text, from whatever `.coverage` is already on disk:

```bash
poetry run coverage report --rcfile=scripts/.coveragerc_ut --sort=cover --skip-covered
```

Everything below is optional and reads the same `.coverage` file — none of it needs a
second test run.

### Directory-Level Rollup and Trend (optional)

coverage.py's own HTML index is a flat file list. For per-directory numbers
(`lib.ipc.pubsub`, `lib.subsystem`, ...) plus a coverage trend chart, render the
Cobertura XML with [ReportGenerator](https://github.com/danielpalme/ReportGenerator).
It is a .NET tool but language-agnostic, and needs the .NET SDK installed once:

```bash
dotnet tool install -g dotnet-reportgenerator-globaltool
```

Then, after any run that produced a `.coverage`:

```bash
poetry run coverage xml -i --rcfile=scripts/.coveragerc_ut -o reports/coverage.xml

reportgenerator \
    -reports:reports/coverage.xml \
    -targetdir:reports/coverage-rg \
    -historydir:reports/coverage-history \
    -reporttypes:"Html_Dark;MarkdownSummaryGithub" \
    -title:"Pits n' Giggles - unit test coverage"

start reports/coverage-rg/index.html
```

`coverage xml` maps each measured directory to a Cobertura `<package>`, which is
what gives the per-directory table. Keeping `-historydir` across runs appends one point
per invocation, so the trend chart fills in over time — delete the directory to reset
it. `MarkdownSummaryGithub` also writes `reports/coverage-rg/SummaryGithub.md`, handy
for pasting into a PR. Method coverage is a paid ReportGenerator feature and shows as
unavailable; line and branch coverage are not.

### Diff Coverage (optional)

Coverage over only the lines a branch changed. `diff-cover` is already in the dev group,
so no extra install:

```bash
poetry run coverage xml -i --rcfile=scripts/.coveragerc_ut -o reports/coverage.xml

poetry run diff-cover reports/coverage.xml \
    --compare-branch=main \
    --html-report reports/diff-coverage.html
```

This is the more useful number when reviewing a refactor: the whole-repo percentage
barely moves, but it will show newly written lines that no test touches.

`-i` on `coverage xml` is deliberate in both cases. It skips entries pointing at source
files that no longer exist, which otherwise abort the report after a branch switch or a
refactor that deleted a module. If a report comes out thinner than expected, re-run the
suite for fresh data rather than trusting a stale `.coverage`.

Everything written under `reports/` is gitignored.

## Allure Report (local)

Requires the Allure 3 CLI (Node.js). `allure-commandline` and the Scoop/Homebrew packages are Allure 2:

```bash
npm install -g allure@3.33.0
```

Then:

```bash
# Clear old results. Not --clean-alluredir: every xdist worker runs it, racing the others' writes
rm -rf reports/allure-results

# Run tests and collect results (add the --cov flags above to feed the coverage reports from the same run)
poetry run pytest tests/ --alluredir=reports/allure-results

# Build the report from scripts/allurerc.yaml, append the run to history, and open it
allure generate -c scripts/allurerc.yaml --clean --open
```

`allure open -c scripts/allurerc.yaml` re-serves the last report without regenerating it.

Each `generate` appends one line to `reports/allure-history.jsonl`, which drives the trend charts and flaky
detection (capped at 200 runs). Deleting `reports/` wholesale resets it. To keep it, delete only
`reports/allure-results/` or `reports/allure-report/`.

Allure has no xfail status. `allure-pytest` reports xfail as skipped, so the strict xfail known bugs are grouped
under the "Known bugs (xfail)" category instead.

The report tree groups tests by epic > feature > story > track (`groupBy` in `scripts/allurerc.yaml`). Suites that
set Allure labels, such as `tests_session_state/`, get their own tree. For every other test, `tests/conftest.py`
fills in folder > file > class.

Allure 3 identifies a test by its name plus its *displayed* parameter values (`repr()`, not the pytest `ids`). So
parametrize over plain values (`str`, numbers, enums):
- `bytes` all display as `<class 'bytes'>`, which merges the cases into one test with "retries". Use `str` and
  `.encode()` inside the test.
- Functions and objects without a `__repr__` display with a memory address, so the case is "new" on every run and
  has no history. Parametrize over a name and look the object up inside the test.

## Layout

| Path | Purpose |
|------|---------|
| `tests_base.py` | Shared `F1TelemetryUnitTestsBase` base class |
| `conftest.py` | pytest config: ignore list, serial→xdist group wiring, VS Code detection, Hypothesis profile |
| `tests_*.py` | Standalone unit test modules |
| `tests_config/` | Config validation tests; field constraints as property tests (see below) |
| `tests_delta/` | Lap delta tests |
| `tests_data_per_driver/` | Per-driver data structure tests |
| `tests_session_state/` | Session state scenarios - typed packets through the real handler and `SessionState` (see below) |
| `tests_wdt/` | Watchdog timer tests (async + sync) |
| `tests_event_counter/` | Event counter and latency stat tests |
| `ipc/` | IPC tests — ZeroMQ pub/sub, router/dealer, parent/child (serial) |
| `tests_openf1/` | OpenF1 API tests — mock-based flow tests + live schema validation (`-m openf1`) |
| `integration_test/` | Integration runner — starts the full app, not collected by pytest. See [its README](integration_test/README.md) |

## Session State Scenarios

`tests_session_state/` tests the backend's state layer as a whole. A scenario builds typed packets,
injects them into the real `F1TelemetryHandler` and `SessionState`, and asserts on the resulting
state and on what the handler asked the outside world to do. Socket, parser and raw-packet path
are skipped. Everything from the frame gate onward is production code.

```text
Packets (packet_helpers.py) -> InjectingTelemetryManager.inject() -> F1TelemetryHandler -> SessionState
```

Fixtures (`conftest.py`):

| Fixture | What it is |
|---------|------------|
| `manager` | `InjectingTelemetryManager` with the handler's callbacks registered. `await manager.inject(packet)` |
| `packets` | Packet helpers bound to `packet_format` (default 2026). Frames count up on their own |
| `frame_gate_enabled` | False by default. `@pytest.mark.parametrize("frame_gate_enabled", [True], indirect=True)` turns the frame gate on |
| `state`, `handler` | The real `SessionState` and `F1TelemetryHandler` |
| `saves` | Records save requests (just-in-case, final classification) instead of writing files |
| `tokens` | Records the handler's `report_*_from_child` tokens |
| `fake_subsystem` | Records `fire_and_forget` names and `dealer.fire` calls, runs nothing |
| `caplog` | Wired to the real `PngLogger` the state layer uses |

A scenario:

```python
async def test_something(manager, packets, state, saves):
    await manager.inject(packets.session(session_uid=100, session_type="RACE", track=TrackID.Silverstone,
                                         total_laps=5, track_length=5891))
    await manager.inject(packets.lap(car(0, lap=1, lap_distance=1000), session_uid=100))
    assert state.m_session_info.m_total_laps == 5
```

To run a scenario on every packet format, add
`@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)`.

Packet helper arguments are only the fields some scenario sets. When a scenario needs another field,
add it as an explicit argument in that change rather than reaching into the packet afterwards.

Report labels. Every test in the suite sits under the "Session state" epic. Each file sets its feature, and
collection fails for a test without one:

```python
pytestmark = allure.feature("Tyre change")

@allure.story("Flashback and tyre set history")   # one story per section of the file
async def test_something(race): ...
```

A test that runs on several track types takes its track from a fixture built with `track_param(track, kind)`
(`harness.py`). Each case is then tagged "normal track", "weird track" or "unknown track". Select a single kind
with `--allure-label track=weird`, or with `-k weird`. Features and stories can also be selected, with
`--allure-features` and `--allure-stories`.

Each injected packet is a report step, nested under the scenario step that sent it (`Race.change_tyres`,
`Race.flashback`, ...). A test that does not pass also gets every packet it injected attached as one JSON file,
"injected packets".

`tests_udp_actions.py` covers UDP action buttons: tyre delta sent to the web app, rising-edge dispatch, live code changes, and every
other pressed code forwarded to the HUD as a `udp-action` dealer fire, asserted on `fake_subsystem.dealer.fires`. The
HUD side (code -> overlay action, live rebinds) is outside this harness, in `tests_hud_udp_actions.py`.

## Config Field Constraints

`tests_config/tests_config_properties.py` checks every settings field against a table of what it should accept.
Each field is one entry in `FIELDS`, written independently of the schema:

```python
FIELDS = {
    NetworkSettings: {
        "wdt_interval_sec": IntRange(1, 120),
        "udp_custom_action_code": IntRange(1, 12, nullable=True),
        ...
    },
    HudSettings: {
        "overlays_speed_unit": Choice(OverlaysSpeedUnit, ("km/h", "mph")),
        ...
    },
}
```

For each entry, Hypothesis checks that the model accepts values inside the spec and rejects values outside it, and
`test_edges` checks each bound and one step past it. The spec kinds are `IntRange`, `FloatRange` (`finite=True`
rejects inf/nan), `IntChoice`, `Choice` (stored enum values, listed), `Flag`, `Text`, `IPv4` (Hypothesis's
`st.ip_addresses`) and `HostPort` (IPv4 or hostname, from `st.ip_addresses` and `provisional.domains`).

When you add or change a config field:

- Add or update its `FIELDS` entry. `test_every_field_is_covered` fails for any field of any model reachable from
  `PngSettings` that has no entry.
- A field no spec can express (a custom string validator, `FilePathStr`, an id-keyed dict) goes in `EXAMPLE_ONLY`
  instead, and keeps hand-written tests in its section's file. Give it a value strategy in `EXAMPLE_ONLY_VALUES`
  too, or the save-and-load property (`test_any_settings_roundtrip`) only ever sees its default.
- A new required field (no default) needs a value in `REQUIRED`, so the other fields' cases can build the model.
- Cross-field rules (port conflicts, distinct UDP action codes) are not covered here. Write example tests for them,
  and add the rule to `_BROKEN_RULES` in `tests_config_io.py`. That checks a saved config breaking it loads with
  exactly the rule's fields reset. `test_one_bad_value_resets_only_that_value` checks the same for one bad value
  in any `FIELDS` field, using its spec's `invalid()` values.

Changing a bound means editing both the schema and `FIELDS`. That is deliberate: a bound changed in only one place
fails the test.

Hypothesis runs under the `png` profile in `conftest.py`: 50 examples, no deadline, no example database, and a fixed
seed per test, so a failure reproduces on every run and machine. It does not shrink: a failing property reports the
first failing example it found. To get a minimal example while debugging, rerun the failing test with
`--hypothesis-profile png-shrink` (slow on whole-settings properties).

## Serial vs Parallel

Tests marked `@pytest.mark.serial` (via module-level `pytestmark`) bind real sockets,
ports, or spawn processes and must not run concurrently. Everything else is parallel-safe.

Current split: ~131 serial / ~710 parallel out of 841 total.

---

## Test Style: Existing vs New

### Why existing tests are in backward-compatibility mode

The existing suite was written against `unittest.TestCase` (and
`unittest.IsolatedAsyncioTestCase` for async tests). pytest runs these natively with
zero code changes — `self.assertEqual`, `setUp`/`tearDown`, `subTest`, and async test
methods all work as-is. The suite was migrated to pytest for parallel execution,
reporting, and CI integration, not to rewrite working tests. The effort to convert
~840 existing tests to native pytest style is high with no functional payoff.

### How to write new tests

New test files should use native pytest style — no base class required:

```python
# Sync test
def test_something():
    result = my_function()
    assert result == expected

# Parametrized
import pytest

@pytest.mark.parametrize("input,expected", [
    (1, 2),
    (2, 4),
])
def test_doubles(input, expected):
    assert double(input) == expected

# Async test — no decorator needed, asyncio_mode=auto picks it up
async def test_async_thing():
    result = await my_coroutine()
    assert result == expected
```

Use plain `assert` instead of `self.assert*` — pytest rewrites assertions to give
detailed failure output automatically.

### A note on async tests

Existing async tests use `unittest.IsolatedAsyncioTestCase`, which creates a **fresh
event loop per test method**. This is correct and safe, but slightly slower than
`pytest-asyncio`'s configurable loop scoping.

For new async tests, use `pytest-asyncio` — `asyncio_mode = "auto"` is set in
`pyproject.toml` so any `async def test_*` is collected automatically with no decorator
needed. It integrates with pytest fixtures and requires no base class.

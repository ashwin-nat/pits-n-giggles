# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install dependencies
poetry install

# First-time only: fetch the f1-save-viewer React submodule (built output served by apps/web)
git submodule update --init

# Run tests
poetry run pytest tests/

# By name pattern (class, method, or keyword)
poetry run pytest tests/ -k "TestWatchDogTimerAsync"
poetry run pytest tests/ -k "test_initial_state_idle"

# Only the serial (IPC/socket/process) suites
poetry run pytest tests/ -m serial

# Only the parallel-safe suites
poetry run pytest tests/ -m "not serial"

# Live API tests (OpenF1 schema checks) — requires network, excluded from default run
poetry run pytest tests/tests_openf1/tests_openf1_integration.py -m openf1 -v -n 0

# Run a single file
poetry run pytest tests/tests_version.py

# Lint
poetry run pylint --rcfile scripts/.pylintrc apps lib

# TypeScript .pngt reader (lib-ts/pngt): tests over tests/pngt_sample_data/, typecheck, build
cd lib-ts/pngt && pnpm install && pnpm test && pnpm typecheck && pnpm build

# Lint QML (HUD overlays)
poetry run python scripts/qmllint.py

# Build executable
poetry run python scripts/build.py

# Unit test coverage (same invocation CI uses; results are uploaded to Codecov)
poetry run pytest tests/ --cov --cov-config=scripts/.coveragerc_ut --cov-report=term-missing

# Integration test coverage
poetry run python scripts/coverage_integration_tests.py

# Build/refresh the graphify code knowledge graph (offline, no LLM)
poetry run graphify extract . --code-only

# Query the graph
poetry run graphify god-nodes --top 15
poetry run graphify query "how does telemetry flow from the backend to the web app?"
poetry run graphify explain "SessionState"
```

`graphify-out/` is a local generated artifact (gitignored) — regenerate it with `extract` above after significant refactors rather than expecting it to stay in sync automatically.

## Tests

See `tests/README.md` for full details. Key conventions:

- Test files must be named `tests_*.py` to be collected; the default run is parallel (`-n auto --dist=loadgroup`) with `openf1`-marked tests excluded.
- Test order and `random` values change every run (pytest-randomly seeds both). The header and the last line print the seed; rerun with `--randomly-seed=N` (or `last`), or use `--randomly-dont-reorganize` for file order.
- Tests that bind real sockets/ports or spawn processes must be marked serial via module-level `pytestmark = pytest.mark.serial` so xdist funnels them to one worker.
- Write **new** tests in native pytest style: plain `assert`, `@pytest.mark.parametrize`, and bare `async def test_*` (asyncio_mode is `auto` — no decorator or base class needed).
- Most existing tests are `unittest.TestCase`-style and run under pytest as-is. Leave untouched tests alone, but upgrade the ones a change touches to native pytest style. If a change touches most of a file, upgrade the whole file.
- Every new or upgraded test gets Allure enrichment: an `@allure.title` (with `{param}` placeholders for what varies), a docstring describing what it does and what is expected (shown as the report description), and an `allure.feature` (module `pytestmark`) plus `allure.story` labels. Parametrize over plain values so the displayed parameters stay stable; see `tests/README.md`.
- Backend state and session handling tests are scenarios in `tests/tests_session_state/`, never mocks of `SessionState`/`DataPerDriver`. Read `tests/tests_session_state/README.md` before adding one.
- `tests/integration_test/` is the full-app integration runner and is not collected by pytest.

## Running Apps

The launcher is the entry point — it spawns every other subsystem (backend, web, hud, broker, mcp_server) as subprocesses and sends them periodic heartbeats over IPC. A subsystem started on its own fails the heartbeat check and self-terminates, so **do not run subsystems standalone**; always go through the launcher:

```bash
poetry run python -m apps.launcher          # Main GUI launcher (starts everything else)
poetry run python -m apps.dev_tools.telemetry_replayer --file-name example.f1pcap   # Dev tool, runs standalone
```

## Architecture

**Pits n' Giggles** is a multi-process F1 telemetry suite. The F1 game broadcasts UDP telemetry; this app captures, parses, analyzes, and displays it via browser dashboards and an in-game overlay.

### Process Model

```
apps/launcher/     — Qt (PySide6) GUI; spawns and monitors all other processes via IPC
apps/backend/      — Dumb core: receives UDP/TCP from F1 game, runs analysis, publishes over IPC only (no HTTP)
apps/web/          — Quart + Socket.IO web server; serves the live dashboards, save-viewer, and home page on one port
apps/hud/          — Always-on-top Qt overlay windows for in-game display
apps/broker/       — ZeroMQ pub/sub broker for multi-client telemetry forwarding
apps/mcp_server/   — Exposes live telemetry as MCP tools (FastMCP; stdio standalone, HTTP/SSE when launcher-managed)
apps/frontend/     — Vanilla JS/HTML/CSS browser UI (served by apps/web)
apps/external/     — Bundled external submodules (f1-save-viewer React app; dist/ served by apps/web under /save-viewer/*)
apps/dev_tools/    — Telemetry replayer and packet capture utilities
```

### Backend Layers (`apps/backend/`)

The backend is a dumb core — it has no HTTP server and pushes everything over IPC. It is structured in three layers:

1. **`telemetry_layer/`** — UDP/TCP socket reception, packet parsing (16 F1 packet types), frame gating
2. **`state_mgmt_layer/`** — `SessionState` aggregates all parsed data; runs overtake/collision detection, tyre wear extrapolation, race analysis
3. **`intf_layer/`** — Publishes state updates over IPC pub/sub (consumed by the broker, then `apps/web`/`apps/hud`/`apps/mcp_server`); answers `driver-info`/`race-info` pull requests over the IPC router/dealer channel

### Shared Library (`lib/`)

Reusable modules consumed by multiple apps:

- **`f1_types/`** — Packet dataclass definitions for F1 2023–2025 seasons (16 packet types)
- **`telemetry_manager/`** — Async UDP/TCP receiver manager and packet parser factory
- **`socket_receiver/`** — Base, UDP, TCP receiver implementations
- **`config/`** — Config loading from `png_config.json`; Pydantic validation models. A load repairs invalid values (only the bad field, or every field a broken rule names, goes back to its default) and never fails on bad content. The launcher is the file's only writer: subsystems load with `read_only=True`. A rule between fields must raise `ConflictError` (or `PortConflictError` / `UdpActionCodeConflictError`) naming its fields, so the loader knows what to reset
- **`ipc/`** — ZeroMQ-based IPC with three patterns: pub/sub (`IpcPubSubBroker`, `IpcPublisherAsync`, `IpcSubscriber*`), req/rep (`IpcServer*`, `IpcClientSync`), and router/dealer (`IpcRouter`, `IpcDealerClient`, `IpcDealerAsync`); also provides `PngSubsysId` for app identity
- **`subsystem/`** — Child-side lifecycle base for launcher-managed subsystems (`PngSubsystem`, `AsyncSubsystem`, `SyncSubsystem`) — see "Subsystem Lifecycle" below
- **`race_ctrl/`** — Race control event tracking: pit stops, car damage, tyre/wing changes; per-driver and per-session managers
- **`tyre_wear_extrapolator/`** — Linear regression tyre wear prediction
- **`delta/`** — Lap delta calculations
- **`openf1/`** — Integration with the external OpenF1 API
- **`wdt/`** — Watchdog timer for async task health monitoring (sync and async variants)
- **`web_server/`** — Shared async web server base (`BaseWebServer`) and uvicorn socket helper used by `apps/web`
- **`assets_loader/`** — Loads fonts and icons (team logos, tyre compounds) for Qt HUD
- **`event_counter/`** — Rate/count statistics tracking for telemetry performance metrics
- **`track_segment_info/`** — Track segment metadata and per-circuit sector boundary database

`lib/` also holds ~19 single-file utility modules at the top level (e.g. `packet_cap.py`, `fuel_rate_recommender.py`, `race_analyzer.py`, `logger.py`, `version.py`) — see `lib/README.md` for the full table. Rules for `lib/`: no UI code or app-specific logic; no internal dependency on `lib/logger.py` — pass a logger object in instead.

### Data Flow

```
F1 Game (UDP/TCP)
  → TelemetryManager (lib/telemetry_manager) parses packets
  → SessionState (state_mgmt_layer) aggregates and runs analysis
  → apps/backend publishes over IPC (pub/sub + router/dealer) via apps/broker
  → apps/web broadcasts to browsers via Socket.IO; apps/hud renders the in-game overlay; apps/mcp_server exposes it as MCP tools
```

### Key Files

- `meta/meta.py` — Single source of version truth (`APP_VERSION`, `APP_NAME_SNAKE`)
- `png_config.json` — Runtime config (ports, capture mode, privacy, HUD, HTTPS)
- `scripts/png.spec` — PyInstaller spec (entry point, hidden imports, version injection)
- `pyproject.toml` — Poetry deps; requires Python 3.12–3.14

## Procedures

These files define step-by-step procedures for common dev tasks. Read the relevant file before starting the task.

- `.claude/commands/perf-report.md` — Generate a performance metrics report from a launcher log file. Use when asked to analyse performance, check latency/loss stats, or generate a report from a log.
- `.claude/commands/add-packet-type.md` — Scaffold a new F1 packet type across `lib/f1_types/` and `lib/telemetry_manager/`. Use when adding support for a new packet ID or season.
- `.claude/commands/new-overlay.md` — Scaffold a new HUD overlay widget. Use when adding a new in-game display panel.
- `.claude/commands/release-notes.md` — Generate user-facing release notes from commits since the last tag. Use when preparing a release.
- `.claude/commands/add-mcp-tool.md` — Scaffold a new MCP tool in `apps/mcp_server/`. Use when adding a new tool to the MCP server.
- `.claude/commands/add-config-field.md` — Add a new config field with validation, subsystem wiring, and tests. Use when adding any new field to `png_config.json`.
- `.claude/commands/add-sensor.md` — Add a recordable lap analyzer sensor (config toggle, snapshot field, manifest entry), optionally wired to a packet field. Use when adding a sensor to `.pngt` recording.
- `.claude/commands/debug.md` — Debug a telemetry bug from symptom to tested fix: inspect recordings offline, replay through the launcher when needed, and for state bugs write the failing session-state test before the fix. Use when asked to investigate or fix wrong values, spikes or state errors.
- `.claude/commands/diff-report.md` — Analyze (or run) `tests/integration_test/runner.py --base <commit>` and summarize what actually changed. Use when asked to check whether a refactor changed behavior, or to make sense of a `--base` diff report.

### IPC Pattern

`lib/ipc/` provides three ZeroMQ-backed communication patterns:

- **Pub/Sub** — `IpcPublisherAsync` broadcasts; `IpcSubscriberAsync`/`IpcSubscriberSync` consume. The launcher uses `IpcPubSubBroker` to fan out state updates to all child processes.
- **Req/Rep** — `IpcClientSync` sends requests; `IpcServerSync`/`IpcServerAsync` handle them. Used for synchronous control commands (e.g. launcher → child process).
- **Router/Dealer** — `IpcRouter` (server-side) paired with `IpcDealerClient`/`IpcDealerAsync` (client-side) for async many-to-one messaging.

`PngSubsysId` enumerates all app identities; IPC sockets bind to OS-assigned ephemeral ports. The broker (`apps/broker/`) uses ZeroMQ independently for external multi-client forwarding.

### Subsystem Lifecycle

The launcher manages its five children like systemd units — spawn, handshake, heartbeat, shutdown, stats. `apps/launcher/subsystems/base_mgr.py` (`PngAppMgrBase`) is the parent side of that contract; `lib/subsystem/` is the child side. **Changes to either must not alter the wire contract with the other.**

Every subsystem subclasses `AsyncSubsystem` (backend, web, mcp_server) or `SyncSubsystem` (broker, hud), and the base owns arg parsing, the logger, config loading, the handshake tokens, the management IPC server and its four built-in handlers, the stats envelope, the task/thread registry and the exception funnel. A subsystem fills in hooks — `collect_stats()`, `on_shutdown()`, `get_shutdown_blockers()` if stopping it can lose data, and `run_forever()` for the sync variant — and declares what it needs:

```python
class WebSubsystem(AsyncSubsystem[SubsystemArgs]):
    NAME = "web"
    DESCRIPTION = "unified web app"
    CONFIG_REQUIRED = True
    READY_ON_START = False     # notify_ready() called later, by hand
    SUBSYS_ID = PngSubsysId.WEB               # dealer identity; required when DEALER is True
    PUBSUB = PubSubRole.SUBSCRIBER      # populates self.subscriber (PUBLISHER -> self.publisher)
    DEALER = True                       # populates self.dealer
```

The type parameter names the subsystem's args dataclass — a subclass of `SubsystemArgs` when it has extra flags (`AsyncSubsystem[McpArgs]`), `SubsystemArgs` itself when it does not. That one declaration both types `self.args` and tells the base what to build the parser from; there is no `add_args()` hook.

**There is one construction phase, not two — no `setup()` hook.** An entry point is `Subsystem().main()`. The base constructor takes no arguments and boots in order: parse argv, `pre_boot()`, build the logger, load config, build the IPC handles. So by the time a subclass's own `__init__` body runs, `self.args`, `self.logger`, `self.settings`, `self.mgmt`, `self.subscriber`/`self.publisher` and `self.dealer` all exist, and it builds everything it owns right there. `main()` is then an ordinary instance method holding the exception funnel for the run itself.

`add_task()` / `add_periodic()` register work rather than starting it — they return a `SubsystemTask` handle and the base calls `asyncio.create_task()` once the loop is up, which is what lets registration happen in a constructor. Hold the handle only if you need to cancel that task yourself (`McpSubsystem`, `F1TelemetryHandler`). Code that registers work without owning the subsystem takes `add_task` as a `AddTask` parameter — that is how the backend's telemetry and state layers register theirs.

Three consequences worth knowing. The config load is inside the constructor, so the constructor does its own reporting — a config that cannot be loaded (a required file missing) logs and exits with a code rather than throwing a traceback at the launcher (`on_exit()` is not called on that path). Invalid values are repaired in memory instead, and the load is read-only: only the launcher writes the file. `pre_boot()`, `make_logger()` and `should_run_mgmt_ipc()` are all called *before* the subclass `__init__` body, so an override must keep to class vars and `self.args`/`self.logger`, and nothing that body assigns may clobber what they set — `HudSubsystem._winmm` is a class attribute for exactly this reason. And constructing a subsystem binds real sockets, so it is a process, not an object you make several of in one interpreter.

The declarations are opt-in: the base constructs what is declared, registers its task/thread, and closes it *after* `on_shutdown()` returns, so per-subsystem teardown order is preserved. It never registers a route and never merges data-plane stats into the payload — topic names, handler bodies and `collect_stats()` stay subsystem-owned. The one key the base adds is `__gc__`: process-level garbage collection stats from `lib/subsystem/gc_monitor.py`, timed while `main()` runs. Before the run, `main()` also freezes the boot heap (`gc.freeze()`) so full collections skip it; `FREEZE_GC = False` opts out.

The three IPC flavours are exposed under their own names, each keeping its own vocabulary — there is deliberately **no abstraction over the three**:

```python
@self.mgmt.on("manual-save")                 # reqrep, the launcher's control channel
@self.subscriber.route("race-table-update")  # pub/sub, the telemetry fabric
@self.dealer.route("driver-info")            # router/dealer, between apps
```

The management server arrives with four of its slots already filled by the base — shutdown, shutdown-check, get-stats and heartbeat-missed are single callback values rather than route-table entries — so `lib/ipc/` refuses a second registration for any of them rather than letting it silently *replace* the base's. `publisher`/`subscriber`/`dealer` are properties returning the library objects themselves — their `route()` writes into a dict keyed by topic that the base never touches — so they can be wrapped or handed onward (as `apps/mcp_server` does for its watchdog). The underlying handles are private; the properties assert if you reach for one the subsystem never declared.

Notes:
- **`READY_ON_START = False` is the common case** (web, hud, mcp_server). The launcher only reaches `AppState.RUNNING` on the init-complete token, so a subsystem that is not usable until a socket is listening or windows are shown injects `notify_ready` into whatever owns that moment, as a mandatory callback.
- **Register work through `add_task()` / `add_periodic()`**, not a threaded `tasks` list. `adopt_task()` exists only for objects whose stop mechanism *is* cancellation and which therefore hold their own handle.
- `request_shutdown()` (async) and `request_stop()` (sync) are **non-blocking by design** — the mgmt IPC server only replies to the launcher once the handler returns.
- **Do not run a subsystem standalone**; it fails the heartbeat check and self-terminates. `apps/mcp_server` is the one exception, via `should_run_mgmt_ipc()`, which gates the mgmt server and all three handshake tokens together — under stdio, stdout carries the MCP protocol and nothing else may touch it.

## graphify

This project has a knowledge graph at graphify-out/ with god nodes, community structure, and cross-file relationships.

If graphify is available, do the below. Else use traditional tools

Rules:
- For codebase questions, first run `graphify query "<question>"` when graphify-out/graph.json exists. Use `graphify path "<A>" "<B>"` for relationships and `graphify explain "<concept>"` for focused concepts. These return a scoped subgraph, usually much smaller than GRAPH_REPORT.md or raw grep output.
- If graphify-out/wiki/index.md exists, use it for broad navigation instead of raw source browsing.
- Read graphify-out/GRAPH_REPORT.md only for broad architecture review or when query/path/explain do not surface enough context.
- After modifying code, run `graphify update .` to keep the graph current (AST-only, no API cost).

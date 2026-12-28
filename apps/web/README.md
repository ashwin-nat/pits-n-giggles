# Web Server

Quart + Socket.IO server behind the browser UI: live dashboards, the save-viewer and the home page, all on one port.

## Modes

| Mode | Launched by | Serves |
|------|-------------|--------|
| Managed | the Launcher | live dashboards, save-viewer, home page. Consumes broker telemetry and queries the backend |
| Headless | you, with `--headless` | home page, save-viewer and lap analyzer (including `/lap-analyzer/api/v1`, which the save-viewer's Lap telemetry tab reads). No launcher, broker or backend needed |

Never run the managed mode standalone: it fails the heartbeat check and self-terminates.

## Lap recording API

`/lap-analyzer/api/v1` serves `.pngt` lap recordings: sessions, drivers, laps and per-lap telemetry. A lap is decoded on the server with `lib/pngt` and sent as JSON arrays of float32 values by key, gzipped, `null` for a missing sample, whatever the file's version, so clients need no format knowledge. `/sessions/<id>/environment` sends the recording's environment samples (weather, temperatures and the like) by key with their `frame_id`, as recorded, or `{}` without any. It is the single API for both the lap analyzer and the bundled save-viewer. Loose recordings are paired to save-viewer sessions by filename (`link_recordings_to_sessions`).

## Headless mode

Serves saved sessions from disk with nothing else running. Not registered: the live pages
(`/live`, `/eng-view`, ...). The saved-session Legacy View (`/legacy/<slug>`) and its `?slug=` data
endpoints stay available; live requests to them return 503. Not started: the management IPC server,
broker subscriber, backend dealer and the emit timers. The browser is not auto-opened, and the
home page and sidebar hide the live-view links.

### Prerequisites

- Poetry environment set up (`poetry install --without-dev`)
- `png_config.json` in the working directory. Headless exits if it is missing, so generate it up front:

```bash
poetry run python -m apps.generate_default_config
```

### Run

From the repo root:

```bash
poetry run python -m apps.web --headless
```

Then open `http://localhost:<Network.server_port>/` (default 4768).

| Flag | Default | Description |
|------|---------|-------------|
| `--headless` | off | Run without a launcher or live data |
| `--log-file` | `png_web_headless.log` | Log file (plain text). Stdout only gets the start and stop messages (version, config and log paths) |
| `--debug` | off | Debug logging |
| `--config-file` | `png_config.json` | Config to load |

### Configuration

All from `png_config.json`; there are no headless-specific settings.

| Setting | Effect |
|---------|--------|
| `Network.server_port` | Port to listen on |
| `Network.bind_address` | Interface to bind. Change it to expose the server beyond localhost |
| `Capture.session_dir` | Directory scanned for saved sessions (relative paths resolve from the app base dir) |
| `HTTPS.cert_path` / `HTTPS.key_path` | Serve over HTTPS |

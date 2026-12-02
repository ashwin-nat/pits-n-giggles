# Dev Tools
Just a collection of tools that make dev life easy

## Running

From the root directory
```bash
poetry run python -m apps.dev_tools.telemetry_replayer --file-name <f1pcap-file-path>
poetry run python -m apps.dev_tools.telemetry_recorder
poetry run python -m apps.dev_tools.compress_pcap <src-file> <dst-file>
poetry run python -m apps.dev_tools.udp_action_code_injector --action-code <code>
poetry run python -m apps.dev_tools.check_save_invariants "data/**/*.json"
poetry run python -m apps.dev_tools.ipc_injector --port <port> <msg.json>
```

## IPC Injector

Sends management IPC commands to a subsystem that the launcher is already running. The payload is a JSON file holding one message, or a list of them sent in order:

```json
{"cmd": "set-global-opacity", "args": {"opacity": 50}}
```

- `--port <int>` (required) - the subsystem's IPC port. It is ephemeral; with the launcher started with `--debug`, find the latest `<name> IPC port reported: <port>` line in the launcher log. Without `--debug`, take the subsystem's listening ports from `netstat -ano` and confirm with `__ping__`, whose reply names the subsystem
- `--timeout <seconds>` (default 5) - reply timeout per message
- `--force` - allow `__shutdown__` and `__terminate__`. `__heartbeat__` is always refused
- Prints one JSON reply per line. Exits 0 only if every reply has `"status": "success"`, so `__ping__` exits 1 even when it gets a reply

## Save Invariant Checker

Checks saved session JSON against the state-layer invariants — relationships that must hold
for *any* session, so there is no recorded baseline to maintain. Catches impossible states
(wear decreasing within a stint, gaps between stint boundaries, duplicate positions), not
merely changed ones.

- Takes files, directories or glob patterns
- `-q` / `--quiet` — only print files that have violations
- `--max-violations N` — cap violations printed per file (default 10, `0` for all)
- Exits 1 if any file has a violation

Wear rules are skipped for time trial sessions and for drivers with restricted telemetry,
since neither reports tyre wear. Skips are counted in the per-file summary, so a pass never
hides the fact that nothing was checked.

The same checks run automatically after every replay in `tests/integration_test/runner.py`.

## UDP Action Code Injector

Crafts one synthetic `BUTTON_STATUS` event packet carrying the given UDP action codes and sends it to the backend — useful for triggering UDP-action-bound features (e.g. custom markers) without the game running.

- `--action-code <int> [<int> ...]` (required) — the UDP action codes (1-12) to inject, all pressed in the one packet
- `--session-uid <int>` (default 0) — header session UID. With 0 the backend keeps its session data, so presses can be injected alongside a replay. A nonzero UID that differs from the current one clears it
- `--ip-addr` (default `127.0.0.1`) and `--port` (default `20777`) — destination server
- Sends over TCP with length-prefix framing by default; pass `--udp-mode` to send as a plain UDP datagram instead. The backend's TCP replay server serves one connection at a time, so to inject while the replayer is running, use `--udp-mode` for both, against a backend that is not in replay-server mode

Repeated presses are a shell loop. Call the venv's Python directly (`poetry env info --executable`), since `poetry run` adds about 2 s per call:

```bash
# one press every 2 s, rotating over 3 codes
for i in $(seq 300); do
    for code in 3 7 9; do "$PY" -m apps.dev_tools.udp_action_code_injector --udp-mode --action-code $code; sleep 2; done
done
```
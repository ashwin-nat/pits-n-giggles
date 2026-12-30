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
poetry run python -m apps.dev_tools.pcap_trace <f1pcap-file-path> [--car N ...] [--all-events] [--json]
poetry run python -m apps.dev_tools.pcap_trace <f1pcap-file-path> --around <session-time> [--window S] [--car N ...]
poetry run python -m apps.dev_tools.pcap_trace <f1pcap-file-path> --at-lap <lap> --lap-time <seconds> [--window S] [--car N ...]
poetry run python -m apps.dev_tools.ipc_injector --port <port> <msg.json>
poetry run python -m apps.dev_tools.router_request <topic> [--data '<json>'] [--to <identity>] [--summary]
poetry run python -m apps.dev_tools.pngt_sensor_encoding <pngt-files-dirs-or-globs> [--sensor KEY ...] [--scale KEY=VALUE ...] [--max-laps N] [--candidates]
```

## Telemetry Replayer

Plays an `.f1pcap` recording back to the app as if the game were running, so you can develop and debug
without launching F1.

- `--file-name <path>` (required) - the capture file to replay
- `--ip-addr` (default `127.0.0.1`) and `--port` (default `20777`) - destination server
- Sends over TCP by default, as fast as the backend accepts it. Pass `--udp-mode` to send as UDP datagrams paced
  by the recorded timestamps, closer to what the game does
- `--speed-multiplier <float>` (default 1.0) - replay speed, UDP mode only
- `--packet-loss <percent>` - simulates that percentage of dropped packets
- `--no-nagle` - disables Nagle's algorithm, TCP mode only

## pngt Sensor Encoding Estimator

Suggests a `.pngt` v2 encoding (scale and order) for each array in one or more recordings, and shows what it
would cost and save. Use it when adding a sensor, or to re-check the encodings against new recordings.

- One row per array, including `lap_distance`, `lap_time_ms` and `frame_id`: whether the values are whole
  numbers, the typical non-zero change between samples, the suggested scale and order, today's size (float32,
  deflate 6), the encoded size (int32, deflate 1, the writer's level), the worst decoded error, and that error
  as a share of a typical change
- **Scale:** 1 for whole-number data (lossless). Otherwise the power of ten that splits a typical change into
  `--steps-per-change` steps (default 20, so the error is at most 2.5% of a typical change), never finer than
  float32 holds and coarsened until the data fits in int32. It is a starting point: a sensor that consumers
  differentiate (world position) may need finer, which `--scale KEY=VALUE` evaluates
- **Order:** whichever of 0, 1 or 2 deflates smallest at that scale, the lower one on a tie
- `--candidates` also prints every order's size at the scales one power of ten either side
- `--sensor KEY` limits the report to that array (repeatable); `--max-laps N` samples N laps evenly across all
  files, for big recordings
- Reads through `lib/pngt`'s reader, so it reads every format version the reader does
- Flags NaN samples and discrete sensors with non-integer values
- Exits 1 if a file can't be read or no laps are found

## Recording Trace

Prints a car's lap and driver status timeline from an `.f1pcap`, straight from the packets, with no app running.
Useful for checking what the game actually sends in a scenario (a flashback landing, an out lap becoming a flying
lap, a garage tyre change) before writing a test for it.

- One line per change of lap number or driver status: overall frame, frame, lap distance, lap time, pit status,
  and the latest fuel, MGU-K harvest this lap, average tyre wear and fitted set
- Fitted set changes and the key events (flashback, session start/end, lights, chequered flag, retirement) in between
- Session UID changes (menu packets on UID 0 aside), each session's type, track and length, and the first
  `FINAL_CLASSIFICATION` on each UID
- `REWIND` when the frame goes back while the overall frame carries on (a flashback, with or without a FLBK event),
  and `RESTART` when both go back to 0, each with the frames and session times either side
- `--around T` prints every packet within `--window` seconds (default 0.1) of session time `T` instead of the
  timeline, in capture order: index, session time, frames, packet type, and each traced car's values from lap data,
  motion, car telemetry, car status, car damage and tyre sets. A time seen twice (a flashback) shows both passes
- `--jumps M` adds a `JUMP` line to the timeline wherever a traced car's position moves more than `M` metres between
  two MOTION packets, with the positions either side. A rewind shows up as a jump next to its `REWIND` line
- `--at-lap N --lap-time S` finds each time the car reached lap time `S` seconds on lap `N` (the form a `.pngt`
  sample's position takes), then prints the packets around each, as `--around` does. A flashback that goes back
  before that point gives a second match
- `--car N` traces car N, and can be repeated. Default: the player. A recording with no player car (index 255) needs
  `--car`
- `--all-events` prints every event, not just the key ones
- `--json` prints one JSON object per line instead of the table, for scripts. Each has a `kind`: `info`, `event`,
  `session_uid`, `final_classification`, `tyre_sets` or `lap`

## IPC Injector

Sends management IPC commands to a subsystem that the launcher is already running. The payload is a JSON file holding one message, or a list of them sent in order:

```json
{"cmd": "set-global-opacity", "args": {"opacity": 50}}
```

- `--port <int>` (required) - the subsystem's IPC port. It is ephemeral; with the launcher started with `--debug`, find the latest `<name> IPC port reported: <port>` line in the launcher log. Without `--debug`, take the subsystem's listening ports from `netstat -ano` and confirm with `__ping__`, whose reply names the subsystem
- `--timeout <seconds>` (default 5) - reply timeout per message
- `--force` - allow `__shutdown__` and `__terminate__`. `__heartbeat__` is always refused
- Prints one JSON reply per line. Exits 0 only if every reply has `"status": "success"`, so `__ping__` exits 1 even when it gets a reply

## Router Request

Sends one request over the broker's router, as another subsystem's dealer would, and prints the reply. The other half of the IPC injector: that one drives a subsystem's management channel, this one its router routes (`driver-info-request`, `race-info-request`, `reference-lap-request`).

```bash
poetry run python -m apps.dev_tools.router_request reference-lap-request --data '{"mode": "pb"}' --summary
```

- `<topic>` (required) - the route name the destination registered with `dealer.route()`
- `--data <json>` (default `{}`) - the request payload, a JSON object
- `--to <identity>` (default `backend`) - the destination's dealer identity
- `--port <int>` - the router port. Defaults to the config default (53836). Unlike the management ports it is fixed, so nothing needs looking up
- `--summary` - shortens every list in the reply to its first and last three items and the count, for the lap-sized ones
- Needs the launcher running. Exits 0 for a reply that is not an error, 1 for a handler error (`"ok": false`) or a transport error (unknown topic, timeout)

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
hides the fact that nothing was checked. Violations listed in `KNOWN_GAME_ISSUES`
(`lib/save_invariants.py`) don't fail a file; they are listed under it with the reason (not with `-q`, if it passed).

The same checks run automatically after every replay in `tests/integration_test/runner.py`.

## UDP Action Code Injector

Crafts one synthetic `BUTTON_STATUS` event packet carrying the given UDP action codes and sends it to the backend — useful for triggering UDP-action-bound features (e.g. the tyre delta) without the game running.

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
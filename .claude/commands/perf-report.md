---
description: Generate a performance metrics report by extracting stats from the perf DB or launcher log file
allowed-tools: Read, Grep, Glob, Bash(python3:*)
---

Generate a full telemetry performance metrics report by extracting stats from the perf metrics DB (default) or a launcher log file (fallback/explicit).

## Input

Resolve the data source in this order:

0. If the user provides a support bundle (`png-support-*.zip`), unzip it into a new directory under the scratchpad
   and use `perf/png_perf.db` (DB extraction) or `logs/png.log` (log extraction) from it, then continue below. The
   bundle's `info.txt` gives the app version and OS to put in the report header.
1. If the user provides a `.db` path → use DB extraction (below).
2. If the user provides a `.log` path or explicitly says "use log file" → use log extraction (below).
3. Otherwise, use the Glob tool to search for `png_perf.db` in the project root. If found, use DB extraction.
4. If not found, search for `png.log` in the project root. If found, use log extraction.
5. If neither is found, ask the user for a path.

## Steps

1. **Extract the stats JSON.**

   **From the DB (default):**

   Use `scripts/perf_extract.py`. It has two modes:

   - **List sessions** — shows all IDs and timestamps so you can identify the right one:
     ```
     python scripts/perf_extract.py png_perf.db --list
     ```
   - **Fetch latest** — most recent row by `id DESC`, fastest option:
     ```
     python scripts/perf_extract.py png_perf.db --latest
     ```
   - **Fetch a specific session** — by row ID or closest timestamp:
     ```
     python scripts/perf_extract.py png_perf.db --fetch --id 7
     python scripts/perf_extract.py png_perf.db --fetch --time 17:15
     ```

   Use `--latest` when the user asks for the latest/most recent session or gives no qualifier. If the user mentions a specific session (e.g. "the run around 17:15" or "session 3"), run `--list` first to confirm, then `--fetch` with the appropriate qualifier.

   **From the log file (fallback/explicit):**

   The launcher writes final subsystem stats to the log on shutdown. Search for the marker string `"Final subsystem stats: "`. The line looks like:

   ```
   [2025-01-01 12:00:00.000] [INFO] Pits n' Giggles vX.Y.Z shutdown complete (forced=False). Final subsystem stats: {...json...}
   ```

   ```python
   import json, sys

   log_path = sys.argv[1]
   marker = "Final subsystem stats: "
   stats = None

   with open(log_path) as f:
       for line in f:
           if marker in line:
               json_str = line[line.index(marker) + len(marker):]
               stats = json.loads(json_str.strip())

   if stats is None:
       print("ERROR: marker not found in log file", file=sys.stderr)
       sys.exit(1)

   print(json.dumps(stats, indent=2))
   ```

   If multiple matching lines exist (multiple sessions in one log), use the **last** one.
   If the marker is not found, tell the user and stop.

2. **Compute all metrics** from the extracted stats dict:

   **Message Loss Rate** (per topic):
   ```
   attempted = sent + queue_full
   loss_rate = (attempted - received) / attempted * 100
   ```
   - `sent` = `stats["Core"]["egress"]["ipc_pub"]["__TOPIC_OUTGOING__"][topic]["count"]`
   - `queue_full` = `stats["Core"]["egress"]["ipc_pub"]["__DROP_HWM_TOPIC__"][topic]["count"]`, 0 if absent.
     These are publisher queue-full drops, which `sent` excludes. Report them in their own column.
     Older sessions never have the key, because their `sent` already includes these drops.
   - `received` = `stats["HUD"]["ingress"]["subscriber"][topic]["__PACKETS__"]["count"]`

   **Latency** (per topic from `stats["HUD"]["ingress"]["subscriber"][topic]["__LATENCY__"]`):
   - p50, p95, p99 in µs (divide `_ns` values by 1000)
   - tail_ratio = p99 / p50

   **Handler success rate**:
   ```
   rate = handler_ok / (handler_ok + handler_errors) * 100
   ```
   from `stats["HUD"]["ingress"]["subscriber"]["__TOTAL__"]`

   **Frame timing — producer ticks** (per overlay from `stats["HUD"]["overlays"][oid]["__FRAMES_PRODUCER__"]["__FRAME__"]`):
   - avg FPS, missed frame %, pacing error. Ticks have a rate contract, so
     budget/miss numbers apply here (and only here).

   **Render smoothness — presented frames** (per overlay, new schema):
   - `["__PRESENT_SMOOTHNESS__"]["__PRESENT__"]`: `presents`, `count` (active
     intervals), `boundaries` (idle gaps — normal for on-demand rendering, not
     a problem), `hitches.count` / `hitches.per_active_min`, `active_time_s`,
     `interval_ns` p50/p95/p99.
   - `["__PRESENT_LATENCY__"]["__TOTAL__"]`: change→present latency
     (LatencyStat schema) — p50/p95/p99 in µs.
   - `["__FRAMES_RENDERED__"]` no longer exists in current builds (removed in
     favor of the two categories above). Older sessions in the DB may still
     contain it — if present, NEVER apply fps targets, miss ratios, or budget
     thresholds to it (presents are on-demand and have no rate contract);
     report its `count` at most.

   **Broker traffic**:
   - Total packets and bytes from `stats["Pit Wall"]["__OVERALL__"]["traffic"]`

   **LAP_DATA frame holes** (from `stats["Core"]["ingress"]["manager"]["lap_data_frame_holes"]`):
   - `holes`, `missing_frames`, `largest_step`. A hole is a jump of 5 or more frames in the LAP_DATA overall frame
     (clean recordings step 1 to 3). It means packets were lost before parsing, anywhere upstream: the game, SimHub,
     or the socket buffer. Kernel buffer drops show up nowhere else.
   - Missing-frame % = `missing_frames / LAP_DATA processed * 100`, with LAP_DATA processed from
     `stats["Core"]["ingress"]["manager"]["packets"]["__PROCESSED__"]["LAP_DATA"]["count"]`.
   - For a replay, the holes may already be in the source recording. If `__RAW__/__TOTAL__` equals the recording's
     packet count, nothing was lost on the way in, and the holes are the recording's own.
   - Absent in sessions before the counter existed.

   **Garbage collection** (every subsystem, from `stats[<subsystem>]["__gc__"]`):
   - `["__PAUSE__"][gen]` for `gen0`, `gen1`, `gen2` (LatencyStat schema): each collection's pause. Report count,
     avg and max in ms (divide `_ns` by 1e6), and total = count * avg. gen2 is the full collection, and the one
     that matters. Its pause grows with the number of long-lived objects.
   - `["__SLOW__"][gen]["count"]`: collections of 100 ms or more. Absent when there were none.
   - `["__TRACKED_OBJECTS__"]["__TOTAL__"]["count"]`: objects the collector tracked at shutdown.
   - gen2 counts are usually under 50, so the small-sample rule applies: give count, avg and max, not percentiles.
   - The launcher log has a `Slow garbage collection` warning for each slow one, with a timestamp. Check whether it
     fell mid-session or at a save (session end), which is expected.
   - A replay faster than real time inflates pauses, because every process competes for the CPU.
   - Absent in sessions before the monitor existed. A few dev sessions from 2026-12-14 have a flat interim schema
     (`collections`, `max_pause_ms` lists indexed by generation): read those as is.

3. **Apply health thresholds**:
   - ✓ loss < 1%, latency p99 < 2ms, tail ratio < 2.0, handler success > 99%, FPS within ±5%
   - ⚠ loss > 2%, p99 > 5ms, tail > 3.0, FPS < 95%
   - 🚩 loss > 10%, p99 > 10ms, handler success < 95%, missed frames > 70%
   - Render smoothness: ✓ hitches < 1/active-min and present latency p95 ≤ 2
     display periods (~33 ms at 60 Hz); ⚠ hitches > 5/active-min or p95 > 4
     periods; 🚩 hitches > 30/active-min. Low `presents` or high `boundaries`
     are NOT unhealthy — they mean content rarely changed (GPU savings).
   - LAP_DATA frame holes: ✓ none; ⚠ any hole (for a replay, check the source recording first); 🚩 missing frames
     > 0.1% of LAP_DATA processed.
   - Garbage collection (gen2 max pause): ✓ < 100 ms; ⚠ 100 ms to 500 ms, or any `__SLOW__` mid-session; 🚩 > 500 ms,
     or tracked objects in the millions. The Shanghai lap skips came from gen2 pauses of about 1 s over 3.9M
     objects.
   - **Small-sample rule**: for any latency/percentile stat with count < 50,
     report "insufficient samples (n=X)" instead of percentiles — a handful of
     events (e.g. rare control commands caught inside a one-off stall) makes
     p95/tail meaningless.

4. **Output a complete markdown report** with these sections:
   1. **Executive Summary** — 1-2 sentences on overall health
   2. **Ingress (Core → Broker)** — UDP packet counts, types processed, dropped (frame gate + parser), LAP_DATA frame holes
   3. **Egress (Core → Broker)** — IPC publish totals, per-topic breakdown, reconnections
   4. **Ingress (Broker → HUD)** — subscriber totals, loss rate, missed messages, stale drops, per-topic
   5. **Latency Analysis** — p50/p95/p99/tail ratio per topic, with ✓/⚠/🚩
   6. **HUD Processing Pipeline** — producer tick timing (FPS accuracy, missed frame %), render smoothness (hitch rate, change→present latency), command latency per overlay
   7. **Broker Statistics** — overall traffic, per-topic packets/bytes, subscription events
   8. **Garbage Collection** — per subsystem: gen0/gen1/gen2 count, avg and max pause, slow collections, tracked objects
   9. **System Health Summary** — table of all major metrics with status indicators
   10. **Observations & Recommendations** — what's healthy, what needs watching

Output the report directly to the terminal in markdown. Do not write it to a file unless the user asks.

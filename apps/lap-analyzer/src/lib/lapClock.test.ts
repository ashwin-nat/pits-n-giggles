// The first five tests, and clockAt() and remoteClock(), are the lap clock tests of linuz90's f1-telemetry-viewer at
// commit 491eba4 (MIT, see lapClock.ts), checking the rebuilt clock where the originals checked the viewer's analysis
// of it: https://github.com/linuz90/f1-telemetry-viewer/blob/491eba4d98f28cb07f965cbcc7d3ab06dd528e3a/tests/lap-telemetry.test.ts#L287-L458

import { test } from "node:test";
import assert from "node:assert/strict";
import { CLOCK_DRIFT_LIMIT_S, prepareLapClock, rebuildLapTime, valueAt, type LapContext } from "./lapClock";
import { syntheticLap, type SyntheticChannels, type SyntheticLapOptions } from "./syntheticLap";
import type { TelemetryPoint } from "../types/api";

const TRACK_LENGTH = 4000;
const CORNERS = [
  { apex: 1000, minKmh: 120 },
  { apex: 2500, minKmh: 160 },
];
const SECTOR_STARTS: [number, number] = [1800, 3000];

function lap(
  options: Partial<SyntheticLapOptions> = {},
  context: Partial<LapContext> = {},
  tweak?: (channels: SyntheticChannels) => void
) {
  const { channels, lapTimeMs } = syntheticLap({ trackLengthM: TRACK_LENGTH, corners: CORNERS, ...options });
  tweak?.(channels);
  const trace = Object.fromEntries(Object.entries(channels).map(([name, values]) => [name, Float32Array.from(values)]));
  return prepareLapClock(
    { lap_distance: trace.lap_distance, lap_time_ms: trace.lap_time_ms, speed: trace.speed },
    { sessionType: "Short Qualifying", lapNumber: 1, lapTimeMs, ...context },
    TRACK_LENGTH,
    SECTOR_STARTS
  );
}

/** Elapsed seconds at `x` metres on a clean recorded clock. */
function clockAt(channels: SyntheticChannels, x: number): number {
  const d = channels.lap_distance;
  const t = channels.lap_time_ms;
  const j = d.findIndex((value) => value >= x);
  return (t[j - 1] + ((t[j] - t[j - 1]) * (x - d[j - 1])) / (d[j] - d[j - 1])) / 1000;
}

/** The largest difference between two rebuilt clocks, every 10 m. */
function maxError(a: { d: Float64Array; t: Float64Array }, b: { d: Float64Array; t: Float64Array }): number {
  let max = 0;
  for (let x = 0; x <= TRACK_LENGTH; x += 10) {
    max = Math.max(max, Math.abs(valueAt(a.d, a.t, x) - valueAt(b.d, b.t, x)));
  }
  return max;
}

function officialSplits(): { splits: number[]; sectorEndsMs: [number, number] } {
  const { channels } = syntheticLap({ trackLengthM: TRACK_LENGTH, corners: CORNERS });
  const splits = SECTOR_STARTS.map((x) => clockAt(channels, x));
  return { splits, sectorEndsMs: splits.map((s) => Math.round(s * 1000)) as [number, number] };
}

/**
 * The clock the game keeps for another car online: it resets `resetLagS`
 * late, the previous lap's time still running until then, and jumps to the
 * official split `syncLagS` after each sector line.
 */
function remoteClock(resetLagS: number, syncLagS: number) {
  return (channels: SyntheticChannels) => {
    const splits = SECTOR_STARTS.map((x) => clockAt(channels, x));
    channels.lap_time_ms = channels.lap_time_ms.map((ms, i) => {
      const t = ms / 1000;
      if (channels.lap_distance[i] <= 0 || t < resetLagS) return 91_000 + ms;
      let clock = t - resetLagS;
      for (const split of splits) {
        if (t >= split + syncLagS) clock = t - syncLagS;
      }
      return clock * 1000;
    });
  };
}

test("another car's late-reset, line-synced clock is rebuilt to the official splits", () => {
  const { splits, sectorEndsMs } = officialSplits();
  const truth = lap();
  for (const [resetLagS, syncLagS] of [
    [0.3, 0.1],
    [0.1, 0.09],
    [0.7, 0.3],
  ]) {
    const remote = (context: Partial<LapContext>) => lap({}, context, remoteClock(resetLagS, syncLagS));
    for (const [prepared, tolerance] of [
      [remote({}), 0.02],
      [remote({ sectorEndsMs }), 0.005],
    ] as const) {
      SECTOR_STARTS.forEach((x, k) => {
        const error = valueAt(prepared.d, prepared.t, x) - splits[k];
        assert.ok(Math.abs(error) < tolerance, `lag ${resetLagS}/${syncLagS}: ${error.toFixed(3)} s at ${x} m`);
      });
      // No jump just after the line.
      assert.ok(Math.abs(valueAt(prepared.d, prepared.t, 40) - valueAt(truth.d, truth.t, 40)) < tolerance);
      assert.ok(Math.abs(prepared.clockDriftS ?? 1) < 0.02);
    }
  }
});

test("a lap whose clock misses its lap time is flagged as unreliable", (t) => {
  const slow = (channels: SyntheticChannels) => {
    channels.lap_time_ms = channels.lap_time_ms.map((ms) => ms * 1.03);
  };
  assert.ok((lap({}, {}, slow).clockDriftS ?? 0) > 1);

  const warn = t.mock.method(console, "warn", () => {});
  const { channels, lapTimeMs } = syntheticLap({ trackLengthM: TRACK_LENGTH, corners: CORNERS });
  slow(channels);
  rebuildLapTime(points(channels), { sessionType: "Race", lapNumber: 3, lapTimeMs }, TRACK_LENGTH, SECTOR_STARTS, "lap 3");
  assert.equal(warn.mock.callCount(), 1);
  assert.match(String(warn.mock.calls[0].arguments[0]), /^lap 3: .* by \d+\.\d{3} s$/);
});

test("a stale clock on alternate samples does not change the clock", () => {
  const brakeLate = { corners: [{ apex: 1000, minKmh: 120, brakeFor: 175 }, CORNERS[1]] };
  assert.ok(maxError(lap({ ...brakeLate, staleClock: true }), lap(brakeLate)) < 0.01);
  // Through a hairpin, where one stale sample is worth 0.2 s.
  const hairpin = { corners: [{ apex: 1000, minKmh: 40 }, CORNERS[1]] };
  assert.ok(maxError(lap({ ...hairpin, staleClock: true }), lap(hairpin)) < 0.01);
});

test("a race's first lap keeps the time from the grid to the line", () => {
  const { channels, lapTimeMs } = syntheticLap({ trackLengthM: TRACK_LENGTH, corners: CORNERS });
  const gridS = 6.75;
  // Another car's clock can also still hold a stale value for the first
  // metres past the line.
  for (const staleUntilM of [0, 20]) {
    const prepared = lap({}, { sessionType: "Race", lapNumber: 1, lapTimeMs: lapTimeMs + gridS * 1000 }, (c) => {
      c.lap_time_ms = c.lap_time_ms.map((ms, i) =>
        c.lap_distance[i] > 0 && c.lap_distance[i] < staleUntilM ? 20_012 + ms : ms + gridS * 1000
      );
    });
    const error = valueAt(prepared.d, prepared.t, 500) - clockAt(channels, 500);
    assert.ok(Math.abs(error - gridS) < 0.02, `${error.toFixed(3)} s`);
    assert.ok(Math.abs(prepared.clockDriftS ?? 1) < 0.02);
  }
});

test("a lap without a usable clock takes its time from speed, anchored to the splits", () => {
  const { splits, sectorEndsMs } = officialSplits();
  // Speed reads 5% low in sector 1, so integrating it alone runs slow there.
  const slowSpeed = (c: SyntheticChannels) => {
    c.speed = c.speed.map((v, i) => (c.lap_distance[i] < SECTOR_STARTS[0] ? v * 0.95 : v));
  };
  for (const clock of [
    (c: SyntheticChannels) => delete c.lap_time_ms,
    (c: SyntheticChannels) => (c.lap_time_ms = c.lap_time_ms.map(() => 0)),
  ]) {
    const prepared = lap({}, { sectorEndsMs }, (c) => {
      slowSpeed(c);
      clock(c);
    });
    assert.ok(prepared.t.every(Number.isFinite));
    assert.equal(prepared.clockDriftS, undefined);
    SECTOR_STARTS.forEach((x, k) => {
      assert.ok(Math.abs(valueAt(prepared.d, prepared.t, x) - splits[k]) < 0.005);
    });
  }
});

// ------------------------- Pits n' Giggles -------------------------------------------------------------------------

/** The lap as the providers hand it over: one point per sample. */
function points(channels: SyntheticChannels, keys: string[] = ["lap_time_ms", "speed"]): TelemetryPoint[] {
  return channels.lap_distance.map((lapDistance, i) => {
    const point: TelemetryPoint = { lapDistance };
    for (const key of keys) {
      if (channels[key] !== undefined) point[key] = channels[key][i];
    }
    return point;
  });
}

/** The lap's timer set back by `stepS` from `atM` on, as the game does online after a late sector change. */
function setBack(atM: number, stepS: number) {
  return (c: SyntheticChannels) => {
    c.lap_time_ms = c.lap_time_ms.map((ms, i) => (c.lap_distance[i] >= atM ? ms - stepS * 1000 : ms));
  };
}

test("a timer set back after a sector line is rebuilt to the official times, for any size of step", () => {
  const { sectorEndsMs } = officialSplits();
  const truth = lap();
  for (const stepS of [0.007, 0.6, 7]) {
    const prepared = lap({}, { sectorEndsMs }, setBack(SECTOR_STARTS[1] + 50, stepS));
    assert.ok(maxError(prepared, truth) < 0.01, `set back ${stepS} s: ${maxError(prepared, truth).toFixed(3)} s off`);
  }
});

test("a race's first lap whose timer ran during the start lights takes the official sector times", () => {
  const { sectorEndsMs } = officialSplits();
  const { lapTimeMs } = syntheticLap({ trackLengthM: TRACK_LENGTH, corners: CORNERS });
  const lightsS = 5.67;
  // As in f1_26_mp_austria_race: ahead by the start lights' time until the end of sector 1, then set back.
  const prepared = lap({}, { sessionType: "Race", lapNumber: 1, lapTimeMs, sectorEndsMs }, (c) => {
    c.lap_time_ms = c.lap_time_ms.map((ms, i) => (c.lap_distance[i] < SECTOR_STARTS[0] + 30 ? ms + lightsS * 1000 : ms));
  });
  // Inside sector 1 the lights' time is spread out, as in the save viewer: it reads the clock at the line as time
  // from the grid, so it starts 4.6 s ahead here and is right by the sector line.
  SECTOR_STARTS.forEach((x, k) => {
    assert.ok(Math.abs(valueAt(prepared.d, prepared.t, x) * 1000 - sectorEndsMs[k]) < 5);
  });
  assert.equal(prepared.t[prepared.t.length - 1], lapTimeMs / 1000);
  // No step back anywhere.
  for (let i = 1; i < prepared.t.length; i += 1) assert.ok(prepared.t[i] >= prepared.t[i - 1]);
});

test("a clean lap keeps its recorded lap time", () => {
  const { channels, lapTimeMs } = syntheticLap({ trackLengthM: TRACK_LENGTH, corners: CORNERS });
  const before = points(channels);
  const after = rebuildLapTime(before, { sessionType: "Race", lapNumber: 3, lapTimeMs }, TRACK_LENGTH, SECTOR_STARTS, "lap");
  after.forEach((point, i) => {
    if (point.lapDistance > 0) {
      assert.ok(Math.abs(point.lap_time_ms - before[i].lap_time_ms) < 5, `${point.lapDistance} m`);
    }
  });
  // Before the line the clock reads 0, and the other sensors are untouched.
  assert.equal(after[0].lap_time_ms, 0);
  assert.deepEqual(after.map((p) => p.speed), before.map((p) => p.speed));
});

test("rebuildLapTime replaces the timer, and leaves a lap it can't rebuild as it is", () => {
  const { channels, lapTimeMs } = syntheticLap({ trackLengthM: TRACK_LENGTH, corners: CORNERS });
  setBack(SECTOR_STARTS[1] + 50, 7)(channels);
  const context: LapContext = { sessionType: "Race", lapNumber: 3, lapTimeMs };
  const rebuilt = rebuildLapTime(points(channels), context, TRACK_LENGTH, null, "lap");
  for (let i = 1; i < rebuilt.length; i += 1) assert.ok(rebuilt[i].lap_time_ms >= rebuilt[i - 1].lap_time_ms);

  const unchanged = (pts: TelemetryPoint[], trackLengthM: number | undefined) =>
    assert.equal(rebuildLapTime(pts, context, trackLengthM, null, "lap"), pts);
  unchanged(points(channels, ["lap_time_ms"]), TRACK_LENGTH); // no speed
  unchanged(points(channels, ["speed"]), TRACK_LENGTH); // no timer
  unchanged(points(channels), 0); // track length unknown
  unchanged(points(channels), undefined);
  unchanged(points(channels).slice(0, 3), TRACK_LENGTH); // one sample past the line
});

test("a lap without an official time keeps its rebuilt clock unpinned", () => {
  const { channels, lapTimeMs } = syntheticLap({ trackLengthM: TRACK_LENGTH, corners: CORNERS });
  const cut = points(channels).filter((p) => p.lapDistance < 2000);
  const lastMs = cut[cut.length - 1].lap_time_ms;
  const rebuilt = rebuildLapTime(
    cut,
    { sessionType: "Race", lapNumber: 3, lapTimeMs: lastMs, untimed: true },
    TRACK_LENGTH,
    SECTOR_STARTS,
    "lap"
  );
  assert.ok(Math.abs(rebuilt[rebuilt.length - 1].lap_time_ms - lastMs) < 5);
  assert.ok(lapTimeMs > lastMs);
});

test("the drift limit is the save viewer's", () => {
  assert.equal(CLOCK_DRIFT_LIMIT_S, 0.3);
});

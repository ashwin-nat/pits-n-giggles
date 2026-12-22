// The lap clock rebuild from linuz90's f1-telemetry-viewer (the save viewer submodule, apps/external/f1-save-viewer),
// at commit 491eba4. Copied, not synced: lapClock() isn't exported. Down to the end of lapClock(), as it is there:
// - LapContext, only the fields lapClock() reads: https://github.com/linuz90/f1-telemetry-viewer/blob/491eba4d98f28cb07f965cbcc7d3ab06dd528e3a/src/analysis/lapTelemetryAnalysis.ts#L286-L311
// - isRaceSessionType(): https://github.com/linuz90/f1-telemetry-viewer/blob/491eba4d98f28cb07f965cbcc7d3ab06dd528e3a/src/utils/sessionTypes.ts#L70-L72
// - isStandingStart(): https://github.com/linuz90/f1-telemetry-viewer/blob/491eba4d98f28cb07f965cbcc7d3ab06dd528e3a/src/utils/lapRecording/reader.ts#L308-L316
// - the clock constants: https://github.com/linuz90/f1-telemetry-viewer/blob/491eba4d98f28cb07f965cbcc7d3ab06dd528e3a/src/analysis/lapTelemetryAnalysis.ts#L89-L124
// - lowerBound(), valueAt(), fillGaps() and lapClock(): https://github.com/linuz90/f1-telemetry-viewer/blob/491eba4d98f28cb07f965cbcc7d3ab06dd528e3a/src/analysis/lapTelemetryAnalysis.ts#L360-L554
// prepareLapClock() is the start of prepareLap(), without the channels the clock doesn't use:
// https://github.com/linuz90/f1-telemetry-viewer/blob/491eba4d98f28cb07f965cbcc7d3ab06dd528e3a/src/analysis/lapTelemetryAnalysis.ts#L585-L639
// rebuildLapTime() is ours.
//
// MIT License
//
// Copyright (c) 2025 linuz90
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in all
// copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
// SOFTWARE.

import type { TelemetryPoint } from "../types/api";

export interface LapContext {
  sessionType: string;
  lapNumber: number;
  /** Started on the grid, as recorded; a race's lap 1 counts either way. */
  standingStart?: boolean | null;
  lapTimeMs: number;
  /**
   * No official lap time: a crash or the save's end cut the lap short. Its
   * rebuilt clock is kept as recorded rather than stretched onto
   * `lapTimeMs`, which then only bounds the standing-start clock.
   */
  untimed?: boolean;
  /** Official elapsed time at the ends of sectors 1 and 2, from the paired session JSON. */
  sectorEndsMs?: readonly [number, number] | null;
}

export function isRaceSessionType(type: string | undefined): boolean {
  return type?.startsWith("Race") ?? false;
}

export function isStandingStart(
  lap: { lapNumber: number; standingStart?: boolean | null },
  sessionType: string,
): boolean {
  return (
    lap.standingStart === true ||
    (isRaceSessionType(sessionType) && lap.lapNumber === 1)
  );
}

// --- Clock -----------------------------------------------------------------
// Online, another car's lap clock is the game's local estimate, not the
// server's timing: it resets to 0 when the lap start arrives, 8–30 m past
// the line (up to 0.9 s late on a laggy connection), and one network update
// after each sector line it jumps to the official split. Between corrections
// it ticks at the right rate. The player's own clock and offline AI cars are
// exact. Measured on Bahrain, Oct 2026: 354 laps of 18 online rivals.

/**
 * Corrections land within this distance after the line or a sector start
 * (47 m the furthest seen), so only clock steps there are checked.
 */
const CLOCK_RESYNC_WINDOW_M = 80;
/**
 * Faster than any car (360 km/h): a lap recorded from mid-lap whose clock
 * says it got there sooner was reset on the way (one lap in 628 of two real
 * races), so it is timed from the line instead.
 */
const FASTEST_MPS = 100;
/**
 * A clock step that disagrees with distance over speed by more than this,
 * within the window, is a correction. Steady steps agree to a few ms;
 * corrections are 40–350 ms. Outside the window lap distance can run up to
 * 0.1 s per sample ahead of speed in hairpins (it follows the track's
 * reference line, not the car's), so steps there are trusted.
 */
const CLOCK_RESYNC_TOLERANCE_S = 0.04;
/** A longer step is the car standing in its pit box, which the clock times right. */
const CLOCK_RESYNC_MAX_S = 0.5;
/**
 * A lap whose rebuilt clock misses its official lap time by more than this
 * is flagged: its trace is not the lap that was timed, or the car warped.
 * Repaired laps land within 0.03 s; the PnG 5.0.0-beta.1 online qualifying
 * laps that ran 1–19 s long, and laps with a network warp, do not.
 */
export const CLOCK_DRIFT_LIMIT_S = 0.3;

/** First index whose value is at or above `target` in a sorted array. */
export function lowerBound(values: ArrayLike<number>, target: number): number {
  let lo = 0;
  let hi = values.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (values[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** Linear interpolation of `values` (sampled at `d`) at distance `x`. */
export function valueAt(
  d: ArrayLike<number>,
  values: ArrayLike<number>,
  x: number,
): number {
  const n = d.length;
  if (n === 0) return Number.NaN;
  if (x <= d[0]) return values[0];
  if (x >= d[n - 1]) return values[n - 1];
  const j = lowerBound(d, x);
  const d0 = d[j - 1];
  const d1 = d[j];
  const w = d1 === d0 ? 0 : (x - d0) / (d1 - d0);
  return values[j - 1] + (values[j] - values[j - 1]) * w;
}

/** Forward-fill NaNs; leading NaNs take the first finite value. */
export function fillGaps(values: Float64Array): void {
  let last = 0;
  for (const value of values) {
    if (Number.isFinite(value)) {
      last = value;
      break;
    }
  }
  for (let i = 0; i < values.length; i += 1) {
    if (Number.isFinite(values[i])) last = values[i];
    else values[i] = last;
  }
}

/**
 * Elapsed seconds at every sample of a prepared lap (`d` runs from 0 to the
 * track length; `clock` holds the recorded clock of samples 1 to n - 2),
 * pinned to 0 at the line and the official lap time at the end.
 *
 * The clock is rebuilt from its own steps, so another car's late reset and
 * line corrections (see Clock in Tuning) never become time: the first sample
 * is reached from the line at its own speed, and a step near a timing line
 * that disagrees with distance over speed is replaced by it. Without a clock,
 * time comes from speed. The official sector splits, when known, then anchor
 * either at the sector starts.
 */
function lapClock(
  d: Float64Array,
  speed: Float64Array,
  clock: readonly number[],
  context: LapContext,
  sectorStartsM: readonly [number, number] | undefined,
): { t: Float64Array; clockDriftS?: number } {
  const n = d.length;
  const trackLengthM = d[n - 1];
  const lapTimeS = context.lapTimeMs / 1000;
  const sectors =
    sectorStartsM &&
    sectorStartsM[0] > 0 &&
    sectorStartsM[0] < sectorStartsM[1] &&
    sectorStartsM[1] < trackLengthM
      ? sectorStartsM
      : undefined;
  // The official times along the lap: the line, the sector starts when the
  // splits are known, and the lap time.
  const ends = context.sectorEndsMs;
  const lapAnchors: [number, number][] =
    sectors &&
    ends &&
    0 < ends[0] &&
    ends[0] < ends[1] &&
    ends[1] < context.lapTimeMs
      ? [
          [0, 0],
          [sectors[0], ends[0] / 1000],
          [sectors[1], ends[1] / 1000],
          [trackLengthM, lapTimeS],
        ]
      : [
          [0, 0],
          [trackLengthM, lapTimeS],
        ];
  // Seconds from the line to each sample at the speeds between: the time when
  // there is no clock, and the yardstick for clock steps when there is.
  const travel = new Float64Array(n);
  for (let i = 1; i < n; i += 1) {
    travel[i] =
      travel[i - 1] +
      (d[i] - d[i - 1]) / Math.max((speed[i] + speed[i - 1]) / 7.2, 1);
  }

  // The exporter repeats the previous clock value on alternate samples, so
  // only samples where it moved count; a clock frozen at one value is none.
  let moved = 0;
  for (let i = 1; i < clock.length; i += 1) {
    if (clock[i] > clock[i - 1]) moved += 1;
  }
  let t: Float64Array;
  let clockDriftS: number | undefined;
  // Where and when the recording began, for a lap recorded from mid-lap.
  let recordedFrom: [number, number] | undefined;
  if (moved < clock.length / 4) {
    t = Float64Array.from(travel);
  } else {
    const lines = [0, ...(sectors ?? [])];
    const nearLine = (x: number) =>
      x > trackLengthM - CLOCK_RESYNC_WINDOW_M ||
      lines.some((line) => x >= line && x <= line + CLOCK_RESYNC_WINDOW_M);
    t = new Float64Array(n).fill(Number.NaN);
    t[0] = 0;
    t[1] = travel[1];
    // A standing start begins on the grid, the clock running from lights
    // out, so past the line it already holds that time. Read it after the
    // last reset near the line: another car's clock can be stale at first.
    if (isStandingStart(context, context.sessionType)) {
      let start = 1;
      for (let i = 2; i < n - 1 && d[i] <= CLOCK_RESYNC_WINDOW_M; i += 1) {
        if (clock[i - 1] < clock[i - 2]) start = i;
      }
      const gridClock = clock[start - 1] - (travel[start] - travel[1]);
      if (gridClock >= 0 && gridClock < lapTimeS) t[1] = gridClock;
    }
    // A lap recorded from mid-lap (a save that began there) starts at its
    // own clock, not the time to drive there from the line, when that clock
    // fits: no faster than any car, and before the next official time.
    const nextOfficialS = lapAnchors.find(([x]) => x > d[1])?.[1] ?? lapTimeS;
    if (
      d[1] > CLOCK_RESYNC_WINDOW_M &&
      clock[0] >= d[1] / FASTEST_MPS &&
      clock[0] < nextOfficialS
    ) {
      t[1] = clock[0];
      recordedFrom = [d[1], clock[0]];
    }
    let last = 1;
    for (let i = 2; i < n - 1; i += 1) {
      // A repeated or missing value is filled in by distance below.
      if (!Number.isFinite(clock[i - 1]) || clock[i - 1] === clock[last - 1])
        continue;
      // Negative for a reset, a flashback, or the previous lap's clock still
      // running past the line.
      const step = clock[i - 1] - clock[last - 1];
      const expected = travel[i] - travel[last];
      const correction =
        nearLine(d[i]) &&
        Math.abs(step - expected) > CLOCK_RESYNC_TOLERANCE_S &&
        step < CLOCK_RESYNC_MAX_S;
      t[i] = t[last] + (step >= 0 && !correction ? step : expected);
      last = i;
    }
    t[n - 1] = t[last] + travel[n - 1] - travel[last];
    let previous = 0;
    for (let i = 1; i < n; i += 1) {
      if (Number.isNaN(t[i])) continue;
      for (let j = previous + 1; j < i; j += 1) {
        t[j] =
          t[previous] +
          ((t[i] - t[previous]) * (d[j] - d[previous])) / (d[i] - d[previous]);
      }
      previous = i;
    }
    clockDriftS = t[n - 1] - lapTimeS;
  }
  if (context.untimed) return { t };

  // Stretch each stretch between anchors onto the official time. A lap
  // recorded from mid-lap keeps its own start: the anchors behind it have
  // no samples to stretch.
  const start = recordedFrom;
  const anchors = start
    ? [start, ...lapAnchors.filter(([x]) => x > start[0])]
    : lapAnchors;
  const from = anchors.map(([x]) => valueAt(d, t, x));
  const rebuilt = Float64Array.from(t);
  let k = 0;
  for (let i = 1; i < n; i += 1) {
    while (k < anchors.length - 2 && d[i] > anchors[k + 1][0]) k += 1;
    const [, to0] = anchors[k];
    const [, to1] = anchors[k + 1];
    t[i] =
      to0 + ((rebuilt[i] - from[k]) * (to1 - to0)) / (from[k + 1] - from[k]);
  }
  t[n - 1] = lapTimeS;
  return { t, clockDriftS };
}

// --- Pits n' Giggles ---------------------------------------------------------

/** A lap's recorded arrays, as the clock needs them. */
export interface LapClockTrace {
  lap_distance: ArrayLike<number>;
  lap_time_ms?: ArrayLike<number>;
  speed?: ArrayLike<number>;
}

/**
 * The lap's distance from the line (`d`, 0 to the track length) and seconds since the line at each of them (`t`).
 * The start of the viewer's prepareLap(). Throws when fewer than two samples lie between the lines.
 */
export function prepareLapClock(
  trace: LapClockTrace,
  context: LapContext,
  trackLengthM: number,
  sectorStartsM?: readonly [number, number] | null,
): { d: Float64Array; t: Float64Array; clockDriftS?: number } {
  const rawDistance = trace.lap_distance;
  const keep: number[] = [];
  let lastDistance = 0;
  for (let i = 0; i < rawDistance.length; i += 1) {
    const value = rawDistance[i];
    // Before the line distance is negative; repeated or backward samples and
    // anything at or past the line would break distance alignment.
    if (!(value > lastDistance) || value >= trackLengthM) continue;
    keep.push(i);
    lastDistance = value;
  }
  if (keep.length < 2) throw new Error("Lap trace has too few samples");

  // Index 0 is the line (d = 0) and n - 1 the next line (d = track length).
  const n = keep.length + 2;
  const d = new Float64Array(n);
  d[n - 1] = trackLengthM;
  keep.forEach((sourceIndex, i) => {
    d[i + 1] = rawDistance[sourceIndex];
  });

  const speed = new Float64Array(n).fill(Number.NaN);
  if (trace.speed) {
    const source = trace.speed;
    keep.forEach((sourceIndex, i) => {
      speed[i + 1] = source[sourceIndex];
    });
  }
  fillGaps(speed);
  speed[0] = speed[1];
  speed[n - 1] = speed[n - 2];

  const clock = trace.lap_time_ms;
  const { t, clockDriftS } = lapClock(
    d,
    speed,
    keep.map((sourceIndex) => (clock?.[sourceIndex] ?? NaN) / 1000),
    context,
    sectorStartsM ?? undefined,
  );
  return { d, t, clockDriftS };
}

/**
 * The points with `lap_time_ms` replaced by the rebuilt clock, so the game's timer corrections never become time.
 * Points before the line read 0, points past the end the lap time. Returned as they are when the lap has no timer or
 * no speed, the track length is unknown, or too few samples lie between the lines. `label` names the lap in the
 * warning for a clock that misses the official lap time.
 */
export function rebuildLapTime(
  points: TelemetryPoint[],
  context: LapContext,
  trackLengthM: number | null | undefined,
  sectorStartsM: readonly [number, number] | null | undefined,
  label: string,
): TelemetryPoint[] {
  if (!(trackLengthM && trackLengthM > 0) || !points.some((p) => p.lap_time_ms !== undefined && p.speed !== undefined)) {
    return points;
  }
  const trace: LapClockTrace = {
    lap_distance: points.map((p) => p.lapDistance),
    lap_time_ms: points.map((p) => p.lap_time_ms ?? NaN),
    speed: points.map((p) => p.speed ?? NaN),
  };
  let clock: ReturnType<typeof prepareLapClock>;
  try {
    clock = prepareLapClock(trace, context, trackLengthM, sectorStartsM);
  } catch {
    return points;
  }
  if (clock.clockDriftS !== undefined && Math.abs(clock.clockDriftS) > CLOCK_DRIFT_LIMIT_S) {
    console.warn(`${label}: rebuilt lap clock misses the official lap time by ${clock.clockDriftS.toFixed(3)} s`);
  }
  return points.map((p) => ({ ...p, lap_time_ms: valueAt(clock.d, clock.t, p.lapDistance) * 1000 }));
}

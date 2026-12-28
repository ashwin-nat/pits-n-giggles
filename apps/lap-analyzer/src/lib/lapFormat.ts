// Lap time and gap formatting for the lap chips and the Choose lap modal.

export function formatLapTime(ms: number | null): string {
  if (ms === null) {
    return "–:––.–––";
  }
  const minutes = Math.floor(ms / 60000);
  const rest = ms % 60000;
  const seconds = Math.floor(rest / 1000);
  const millis = Math.round(rest % 1000);
  return `${minutes}:${String(seconds).padStart(2, "0")}.${String(millis).padStart(3, "0")}`;
}

// Signed seconds, e.g. "+0.412" or "-0.100".
export function formatGap(ms: number): string {
  const seconds = ms / 1000;
  return `${seconds > 0 ? "+" : ""}${seconds.toFixed(3)}`;
}

// Not captured in full (the recording or the lap stopped mid-way). Still pickable; the picker warns.
// "no lap time" is judge_lap_coverage()'s reason for a fully recorded, untimed lap.
export function isPartialLap(lap: { complete?: boolean; incompleteReason?: string | null }): boolean {
  return lap.complete === false && lap.incompleteReason !== "no lap time";
}

// Fastest valid timed lap, the driver's personal best; null when there is none.
export function bestValidLapMs(laps: readonly { lapTime: number | null; valid: boolean }[]): number | null {
  const times = laps.filter((l) => l.valid && l.lapTime !== null).map((l) => l.lapTime as number);
  return times.length > 0 ? Math.min(...times) : null;
}

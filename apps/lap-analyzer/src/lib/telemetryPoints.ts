import type { TelemetryPoint } from "../types/api";
import { MalformedSessionError } from "./pngtErrors";

// One lap's arrays by key -> TelemetryPoint[]. lap_distance and lap_time_ms are mandatory pngt
// arrays, so they are always included (the chart derives the delta trace from
// lap_time_ms); a requested sensor missing from the lap is omitted from every point.
// NaN, the format's missing-sample marker, is kept as-is.
// A car standing still or going backwards adds no points until it passes its furthest distance
// again: the charts, the map and the section table need distance to increase through the lap.
export function arraysToTelemetryPoints(
  arrays: Record<string, ArrayLike<number>>,
  sensors: string[],
  label: string
): TelemetryPoint[] {
  const lapDistance = arrays["lap_distance"];
  if (lapDistance === undefined) {
    throw new MalformedSessionError(label, "lap is missing the required 'lap_distance' array");
  }
  const lapTimeMs = arrays["lap_time_ms"];

  const points: TelemetryPoint[] = [];
  let furthest = -Infinity;
  for (let i = 0; i < lapDistance.length; i++) {
    if (lapDistance[i] <= furthest) continue;
    furthest = lapDistance[i];
    const point: TelemetryPoint = { lapDistance: lapDistance[i] };
    if (lapTimeMs !== undefined) {
      point["lap_time_ms"] = lapTimeMs[i];
    }
    for (const sensor of sensors) {
      const array = arrays[sensor];
      if (array !== undefined) {
        point[sensor] = array[i];
      }
    }
    points.push(point);
  }
  return points;
}

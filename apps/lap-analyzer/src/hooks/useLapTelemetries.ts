import { useMemo, useRef } from "react";
import { useQueries, useQueryClient } from "@tanstack/react-query";
import { useLapAnalyzerProvider } from "../providers/ProviderContext";
import { isCompleteLap, type LapSelection } from "../types/store";
import type { TelemetryPoint } from "../types/api";
import { useSessions } from "./useSessions";
import type { LoadedLap } from "../lib/lapSeries";
import { POSITION_KEYS } from "../lib/mapGeometry";
import { rebuildLapTime } from "../lib/lapClock";

// One telemetry query per lap slot, keyed by lap alone and carrying every
// sensor its session recorded. The charts, the section table and the map all
// read the same query, so each lap is downloaded once and toggling a sensor
// does not refetch. `laps[i]` is slot i; `undefined` while that slot is
// incomplete or still loading.
export function useLapTelemetries(laps: readonly LapSelection[]) {
  const active = useLapAnalyzerProvider();
  const { data: sessions } = useSessions();
  const queryClient = useQueryClient();
  // Last loaded points per slot. keepPreviousData can't do this here: useQueries gives a new lap key a
  // new observer, which has no previous data.
  const lastData = useRef<(TelemetryPoint[] | undefined)[]>([]);

  const queries = useQueries({
    queries: laps.map((lap, slot) => {
      const session = sessions?.find((s) => s.id === lap.sessionId);
      const manifest = session?.sensorManifest;
      return {
        queryKey: ["telemetry", active?.id ?? null, lap.sessionId, lap.driverIndex, lap.lapNumber],
        queryFn: async (): Promise<TelemetryPoint[]> => {
          if (active === null || !isCompleteLap(lap) || session === undefined || manifest === undefined) {
            throw new Error("useLapTelemetries queried an incomplete lap");
          }
          const { provider } = active;
          const [points, laps] = await Promise.all([
            provider.getTelemetry(
              lap.sessionId,
              lap.driverIndex,
              lap.lapNumber,
              // Not in the manifest (should_display=False), but the track map needs them.
              [...manifest.map((s) => s.key), ...POSITION_KEYS]
            ),
            // The pickers' lap list, from the cache when they have loaded it
            queryClient.ensureQueryData({
              queryKey: ["laps", active.id, lap.sessionId, lap.driverIndex],
              queryFn: () => provider.getLaps(lap.sessionId, lap.driverIndex),
            }),
          ]);
          const row = laps.find((l) => l.lapNumber === lap.lapNumber);
          if (row === undefined) {
            return points;
          }
          // Online the game sets other cars' lap timers back: rebuilt from distance, speed and the official times
          return rebuildLapTime(
            points,
            {
              sessionType: session.type,
              lapNumber: row.lapNumber,
              standingStart: row.standingStart,
              lapTimeMs: row.lapTime ?? Math.max(0, ...points.map((p) => p.lap_time_ms ?? 0)),
              untimed: row.lapTime === null,
              sectorEndsMs: row.sectorEndsMs,
            },
            session.trackLengthM,
            session.sectorStartsM,
            `${session.name}, driver ${lap.driverIndex}, lap ${lap.lapNumber}`
          );
        },
        enabled: active !== null && manifest !== undefined && isCompleteLap(lap),
        // A recorded lap never changes.
        staleTime: Infinity,
        // Keep the slot's previous lap on screen while a change loads; a cleared slot shows nothing.
        placeholderData: isCompleteLap(lap) ? () => lastData.current[slot] : undefined,
      };
    }),
  });
  queries.forEach((q, slot) => {
    if (q.data !== undefined && !q.isPlaceholderData) {
      lastData.current[slot] = q.data;
    }
  });

  const data = queries.map((q) => q.data);
  // One dependency that changes whenever any slot's data does; a spread of the
  // data would change the deps array's length with the lap count.
  const dataKey = queries.map((q) => `${q.dataUpdatedAt}:${q.data === undefined ? 0 : 1}`).join(",");
  const loaded = useMemo<(LoadedLap | undefined)[]>(
    () =>
      data.map((points, slot) => {
        const manifest = sessions?.find((s) => s.id === laps[slot]?.sessionId)?.sensorManifest;
        return points === undefined || manifest === undefined ? undefined : { points, manifest };
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [dataKey, sessions, laps]
  );

  return {
    laps: loaded,
    isFetching: queries.some((q) => q.isFetching),
    // Per slot, so one failed comparison lap does not take the others down.
    errors: queries.map((q) => (q.error instanceof Error ? q.error : q.error ? new Error(String(q.error)) : null)),
    // Refetches only the slots that failed.
    retry: () => queries.forEach((q) => q.error && void q.refetch()),
  };
}

import type { Session, Driver, Lap, TelemetryPoint } from "../types/api";
import type { LapAnalyzerProvider, ProviderCapabilities } from "./types";
import { arraysToTelemetryPoints } from "../lib/telemetryPoints";

const API_ROOT = "/lap-analyzer/api/v1";

interface ApiErrorEnvelope {
  error?: { code?: string; message?: string };
}

// Thrown for both a non-2xx response (code/message read from the API's own
// {error: {code, message}} envelope, per the API spec) and a malformed one
// (fetch/JSON failure) -- callers (see selectorStates.tsx's ErrorMessage) only
// ever read `.message`, so both cases collapse to the same shape.
export class ApiError extends Error {
  constructor(readonly code: string, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

async function fetchOk(path: string): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path);
  } catch (cause) {
    throw new ApiError("NETWORK_ERROR", `Request to ${path} failed: ${String(cause)}`);
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => undefined)) as ApiErrorEnvelope | undefined;
    const code = body?.error?.code ?? "UNKNOWN_ERROR";
    const message = body?.error?.message ?? `Request to ${path} failed with status ${response.status}`;
    throw new ApiError(code, message);
  }
  return response;
}

async function getJson<T>(path: string): Promise<T> {
  return (await (await fetchOk(path)).json()) as T;
}

// Implements LapAnalyzerProvider against the Phase 6 backend
// (/lap-analyzer/api/v1/*) instead of a locally-parsed .pngt file. Every
// response field is already the API's camelCase shape (see the backend's
// lap_analyzer_api.py), so unlike LocalFileProvider there is no field mapping
// here -- just the fetch and the error envelope translation above.
export class RemoteApiProvider implements LapAnalyzerProvider {
  readonly capabilities: ProviderCapabilities = {
    mutations: false,
    incidents: false,
  };

  async getSessions(): Promise<Session[]> {
    return getJson<Session[]>(`${API_ROOT}/sessions`);
  }

  async getDrivers(sessionId: string): Promise<Driver[]> {
    return getJson<Driver[]>(`${API_ROOT}/sessions/${encodeURIComponent(sessionId)}/drivers`);
  }

  async getLaps(sessionId: string, driverIndex: number): Promise<Lap[]> {
    return getJson<Lap[]>(
      `${API_ROOT}/sessions/${encodeURIComponent(sessionId)}/drivers/${driverIndex}/laps`
    );
  }

  async getTelemetry(
    sessionId: string,
    driverIndex: number,
    lapNumber: number,
    sensors: string[]
  ): Promise<TelemetryPoint[]> {
    const path = `${API_ROOT}/telemetry/${encodeURIComponent(sessionId)}/${driverIndex}/${lapNumber}`;
    const lap = await getJson<Record<string, (number | null)[]>>(path);
    // The values are float32's shortest text, so Float32Array gives back exactly what getSensor() decodes.
    const arrays: Record<string, Float32Array> = {};
    for (const key of new Set(["lap_distance", "lap_time_ms", ...sensors])) {
      if (lap[key] !== undefined) {
        arrays[key] = Float32Array.from(lap[key], (v) => v ?? NaN);
      }
    }
    return arraysToTelemetryPoints(arrays, sensors, path);
  }
}

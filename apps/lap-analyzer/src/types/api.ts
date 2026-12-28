// Shared data model types, mirrored field-for-field from the telemetry API spec's
// JSON models. Every provider implementation (LocalFileProvider, RemoteApiProvider)
// returns these shapes; every UI component consumes them. This is the one contract
// that must not drift between providers.

export interface SensorDefinition {
  key: string; // dotted-path, e.g. "tyre_temp.fl.inner"
  label: string;
  unit: string;
  type: "continuous" | "discrete";
  // Known-fixed (min, max), e.g. throttle/brake are 0-100. When present, the
  // chart's y-axis is clamped to exactly this range instead of deriving one
  // from the recorded data -- see ChartLane's yAxisRange.
  range?: [number, number];
}

export interface SessionBest {
  driverIndex: number;
  lapNumber: number;
  lapTimeMs: number;
}

export interface Session {
  id: string; // opaque string; derivation differs per provider, see LocalFileProvider
  name: string;
  trackId: number;
  trackName: string;
  date: string; // ISO 8601
  type: string; // e.g. "Race", "Qualifying", "Practice" -- open set, sim has ~18 session types
  appVersion: string;
  gameYear: number;
  formula: string;
  gameVersion: string;
  sessionBest: SessionBest | null;
  // The save-viewer session in the same container; absent for local files and older saves.
  sessionSlug?: string | null;
  // Driver index of the recording player's car; absent/null for older recordings.
  playerIndex?: number | null;
  // Metres; 0 or absent when unknown.
  trackLengthM?: number;
  // [sector 2 start, sector 3 start], metres; null or absent when unknown.
  sectorStartsM?: [number, number] | null;
  sensorManifest: SensorDefinition[];
}

export interface Driver {
  index: number;
  name: string;
  team: string;
  carNumber: number;
  nationality: string | null;
  platform: string | null;
  telemetrySettings: "Public" | "Restricted";
  // Classified position; null when the file has no session data.
  position: number | null;
}

export interface Lap {
  lapNumber: number;
  lapTime: number | null; // ms; null if not completed
  valid: boolean;
  tyreCompound: string;
  tyreLaps: number;
  pitInLap: boolean | null; // null in version 1 files, which don't record pit laps
  pitOutLap: boolean | null;
  ersHarvestLimitJ: number | null; // null in recordings made before this field existed
  isGood: boolean;
  // Started from rest on the grid; null or absent in files written before it existed.
  standingStart?: boolean | null;
  // Had overtake mode (2026 regulations); null or absent when unknown.
  overtakeActive?: boolean | null;
  // Official elapsed time at the ends of sectors 1 and 2, ms; null or absent when unknown.
  sectorEndsMs?: [number, number] | null;
  // Whether the recording covers the lap start to finish; absent for local files.
  complete?: boolean;
  incompleteReason?: string | null;
}

export interface TelemetryPoint {
  lapDistance: number;
  [sensorKey: string]: number;
}

export interface TrackSection {
  label: string;
  distanceStart: number;
  distanceEnd: number;
  type: "straight" | "corner" | "complex_corner";
  cornerNumbers: number[]; // empty for straights
}

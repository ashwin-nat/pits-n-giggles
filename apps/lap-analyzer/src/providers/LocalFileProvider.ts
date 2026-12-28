import { open, type PngtFile } from "pngt";
import type { Session, Driver, Lap, TelemetryPoint, SensorDefinition } from "../types/api";
import type { LapAnalyzerProvider, ProviderCapabilities } from "./types";
import { arraysToTelemetryPoints } from "../lib/telemetryPoints";
import { NoLapRecordingError } from "../lib/pngtErrors";

interface ParsedArchive {
  file: PngtFile;
  session: Session;
  drivers: Driver[];
}

// session_type is documented in the pngt format spec as an intentionally open
// string (new sim session types must not require a format change) -- this
// only capitalizes the raw value, it does not validate it against a fixed set.
function titleCaseSessionType(raw: string): Session["type"] {
  const words = raw.split(/[_\s]+/).filter(Boolean);
  return words.map((w) => w.charAt(0).toUpperCase() + w.slice(1)).join(" ");
}

interface ClassificationEntry {
  index: number;
  "track-position": number;
  "final-classification"?: { position?: number } | null;
}

// Mirrors _classified_positions in apps/web/pngt_discovery.py.
function classifiedPositions(sessionData: Record<string, unknown> | null): Map<number, number> {
  const entries = (sessionData?.["classification-data"] ?? []) as ClassificationEntry[];
  return new Map(entries.map((e) => [e.index, e["final-classification"]?.position || e["track-position"]]));
}

export class LocalFileProvider implements LapAnalyzerProvider {
  readonly capabilities: ProviderCapabilities = {
    mutations: false,
    incidents: false,
  };

  private readonly file: File;
  private initPromise: Promise<ParsedArchive> | null = null;

  constructor(file: File) {
    this.file = file;
  }

  private async init(): Promise<ParsedArchive> {
    if (this.initPromise === null) {
      this.initPromise = this.parse();
    }
    return this.initPromise;
  }

  private async parse(): Promise<ParsedArchive> {
    const file = await open(this.file, { name: this.file.name || "<uploaded file>" });
    if (!file.contents.lap_telemetry) {
      throw new NoLapRecordingError(file.name);
    }

    const s = file.session;
    const sensorManifest: SensorDefinition[] = Object.values(file.sensors)
      .filter((sensor) => sensor.should_display)
      .map(({ key, label, unit, type, range }) => ({ key, label, unit, type, range: range ? [range[0], range[1]] : undefined }));

    const best = s.laps.session_best;
    const session: Session = {
      id: `${s.session_uid}-${s.track.id}-${s.timestamp}`,
      name: s.session_name,
      trackId: s.track.id,
      trackName: s.track.name,
      date: s.timestamp,
      type: titleCaseSessionType(s.session_type),
      appVersion: s.app_version,
      gameYear: s.game_year,
      formula: s.formula,
      gameVersion: s.game_version,
      sessionBest: best ? { driverIndex: best.driver_index, lapNumber: best.lap_number, lapTimeMs: best.lap_time_ms } : null,
      playerIndex: s.player_index,
      trackLengthM: s.track_length_m ?? 0,
      sectorStartsM: s.sector_starts_m ? [s.sector_starts_m[0], s.sector_starts_m[1]] : null,
      sensorManifest,
    };

    const positions = classifiedPositions(file.sessionData());
    const drivers: Driver[] = [...file.drivers].map((d) => ({
      index: d.driver_index,
      name: d.name,
      team: d.team,
      carNumber: d.car_number,
      nationality: d.nationality,
      platform: d.platform,
      telemetrySettings: d.is_telemetry_public ? "Public" : "Restricted",
      position: positions.get(d.driver_index) ?? null,
    }));

    return { file, session, drivers };
  }

  async getSessions(): Promise<Session[]> {
    const { session } = await this.init();
    return [session];
  }

  async getDrivers(_sessionId: string): Promise<Driver[]> {
    const { drivers } = await this.init();
    return drivers;
  }

  async getLaps(_sessionId: string, driverIndex: number): Promise<Lap[]> {
    const { file } = await this.init();
    return file.laps(driverIndex).map((l) => ({
      lapNumber: l.lap_number,
      lapTime: l.lap_time_ms,
      valid: l.valid,
      tyreCompound: l.tyre_compound,
      tyreLaps: l.tyre_laps,
      pitInLap: l.pit_in_lap,
      pitOutLap: l.pit_out_lap,
      ersHarvestLimitJ: l.ers_harvest_limit_j,
      isGood: l.is_good,
      standingStart: l.standing_start,
      overtakeActive: l.overtake_active,
      sectorEndsMs: l.sector_ends_ms ? [l.sector_ends_ms[0], l.sector_ends_ms[1]] : null,
    }));
  }

  async getTelemetry(
    _sessionId: string,
    driverIndex: number,
    lapNumber: number,
    sensors: string[]
  ): Promise<TelemetryPoint[]> {
    const { file } = await this.init();
    const lap = file.lap(driverIndex, lapNumber);
    const arrays: Record<string, Float32Array> = {};
    for (const key of ["lap_distance", "lap_time_ms", ...sensors]) {
      const values = lap.getSensor(key);
      if (values !== null) {
        arrays[key] = values;
      }
    }
    return arraysToTelemetryPoints(arrays, sensors, file.name);
  }
}

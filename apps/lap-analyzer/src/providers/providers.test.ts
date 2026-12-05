// Both providers over the shared .pngt sample data (tests/pngt_sample_data/README.md): LocalFileProvider on the
// file, RemoteApiProvider on a stubbed fetch serving what apps/web serves (each lap decoded, as float32 arrays).

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { afterEach, describe, test } from "node:test";
import { fileURLToPath } from "node:url";
import { strToU8, unzipSync, zipSync } from "fflate";
import { LocalFileProvider } from "./LocalFileProvider";
import { NoLapRecordingError } from "../lib/pngtErrors";
import { RemoteApiProvider } from "./RemoteApiProvider";
import type { TelemetryPoint } from "../types/api";

interface ExpectedSensor {
  label: string;
  unit: string;
  type: "continuous" | "discrete";
  should_display: boolean;
  range: [number, number] | null;
}

interface Expected {
  version?: number;
  contents?: { lap_telemetry: boolean };
  session?: {
    session_uid: string;
    session_name: string;
    session_type: string;
    app_version: string;
    game_year: number;
    formula: string;
    game_version: string;
    timestamp: string;
    track: { id: number; name: string };
    player_index: number | null;
    laps: { session_best: { driver_index: number; lap_number: number; lap_time_ms: number } | null };
  };
  sensors?: Record<string, ExpectedSensor>;
  drivers?: Array<Record<string, unknown> & { driver_index: number; is_telemetry_public: boolean }>;
  laps?: Record<string, Array<Record<string, unknown>>>;
  telemetry?: Record<string, Record<string, { values: (number | null)[] }>>;
  error?: string;
  at?: "open" | "lap";
  lap?: string;
}

const SAMPLE_DIR = fileURLToPath(new URL("../../../../tests/pngt_sample_data/", import.meta.url));
const EXPECTED: Record<string, Expected> = Object.fromEntries(
  readdirSync(SAMPLE_DIR).filter((f) => f.endsWith(".json")).sort()
    .map((f) => [f.slice(0, -".json".length), JSON.parse(readFileSync(SAMPLE_DIR + f, "utf-8"))]),
);
const WITH_LAPS = Object.keys(EXPECTED).filter((n) => EXPECTED[n].session !== undefined);
const REJECTED_AT_OPEN = Object.keys(EXPECTED).filter((n) => EXPECTED[n].at === "open");
const REJECTED_AT_LAP = Object.keys(EXPECTED).filter((n) => EXPECTED[n].at === "lap");
const SESSION_ID = "sample";
const MANDATORY = ["lap_distance", "lap_time_ms"];

// ------------------------- HELPERS -----------------------------------------------------------------------------------

function bytesOf(name: string): Uint8Array<ArrayBuffer> {
  return Uint8Array.from(readFileSync(`${SAMPLE_DIR}${name}.pngt`));
}

function local(name: string): LocalFileProvider {
  return new LocalFileProvider(new File([bytesOf(name)], `${name}.pngt`));
}

function lapIds(name: string): [number, number][] {
  return Object.keys(EXPECTED[name].telemetry ?? {}).map((id) => id.split("/").map(Number) as [number, number]);
}

function sensorKeys(name: string): string[] {
  return Object.keys(EXPECTED[name].sensors ?? {});
}

/** Every sensor key the manifest lists, as lap-analyzer asks for them. A rejected case has no expected sensors. */
function manifestKeys(name: string): string[] {
  const manifest = unzipSync(bytesOf(name), { filter: (f) => f.name === "manifest.json" })["manifest.json"];
  return Object.keys(JSON.parse(new TextDecoder().decode(manifest)).sensors);
}

/** A 1-D little-endian float32 .npy, as numpy writes it: a header padded to 64 bytes, then the data. */
function npy(values: Float32Array): Uint8Array {
  const dict = `{'descr': '<f4', 'fortran_order': False, 'shape': (${values.length},), }`;
  const header = dict + " ".repeat(63 - ((10 + dict.length) % 64)) + "\n";
  const out = new Uint8Array(10 + header.length + values.byteLength);
  out.set([0x93, ...strToU8("NUMPY"), 1, 0, header.length & 0xff, header.length >> 8]);
  out.set(strToU8(header), 10);
  out.set(new Uint8Array(values.buffer), 10 + header.length);
  return out;
}

/**
 * Stubs fetch with apps/web's telemetry route as it answers: each lap decoded by lib/pngt, sent as an .npz of
 * float32 arrays with NaN kept. Here the decoded values are expected.json's; a lap the file lacks is a 404.
 */
function serve(name: string): void {
  globalThis.fetch = async (input: RequestInfo | URL) => {
    const path = String(input);
    const lap = /^\/lap-analyzer\/api\/v1\/telemetry\/sample\/(\d+)\/(\d+)$/.exec(path);
    const arrays = lap && EXPECTED[name].telemetry?.[`${lap[1]}/${lap[2]}`];
    if (!arrays) {
      return Response.json({ error: { code: "LAP_NOT_FOUND", message: path } }, { status: 404 });
    }
    const npz = zipSync(Object.fromEntries(Object.entries(arrays).map(([key, { values }]) =>
      [`${key}.npy`, npy(Float32Array.from(values, (v) => v ?? NaN))])));
    return new Response(npz, { headers: { "Content-Type": "application/octet-stream" } });
  };
}

/** A trace's values for one key, NaN as null, as expected.json writes them. */
function column(points: TelemetryPoint[], key: string): (number | null)[] {
  return points.map((p) => (Number.isNaN(p[key]) ? null : p[key]));
}

/** expected.json values are the shortest decimals that round back to float32. */
function asFloat32(values: (number | null)[]): (number | null)[] {
  return values.map((v) => (v === null ? null : Math.fround(v)));
}

async function rejectsWith(promise: Promise<unknown>, errorName: string): Promise<void> {
  await assert.rejects(promise, (err: Error) => {
    assert.equal(err.name, errorName, err.message);
    return true;
  });
}

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

// ------------------------- LOCAL FILE --------------------------------------------------------------------------------

describe("LocalFileProvider", () => {
  for (const name of WITH_LAPS) {
    const expected = EXPECTED[name];

    test(`${name}: session`, async () => {
      const s = expected.session!;
      const best = s.laps.session_best;
      const [session] = await local(name).getSessions();
      assert.deepEqual(session, {
        id: `${s.session_uid}-${s.track.id}-${s.timestamp}`,
        name: s.session_name,
        trackId: s.track.id,
        trackName: s.track.name,
        date: s.timestamp,
        type: s.session_type.charAt(0).toUpperCase() + s.session_type.slice(1),
        appVersion: s.app_version,
        gameYear: s.game_year,
        formula: s.formula,
        gameVersion: s.game_version,
        sessionBest: best && { driverIndex: best.driver_index, lapNumber: best.lap_number, lapTimeMs: best.lap_time_ms },
        playerIndex: s.player_index,
        sensorManifest: Object.entries(expected.sensors!)
          .filter(([, d]) => d.should_display)
          .map(([key, d]) => ({ key, label: d.label, unit: d.unit, type: d.type, range: d.range ?? undefined })),
      });
    });

    test(`${name}: drivers and laps`, async () => {
      const provider = local(name);
      const drivers = await provider.getDrivers(SESSION_ID);
      assert.deepEqual(drivers, expected.drivers!.map((d) => ({
        index: d.driver_index,
        name: d.name,
        team: d.team,
        carNumber: d.car_number,
        nationality: d.nationality,
        platform: d.platform,
        telemetrySettings: d.is_telemetry_public ? "Public" : "Restricted",
      })));
      for (const driver of drivers) {
        assert.deepEqual(await provider.getLaps(SESSION_ID, driver.index), expected.laps![driver.index].map((l) => ({
          lapNumber: l.lap_number,
          lapTime: l.lap_time_ms,
          valid: l.valid,
          tyreCompound: l.tyre_compound,
          tyreLaps: l.tyre_laps,
          pitInLap: l.pit_in_lap,
          pitOutLap: l.pit_out_lap,
          ersHarvestLimitJ: l.ers_harvest_limit_j,
          isGood: l.is_good,
        })));
      }
    });

    test(`${name}: telemetry`, async () => {
      const provider = local(name);
      for (const [driver, lap] of lapIds(name)) {
        const arrays = expected.telemetry![`${driver}/${lap}`];
        const points = await provider.getTelemetry(SESSION_ID, driver, lap, sensorKeys(name));
        assert.deepEqual(column(points, "lapDistance"), asFloat32(arrays.lap_distance.values));
        for (const key of Object.keys(arrays).filter((k) => k !== "lap_distance")) {
          assert.deepEqual(column(points, key), asFloat32(arrays[key].values), `${driver}/${lap} ${key}`);
        }
        // A sensor the lap doesn't hold is left out of every point
        const absent = sensorKeys(name).filter((k) => arrays[k] === undefined);
        assert.ok(points.every((p) => absent.every((k) => !(k in p))), `${driver}/${lap} holds ${absent}`);
      }
    });
  }

  test("only the sensors asked for come back, with the mandatory columns", async () => {
    const [driver, lap] = lapIds("v2_orders")[0];
    const points = await local("v2_orders").getTelemetry(SESSION_ID, driver, lap, ["speed"]);
    assert.deepEqual(Object.keys(points[0]).sort(), ["lapDistance", "lap_time_ms", "speed"]);
  });

  test("laps: [] for a listed driver without data, DriverNotFoundError for an unlisted index", async () => {
    const provider = local("restricted_driver");
    const listed = (await provider.getDrivers(SESSION_ID)).map((d) => d.index);
    const restricted = EXPECTED.restricted_driver.drivers!.find((d) => !d.is_telemetry_public)!.driver_index;
    assert.deepEqual(await provider.getLaps(SESSION_ID, restricted), []);
    await rejectsWith(provider.getLaps(SESSION_ID, Math.max(...listed) + 1), "DriverNotFoundError");
  });

  test("a file with only session data is NoLapRecordingError", async () => {
    await assert.rejects(local("session_data_only").getSessions(), NoLapRecordingError);
  });

  for (const name of REJECTED_AT_OPEN) {
    test(`${name}: rejected on open with ${EXPECTED[name].error}`, async () => {
      await rejectsWith(local(name).getSessions(), EXPECTED[name].error!);
    });
  }

  for (const name of REJECTED_AT_LAP) {
    test(`${name}: lap ${EXPECTED[name].lap} rejected with ${EXPECTED[name].error}`, async () => {
      const [driver, lap] = EXPECTED[name].lap!.split("/").map(Number);
      await rejectsWith(local(name).getTelemetry(SESSION_ID, driver, lap, manifestKeys(name)), EXPECTED[name].error!);
    });
  }
});

// ------------------------- REMOTE API --------------------------------------------------------------------------------

describe("RemoteApiProvider", () => {
  for (const name of WITH_LAPS.filter((n) => lapIds(n).length > 0)) {
    test(`${name}: the server's decoded laps shape into the points the local file gives`, async () => {
      serve(name);
      const remote = new RemoteApiProvider();
      for (const [driver, lap] of lapIds(name)) {
        const sensors = [...sensorKeys(name), ...MANDATORY];
        assert.deepEqual(
          await remote.getTelemetry(SESSION_ID, driver, lap, sensors),
          await local(name).getTelemetry(SESSION_ID, driver, lap, sensors),
          `${driver}/${lap}`,
        );
      }
    });
  }

  test("only the sensors asked for come back, with the mandatory columns", async () => {
    serve("v2_orders");
    const [driver, lap] = lapIds("v2_orders")[0];
    const points = await new RemoteApiProvider().getTelemetry(SESSION_ID, driver, lap, ["speed"]);
    assert.deepEqual(Object.keys(points[0]).sort(), ["lapDistance", "lap_time_ms", "speed"]);
  });

  test("a lap the server doesn't have is an ApiError with the server's code", async () => {
    serve("v2_orders");
    await assert.rejects(new RemoteApiProvider().getTelemetry(SESSION_ID, 0, 99, []),
      (err: Error & { code?: string }) => err.name === "ApiError" && err.code === "LAP_NOT_FOUND");
  });
});

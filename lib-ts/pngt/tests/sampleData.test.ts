// lib-ts/pngt against the sample data in tests/pngt_sample_data/, as that folder's README describes. The
// same cases tests/tests_pngt_sample_data.py runs against lib/pngt.

import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { describe, test } from "node:test";
import { fileURLToPath } from "node:url";
import { strToU8, unzipSync, zipSync } from "fflate";
import * as pngt from "../src/index.js";
import { open as openPath } from "../src/node.js";

interface ExpectedArray {
  values: (number | null)[];
  written?: (number | null)[];
  bound?: number;
}

interface Expected {
  description: string;
  contents?: unknown;
  session_data?: unknown;
  version?: number;
  session?: unknown;
  sensors?: unknown;
  drivers?: unknown;
  laps?: Record<string, unknown>;
  telemetry?: Record<string, Record<string, ExpectedArray>>;
  error?: string;
  at?: "open" | "lap";
  lap?: string;
}

const SAMPLE_DIR = fileURLToPath(new URL("../../../tests/pngt_sample_data/", import.meta.url));
const EXPECTED: Record<string, Expected> = Object.fromEntries(
  readdirSync(SAMPLE_DIR).filter((f) => f.endsWith(".json")).sort()
    .map((f) => [f.slice(0, -".json".length), JSON.parse(readFileSync(SAMPLE_DIR + f, "utf-8"))]),
);
const READABLE = Object.keys(EXPECTED).filter((name) => EXPECTED[name]!.error === undefined);
const REJECTED = Object.keys(EXPECTED).filter((name) => EXPECTED[name]!.error !== undefined);
const WITH_LAPS = READABLE.filter((name) => Object.keys(EXPECTED[name]!.telemetry ?? {}).length > 0);

// ------------------------- HELPERS -----------------------------------------------------------------------------------

function bytesOf(name: string): Uint8Array<ArrayBuffer> {
  return Uint8Array.from(readFileSync(`${SAMPLE_DIR}${name}.pngt`));
}

function openCase(name: string): Promise<pngt.PngtFile> {
  return pngt.open(bytesOf(name), { name });
}

const MANDATORY_KEYS = ["lap_distance", "lap_time_ms"];

/** One archive entry as stored. */
function entryOf(name: string, entry: string): Uint8Array {
  const bytes = unzipSync(bytesOf(name), { filter: (f) => f.name === entry })[entry];
  assert.ok(bytes, `${name} has no ${entry}`);
  return bytes;
}

function lapIds(name: string): [number, number][] {
  return Object.keys(EXPECTED[name]!.telemetry!).map((id) => id.split("/").map(Number) as [number, number]);
}

/** Every array of the lap by key: the two every lap has, then the file's sensors. */
function allArrays(f: pngt.PngtFile, lap: pngt.Lap): Record<string, Float32Array> {
  return Object.fromEntries([...MANDATORY_KEYS, ...Object.keys(f.sensors)].map((key) => [key, lap.getSensor(key)!]));
}

/** Equal as JSON text with sorted keys, so 1 and true differ. */
function assertSame(actual: unknown, expected: unknown): void {
  assert.equal(JSON.stringify(sortKeys(actual), null, 1), JSON.stringify(sortKeys(expected), null, 1));
}

function sortKeys(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map(sortKeys);
  }
  if (typeof value === "object" && value !== null) {
    return Object.fromEntries(Object.keys(value).sort().map((k) => [k, sortKeys((value as Record<string, unknown>)[k])]));
  }
  return value;
}

/** Distance from |x| to the next float32 up, as numpy's spacing() on float32. */
function spacing32(x: number): number {
  const magnitude = Math.abs(Math.fround(x));
  const view = new DataView(new ArrayBuffer(4));
  view.setFloat32(0, magnitude);
  view.setUint32(0, view.getUint32(0) + 1);
  return view.getFloat32(0) - magnitude;
}

function assertArrays(decoded: Record<string, Float32Array>, expected: Record<string, ExpectedArray>): void {
  assert.deepEqual(Object.keys(decoded).sort(), Object.keys(expected).sort());
  for (const [key, want] of Object.entries(expected)) {
    const got = decoded[key]!;
    assert.ok(got instanceof Float32Array, key);
    assert.equal(got.length, want.values.length, key);
    want.values.forEach((v, i) => {
      if (v === null) {
        assert.ok(Number.isNaN(got[i]), `${key}[${i}] is ${got[i]}, expected NaN`);
      } else {
        assert.equal(got[i], Math.fround(v), `${key}[${i}]`);
      }
    });
    want.written?.forEach((w, i) => {
      if (w !== null) {
        const written = Math.fround(w);
        assert.ok(Math.abs(got[i]! - written) <= want.bound! + spacing32(written),
          `${key}[${i}] is ${got[i]}, not within ${want.bound} of ${written}`);
      }
    });
  }
}

/** The error's own fields, as JSON, equal `fields`. */
function sameJson(err: object, fields: Record<string, unknown>): boolean {
  const own = Object.fromEntries(Object.keys(fields).map((k) => [k, (err as Record<string, unknown>)[k]]));
  return JSON.stringify(own) === JSON.stringify(fields);
}

function errorClass(name: string): new (...args: never[]) => Error {
  const cls = (pngt as Record<string, unknown>)[name];
  assert.equal(typeof cls, "function", `pngt exports no ${name}`);
  return cls as new (...args: never[]) => Error;
}

/** Matches an error of the class the sample data names, with `name` set as the browser build needs. */
function isError(name: string): (err: unknown) => boolean {
  const cls = errorClass(name);
  return (err) => err instanceof cls && err.name === name;
}

// ------------------------- SAMPLE DATA -------------------------------------------------------------------------------

describe("readable sample files", () => {
  for (const name of READABLE) {
    test(`reads ${name} as expected`, async () => {
      const expected = EXPECTED[name]!;
      const f = await openCase(name);
      assertSame(f.contents, expected.contents);
      assertSame(f.sessionData(), expected.session_data);
      if (!f.contents.lap_telemetry) {
        assert.throws(() => f.session, isError("SectionNotPresentError"));
        return;
      }

      assert.equal(f.version, expected.version);
      assertSame(f.session, expected.session);
      assertSame(Object.fromEntries(Object.entries(f.sensors).map(([key, s]) =>
        [key, { label: s.label, unit: s.unit, type: s.type, should_display: s.should_display, range: s.range }])),
        expected.sensors);
      assertSame([...f.drivers], expected.drivers);
      for (const [driver, laps] of Object.entries(expected.laps!)) {
        assertSame(f.laps(Number(driver)), laps);
      }
      for (const [lapId, arrays] of Object.entries(expected.telemetry!)) {
        const [driver, lap] = lapId.split("/").map(Number) as [number, number];
        assertArrays(allArrays(f, f.lap(driver, lap)), arrays);
      }
    });
  }
});

describe("rejected sample files", () => {
  for (const name of REJECTED) {
    test(`rejects ${name}`, async () => {
      const expected = EXPECTED[name]!;
      if (expected.at === "open") {
        await assert.rejects(openCase(name), isError(expected.error!));
        return;
      }
      const [driver, lapNumber] = expected.lap!.split("/").map(Number) as [number, number];
      const f = await openCase(name);
      const lap = f.lap(driver, lapNumber);
      assert.throws(() => allArrays(f, lap), isError(expected.error!));
    });
  }
});

test("every sample file has its expected.json, and the reverse", () => {
  const pngtFiles = readdirSync(SAMPLE_DIR).filter((f) => f.endsWith(".pngt")).map((f) => f.slice(0, -".pngt".length));
  assert.deepEqual(pngtFiles.sort(), Object.keys(EXPECTED).sort());
  assert.ok(READABLE.length && REJECTED.length && WITH_LAPS.length);
});

// ------------------------- READ API ----------------------------------------------------------------------------------

describe("laps", () => {
  for (const name of ["same_lap_v1", "same_lap_v2"]) {
    test(`lap() and the matching laps() entry hold the same row and values, on ${name}`, async () => {
      const f = await openCase(name);
      for (const driver of f.drivers) {
        for (const listed of f.laps(driver)) {
          for (const lookedUp of [f.lap(driver, listed.lap_number), f.lap(driver.driver_index, listed.lap_number)]) {
            assert.notEqual(lookedUp, listed);
            assertSame(lookedUp, listed);
            assert.deepEqual(allArrays(f, lookedUp), allArrays(f, listed));
          }
        }
      }
    });
  }

  test("a laps.json row without its lap file is not a lap", async () => {
    const f = await openCase("lap_row_without_telemetry");
    assert.deepEqual(f.laps(0).map((lap) => lap.lap_number), [2]);
    assert.ok(f.isLapAvailable(0, 2) && !f.isLapAvailable(0, 1));
    assert.throws(() => f.lap(0, 1), (err: unknown) => isError("LapNotFoundError")(err) &&
      sameJson(err as pngt.LapNotFoundError, { driver_index: 0, lap: 1, available: [2] }));
    const best = f.session.laps.session_best!;
    assert.ok(f.isLapAvailable(best.driver_index, best.lap_number));
  });

  test("a driver whose laps.json rows all lack a lap file has no laps", async () => {
    const entries = unzipSync(bytesOf("restricted_driver"));
    delete entries["drivers/01/lap_001.npz"];
    const f = await pngt.open(zipSync(entries));
    assert.ok(!f.isDriverAvailable(1) && !f.isLapAvailable(1, 1));
    assert.deepEqual(f.laps(1), []);
    assert.throws(() => f.lap(1, 1), (err: unknown) => isError("LapNotFoundError")(err) &&
      sameJson(err as pngt.LapNotFoundError, { driver_index: 1, lap: 1, available: [] }));
    assert.throws(() => f.lap(7, 1), (err: unknown) => isError("DriverNotFoundError")(err) &&
      sameJson(err as pngt.DriverNotFoundError, { driver_index: 7, available: [0] }));
  });
});

describe("sensors", () => {
  for (const name of WITH_LAPS) {
    test(`every lap holds every sensor and the two mandatory keys, num_points long, on ${name}`, async () => {
      const f = await openCase(name);
      assert.ok(!MANDATORY_KEYS.some((key) => key in f.sensors));
      for (const [driver, lapNumber] of lapIds(name)) {
        const lap = f.lap(driver, lapNumber);
        for (const [key, values] of Object.entries(allArrays(f, lap))) {
          assert.ok(values instanceof Float32Array && values.length === lap.num_points, key);
        }
      }
    });
  }

  for (const key of ["no.such.sensor", "Speed", "", "toString"]) {
    test(`getSensor() returns null for ${JSON.stringify(key)}, a key the manifest doesn't list`, async () => {
      assert.equal((await openCase("same_lap_v2")).lap(0, 1).getSensor(key), null);
    });
  }

  test("getSensor() decodes a key once and returns the same array after", async () => {
    const lap = (await openCase("same_lap_v2")).lap(0, 1);
    const first = lap.getSensor("speed");
    assert.equal(lap.getSensor("speed"), first);
  });
});

describe("missing drivers and laps", () => {
  test("unknown, restricted and stored drivers, by lap(), laps() and the availability checks", async () => {
    const f = await openCase("restricted_driver");
    for (const call of [() => f.lap(7, 1), () => f.laps(7)]) {
      assert.throws(call, (err: unknown) => isError("DriverNotFoundError")(err) &&
        sameJson(err as pngt.DriverNotFoundError, { driver_index: 7, available: [0, 1] }));
    }
    assert.ok(!f.isDriverAvailable(7) && !f.isLapAvailable(7, 1));

    assert.deepEqual(f.laps(5), []);
    assert.ok(!f.isDriverAvailable(5) && !f.isLapAvailable(5, 1));
    assert.throws(() => f.lap(5, 1), (err: unknown) => isError("LapNotFoundError")(err) &&
      sameJson(err as pngt.LapNotFoundError, { driver_index: 5, lap: 1, available: [] }));

    assert.ok(f.isDriverAvailable(0) && f.isLapAvailable(0, 2) && !f.isLapAvailable(0, 99));
    assert.throws(() => f.lap(0, 99), (err: unknown) => isError("LapNotFoundError")(err) &&
      sameJson(err as pngt.LapNotFoundError, { driver_index: 0, lap: 99, available: [1, 2] }));
    for (const name of ["DriverNotFoundError", "LapNotFoundError"]) {
      assert.ok(errorClass(name).prototype instanceof pngt.PngtError, name);
    }
  });
});

describe("drivers", () => {
  test("drivers by index, the player, and laps by driver", async () => {
    const f = await openCase("restricted_driver");
    assert.deepEqual([...f.drivers].map((d) => d.driver_index), [0, 1, 5]);
    assert.ok(f.drivers.size === 3 && f.drivers.has(5) && !f.drivers.has(7));
    assert.ok(f.drivers.get(5).driver_index === 5 && !f.drivers.get(5).is_telemetry_public);
    assert.equal(f.drivers.player, f.drivers.get(0));
    assertSame(f.laps(f.drivers.player!), f.laps(0));
    assert.equal(f.laps(0).length, 2);
    assertSame(f.lap(f.drivers.get(0), 2), f.lap(0, 2));
    assert.throws(() => f.drivers.get(7), (err: unknown) => isError("DriverNotFoundError")(err) &&
      sameJson(err as pngt.DriverNotFoundError, { driver_index: 7, available: [0, 1, 5] }));
  });

  test("no player in a file that doesn't name one", async () => {
    const f = await openCase("older_optional_fields_absent");
    assert.equal(f.drivers.player, null);
    assert.equal(f.drivers.size, 2);
  });
});

test("a session-data-only file opens, and its lap reads throw SectionNotPresentError", async () => {
  const f = await openCase("session_data_only");
  assert.equal(f.contents.lap_telemetry, false);
  assertSame(f.sessionData(), EXPECTED["session_data_only"]!.session_data);
  const isLapTelemetryMissing = (err: unknown) =>
    isError("SectionNotPresentError")(err) && (err as pngt.SectionNotPresentError).section === "lap_telemetry";
  const calls = [() => f.session, () => f.drivers, () => f.sensors, () => f.manifest, () => f.lap(0, 1),
    () => f.laps(0), () => f.isDriverAvailable(0), () => f.isLapAvailable(0, 1)];
  for (const call of calls) {
    assert.throws(call, isLapTelemetryMissing);
  }
});

test("fastest valid lap's speed trace in a few lines", async () => {
  const f = await openCase("header_no_contents");
  const best = f.laps(f.drivers.player!).filter((lap) => lap.valid)
    .reduce((a, b) => (b.lap_time_ms! < a.lap_time_ms! ? b : a));
  const speed = best.getSensor("speed")!;
  assert.equal(best.lap_number, 2);
  assert.ok(speed instanceof Float32Array);
  assert.equal(speed.length, best.getSensor("lap_distance")!.length);
});

// ------------------------- TS ONLY -----------------------------------------------------------------------------------

describe("inputs", () => {
  test("open() takes a Blob, an ArrayBuffer, a Uint8Array view at an offset, and a path", async () => {
    const bytes = bytesOf("same_lap_v2");
    const shifted = new Uint8Array(bytes.length + 3);
    shifted.set(bytes, 3);
    const files = [
      await pngt.open(new Blob([bytes])),
      await pngt.open(bytes.slice().buffer),
      await pngt.open(shifted.subarray(3)),
      await openPath(`${SAMPLE_DIR}same_lap_v2.pngt`),
    ];
    for (const f of files) {
      assertSame(f.session, EXPECTED["same_lap_v2"]!.session);
    }
  });

  test("errors name the file", async () => {
    await assert.rejects(pngt.open(new File([new Uint8Array(8)], "dropped.pngt")), /dropped\.pngt/);
    await assert.rejects(pngt.open(new Uint8Array(8), { name: "mine.pngt" }), /mine\.pngt/);
    await assert.rejects(openPath(`${SAMPLE_DIR}reject_not_a_zip.pngt`), /reject_not_a_zip\.pngt/);
  });
});

describe("session data text", () => {
  test("sessionDataText() is the entry as stored, and parses to sessionData()", async () => {
    const f = await openCase("session_data_only");
    const text = f.sessionDataText();
    assert.equal(text, new TextDecoder().decode(entryOf("session_data_only", f.contents.session_data!)));
    assert.deepEqual(JSON.parse(text!), f.sessionData());
  });

  test("sessionDataText() is null for a file without session data", async () => {
    assert.equal((await openCase("restricted_driver")).sessionDataText(), null);
  });
});

test("session_uid is the top-level member, not one nested under it", async () => {
  const entries = unzipSync(bytesOf("session_uid_above_int64"));
  const session = JSON.parse(new TextDecoder().decode(entries["session.json"]));
  const uid = (EXPECTED["session_uid_above_int64"]!.session as { session_uid: string }).session_uid;
  const text = JSON.stringify({ extra: { session_uid: 7, "a\"b": ["session_uid", 8] }, ...session })
    .replace(/"session_uid":\d+(?=,"session_name")/, `"session_uid":${uid}`);
  entries["session.json"] = strToU8(text);
  const f = await pngt.open(zipSync(entries));
  assert.equal(f.session.session_uid, uid);
});

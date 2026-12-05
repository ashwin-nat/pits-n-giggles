import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync, readFileSync, readdirSync, existsSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { syncGeometry, syncPngt, syncSegments } from "./sync";

function makeTempDir(): string {
  return mkdtempSync(join(tmpdir(), "sync-test-"));
}

test("copies every .json file from source to dest and returns the count", () => {
  const sourceDir = makeTempDir();
  const destDir = join(makeTempDir(), "nested", "dest");
  try {
    writeFileSync(join(sourceDir, "Monaco.json"), JSON.stringify({ circuit_number: 5 }));
    writeFileSync(join(sourceDir, "Monza.json"), JSON.stringify({ circuit_number: 6 }));

    const count = syncSegments(sourceDir, destDir);

    assert.equal(count, 2);
    assert.deepEqual(readdirSync(destDir).sort(), ["Monaco.json", "Monza.json"]);
    assert.equal(
      readFileSync(join(destDir, "Monaco.json"), "utf-8"),
      JSON.stringify({ circuit_number: 5 })
    );
  } finally {
    rmSync(sourceDir, { recursive: true, force: true });
    rmSync(destDir, { recursive: true, force: true });
  }
});

test("creates the destination directory when it does not exist", () => {
  const sourceDir = makeTempDir();
  const destDir = join(makeTempDir(), "does", "not", "exist", "yet");
  try {
    writeFileSync(join(sourceDir, "Baku.json"), "{}");

    assert.equal(existsSync(destDir), false);
    syncSegments(sourceDir, destDir);
    assert.equal(existsSync(destDir), true);
  } finally {
    rmSync(sourceDir, { recursive: true, force: true });
    rmSync(destDir, { recursive: true, force: true });
  }
});

test("skips non-.json files", () => {
  const sourceDir = makeTempDir();
  const destDir = makeTempDir();
  try {
    writeFileSync(join(sourceDir, "Baku.json"), "{}");
    writeFileSync(join(sourceDir, "README.md"), "not a segment file");

    const count = syncSegments(sourceDir, destDir);

    assert.equal(count, 1);
    assert.deepEqual(readdirSync(destDir), ["Baku.json"]);
  } finally {
    rmSync(sourceDir, { recursive: true, force: true });
    rmSync(destDir, { recursive: true, force: true });
  }
});

test("throws on an empty source directory instead of silently syncing nothing", () => {
  const sourceDir = makeTempDir();
  const destDir = makeTempDir();
  try {
    assert.throws(() => syncSegments(sourceDir, destDir), /No \.json files found/);
  } finally {
    rmSync(sourceDir, { recursive: true, force: true });
    rmSync(destDir, { recursive: true, force: true });
  }
});

test("throws when the source directory has files but none are .json", () => {
  const sourceDir = makeTempDir();
  const destDir = makeTempDir();
  try {
    writeFileSync(join(sourceDir, "README.md"), "not a segment file");
    assert.throws(() => syncSegments(sourceDir, destDir), /No \.json files found/);
  } finally {
    rmSync(sourceDir, { recursive: true, force: true });
    rmSync(destDir, { recursive: true, force: true });
  }
});

test("throws when the source directory does not exist", () => {
  const sourceDir = join(makeTempDir(), "does-not-exist");
  const destDir = makeTempDir();
  try {
    assert.throws(() => syncSegments(sourceDir, destDir));
  } finally {
    rmSync(destDir, { recursive: true, force: true });
  }
});

function geometryFixture(circuits: number[], files: string[]) {
  const segments = makeTempDir();
  const source = makeTempDir();
  const dest = join(makeTempDir(), "out");
  for (const n of circuits) {
    writeFileSync(join(segments, `t${n}.json`), JSON.stringify({ circuit_number: n }));
  }
  for (const f of files) {
    writeFileSync(join(source, f), "x");
  }
  return { segments, source, dest };
}

test("geometry: copies only c<n>.npz files", () => {
  const { segments, source, dest } = geometryFixture([1], ["c1.npz", "notes.txt"]);
  assert.equal(syncGeometry(source, dest, segments, true), 1);
  assert.deepEqual(readdirSync(dest), ["c1.npz"]);
});

test("geometry: strict fails when a circuit has no file", () => {
  const { segments, source, dest } = geometryFixture([1, 2], ["c1.npz"]);
  assert.throws(() => syncGeometry(source, dest, segments, true), /circuit\(s\): 2/);
});

test("geometry: not strict skips missing files and a missing folder", () => {
  const { segments, source, dest } = geometryFixture([1, 2], ["c1.npz"]);
  assert.equal(syncGeometry(source, dest, segments, false), 1);
  assert.equal(syncGeometry(join(source, "nope"), dest, segments, false), 0);
});

test("pngt: copies the .ts sources except node.ts", () => {
  const source = makeTempDir();
  const dest = join(makeTempDir(), "vendor", "pngt");
  for (const f of ["index.ts", "archive.ts", "node.ts", "README.md"]) {
    writeFileSync(join(source, f), f);
  }
  assert.equal(syncPngt(source, dest), 2);
  assert.deepEqual(readdirSync(dest).sort(), ["archive.ts", "index.ts"]);
});

test("pngt: removes a file the source no longer has", () => {
  const source = makeTempDir();
  const dest = makeTempDir();
  writeFileSync(join(source, "index.ts"), "");
  writeFileSync(join(dest, "npy.ts"), "stale");
  syncPngt(source, dest);
  assert.deepEqual(readdirSync(dest), ["index.ts"]);
});

test("pngt: throws when the source has no index.ts", () => {
  const source = makeTempDir();
  writeFileSync(join(source, "archive.ts"), "");
  assert.throws(() => syncPngt(source, makeTempDir()), /No index\.ts/);
});

// Copies what lap-analyzer bundles from the main repo into gitignored folders under src/, so Vite bundles it:
// assets/track-segments/*.json -> assets/track-data/segments/, assets/track-data/c<n>.npz -> assets/track-data/,
// and the lib-ts/pngt reader's source -> vendor/pngt/ (README, "Track data" and "Reading .pngt files").
// Run via `pnpm sync` whenever any of them changes.
import { readdirSync, readFileSync, copyFileSync, mkdirSync, existsSync, rmSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

// pngt's Node entry point reads by path with node:fs, which a browser bundle can't hold.
const PNGT_SKIPPED = new Set(["node.ts"]);

export function syncSegments(sourceDir: string, destDir: string): number {
  const jsonFiles = readdirSync(sourceDir).filter((file) => file.endsWith(".json"));
  if (jsonFiles.length === 0) {
    throw new Error(`No .json files found in source dir: ${sourceDir}`);
  }

  mkdirSync(destDir, { recursive: true });
  for (const file of jsonFiles) {
    copyFileSync(join(sourceDir, file), join(destDir, file));
  }
  return jsonFiles.length;
}

// Copies assets/track-data/c<n>.npz. Strict (release build): every circuit in the segment files must have
// a geometry file, else the build fails. Not strict (pnpm dev): a missing folder or file is skipped.
export function syncGeometry(
  sourceDir: string,
  destDir: string,
  segmentsDir: string,
  strict: boolean
): number {
  const files = existsSync(sourceDir) ? readdirSync(sourceDir).filter((f) => /^c\d+\.npz$/.test(f)) : [];
  if (strict) {
    const missing = readdirSync(segmentsDir)
      .filter((f) => f.endsWith(".json"))
      .map((f) => Number(JSON.parse(readFileSync(join(segmentsDir, f), "utf-8")).circuit_number))
      .filter((n) => !files.includes(`c${n}.npz`));
    if (missing.length > 0) {
      throw new Error(`No track geometry file in ${sourceDir} for circuit(s): ${missing.join(", ")}`);
    }
  }
  if (files.length === 0) {
    return 0;
  }
  mkdirSync(destDir, { recursive: true });
  for (const file of files) {
    copyFileSync(join(sourceDir, file), join(destDir, file));
  }
  return files.length;
}

// Replaces destDir with lib-ts/pngt/src's .ts files, so a file removed upstream doesn't linger.
export function syncPngt(sourceDir: string, destDir: string): number {
  const files = readdirSync(sourceDir).filter((f) => f.endsWith(".ts") && !PNGT_SKIPPED.has(f));
  if (!files.includes("index.ts")) {
    throw new Error(`No index.ts in pngt source dir: ${sourceDir}`);
  }
  rmSync(destDir, { recursive: true, force: true });
  mkdirSync(destDir, { recursive: true });
  for (const file of files) {
    copyFileSync(join(sourceDir, file), join(destDir, file));
  }
  return files.length;
}

function main(): void {
  const moduleDir = dirname(fileURLToPath(import.meta.url));
  const repoRoot = join(moduleDir, "..", "..", "..");
  const sourceDir = join(repoRoot, "assets", "track-segments");
  const destDir = join(moduleDir, "..", "src", "assets", "track-data", "segments");

  const count = syncSegments(sourceDir, destDir);
  console.log(`Synced ${count} track segment file(s) from ${sourceDir} to ${destDir}`);

  const geometrySrc = join(repoRoot, "assets", "track-data");
  const geometryDest = join(moduleDir, "..", "src", "assets", "track-data");
  const strict = process.argv.includes("--strict");
  const geometryCount = syncGeometry(geometrySrc, geometryDest, sourceDir, strict);
  console.log(`Synced ${geometryCount} track geometry file(s) from ${geometrySrc} to ${geometryDest}`);

  const pngtSrc = join(repoRoot, "lib-ts", "pngt", "src");
  const pngtDest = join(moduleDir, "..", "src", "vendor", "pngt");
  const pngtCount = syncPngt(pngtSrc, pngtDest);
  console.log(`Synced ${pngtCount} pngt source file(s) from ${pngtSrc} to ${pngtDest}`);
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? "").href) {
  main();
}

# lap-analyzer

# TODO - fill this after

## Setup

```bash
pnpm install
pnpm sync   # copies assets/track-segments/*.json and assets/track-data/*.npz from the main repo into
             # src/assets/track-data/, and lib-ts/pngt/src into src/synced/pngt/ (both gitignored)
```

## Scripts

- `pnpm sync` - re-syncs the bundled track-segments, track-geometry and pngt reader
  from the main repo. Re-run whenever `assets/track-segments/`, `assets/track-data/`
  or `lib-ts/pngt/src/` changes.
- `pnpm test:chart-math` - the pure-logic tests (`tsx --test`).
- `pnpm test:providers` - both providers over the shared `.pngt` sample data.
- `pnpm test:sync` - the sync script.
- `pnpm typecheck` - `tsc --noEmit`.

## Track data

Track segments (`assets/track-segments/*.json`) and track geometry
(`assets/track-data/c<n>.npz`) are static reference data: they change only with a
release and are versioned with this app. Both are copied into the bundle at build time
by `sync` and read from it (`src/lib/segments.ts`, `src/lib/trackGeometry.ts`).
The provider carries only what varies by source: sessions, drivers, laps and telemetry.
The release build fails if a layout has no geometry file (`--strict`). Python reads
`assets/` directly.

## Reading .pngt files

Whoever holds the file decodes it, through the repo's reader for its language.
`LocalFileProvider` opens a dropped file with `lib-ts/pngt`: `pnpm sync` copies its
source into `src/synced/pngt/`, and `pngt` resolves there through an alias in
`vite.config.ts` and `paths` in `tsconfig.json`. In remote mode the server decodes
each lap with `lib/pngt` and sends it as JSON arrays of float32 values, `null` for a
missing sample, so `RemoteApiProvider` needs no format knowledge. Shaping a lap into
`TelemetryPoint[]` and interpolation stay here, not in the readers.

## Track map and markers

The map panel draws the track from `assets/track-data/c<circuit>.npz` and the
segment files. Everything on it comes from the bundled files; no backend change
is needed.

- **Marks per formula** are decided by `src/lib/formulas.ts`, a table keyed by the
  session's `formula` string. F1 26 shows active aero and overtake, every other
  formula shows DRS, and the speed trap shows for all. The same table gives the
  display names used for the game ("F1 2025", "F1 26").
- **`src/lib/trackMarkers.ts`** builds the markers (zones, points, brake boards) from
  a track's segment file and the formula rules. The map and the section strip
  both draw from it. The **Markers** button in the header hides them on both.
- **Brake boards and point labels** appear only when the map is zoomed in far
  enough to fit them.
- **Corner badges** show the turn number; hovering one shows its name and span.

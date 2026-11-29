# MIT License
#
# Copyright (c) [2026] [Ashwin Natarajan]
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import argparse
import glob
import math
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

import numpy as np
from tabulate import tabulate

from lib.pngt import (MANDATORY_TELEMETRY_KEYS, PngtError, SensorType,
                      read_driver_laps, read_lap_telemetry, read_session)

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

ORDERS = (0, 1, 2)
INT32_MAX = 2**31 - 1
ENCODED_DEFLATE_LEVEL = 1   # what the v2 writer uses
CURRENT_DEFLATE_LEVEL = 6   # np.savez_compressed's default
DEFAULT_STEPS_PER_CHANGE = 20
_REPORT_ALIGN = ("left", "left", "left", "right", "right", "right", "right", "right", "right", "right", "right", "left")

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(frozen=True)
class SensorStats:
    """What the recorded values of one array look like, across every sampled lap."""
    key: str
    discrete: bool
    samples: int
    nan_count: int
    integral: bool
    max_abs: float
    typical_step: float  # median non-zero change between consecutive samples; 0 if constant

@dataclass(frozen=True)
class Candidate:
    """One scale, with the encoded size for each order and the worst decoded error."""
    scale: float
    sizes: dict[int, int]  # order -> deflated bytes, summed over laps
    max_error: float

    @property
    def best_order(self) -> int:
        """Order with the smallest output; the lower order wins a tie."""
        return min(ORDERS, key=lambda order: (self.sizes[order], order))

    @property
    def best_size(self) -> int:
        """Size at best_order."""
        return self.sizes[self.best_order]

@dataclass(frozen=True)
class Estimate:
    """A sensor's stats, its suggested candidate, the neighbouring scales tried, and today's size."""
    stats: SensorStats
    suggested: Candidate
    others: list[Candidate]
    current_size: int
    warnings: list[str]

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def collect_stats(key: str, laps: Sequence[np.ndarray], discrete: bool) -> SensorStats:
    """Summarise one array's values over a set of laps, without crossing lap boundaries."""
    finite = [lap[np.isfinite(lap)].astype(np.float64) for lap in laps]
    values = np.concatenate(finite) if finite else np.empty(0)
    steps = [np.abs(np.diff(lap)) for lap in finite if lap.size > 1]
    nonzero = np.concatenate(steps) if steps else np.empty(0)
    nonzero = nonzero[nonzero > 0]
    return SensorStats(
        key=key,
        discrete=discrete,
        samples=int(sum(lap.size for lap in laps)),
        nan_count=int(sum(np.count_nonzero(np.isnan(lap)) for lap in laps)),
        integral=bool(values.size and np.all(values == np.round(values))),
        max_abs=float(np.max(np.abs(values))) if values.size else 0.0,
        typical_step=float(np.median(nonzero)) if nonzero.size else 0.0,
    )


def suggest_scale(stats: SensorStats, steps_per_change: float = DEFAULT_STEPS_PER_CHANGE) -> float:
    """A power-of-ten scale that resolves a typical change into `steps_per_change` steps.

    Integer-valued data gets 1 (lossless). The scale is never finer than float32 could hold at the
    data's largest magnitude, and is coarsened until the largest value fits in int32.
    """
    if stats.integral:
        scale = 1.0
    else:
        if stats.typical_step > 0:
            base = stats.typical_step / steps_per_change
        else:
            base = stats.max_abs / 1000 if stats.max_abs > 0 else 1.0
        scale = 10.0 ** math.floor(math.log10(base))
        float32_step = float(np.spacing(np.float32(stats.max_abs))) if stats.max_abs > 0 else 0.0
        if float32_step > scale:
            scale = 10.0 ** math.ceil(math.log10(float32_step))
    while stats.max_abs / scale > INT32_MAX:
        scale *= 10
    return scale


def encode(values: np.ndarray, scale: float, order: int) -> Optional[np.ndarray]:
    """int32 of round(v / scale), differenced `order` times. NaN is forward-filled (0 before the
    first finite sample). Returns None if any value or difference doesn't fit in int32."""
    filled = _forward_fill(values.astype(np.float64))
    encoded = np.round(filled / scale).astype(np.int64)
    for _ in range(order):
        encoded = np.diff(encoded, prepend=np.int64(0))
    if encoded.size and np.max(np.abs(encoded)) > INT32_MAX:
        return None
    return encoded.astype("<i4")


def decode(encoded: np.ndarray, scale: float, order: int) -> np.ndarray:
    """Inverse of encode(), apart from the NaNs it filled. Sums in int64, multiplies in float64."""
    decoded = encoded.astype(np.int64)
    for _ in range(order):
        decoded = np.cumsum(decoded)
    return decoded * scale


def evaluate(laps: Sequence[np.ndarray], scale: float) -> Optional[Candidate]:
    """Encoded size per order and worst error for one scale, or None if it overflows int32."""
    sizes = {order: 0 for order in ORDERS}
    max_error = 0.0
    for lap in laps:
        finite = np.isfinite(lap)
        for order in ORDERS:
            encoded = encode(lap, scale, order)
            if encoded is None:
                return None
            sizes[order] += len(zlib.compress(encoded.tobytes(), ENCODED_DEFLATE_LEVEL))
            if order == ORDERS[-1] and finite.any():
                error = np.abs(decode(encoded, scale, order)[finite] - lap[finite].astype(np.float64))
                max_error = max(max_error, float(np.max(error)))
    return Candidate(scale=scale, sizes=sizes, max_error=max_error)


def estimate(key: str, laps: Sequence[np.ndarray], discrete: bool,
             scale_override: Optional[float] = None,
             steps_per_change: float = DEFAULT_STEPS_PER_CHANGE) -> Estimate:
    """Suggest a scale and order for one array, and try the scales either side of it."""
    stats = collect_stats(key, laps, discrete)
    scale = scale_override if scale_override is not None else suggest_scale(stats, steps_per_change)
    warnings = []
    suggested = evaluate(laps, scale)
    if suggested is None:
        raise ValueError(f"{key}: scale {scale:g} overflows int32")
    others = [c for c in (evaluate(laps, scale / 10), evaluate(laps, scale * 10)) if c is not None]
    if stats.nan_count:
        warnings.append(f"{stats.nan_count} NaN samples")
    if discrete and not stats.integral:
        warnings.append("discrete but not integer-valued")
    current = sum(len(zlib.compress(lap.astype("<f4").tobytes(), CURRENT_DEFLATE_LEVEL)) for lap in laps)
    return Estimate(stats=stats, suggested=suggested, others=others, current_size=current, warnings=warnings)


def load_laps(paths: Sequence[Path], sensors: Optional[set[str]],
              max_laps: Optional[int]) -> tuple[dict[str, list[np.ndarray]], dict[str, bool], int]:
    """Every array across the files' public drivers' laps, keyed by name, with whether each is
    discrete. `max_laps` samples evenly across all laps. Returns (arrays, discrete, laps read)."""
    discrete: dict[str, bool] = {key: False for key in MANDATORY_TELEMETRY_KEYS}
    targets = []
    for path in paths:
        session = read_session(path)
        for sensor in session.sensors:
            discrete[sensor.key] = sensor.type == SensorType.DISCRETE
        for driver in session.drivers:
            targets.extend((path, driver.driver_index, lap.lap_number)
                           for lap in read_driver_laps(path, driver.driver_index))
    if max_laps and len(targets) > max_laps:
        targets = [targets[i] for i in np.linspace(0, len(targets) - 1, max_laps).astype(int)]
    arrays: dict[str, list[np.ndarray]] = {}
    for path, driver_index, lap_number in targets:
        for key, values in read_lap_telemetry(path, driver_index, lap_number).items():
            if sensors is None or key in sensors:
                arrays.setdefault(key, []).append(np.asarray(values))
    return arrays, discrete, len(targets)


def format_report(estimates: Sequence[Estimate], show_candidates: bool) -> str:
    """The estimates as a table, largest current size first, with a total row. With
    `show_candidates`, a second table gives every order's size at each scale tried."""
    ordered = sorted(estimates, key=lambda e: e.current_size, reverse=True)
    rows = []
    for est in ordered:
        stats, cand = est.stats, est.suggested
        rows.append([
            stats.key, "disc" if stats.discrete else "cont", "yes" if stats.integral else "no",
            f"{stats.typical_step:.4g}", f"{cand.scale:g}", cand.best_order,
            _mb(est.current_size), _mb(cand.best_size), _ratio(est.current_size - cand.best_size, est.current_size),
            f"{cand.max_error:.3g}", _ratio(cand.max_error, stats.typical_step, ".2%"),
            "; ".join(est.warnings),
        ])
    today = sum(e.current_size for e in estimates)
    encoded = sum(e.suggested.best_size for e in estimates)
    rows.append(["total", "", "", "", "", "", _mb(today), _mb(encoded), _ratio(today - encoded, today),
                 "", "", ""])
    report = tabulate(rows, headers=["sensor", "type", "int", "step", "scale", "order", "today", "encoded",
                                     "saved", "max err", "err/step", "notes"],
                      disable_numparse=True, colalign=_REPORT_ALIGN)
    if not show_candidates:
        return report
    candidate_rows = [
        [est.stats.key, f"{cand.scale:g}", *(_mb(cand.sizes[order]) for order in ORDERS), f"{cand.max_error:.3g}",
         "<- suggested" if cand is est.suggested else ""]
        for est in ordered
        for cand in sorted([est.suggested, *est.others], key=lambda c: c.scale)
    ]
    candidates = tabulate(candidate_rows, headers=["sensor", "scale", *(f"order {o}" for o in ORDERS), "max err", ""],
                          disable_numparse=True, colalign=("left", "right", "right", "right", "right", "right", "left"))
    return f"{report}\n\n{candidates}"


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Suggest a v2 scale and order for each array in one or more .pngt files.

    Returns:
        0 on success, 1 if a file can't be read or no laps were found.
    """
    parser = argparse.ArgumentParser(description="Suggest per-sensor scale/order for the .pngt v2 encoding")
    parser.add_argument("files", nargs="+", help=".pngt files, directories or glob patterns")
    parser.add_argument("--sensor", action="append", help="Only this array key (repeatable)")
    parser.add_argument("--scale", action="append", default=[], metavar="KEY=VALUE",
                        help="Evaluate this scale for KEY instead of the suggested one (repeatable)")
    parser.add_argument("--max-laps", type=int, help="Sample at most this many laps, spread across the files")
    parser.add_argument("--steps-per-change", type=float, default=DEFAULT_STEPS_PER_CHANGE,
                        help="Resolve a typical sample-to-sample change into this many steps "
                             f"(default {DEFAULT_STEPS_PER_CHANGE:g})")
    parser.add_argument("--candidates", action="store_true",
                        help="Also print sizes for every order at the scales either side")
    args = parser.parse_args(argv)

    try:
        overrides = _parse_overrides(args.scale)
        paths = _expand(args.files)
        if not paths:
            print("Error: no .pngt files found", file=sys.stderr)
            return 1
        arrays, discrete, lap_count = load_laps(paths, set(args.sensor) if args.sensor else None, args.max_laps)
        if not arrays:
            print("Error: no laps found", file=sys.stderr)
            return 1
        estimates = [estimate(key, laps, discrete.get(key, False), overrides.get(key), args.steps_per_change)
                     for key, laps in arrays.items()]
    except (PngtError, OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print(f"{lap_count} laps from {len(paths)} file(s). Sizes are deflated bytes summed over those laps.")
    print(format_report(estimates, args.candidates))
    return 0


def _forward_fill(values: np.ndarray) -> np.ndarray:
    valid = ~np.isnan(values)
    if valid.all():
        return values
    if not valid.any():
        return np.zeros_like(values)
    index = np.maximum.accumulate(np.where(valid, np.arange(values.size), 0))
    filled = values[index]
    filled[: np.argmax(valid)] = 0.0
    return filled


def _parse_overrides(items: Sequence[str]) -> dict[str, float]:
    overrides = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            raise ValueError(f"--scale expects KEY=VALUE, got {item!r}")
        overrides[key] = float(value)
        if overrides[key] <= 0:
            raise ValueError(f"--scale {key}: scale must be positive")
    return overrides


def _expand(patterns: Sequence[str]) -> list[Path]:
    paths: list[Path] = []
    for pattern in patterns:
        path = Path(pattern)
        if path.is_dir():
            paths.extend(sorted(path.rglob("*.pngt")))
        elif path.is_file():
            paths.append(path)
        else:
            paths.extend(Path(p) for p in sorted(glob.glob(pattern, recursive=True)))
    return paths


def _mb(size: int) -> str:
    return f"{size / 1e6:.2f}M"


def _ratio(numerator: float, denominator: float, fmt: str = ".0%") -> str:
    return format(numerator / denominator, fmt) if denominator else "-"

if __name__ == '__main__':
    sys.exit(main())

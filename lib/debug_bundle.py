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

"""Builds the support bundle zip the launcher's "Support bundle" button produces: log, config, perf database and
user-attached files.

    entries = [BundleEntry(Path("png.log"), "logs/png.log"), *collect_attachments(chosen_paths)]
    build_bundle(Path("out.zip"), entries, info_header, is_cancelled=event.is_set)
"""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, List, Tuple

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

INFO_ARCNAME = "info.txt"
ATTACHMENTS_DIR = "attachments"

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class BundleCancelled(Exception):
    """Raised by `build_bundle` when `is_cancelled` returned True. The partial zip is already deleted."""

@dataclass(frozen=True)
class BundleEntry:
    """One file to put in the zip, stored under `arcname`."""
    src: Path
    arcname: str

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def collect_attachments(paths: Iterable[Path]) -> List[BundleEntry]:
    """Expand user-picked files and folders into entries under `attachments/`, folders recursively.

    Two picks with the same name get a numeric prefix so neither overwrites the other.
    """
    entries: List[BundleEntry] = []
    used = set()

    def add(src: Path, rel: str):
        arcname = f"{ATTACHMENTS_DIR}/{rel}"
        n = 1
        while arcname in used:
            arcname = f"{ATTACHMENTS_DIR}/{n}_{rel}"
            n += 1
        used.add(arcname)
        entries.append(BundleEntry(src, arcname))

    for path in paths:
        if path.is_dir():
            for child in sorted(p for p in path.rglob("*") if p.is_file()):
                add(child, f"{path.name}/{child.relative_to(path).as_posix()}")
        else:
            add(path, path.name)
    return entries

def total_size(entries: Iterable[BundleEntry]) -> int:
    """Uncompressed bytes of every entry that exists."""
    return sum(e.src.stat().st_size for e in entries if e.src.is_file())

def build_bundle(dest: Path,
                 entries: List[BundleEntry],
                 info_header: str,
                 is_cancelled: Callable[[], bool]) -> Tuple[List[str], List[str]]:
    """Write the zip. Entries whose source does not exist are skipped. `info.txt` is written last: `info_header`
    followed by what was included and what was skipped.

    Args:
        dest: Zip to create. Deleted again if the build is cancelled or fails.
        entries: What to put in.
        info_header: Text placed at the top of info.txt.
        is_cancelled: Polled between files, so a cancel waits for the file being written.

    Returns:
        (included arcnames, skipped arcnames)

    Raises:
        BundleCancelled: `is_cancelled` returned True.
    """
    present = [e for e in entries if e.src.is_file()]
    skipped = [e.arcname for e in entries if not e.src.is_file()]
    complete = False
    try:
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
            for entry in present:
                if is_cancelled():
                    raise BundleCancelled()
                zf.write(entry.src, entry.arcname)
            zf.writestr(INFO_ARCNAME, _info_text(info_header, [e.arcname for e in present], skipped))
        complete = True
    finally:
        if not complete:
            dest.unlink(missing_ok=True)
    return [e.arcname for e in present], skipped

def _info_text(header: str, included: List[str], skipped: List[str]) -> str:
    lines = [header.rstrip(), "", "Included:", *(f"  {a}" for a in included)]
    if skipped:
        lines += ["", "Not found, skipped:", *(f"  {a}" for a in skipped)]
    return "\n".join(lines) + "\n"

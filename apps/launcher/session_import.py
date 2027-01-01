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

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

_MAX_FAILURES_SHOWN = 5

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(frozen=True)
class ImportResult:
    """What happened to each chosen file, by name. Files not reached because of a stop are in none of the lists."""
    imported: List[str] = field(default_factory=list)
    skipped: List[str] = field(default_factory=list)
    failed: Dict[str, str] = field(default_factory=dict)    # name -> reason

    def __str__(self) -> str:
        """The message for the user."""
        lines = [f"{_files(len(self.imported))} imported."]
        if self.skipped:
            lines.append(f"{_files(len(self.skipped))} skipped, already in your sessions.")
        if self.failed:
            lines.append(f"\n{_files(len(self.failed))} could not be copied:")
            lines += [f"- {name}: {reason}" for name, reason in list(self.failed.items())[:_MAX_FAILURES_SHOWN]]
            if len(self.failed) > _MAX_FAILURES_SHOWN:
                lines.append(f"- and {len(self.failed) - _MAX_FAILURES_SHOWN} more")
        return "\n".join(lines)

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def get_import_dir(session_dir: Path) -> Path:
    """Where imported files go inside the sessions folder."""
    return session_dir / "import"


def find_already_imported(files: List[Path], session_dir: Path) -> List[Path]:
    """The files whose name is already taken in the import folder. Files that are in the sessions folder themselves
    are left out, since import_sessions() skips those anyway."""
    # os.path.exists: Path.exists() raises if access is denied. The copy then fails and reports that
    return [file for file in files
            if os.path.exists(get_import_dir(session_dir) / file.name) and not _is_inside(file, session_dir)]


def import_sessions(files: List[Path], session_dir: Path, replace: bool,
                    should_stop: Callable[[], bool]) -> ImportResult:
    """Copy session files into the import folder, keeping their names and dates. One that fails does not stop the rest.

    Args:
        files (List[Path]): The files to copy
        session_dir (Path): The sessions folder
        replace (bool): Whether to replace a file that was already imported, or skip it
        should_stop (Callable[[], bool]): Checked before each file. True leaves the remaining ones out
    """
    result = ImportResult()
    for file in files:
        if should_stop():
            break
        dest = get_import_dir(session_dir) / file.name
        try:
            if _is_inside(file, session_dir) or (dest.exists() and not replace):
                result.skipped.append(file.name)
                continue
            _copy(file, dest)
            result.imported.append(file.name)
        except OSError as e:
            result.failed[file.name] = e.strerror or str(e)
    return result


def _copy(src: Path, dest: Path) -> None:
    """Copy via a temporary name, which the web app's folder watcher ignores, so it never reads half a file."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp")
    try:
        shutil.copyfile(src, tmp)
        stat = src.stat()
        os.utime(tmp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _is_inside(file: Path, folder: Path) -> bool:
    return file.resolve().is_relative_to(folder.resolve())


def _files(count: int) -> str:
    return "1 file" if count == 1 else f"{count} files"

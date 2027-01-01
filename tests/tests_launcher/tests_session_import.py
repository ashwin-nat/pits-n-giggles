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
#
"""Importing session files: what gets copied where, and what the user is told."""

import genericpath
import os
from pathlib import Path
from typing import List

import allure
import pytest

from apps.launcher.session_import import (ImportResult, find_already_imported,
                                          import_sessions)

pytestmark = allure.feature("Session import")

# ----------------------------------------------------------------------------------------------------------------------

OLD_MTIME_NS = 1_600_000_000_000_000_000


@pytest.fixture(name="session_dir")
def _session_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


def _make(folder: Path, *names: str) -> List[Path]:
    """Files in folder that each hold their own name, all with an old date."""
    folder.mkdir(parents=True, exist_ok=True)
    files = [folder / name for name in names]
    for file in files:
        file.write_text(file.name, encoding="utf-8")
        os.utime(file, ns=(OLD_MTIME_NS, OLD_MTIME_NS))
    return files


def _never() -> bool:
    return False


@allure.story("Copy")
@allure.title("Files are copied with their names and dates, and the originals stay")
def test_copies_files(tmp_path: Path, session_dir: Path):
    """Imports a .json and its .pngt into a sessions folder that does not exist yet.

    Expected: both are in the import folder with the same content and date, nothing else is there, and the originals
    are untouched."""
    files = _make(tmp_path / "from", "race.json", "race.pngt")

    result = import_sessions(files, session_dir, False, _never)

    assert result == ImportResult(imported=["race.json", "race.pngt"])
    copies = sorted((session_dir / "import").iterdir())
    assert [(copy.name, copy.read_text(encoding="utf-8")) for copy in copies] == [
        ("race.json", "race.json"), ("race.pngt", "race.pngt")]
    assert {copy.stat().st_mtime_ns for copy in copies} == {OLD_MTIME_NS}
    assert all(file.exists() for file in files)


@allure.story("Already there")
@pytest.mark.parametrize("replace", [True, False])
@allure.title("A file that was already imported follows the answer (replace={replace})")
def test_already_imported(tmp_path: Path, session_dir: Path, replace: bool):
    """One of two chosen files has the name of a file imported earlier.

    Expected: only that one is reported as already imported. It is replaced or skipped, and the other is copied."""
    files = _make(tmp_path / "from", "old.pngt", "new.pngt")
    _make(session_dir / "import", "old.pngt")[0].write_text("earlier import", encoding="utf-8")

    assert find_already_imported(files, session_dir) == [files[0]]
    result = import_sessions(files, session_dir, replace, _never)

    assert result == (ImportResult(imported=["old.pngt", "new.pngt"]) if replace
                      else ImportResult(imported=["new.pngt"], skipped=["old.pngt"]))
    assert (session_dir / "import" / "old.pngt").read_text(encoding="utf-8") == (
        "old.pngt" if replace else "earlier import")


@allure.story("Already there")
@pytest.mark.parametrize("subdir", ["import", "2027_01_01"])
@allure.title("A file chosen from inside the sessions folder ({subdir}) is skipped")
def test_file_inside_sessions_folder(session_dir: Path, subdir: str):
    """Chooses a file that is already in the sessions folder, with replace on.

    Expected: no question about replacing it. It is skipped and unchanged, with no second copy."""
    files = _make(session_dir / subdir, "race.pngt")

    assert not find_already_imported(files, session_dir)
    assert import_sessions(files, session_dir, True, _never) == ImportResult(skipped=["race.pngt"])
    assert list(session_dir.rglob("*.pngt")) == files


@allure.story("Failures")
@allure.title("One file that cannot be copied does not stop the rest")
def test_one_failure(tmp_path: Path, session_dir: Path):
    """The second of three chosen files is gone by the time it is copied.

    Expected: the other two are imported, and the message names the missing one."""
    files = _make(tmp_path / "from", "a.pngt", "b.pngt", "c.pngt")
    files[1].unlink()

    result = import_sessions(files, session_dir, False, _never)

    assert result.imported == ["a.pngt", "c.pngt"]
    assert list(result.failed) == ["b.pngt"]
    assert "b.pngt" in str(result)
    assert sorted(path.name for path in (session_dir / "import").iterdir()) == ["a.pngt", "c.pngt"]


@allure.story("Failures")
@allure.title("A replace that fails at the last step keeps the old file")
def test_failed_replace_keeps_the_old_file(tmp_path: Path, session_dir: Path, monkeypatch: pytest.MonkeyPatch):
    """The copy is complete, but cannot take the place of the old file, as when the web app is reading it.

    Expected: the failure is reported with its reason, the old file is unchanged, and no temporary file is left."""
    def _denied(*_args):
        raise PermissionError(13, "Access is denied")
    monkeypatch.setattr(os, "replace", _denied)
    files = _make(tmp_path / "from", "race.pngt")
    _make(session_dir / "import", "race.pngt")[0].write_text("earlier import", encoding="utf-8")

    result = import_sessions(files, session_dir, True, _never)

    assert result == ImportResult(failed={"race.pngt": "Access is denied"})
    left = list((session_dir / "import").iterdir())
    assert [(path.name, path.read_text(encoding="utf-8")) for path in left] == [("race.pngt", "earlier import")]


@allure.story("Failures")
@allure.title("An import folder that cannot be accessed is reported")
def test_no_access_to_import_folder(tmp_path: Path, session_dir: Path, monkeypatch: pytest.MonkeyPatch):
    """Every look at a file in the import folder is denied.

    Expected: neither function raises. Nothing counts as already imported, and the file is reported as failed."""
    real_stat = os.stat

    def _stat(path, *args, **kwargs):
        if Path(path).parent == session_dir / "import":
            raise PermissionError(13, "Access is denied")
        return real_stat(path, *args, **kwargs)
    files = _make(tmp_path / "from", "race.pngt")
    monkeypatch.setattr(os, "stat", _stat)
    monkeypatch.setattr(os.path, "exists", genericpath.exists)     # The Windows one does not go through os.stat

    assert not find_already_imported(files, session_dir)
    assert import_sessions(files, session_dir, False, _never) == ImportResult(
        failed={"race.pngt": "Access is denied"})


@allure.story("Closing")
@allure.title("A stop leaves the remaining files out")
def test_stop(tmp_path: Path, session_dir: Path):
    """The launcher starts closing while the first of two files is copied.

    Expected: the first is complete and the second is not copied."""
    files = _make(tmp_path / "from", "a.pngt", "b.pngt")

    result = import_sessions(files, session_dir, False, iter([False, True]).__next__)

    assert result == ImportResult(imported=["a.pngt"])
    assert [path.name for path in (session_dir / "import").iterdir()] == ["a.pngt"]


@allure.story("Message")
@pytest.mark.parametrize("result, message", [
    (ImportResult(imported=["a"]), "1 file imported."),
    (ImportResult(imported=["a", "b"], skipped=["c"]), "2 files imported.\n1 file skipped, already in your sessions."),
    (ImportResult(failed={str(i): "No space" for i in range(6)}),
     "0 files imported.\n\n6 files could not be copied:\n"
     "- 0: No space\n- 1: No space\n- 2: No space\n- 3: No space\n- 4: No space\n- and 1 more"),
], ids=["one", "skipped", "many failed"])
@allure.title("The message counts files and names the first few failures")
def test_message(result: ImportResult, message: str):
    """Turns a result into the text of the final message.

    Expected: imported files are always counted, the other lines only appear when needed, and a long list of failures
    is cut short."""
    assert str(result) == message

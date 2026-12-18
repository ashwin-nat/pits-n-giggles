# MIT License
#
# Copyright (c) [2025] [Ashwin Natarajan]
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

"""The support bundle zip: attachment expansion, cancel and skipped entries."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import zipfile
from pathlib import Path

import allure
import pytest

from lib.debug_bundle import (BundleCancelled, BundleEntry, build_bundle,
                              collect_attachments)

pytestmark = allure.feature("Support bundle")

# -------------------------------------- HELPERS -----------------------------------------------------------------------

def _build(dest: Path, entries, cancel_after_checks: int = 0):
    checks = []

    def is_cancelled():
        checks.append(1)
        return bool(cancel_after_checks) and len(checks) > cancel_after_checks

    return build_bundle(dest, entries, "header", is_cancelled)

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Building")
@allure.title("Entries are stored byte for byte under their arcname")
def test_build_copies_bytes(tmp_path):
    """
    Bundles a text log and a binary file.

    Expected: both come back identical under their arcnames, and info.txt lists both.
    """
    log = tmp_path / "png.log"
    log.write_bytes(b"opened C:\\x\nnext line\n")
    blob = tmp_path / "rec.pngt"
    blob.write_bytes(b"\x00\x01\x02")
    dest = tmp_path / "out.zip"

    included, skipped = _build(dest, [BundleEntry(log, "logs/png.log"), BundleEntry(blob, "attachments/rec.pngt")])

    with zipfile.ZipFile(dest) as zf:
        assert zf.read("logs/png.log") == log.read_bytes()
        assert zf.read("attachments/rec.pngt") == blob.read_bytes()
        assert "logs/png.log" in zf.read("info.txt").decode()
    assert included == ["logs/png.log", "attachments/rec.pngt"]
    assert not skipped


@allure.story("Building")
@allure.title("A missing source is skipped and listed in info.txt")
def test_build_skips_missing(tmp_path):
    """
    Bundles one real file and one that does not exist, as a perf database that was never written.

    Expected: the zip is built, the missing entry is reported as skipped and named in info.txt.
    """
    real = tmp_path / "a.txt"
    real.write_text("x")
    dest = tmp_path / "out.zip"

    included, skipped = _build(dest, [BundleEntry(real, "a.txt"), BundleEntry(tmp_path / "gone.db", "perf/gone.db")])

    assert included == ["a.txt"]
    assert skipped == ["perf/gone.db"]
    with zipfile.ZipFile(dest) as zf:
        info = zf.read("info.txt").decode()
    assert "Not found, skipped:" in info and "perf/gone.db" in info


@allure.story("Building")
@allure.title("Cancelling deletes the partial zip")
def test_build_cancel_removes_zip(tmp_path):
    """
    Cancels the build once the first of two files has been written.

    Expected: BundleCancelled is raised and no zip is left behind.
    """
    a, b = tmp_path / "a.bin", tmp_path / "b.bin"
    a.write_bytes(b"a")
    b.write_bytes(b"b")
    dest = tmp_path / "out.zip"

    with pytest.raises(BundleCancelled):
        _build(dest, [BundleEntry(a, "a.bin"), BundleEntry(b, "b.bin")], cancel_after_checks=1)

    assert not dest.exists()


@allure.story("Attachments")
@allure.title("Folders are expanded recursively and name clashes do not overwrite")
def test_collect_attachments(tmp_path):
    """
    Attaches a folder with a nested file, a loose file, and a second loose file of the same name from another folder.

    Expected: every file lands under attachments/, folders keep their layout and the clash gets a numeric prefix.
    """
    (tmp_path / "sess" / "sub").mkdir(parents=True)
    (tmp_path / "sess" / "sub" / "a.pngt").write_text("1")
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "b.txt").write_text("2")
    (tmp_path / "y").mkdir()
    (tmp_path / "y" / "b.txt").write_text("3")

    entries = collect_attachments([tmp_path / "sess", tmp_path / "x" / "b.txt", tmp_path / "y" / "b.txt"])

    assert [e.arcname for e in entries] == ["attachments/sess/sub/a.pngt", "attachments/b.txt", "attachments/1_b.txt"]

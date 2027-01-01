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

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import allure
import pytest

from lib import save_to_disk as save_to_disk_module
from lib.save_to_disk import save_json_to_file

# ----------------------------------------------------------------------------------------------------------------------

FILE_NAME = "race-info.json"
FROZEN_NOW = datetime(2026, 11, 15, 12, 0, 0)

pytestmark = [allure.feature("Save to disk")]


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """save_to_disk's clock stopped at FROZEN_NOW, so the date folder is known."""
    class FrozenDatetime(datetime):
        """datetime with now() stopped."""
        @classmethod
        def now(cls, tz: Any = None) -> datetime:
            return FROZEN_NOW
    monkeypatch.setattr(save_to_disk_module, "datetime", FrozenDatetime)


@allure.story("Location")
@pytest.mark.parametrize("session_dir", [".", "my sessions/f1"])
@allure.title("A save into {session_dir!r} lands in its date folder")
async def test_saves_into_the_date_folder(tmp_path: Path, session_dir: str) -> None:
    """Saves a dict into a sessions folder that exists, and into a nested one that does not.

    Expected: the file is <session_dir>/2026_11_15/race-info.json, missing folders are created, and it reads back
    as the same dict."""
    data = {"driver": "Hamilton", "position": 2}

    file_path = await save_json_to_file(data, FILE_NAME, tmp_path / session_dir)

    assert file_path == tmp_path / session_dir / "2026_11_15" / FILE_NAME
    assert json.loads(file_path.read_text(encoding="utf-8")) == data


@allure.story("Atomic write")
@allure.title("A save leaves no .tmp file behind")
async def test_leaves_no_tmp_file(tmp_path: Path) -> None:
    """Saves a dict. The write goes to a .tmp file that is renamed, so a reader never sees a partial file.

    Expected: the date folder holds only the final file."""
    file_path = await save_json_to_file({"driver": "Leclerc"}, FILE_NAME, tmp_path)

    assert [path.name for path in file_path.parent.iterdir()] == [FILE_NAME]


@allure.story("Errors")
@allure.title("A permission error while writing reaches the caller")
async def test_permission_error_is_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Opening the file for writing raises PermissionError.

    Expected: save_json_to_file raises it, and no file is left at the final path."""
    def denied(*_args: Any, **_kwargs: Any) -> None:
        raise PermissionError("Mocked permission denied")
    monkeypatch.setattr(save_to_disk_module.aiofiles, "open", denied)

    with pytest.raises(PermissionError):
        await save_json_to_file({"driver": "Verstappen"}, FILE_NAME, tmp_path)

    assert not (tmp_path / "2026_11_15" / FILE_NAME).exists()

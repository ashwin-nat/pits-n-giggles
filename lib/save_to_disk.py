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
# pylint: skip-file

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import json
import os
from datetime import datetime
from pathlib import Path

import aiofiles

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

async def save_json_to_file(
    data: dict,
    filename: str,
    session_dir: Path
) -> Path:
    """
    Saves the given dictionary as a JSON file in <session_dir>/<YYYY_MM_DD>/.

    Args:
        data (dict): The data to save.
        filename (str): Name of the file (e.g., "race.json").
        session_dir (Path): The sessions folder. Created if missing.

    Returns:
        Path: The full path to the saved JSON file.
    """
    dest_dir = session_dir / datetime.now().strftime("%Y_%m_%d")
    dest_dir.mkdir(parents=True, exist_ok=True)

    file_path = dest_dir / filename
    # Write here, then rename atomically -- a reader must never see a truncated file_path.
    tmp_path = file_path.with_name(file_path.name + ".tmp")
    json_str = json.dumps(data, separators=(",", ":"))
    async with aiofiles.open(tmp_path, mode='w', encoding='utf-8') as json_file:
        await json_file.write(json_str)
    os.replace(tmp_path, file_path)

    return file_path

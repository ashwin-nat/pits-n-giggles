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
# Tests for the pure parts of apps.backend.state_mgmt_layer.save_request (stem, session data entry).
# build_save_request() itself snapshots a live SessionState, so its gating-table rows wait for the
# state test infrastructure.

import json
import os
import sys
from datetime import datetime
from pathlib import Path

import allure
import pytest

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

from apps.backend.state_mgmt_layer.save_request import (SaveReason, SaveRequest, build_stem, claim_stem, release_claim)

# ----------------------------------------------------------------------------------------------------------------------

NOW = datetime(2026, 10, 21, 19, 59, 31)

pytestmark = [allure.feature("Save request")]


@allure.story("Naming")
@pytest.mark.parametrize("reason, expected", [
    (SaveReason.AUTO, "Race_Mexico_2026_10_21_19_59_31"),
    (SaveReason.MANUAL, "Race_Mexico_Manual_2026_10_21_19_59_31"),
    (SaveReason.JUST_IN_CASE, "Race_Mexico_Just_in_case_2026_10_21_19_59_31"),
])
@allure.title("The stem of a {reason} save is {expected}")
def test_build_stem(reason, expected):
    """Builds a stem for each save reason. Expected: the reason's token, if any, sits before the timestamp."""
    assert build_stem("Race_Mexico_", reason, NOW) == expected


@allure.story("Debug reason")
@allure.title("An auto save has a descriptive debug reason")
def test_debug_reason_auto_is_descriptive():
    """Expected: an auto save's reason names the final classification."""
    assert SaveReason.AUTO.debug_reason == "Auto-save after final classification"


@allure.story("Debug reason")
@allure.title("Manual and just-in-case debug reasons match the loose files")
def test_debug_reason_matches_loose_file_values():
    """Expected: the same reason strings the separate-files saves write."""
    assert SaveReason.MANUAL.debug_reason == "Manual"
    assert SaveReason.JUST_IN_CASE.debug_reason == "Just_in_case"


def _request(session_data, lap_telemetry_args=None):
    return SaveRequest(
        stem="Race_Mexico_Manual_2026_10_21_19_59_31",
        dest_path=Path("data/2026_10_21/telemetry/x.pngt"),
        reason=SaveReason.MANUAL,
        session_uid=1,
        session_data=session_data,
        lap_telemetry_args=lap_telemetry_args,
    )


@allure.story("Session data entry")
@allure.title("The session data entry is named after the stem and compact")
def test_session_data_entry_is_named_after_stem_and_compact():
    """Expected: <stem>.json under session_data/, holding the JSON with no whitespace."""
    data = {"a": [1, 2], "debug": {"reason": "Manual"}}
    entry = _request(data).session_data_entry()

    assert entry.file_name == "Race_Mexico_Manual_2026_10_21_19_59_31.json"
    assert entry.entry_name == "session_data/Race_Mexico_Manual_2026_10_21_19_59_31.json"
    assert entry.payload == json.dumps(data, separators=(",", ":")).encode("utf-8")


@allure.story("Log text")
@pytest.mark.parametrize("has_lap_telemetry, expected", [
    (False, "lap_telemetry=False"),
    (True, "lap_telemetry=True"),
])
@allure.title("A request describes itself as {expected}")
def test_str(has_lap_telemetry, expected):
    """Expected: the log text says whether lap telemetry goes in beside the session data."""
    assert str(_request({"a": 1}, ("args",) if has_lap_telemetry else None)) == expected


@allure.story("Unique file names")
@allure.title("Claims in the same second get different stems")
def test_claim_stem_never_hands_out_the_same_container_twice(tmp_path):
    """Claims three stems at one instant. Expected: each is a second later than the last."""
    first = claim_stem("Race_Mexico_", SaveReason.MANUAL, NOW, tmp_path)
    second = claim_stem("Race_Mexico_", SaveReason.MANUAL, NOW, tmp_path)
    third = claim_stem("Race_Mexico_", SaveReason.MANUAL, NOW, tmp_path)

    assert first == "Race_Mexico_Manual_2026_10_21_19_59_31"
    assert second == "Race_Mexico_Manual_2026_10_21_19_59_32"
    assert third == "Race_Mexico_Manual_2026_10_21_19_59_33"


@allure.story("Unique file names")
@allure.title("A claim skips a container already on disk")
def test_claim_stem_skips_a_container_already_on_disk(tmp_path):
    """Expected: the stem moves a second past the existing .pngt."""
    (tmp_path / "Race_Mexico_2026_10_21_19_59_31.pngt").write_bytes(b"")

    assert claim_stem("Race_Mexico_", SaveReason.AUTO, NOW, tmp_path) == "Race_Mexico_2026_10_21_19_59_32"


@allure.story("Unique file names")
@allure.title("A released claim can be claimed again")
def test_released_claim_can_be_claimed_again(tmp_path):
    """Expected: the same stem after release_claim()."""
    first = claim_stem("Race_Mexico_", SaveReason.MANUAL, NOW, tmp_path)
    release_claim(tmp_path / f"{first}.pngt")

    assert claim_stem("Race_Mexico_", SaveReason.MANUAL, NOW, tmp_path) == first

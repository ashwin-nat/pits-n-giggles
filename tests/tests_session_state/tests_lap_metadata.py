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

"""Lap metadata: the fields that hold for a whole lap (tyres, ERS harvest limit, overtake mode), as a save writes them.

The packets carry the car's state right now, which near the line, past the flag and after a flashback can be another
lap's. Every test sends every field and checks every lap in full. To cover a new field, add it to A, B and C, to
_send(), and to _stored() if some games don't have it.
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from dataclasses import asdict
from typing import Any, Dict, List, Optional

import allure
import pytest

from apps.backend.state_mgmt_layer.intf import StreamOverlayData
from lib.f1_types import (CarStatusData, LapData, PacketSessionData,
                          SessionType24, VisualTyreCompound)

from .harness import (FLYING, FP, GARAGE, IN_LAP, LAP_TRACK_LENGTHS, ON_TRACK,
                      OUT_LAP, QUALI, RACE, PlayerCar, title)
from .packet_helpers import (ALL_FORMATS, FIRST_HARD_IDX, FIRST_MEDIUM_IDX,
                             FIRST_SOFT_IDX, TYRE_SET_ALLOCATION, classified,
                             lap_time)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

FormulaType = PacketSessionData.FormulaType
Fields = Dict[str, Any]

# Every formula on the 2026 game, and one F1 and one other formula on each older game
GAMES = [(2026, formula) for formula in FormulaType.declared_members()] + [
    (packet_format, formula) for packet_format in ALL_FORMATS if packet_format < 2026
    for formula in (FormulaType.F1_MODERN, FormulaType.F2)]

pytestmark = [allure.feature("Lap metadata"),
              pytest.mark.parametrize("packet_format, formula", GAMES, indirect=["packet_format"])]

# Three laps' fields, as LapMetadata has them. A and C both differ from B in every field
A = {"tyre_compound": "Soft", "tyre_laps": 7, "ers_harvest_limit_j": 8.5e6, "overtake_active": True}
B = {"tyre_compound": "Medium", "tyre_laps": 2, "ers_harvest_limit_j": 8.0e6, "overtake_active": False}
C = {"tyre_compound": "Hard", "tyre_laps": 0, "ers_harvest_limit_j": 5.5e6, "overtake_active": True}
# The rest of LapMetadata, tested elsewhere
OTHER_FIELDS = {"lap_number", "lap_time_ms", "valid", "pit_in_lap", "pit_out_lap", "sector_ends_ms", "standing_start"}
COMPOUNDS = {str(compound): compound for compound in (VisualTyreCompound.SOFT, VisualTyreCompound.MEDIUM,
                                                      VisualTyreCompound.HARD)}
SET_IDS = {"Soft": FIRST_SOFT_IDX, "Medium": FIRST_MEDIUM_IDX, "Hard": FIRST_HARD_IDX}
OVERLAY, SESSION_SAVE = "stream overlay", "session save"
# What each output has for a lap's tyres. Only the overlay has the set ID
TYRE_KEYS = {OVERLAY: ("visual-tyre-compound", "actual-tyre-compound", "tyre-age-laps", "tyre-set-id"),
             SESSION_SAVE: ("visual-tyre-compound", "actual-tyre-compound", "tyres-age-laps")}

# ------------------------- HELPERS ------------------------------------------------------------------------------------

async def _send(car: PlayerCar, fields: Fields) -> None:
    """Every packet that carries one of the fields, and the fitted set. Only the 2026 game has CAR_TELEMETRY_2."""
    await car.car_damage(wear=5.0)
    await car.tyre_sets(SET_IDS[fields["tyre_compound"]])
    await car.car_status(fuel=50.0, compound=COMPOUNDS[fields["tyre_compound"]], tyre_age=fields["tyre_laps"],
                         harvest_limit_mj=fields["ers_harvest_limit_j"] / 1e6)
    if car.packets.packet_format >= 2026:
        await car.overtake(fields["overtake_active"])


def _stored(car: PlayerCar, fields: Fields, sector_1_seen: bool = True) -> Fields:
    """What a save has for a lap driven on fields. Only F1_26 has overtake mode and a harvest limit that changes: other
    F1 cars have a fixed limit, and other formulas none. Overtake mode is unknown if sector 1 wasn't seen."""
    if car.formula == FormulaType.F1_26:
        return fields if sector_1_seen else {**fields, "overtake_active": None}
    limit = CarStatusData.MAX_MGUK_HARV_PER_LAP if car.formula.is_f1() else None
    return {**fields, "ers_harvest_limit_j": limit, "overtake_active": None}


def _saved(car: PlayerCar) -> Dict[int, Fields]:
    """Every lap's fields as a save would write them, the lap in progress included. All of LapMetadata except
    OTHER_FIELDS, so a new field fails the tests until it is in A, B and C, or in OTHER_FIELDS."""
    export = car.driver.exportTelemetry()
    laps = [*export.completed_laps, *([export.in_progress_lap] if export.in_progress_lap else [])]
    return {lap.metadata.lap_number: {field: value for field, value in asdict(lap.metadata).items()
                                      if field not in OTHER_FIELDS} for lap in laps}


def _saved_limits(car: PlayerCar) -> Dict[int, Optional[float]]:
    """Each completed lap's harvest limit in the session save, which has it too."""
    return {lap["lap-number"]: lap["ers-stats"]["ers-harv-limit-mguk-j"]
            for lap in car.driver.toJSON()["per-lap-info"]}


def _tyres(car: PlayerCar, output: str) -> Dict[int, List[Any]]:
    """Each lap's TYRE_KEYS in output: the stream overlay's lap time history, or the session save's per-lap-info."""
    if output == OVERLAY:
        laps = StreamOverlayData(car.state).toJSON()["lap-time-history"]["lap-time-history-data"]
        rows = {lap["lap-number"]: lap["tyre-set-info"] for lap in laps if lap["tyre-set-info"]}
    else:
        rows = {lap["lap-number"]: lap["car-status-data"] for lap in car.driver.toJSON()["per-lap-info"]}
    return {lap: [row[key] for key in TYRE_KEYS[output]] for lap, row in rows.items()}


def _output_tyres(fields: Fields, output: str) -> List[Any]:
    """What output should have in TYRE_KEYS for a lap driven on fields."""
    set_id = SET_IDS[fields["tyre_compound"]]
    actual, visual = TYRE_SET_ALLOCATION[set_id]
    return [str(visual), str(actual), fields["tyre_laps"], set_id][:len(TYRE_KEYS[output])]


async def _session_history(car: PlayerCar, num_laps: int) -> None:
    """The player's SESSION_HISTORY, with num_laps finished laps."""
    await car.manager.inject(car.packets.session_history(
        car_idx=0, laps=[lap_time(90000 + lap, valid=True) for lap in range(num_laps)], session_uid=car.session_uid,
        best_lap=1))


async def _drive_lap(car: PlayerCar, lap: int, fields: Fields, *, first: Optional[Fields] = None,
                     last: Optional[Fields] = None) -> None:
    """A lap on fields, up to 10 m before its line. first is sent instead in its first 130 m, and last in its last
    50 m."""
    length = LAP_TRACK_LENGTHS[car.track]
    for distance, sent in ((1.0, first or fields), (130.0, first or fields), (200.0, fields), (length / 2, fields),
                           (length - 100.0, fields), (length - 50.0, last or fields)):
        await car.drive(ON_TRACK, lap, distance)
        await _send(car, sent)
    await car.drive(ON_TRACK, lap, length - 10.0)


async def _classify(car: PlayerCar, num_laps: int) -> None:
    """The final classification, with num_laps laps."""
    with allure.step(f"{num_laps} laps classified"):
        await car.manager.inject(car.packets.final_classification(classified(position=1, num_laps=num_laps),
                                                                  session_uid=car.session_uid))

# ------------------------- NEAR THE LINE ------------------------------------------------------------------------------

@allure.story("Near the line")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("change", ["before", "after"])
@title("Each lap keeps its own fields when they change {change} the line, {formula.name}")
async def test_fields_change_near_the_line(player_car: PlayerCar, session: SessionType24, formula: FormulaType,
                                           change: str) -> None:
    """Race. Three laps, each on its own fields. The next lap's come 50 m before the line, or more than 130 m after it.

    Before: tyres with the pit box before the line (f1_25_sp_aus_5lap_1stop, set from overall frame 11342, line at
    11897), and overtake mode at its activation line. After: tyres with the box after it (f1_25_sp_imola_5lap_1stop,
    line at 16809, set from 17335), the harvest limit (f1_26_sp_race_austria_backmarker_incidents, 8826), overtake mode
    at Spa and AI cars' tyre age.

    Expected: every lap has its own, in a save made just before the line too."""
    before = change == "before"
    await player_car.session(session, formula)
    await _drive_lap(player_car, 1, A, last=B if before else None)
    await _drive_lap(player_car, 2, B, first=None if before else A, last=C if before else None)
    assert _saved(player_car) == {1: _stored(player_car, A), 2: _stored(player_car, B)}

    await _drive_lap(player_car, 3, C, first=None if before else B)
    assert _saved(player_car) == {lap: _stored(player_car, fields) for lap, fields in ((1, A), (2, B), (3, C))}

@allure.story("Near the line")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("A flying lap doesn't keep the out lap's fields, {formula.name}")
async def test_out_lap_to_flying_lap(player_car: PlayerCar, session: SessionType24, formula: FormulaType) -> None:
    """Practice or quali. The out lap is driven through all three sectors at negative distances, as in
    f1_26_sp_career_fp_singapore. The flying lap after it has the same lap number and other fields.

    Expected: lap 1 has the flying lap's."""
    length = LAP_TRACK_LENGTHS[player_car.track]
    with allure.step("Out lap"):
        await player_car.session(session, formula)
        for distance in (100.0 - length, -length / 2, -100.0):
            await player_car.drive(OUT_LAP, 1, distance)
            await _send(player_car, A)
    with allure.step("Flying lap on other fields"):
        for distance in (1.0, length / 2, length - 100.0):
            await player_car.drive(FLYING, 1, distance)
            await _send(player_car, B)
        await player_car.drive(FLYING, 2, 1.0)

    assert _saved(player_car)[1] == _stored(player_car, B)


@allure.story("Near the line")
@pytest.mark.parametrize("session", [RACE])
@title("A lap started again after the lap number fell has its new fields, {formula.name}")
async def test_lap_number_falls_by_two(player_car: PlayerCar, session: SessionType24, formula: FormulaType) -> None:
    """Race. In sector 2 of lap 4 the lap number falls to 2 with no flashback event, and lap 4 is reached again on other
    fields. Built, no recording has it.

    Expected: lap 4 has the fields it was driven on the second time."""
    await player_car.session(session, formula)
    with allure.step("Laps 2 and 3, then lap 4 into sector 2"):
        await _drive_lap(player_car, 2, B)
        await _drive_lap(player_car, 3, B)
        for distance in (1.0, LAP_TRACK_LENGTHS[player_car.track] / 2):
            await player_car.drive(ON_TRACK, 4, distance)
            await _send(player_car, A)
    with allure.step("Back to lap 2, then laps 2 to 4 on other fields"):
        for lap in (2, 3, 4):
            await _drive_lap(player_car, lap, B)
        await player_car.drive(ON_TRACK, 5, 1.0)

    assert _saved(player_car)[4] == _stored(player_car, B)

# ------------------------- GARAGE -------------------------------------------------------------------------------------

@allure.story("Garage")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("The out lap has the fields it leaves the garage with, {formula.name}")
async def test_fields_change_in_the_garage(player_car: PlayerCar, session: SessionType24, formula: FormulaType) -> None:
    """Practice or quali. An in lap ends in the garage, the fields change there, and the car leaves on the same lap
    number. In the garage it reports pit status NONE and then PITTING, and sectors 1 and 2, as cars do in
    f1_25_mp_quali_sprint_austria_spec (car 6, overall frames 0 to 2818) and f1_25_mp_fp_austria_full_spec.

    Expected: the out lap has the new ones, in the pit lane and later on."""
    length = LAP_TRACK_LENGTHS[player_car.track]
    with allure.step("In lap, then the garage on the same fields"):
        await player_car.session(session, formula)
        for distance in (1.0, length / 2):
            await player_car.drive(IN_LAP, 2, distance)
            await _send(player_car, A)
        for in_pits, sector in ((False, LapData.Sector.SECTOR1), (True, LapData.Sector.SECTOR1),
                                (True, LapData.Sector.SECTOR2)):
            await player_car.drive(GARAGE, 2, 56.9, in_pits=in_pits, sector=sector)
            await _send(player_car, A)
    with allure.step("The fields change, then out into the pit lane"):
        await _send(player_car, B)
        await player_car.drive(OUT_LAP, 2, 60.0, in_pits=True)
        await _send(player_car, B)
    assert _saved(player_car) == {2: _stored(player_car, B)}

    await player_car.drive(OUT_LAP, 2, length / 2)
    assert _saved(player_car) == {2: _stored(player_car, B)}

# ------------------------- SESSION END --------------------------------------------------------------------------------

@allure.story("Session end")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("past_the_line", [True, False])
@title("The last lap keeps its own fields when they change at the flag, past the line: {past_the_line}, {formula.name}")
async def test_fields_change_at_the_flag(player_car: PlayerCar, session: SessionType24, formula: FormulaType,
                                         past_the_line: bool) -> None:
    """Race. Lap 2 is the last. The fields change once the car is past the line, still on lap 2 and in sector 1 again, as
    for car 5 in f1_26_sp_race_suzuka_flashback_over_line, or while it is short of it, as for car 19 in
    f1_26_sp_monza_restricted_5lap (overall frame 27067). Then the final classification.

    Expected: lap 2 has its own."""
    await player_car.session(session, formula)
    await _drive_lap(player_car, 1, A)
    await _drive_lap(player_car, 2, B)
    if past_the_line:
        await player_car.drive(ON_TRACK, 2, 1.0)
    await _send(player_car, C)
    await _classify(player_car, 2)

    expected = {1: _stored(player_car, A), 2: _stored(player_car, B)}
    assert _saved(player_car) == expected
    assert _saved_limits(player_car) == {lap: fields["ers_harvest_limit_j"] for lap, fields in expected.items()}


@allure.story("Session end")
@pytest.mark.parametrize("session", [FP])
@title("A session fast-forward doesn't carry the cut off lap's fields over, {formula.name}")
async def test_session_fast_forward(player_car: PlayerCar, session: SessionType24, formula: FormulaType) -> None:
    """Practice. The session is skipped to its end in sector 2 of lap 4: the car jumps to lap 10, also in sector 2,
    without reaching the line.

    Expected: lap 10 has the fields sent on it, and no overtake mode."""
    middle = LAP_TRACK_LENGTHS[player_car.track] / 2
    await player_car.session(session, formula)
    for lap, distance, fields in ((4, 1.0, A), (4, middle, A), (10, middle + 1.0, B), (10, middle + 2.0, B)):
        await player_car.drive(FLYING, lap, distance)
        await _send(player_car, fields)

    assert _saved(player_car)[10] == _stored(player_car, B, sector_1_seen=False)

# ------------------------- FLASHBACKS ---------------------------------------------------------------------------------

@allure.story("Flashbacks")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("ends_at", ["line", "flag"])
@title("A flashback over the line keeps the redone lap's fields and drops the undone lap's, ended at the {ends_at}, "
       "{formula.name}")
async def test_flashback_over_the_line(player_car: PlayerCar, session: SessionType24, formula: FormulaType,
                                       ends_at: str) -> None:
    """Race. The fields change before the end of lap 2, and lap 3 is driven into sector 2. A flashback lands in sector 3
    of lap 2, where the game still sends lap 3's, as it does the harvest limit in
    f1_26_sp_race_austria_backmarker_incidents (overall frame 8917, car 1). Lap 3 is then redone on other fields, as when
    a stop is redone on another compound (f1_25_sp_aus_5lap_1stop_flashback, 11491 to 12796, redoes it on the same one).
    It is driven to the line, or the race is classified early on it.

    Expected: lap 2 has its own throughout, and lap 3 the redone ones."""
    length = LAP_TRACK_LENGTHS[player_car.track]
    with allure.step("Lap 2 on its own fields, lap 3's sent before its line, then lap 3 into sector 2"):
        await player_car.session(session, formula)
        await _drive_lap(player_car, 2, A, last=B)
        for distance in (1.0, length / 2):
            await player_car.drive(ON_TRACK, 3, distance)
            await _send(player_car, B)
    assert _saved(player_car) == {2: _stored(player_car, A), 3: _stored(player_car, B)}

    with allure.step("Flashback to 100 m before the end of lap 2, then over the line again"):
        await player_car.flashback(ON_TRACK, 2, length - 100.0)
        await _send(player_car, B)
        assert _saved(player_car) == {2: _stored(player_car, A)}
        await _send(player_car, C)
        await player_car.drive(ON_TRACK, 3, 1.0)
        await _send(player_car, C)
    redone = {2: _stored(player_car, A), 3: _stored(player_car, C)}
    assert _saved(player_car) == redone

    with allure.step(f"Lap 3 redone, up to the {ends_at}"):
        if ends_at == "line":
            await _drive_lap(player_car, 3, C, last=B)
            await player_car.drive(ON_TRACK, 4, 1.0)
        else:
            await _classify(player_car, 3)
    assert {lap: fields for lap, fields in _saved(player_car).items() if lap < 4} == redone


@allure.story("Flashbacks")
@pytest.mark.parametrize("session", [RACE])
@title("A flashback into sector 1 takes the redone sector's fields, {formula.name}")
async def test_flashback_into_sector_1(player_car: PlayerCar, session: SessionType24, formula: FormulaType) -> None:
    """Race. Lap 2 is driven into sector 2. A flashback lands in its sector 1, which is redone on other fields, as when a
    stop just after the line is redone on another compound. Built, no recording has it.

    Expected: lap 2 has the redone ones."""
    length = LAP_TRACK_LENGTHS[player_car.track]
    await player_car.session(session, formula)
    for distance in (1.0, 100.0, length / 2):
        await player_car.drive(ON_TRACK, 2, distance)
        await _send(player_car, B)
    with allure.step("Flashback to 100 m, then the lap driven to the end"):
        await player_car.flashback(ON_TRACK, 2, 100.0)
        await _send(player_car, A)
        await player_car.drive(ON_TRACK, 2, length / 2, length - 100.0)
        await player_car.drive(ON_TRACK, 3, 1.0)

    assert _saved(player_car)[2] == _stored(player_car, A)


@allure.story("Flashbacks")
@pytest.mark.parametrize("session", [RACE])
@title("A flashback into sector 3 of the last lap keeps its fields past the flag, {formula.name}")
async def test_flashback_on_the_last_lap(player_car: PlayerCar, session: SessionType24, formula: FormulaType) -> None:
    """Race. Lap 2 is the last. A flashback lands in its sector 3, then the car crosses the line, still on lap 2 and in
    sector 1 again, and the fields change. Then the final classification. Built, no recording has it.

    Expected: lap 2 has its own."""
    length = LAP_TRACK_LENGTHS[player_car.track]
    await player_car.session(session, formula)
    await _drive_lap(player_car, 2, B)
    with allure.step("Flashback to 100 m before the line, then past it on other fields"):
        await player_car.flashback(ON_TRACK, 2, length - 100.0)
        await _send(player_car, B)
        await player_car.drive(ON_TRACK, 2, length - 10.0, 1.0)
        await _send(player_car, C)
    await _classify(player_car, 2)

    assert _saved(player_car) == {2: _stored(player_car, B)}


@allure.story("Flashbacks")
@pytest.mark.parametrize("session", [FP, QUALI])
@title("An out lap after a flashback into the garage has its own fields, {formula.name}")
async def test_flashback_into_the_garage(player_car: PlayerCar, session: SessionType24, formula: FormulaType) -> None:
    """Practice or quali. A flashback from sector 2 lands in the garage, also in sector 2. The fields change there, and the
    car leaves on the same lap number. Built, no recording has it.

    Expected: the out lap has the new ones."""
    length = LAP_TRACK_LENGTHS[player_car.track]
    await player_car.session(session, formula)
    for distance in (1.0, length / 2):
        await player_car.drive(FLYING, 2, distance)
        await _send(player_car, A)
    with allure.step("Flashback into the garage, where the fields change"):
        await player_car.flashback(GARAGE, 2, 56.9, in_pits=True, sector=LapData.Sector.SECTOR2)
        await _send(player_car, B)
    with allure.step("Out lap"):
        for distance in (60.0, length / 2):
            await player_car.drive(OUT_LAP, 2, distance)
            await _send(player_car, B)

    assert _saved(player_car) == {2: _stored(player_car, B)}

# ------------------------- STREAM OVERLAY AND SESSION SAVE ------------------------------------------------------------

@allure.story("Stream overlay and session save")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("change", ["before", "after"])
@pytest.mark.parametrize("output", [OVERLAY, SESSION_SAVE])
@title("Each lap in the {output} has its own tyres when they change {change} the line, {formula.name}")
async def test_output_tyres_change_near_the_line(player_car: PlayerCar, session: SessionType24, formula: FormulaType,
                                                 change: str, output: str) -> None:
    """Race. Two laps, each on its own tyres, and a third started. The next lap's come 50 m before the line, or more than
    130 m after it.

    Before: the pit box is before the line (f1_25_sp_aus_5lap_1stop, set from overall frame 11342, line at 11897). After:
    the box is after it (f1_25_sp_imola_5lap_1stop, line at 16809, set from 17335).

    Expected: laps 1 and 2 have the tyres they were driven on."""
    before = change == "before"
    await player_car.session(session, formula)
    await _drive_lap(player_car, 1, A, last=B if before else None)
    await _drive_lap(player_car, 2, B, first=None if before else A, last=C if before else None)
    await player_car.drive(ON_TRACK, 3, 1.0)
    await _session_history(player_car, 2)

    assert _tyres(player_car, output) == {1: _output_tyres(A, output), 2: _output_tyres(B, output)}


@allure.story("Stream overlay and session save")
@pytest.mark.parametrize("session", [RACE])
@pytest.mark.parametrize("output", [OVERLAY, SESSION_SAVE])
@title("The last lap in the {output} has the tyre age it was driven on, {formula.name}")
async def test_output_last_lap_tyre_age(player_car: PlayerCar, session: SessionType24, formula: FormulaType,
                                        output: str) -> None:
    """Race. Lap 2 is the last. Past the line, still on lap 2, the game sends an age one higher, then the final
    classification, as for all 20 cars in f1_25_sp_aus_5lap_1stop.

    Expected: lap 2 has the age it was driven on."""
    lap_1 = {**B, "tyre_laps": 1}
    await player_car.session(session, formula)
    await _drive_lap(player_car, 1, lap_1)
    await _drive_lap(player_car, 2, B)
    await player_car.drive(ON_TRACK, 2, 1.0)
    await _send(player_car, {**B, "tyre_laps": 3})
    await _classify(player_car, 2)
    await _session_history(player_car, 2)

    assert _tyres(player_car, output) == {1: _output_tyres(lap_1, output), 2: _output_tyres(B, output)}

# ------------------------- NOT SEEN IN SECTOR 1 -----------------------------------------------------------------------

@allure.story("Sector 1 not seen")
@pytest.mark.parametrize("session", [RACE])
@title("A lap joined after sector 1 has the current fields, {formula.name}")
async def test_lap_joined_after_sector_1(player_car: PlayerCar, session: SessionType24, formula: FormulaType) -> None:
    """Race. Recording starts in sector 2 of lap 3.

    Expected: lap 3 has the fields sent on it, and no overtake mode. The stream overlay has the car's
    current tyres while it is driven. Once it is done, the overlay and the session save have its end-of-lap ones."""
    length = LAP_TRACK_LENGTHS[player_car.track]
    await player_car.session(session, formula)
    for distance in (length / 2, length - 100.0):
        await player_car.drive(ON_TRACK, 3, distance)
        await _send(player_car, A)
    await _session_history(player_car, 3)
    assert _tyres(player_car, OVERLAY) == {3: _output_tyres(A, OVERLAY)}, "lap 3 in progress"
    await player_car.drive(ON_TRACK, 4, 1.0)

    assert _saved(player_car)[3] == _stored(player_car, A, sector_1_seen=False)
    for output in (OVERLAY, SESSION_SAVE):
        assert _tyres(player_car, output) == {3: _output_tyres(A, output)}


@allure.story("Sector 1 not seen")
@pytest.mark.parametrize("session", [RACE])
@title("A flashback into a lap that was never recorded doesn't give it the later lap's fields, {formula.name}")
async def test_flashback_into_an_unrecorded_lap(player_car: PlayerCar, session: SessionType24,
                                                formula: FormulaType) -> None:
    """Race. Recording starts in sector 1 of lap 3. A flashback lands in sector 3 of lap 2, and the car crosses the line
    again.

    Expected: lap 2 has the fields sent on it, and no overtake mode."""
    with allure.step("Recording starts in sector 1 of lap 3"):
        await player_car.session(session, formula)
        await player_car.drive(ON_TRACK, 3, 1.0)
        await _send(player_car, A)

    length = LAP_TRACK_LENGTHS[player_car.track]
    with allure.step("Flashback to 100 m before the end of lap 2"):
        await player_car.flashback(ON_TRACK, 2, length - 100.0, after=player_car.lap_data()[-1])

    with allure.step("Lap 2 driven over the line on other fields"):
        await _send(player_car, B)
        await player_car.drive(ON_TRACK, 2, length - 50.0)
        await player_car.drive(ON_TRACK, 3, 1.0)

    assert _saved(player_car)[2] == _stored(player_car, B, sector_1_seen=False)

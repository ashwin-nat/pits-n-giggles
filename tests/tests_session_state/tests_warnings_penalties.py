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

"""Warning and penalty history: LAP_DATA carries only running counts, and each change of one becomes a history entry with
where on the lap the car was."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Dict, List, Tuple

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from apps.backend.state_mgmt_layer.data_per_driver import WarningPenaltyEntry
from lib.f1_types import LapData, TrackID

from .harness import LAP_TRACK_LENGTHS, RACE, InjectingTelemetryManager, flashback
from .packet_helpers import ALL_FORMATS, Packets, ai, car, player

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

UID = 100
EntryType = WarningPenaltyEntry.EntryType
SECTOR1, SECTOR3 = LapData.Sector.SECTOR1, LapData.Sector.SECTOR3

ENTRY_TYPES = [entry_type.name for entry_type in EntryType]

pytestmark = [allure.feature("Warnings and penalties"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

@pytest.fixture(autouse=True)
async def race(manager: InjectingTelemetryManager, packets: Packets, track: TrackID) -> None:
    """A race on track with the player on car 0 and an AI on car 1. No LAP_DATA yet."""
    with allure.step(f"Race at {track.name}"):
        await manager.inject(packets.session(session_uid=UID, session_type=RACE.name, track=track, total_laps=20,
                                             track_length=LAP_TRACK_LENGTHS[track]))
        await manager.inject(packets.participants(player("Player"), ai("AI"), session_uid=UID))


def lap_data_counts(entry_type: str, count: int) -> Dict[str, int]:
    """The car() arguments for a car with count warnings or penalties of entry_type, and none of the others."""
    return {
        # The game's total includes the corner cutting warnings. What's left over is the other warnings
        "CORNER_CUTTING_WARNING": {"total_warnings": count, "corner_cutting_warnings": count},
        "OTHER_WARNING": {"total_warnings": count, "corner_cutting_warnings": 0},
        "DT_PENALTY": {"unserved_drive_throughs": count},
        "SG_PENALTY": {"unserved_stop_gos": count},
        "TIME_PENALTY": {"penalties_s": count},
    }[entry_type]


def changes(state: SessionState, index: int = 0) -> List[Tuple[EntryType, int, int]]:
    """A car's history, oldest first, as (type, old value, new value)."""
    return [(entry.m_entry_type, entry.m_old_value, entry.m_new_value)
            for entry in state.m_driver_data[index].m_warning_penalty_history.getEntries()]

# ------------------------- COUNT CHANGES ------------------------------------------------------------------------------

@allure.story("Count changes")
@pytest.mark.parametrize("entry_type", ENTRY_TYPES)
@allure.title("{entry_type}: each change is one entry ({track.name}, {packet_format})")
async def test_each_change_is_one_entry(manager: InjectingTelemetryManager, packets: Packets, state: SessionState,
                                        track: TrackID, entry_type: str) -> None:
    """Race. One count goes 0, 1, 1, 2, 1 over five LAP_DATA, the last two on lap 3. f1_25_mp_spec_race_austrailia has
    car 1's unserved stop-gos going 1, 2, 1 like this. The scanned recordings have no drive-through, so that one is
    built the same way.

    Expected: three entries of that type only, 0 to 1, 1 to 2 and 2 to 1, each with the lap, sector, distance and lap
    percentage of the LAP_DATA it changed on. The repeated count adds nothing."""
    length = LAP_TRACK_LENGTHS[track]
    for count, lap, distance, sector in ((0, 2, 100.0, SECTOR1), (1, 2, length * 0.75, SECTOR3),
                                         (1, 2, length * 0.8, SECTOR3), (2, 3, length * 0.25, SECTOR1),
                                         (1, 3, length * 0.875, SECTOR3)):
        with allure.step(f"{entry_type} count {count}: lap {lap} at {distance} m"):
            await manager.inject(packets.lap(car(0, lap=lap, lap_distance=distance, sector=sector,
                                                 **lap_data_counts(entry_type, count)), session_uid=UID))

    kind = EntryType[entry_type]
    with allure.step("One entry per change"):
        assert changes(state) == [(kind, 0, 1), (kind, 1, 2), (kind, 2, 1)]
    entries = state.m_driver_data[0].m_warning_penalty_history.getEntries()
    with allure.step("Each entry is placed where its count changed"):
        assert [(entry.m_lap_number, entry.m_sector_number) for entry in entries] == [(2, SECTOR3), (3, SECTOR1),
                                                                                      (3, SECTOR3)]
        assert [entry.m_distance_from_start for entry in entries] == pytest.approx(
            [length * 0.75, length * 0.25, length * 0.875])
        assert [entry.m_lap_progress_percent for entry in entries] == pytest.approx([75.0, 25.0, 87.5])


@allure.story("Count changes")
@allure.title("A warning that brings a time penalty is two entries ({track.name}, {packet_format})")
async def test_warning_and_penalty_on_one_frame(manager: InjectingTelemetryManager, packets: Packets,
                                                state: SessionState) -> None:
    """Race. The AI has 2 corner cutting warnings and 1 other. The third cut brings a 3 s penalty on the same LAP_DATA,
    as car 3 has at overall frame 20380 of f1_26_mp_austria_race. The player has nothing throughout.

    Expected: the AI gets a corner cutting entry (2 to 3) and a time penalty entry (0 to 3). The other warnings, still
    1, get none, and neither does the player."""
    with allure.step("The AI builds up 2 corner cutting warnings and 1 other"):
        await manager.inject(packets.lap(car(0, lap=3, lap_distance=100.0), car(1, lap=3, lap_distance=90.0),
                                         session_uid=UID))
        await manager.inject(packets.lap(
            car(0, lap=3, lap_distance=200.0),
            car(1, lap=3, lap_distance=190.0, corner_cutting_warnings=2, total_warnings=3), session_uid=UID))
    before = len(changes(state, index=1))
    with allure.step("The AI's third cut brings a 3 s penalty"):
        await manager.inject(packets.lap(
            car(0, lap=3, lap_distance=300.0),
            car(1, lap=3, lap_distance=290.0, corner_cutting_warnings=3, total_warnings=4, penalties_s=3),
            session_uid=UID))

    with allure.step("Two new entries for the AI, none for the player"):
        assert changes(state, index=1)[before:] == [(EntryType.CORNER_CUTTING_WARNING, 2, 3),
                                                    (EntryType.TIME_PENALTY, 0, 3)]
        assert not changes(state, index=0)


@allure.story("Count changes")
@allure.title("A warning that changes type without changing the total is two entries ({track.name}, {packet_format})")
async def test_corner_cutting_count_changes_alone(manager: InjectingTelemetryManager, packets: Packets,
                                                  state: SessionState) -> None:
    """Race. The player has 1 corner cutting warning and 1 other, then 2 corner cutting ones and the same total of 2.
    No known recording has this; the sequence is built, because every other scenario changes the total too.

    Expected: a corner cutting entry (1 to 2) and an other warning entry (1 to 0)."""
    with allure.step("1 corner cutting warning and 1 other"):
        await manager.inject(packets.lap(
            car(0, lap=3, lap_distance=100.0, corner_cutting_warnings=1, total_warnings=2), session_uid=UID))
    before = len(changes(state))
    with allure.step("2 corner cutting warnings, same total"):
        await manager.inject(packets.lap(
            car(0, lap=3, lap_distance=200.0, corner_cutting_warnings=2, total_warnings=2), session_uid=UID))

    with allure.step("One entry for each type"):
        assert changes(state)[before:] == [(EntryType.CORNER_CUTTING_WARNING, 1, 2), (EntryType.OTHER_WARNING, 1, 0)]

# ------------------------- MID-SESSION JOIN ---------------------------------------------------------------------------

@allure.story("Joining mid-session")
@pytest.mark.parametrize("entry_type", ENTRY_TYPES)
@allure.title("{entry_type}: a count already there on the first packet is kept ({track.name}, {packet_format})")
async def test_first_packet_with_a_count(manager: InjectingTelemetryManager, packets: Packets, state: SessionState,
                                         track: TrackID, entry_type: str) -> None:
    """Race, joined on lap 5. The first LAP_DATA already has 3 of one count for the player and nothing for the AI, and
    the second is the same. f1_25_sp_qatar_partial joins like this on lap 24: car 20's first LAP_DATA, at overall frame
    42425, already has warnings and penalties. Here each count is on its own.

    Expected: one entry for the player, 0 to 3, placed where the first LAP_DATA was. None for the AI."""
    length = LAP_TRACK_LENGTHS[track]
    for fraction in (0.5, 0.625):
        with allure.step(f"{entry_type} count 3: lap 5 at {length * fraction} m"):
            await manager.inject(packets.lap(
                car(0, lap=5, lap_distance=length * fraction, sector=LapData.Sector.SECTOR2,
                    **lap_data_counts(entry_type, 3)),
                car(1, lap=5, lap_distance=100.0), session_uid=UID))

    with allure.step("One entry for the player, where the first LAP_DATA was, none for the AI"):
        assert changes(state) == [(EntryType[entry_type], 0, 3)]
        entry = state.m_driver_data[0].m_warning_penalty_history.getEntries()[0]
        assert (entry.m_lap_number, entry.m_sector_number) == (5, LapData.Sector.SECTOR2)
        assert entry.m_distance_from_start == pytest.approx(length * 0.5)
        assert entry.m_lap_progress_percent == pytest.approx(50.0)
        assert not changes(state, index=1)


@allure.story("Joining mid-session")
@allure.title("Every count on the first packet, in entry order ({track.name}, {packet_format})")
async def test_first_packet_with_every_count(manager: InjectingTelemetryManager, packets: Packets,
                                             state: SessionState) -> None:
    """Race, joined on lap 24. The player's first LAP_DATA has 3 corner cutting warnings, 1 other and 3 s of penalties,
    as car 20 has at overall frame 42425 of f1_25_sp_qatar_partial. The 2 drive-throughs and 4 stop-gos are added.

    Expected: one entry per type, all from 0, in the order the saved JSON lists them: corner cutting, other warnings,
    drive-through, stop-go, time penalty."""
    with allure.step("First LAP_DATA, with every count set"):
        await manager.inject(packets.lap(
            car(0, lap=24, lap_distance=1607.0, corner_cutting_warnings=3, total_warnings=4, penalties_s=3,
                unserved_drive_throughs=2, unserved_stop_gos=4), session_uid=UID))

    with allure.step("One entry per type, in order"):
        assert changes(state) == [(EntryType.CORNER_CUTTING_WARNING, 0, 3), (EntryType.OTHER_WARNING, 0, 1),
                                  (EntryType.DT_PENALTY, 0, 2), (EntryType.SG_PENALTY, 0, 4),
                                  (EntryType.TIME_PENALTY, 0, 3)]

# ------------------------- FLASHBACKS ---------------------------------------------------------------------------------

@allure.story("Flashbacks")
@allure.title("A penalty undone by a flashback is a second entry ({track.name}, {packet_format})")
async def test_flashback_undoes_a_penalty(manager: InjectingTelemetryManager, packets: Packets,
                                          state: SessionState, track: TrackID) -> None:
    """Race. The player gets a 3 s penalty late on lap 3 and flashes back to before it, as at overall frames 16119 and
    16180 of f1_25_sp_imola_5lap_1stop.

    Expected: the history keeps the penalty (0 to 3) and adds the drop back (3 to 0), at the landing's distance."""
    length = LAP_TRACK_LENGTHS[track]
    before, penalty, landing = length * 0.75, length * 0.875, length * 0.8
    with allure.step(f"A 3 s penalty at {penalty} m on lap 3"):
        await manager.inject(packets.lap(car(0, lap=3, lap_distance=before, sector=SECTOR3), session_uid=UID))
        await manager.inject(packets.lap(car(0, lap=3, lap_distance=penalty, sector=SECTOR3, penalties_s=3),
                                         session_uid=UID))
    with allure.step(f"Flashback to {landing} m, before the penalty"):
        await flashback(manager, packets, car(0, lap=3, lap_distance=landing, sector=SECTOR3), UID)

    with allure.step("The penalty and the drop back are both kept"):
        assert changes(state) == [(EntryType.TIME_PENALTY, 0, 3), (EntryType.TIME_PENALTY, 3, 0)]
        entries = state.m_driver_data[0].m_warning_penalty_history.getEntries()
        assert [entry.m_distance_from_start for entry in entries] == pytest.approx([penalty, landing])

# ------------------------- SAVED JSON ---------------------------------------------------------------------------------

@allure.story("Saved JSON")
@allure.title("An entry's saved JSON ({track.name}, {packet_format})")
async def test_entry_json(manager: InjectingTelemetryManager, packets: Packets, state: SessionState,
                          track: TrackID) -> None:
    """Race. The player gets a stop-go penalty three quarters into lap 2.

    Expected: the entry's JSON has the readable type and sector names the save viewer reads, and the values."""
    distance = LAP_TRACK_LENGTHS[track] * 0.75
    with allure.step(f"A stop-go penalty at {distance} m on lap 2"):
        await manager.inject(packets.lap(car(0, lap=2, lap_distance=100.0), session_uid=UID))
        await manager.inject(packets.lap(car(0, lap=2, lap_distance=distance, sector=SECTOR3, unserved_stop_gos=1),
                                         session_uid=UID))

    with allure.step("The entry's JSON"):
        entry, = state.m_driver_data[0].m_warning_penalty_history.getEntries()
        assert entry.toJSON() == {
            "entry-type": "Sg Penalty",
            "old-value": 0,
            "new-value": 1,
            "lap-number": 2,
            "sector-number": "S3",
            "distance-from-start": pytest.approx(distance),
            "lap-progress-percent": pytest.approx(75.0),
        }

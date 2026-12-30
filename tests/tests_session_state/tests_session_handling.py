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

"""Session handling scenarios: F1TelemetryHandler's session UID gate, its same-UID restart check, and the saves
they request. The packet sequences are from the test_data/ recordings: every session ends with SEND, then
SESSION_HISTORY bursts and FINAL_CLASSIFICATION, all on overall frame 0.
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import List

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from apps.backend.telemetry_layer.telemetry_handler import F1TelemetryHandler
from lib.f1_types import PacketEventData, SessionType24, TrackID

from .harness import (ALL_SESSIONS, FP, GARAGE, ON_TRACK, OUT_LAP, QUALI, RACE,
                      SAVE_FORMATS, TT, InjectingTelemetryManager, PlayerCar, SaveRecorder,
                      SaveRequestRecord, TokenRecorder, button_events, racing_status,
                      saves_finished, title)
from .packet_helpers import (ALL_FORMATS, FIRST_SOFT_IDX, CarSpec, Packets, ai, car,
                             classified, lap_time, player)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

UID, NEXT_UID = 100, 200

# The JSON and the .pngt, both requested on FINAL_CLASSIFICATION for UID 100
FINAL_SAVES = [SaveRequestRecord("final_classification", "json", UID),
               SaveRequestRecord("final_classification", "pngt", UID)]
JUST_IN_CASE_SAVES = [SaveRequestRecord("just_in_case", "json", UID),
                      SaveRequestRecord("just_in_case", "pngt", UID)]

AUTOSAVE_TRIGGERS = ["final_classification", "just_in_case"]

pytestmark = allure.feature("Session handling")

# ------------------------- HELPERS ------------------------------------------------------------------------------------

async def _session_in_progress(manager: InjectingTelemetryManager, packets: Packets, session_uid: int,
                               session: SessionType24 = RACE) -> None:
    """A session at Silverstone on session_uid: two cars, one lap in progress, a lap history for the player."""
    await manager.inject(packets.session(session_uid=session_uid, session_type=session.name,
                                         track=TrackID.Silverstone, total_laps=5, track_length=5891))
    await manager.inject(packets.participants(player("Player"), ai("Opponent"), session_uid=session_uid))
    await manager.inject(packets.lap(car(0, lap=1, lap_distance=1000, status=racing_status(session)),
                                     car(1, lap=1, lap_distance=900, status=racing_status(session)),
                                     session_uid=session_uid))
    await manager.inject(packets.session_history(car_idx=0, laps=[lap_time(92_000, valid=True)],
                                                 session_uid=session_uid))


async def _session_end(manager: InjectingTelemetryManager, packets: Packets, session_uid: int) -> None:
    """SEND, menu button events on UID 0, a SESSION_HISTORY for every car and FINAL_CLASSIFICATION, all on overall
    frame 0 (as in f1_25_mp_coop_quali_australia)."""
    await manager.inject(packets.event(PacketEventData.EventPacketType.SESSION_ENDED, None,
                                       session_uid=session_uid, overall_frame=0))
    await button_events(manager, packets, 3, session_uid=0, overall_frame=0)
    for packet in packets.session_history_burst(laps=[lap_time(92_000, valid=True)], session_uid=session_uid,
                                                overall_frame=0):
        await manager.inject(packet)
    await manager.inject(packets.final_classification(classified(position=1, num_laps=5),
                                                      classified(position=2, num_laps=5),
                                                      session_uid=session_uid, overall_frame=0))


async def _session_on_lap_1(manager: InjectingTelemetryManager, packets: Packets, session: SessionType24,
                            lap_1: CarSpec) -> None:
    """A session at Catalunya on UID 100 with only the player, at lap_1, and an untimed lap 1 in their history."""
    await manager.inject(packets.session(session_uid=UID, session_type=session.name, track=TrackID.Catalunya,
                                         total_laps=5, track_length=4664))
    await manager.inject(packets.participants(player("Player"), session_uid=UID))
    await manager.inject(packets.lap(lap_1, session_uid=UID))
    await manager.inject(packets.session_history(car_idx=0, laps=[lap_time(0, valid=True)], session_uid=UID))


async def _autosave(manager: InjectingTelemetryManager, packets: Packets, trigger: str,
                    num_laps: List[int]) -> None:
    """End UID 100 with SEND and a FINAL_CLASSIFICATION of num_laps, one entry per car, or for "just_in_case" with a
    LAP_DATA on UID 200."""
    if trigger == "just_in_case":
        await manager.inject(packets.lap(car(0, lap=1, lap_distance=10), session_uid=NEXT_UID))
        return
    await manager.inject(packets.event(PacketEventData.EventPacketType.SESSION_ENDED, None,
                                       session_uid=UID, overall_frame=0))
    await manager.inject(packets.final_classification(
        *[classified(position=index + 1, num_laps=laps) for index, laps in enumerate(num_laps)],
        session_uid=UID, overall_frame=0))


def _skipped(tokens: TokenRecorder) -> list:
    """The save-skipped tokens reported. A unified save's write also reports its own start and end."""
    return [arg for name, arg in tokens.records if name == "report_session_save_skipped_from_child"]


def _is_cleared(state: SessionState) -> bool:
    return state.m_session_info.m_session_uid is None and all(driver is None for driver in state.m_driver_data)

# ------------------------- SESSION UID CHANGE -------------------------------------------------------------------------

@allure.story("Session UID change")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("A UID change clears the state and saves the old session just in case (Race, {packet_format})")
@SAVE_FORMATS
async def test_uid_change_clears_and_saves_just_in_case(manager: InjectingTelemetryManager, packets: Packets,
                                                        state: SessionState, handler: F1TelemetryHandler,
                                                        saves: SaveRecorder, tokens: TokenRecorder) -> None:
    """Race on UID 100 with lap data and no FINAL_CLASSIFICATION, then a LAP_DATA on UID 200.

    Expected: a just-in-case JSON and .pngt are requested for UID 100, then the state is cleared for UID 200."""
    await _session_in_progress(manager, packets, UID)
    assert state.has_lap_data
    assert saves.requests == []

    await manager.inject(packets.lap(car(0, lap=1, lap_distance=10), session_uid=NEXT_UID))

    assert saves.requests == JUST_IN_CASE_SAVES
    assert _skipped(tokens) == []
    assert handler.m_last_session_uid == NEXT_UID
    assert _is_cleared(state)


@allure.story("Session UID change")
@allure.title("A UID change after FINAL_CLASSIFICATION skips the just-in-case save (Race, {packet_format})")
@SAVE_FORMATS
async def test_uid_change_after_final_classification_skips_just_in_case(
        manager: InjectingTelemetryManager, packets: Packets, state: SessionState, handler: F1TelemetryHandler,
        saves: SaveRecorder, tokens: TokenRecorder) -> None:
    """Race on UID 100 to FINAL_CLASSIFICATION, and its saves finish. Then a LAP_DATA on UID 200.

    Expected: only the final classification's saves. The state is cleared for UID 200."""
    await _session_in_progress(manager, packets, UID)
    await manager.inject(packets.final_classification(classified(position=1, num_laps=5),
                                                      classified(position=2, num_laps=5), session_uid=UID))
    assert saves.requests == FINAL_SAVES
    await saves_finished(handler)     # so no save task is running when UID 200 arrives

    await manager.inject(packets.lap(car(0, lap=1, lap_distance=10), session_uid=NEXT_UID))

    assert saves.requests == FINAL_SAVES
    assert _skipped(tokens) == []
    assert handler.m_last_session_uid == NEXT_UID
    assert all(driver is None for driver in state.m_driver_data)


@allure.story("Session UID change")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@allure.title("A SESSION_HISTORY burst on UID 0 mid-session doesn't clear it ({session}, {packet_format})")
async def test_menu_packets_on_uid_0_do_not_clear(manager: InjectingTelemetryManager, packets: Packets,
                                                  state: SessionState, handler: F1TelemetryHandler,
                                                  saves: SaveRecorder, session: SessionType24) -> None:
    """Practice, quali or race on UID 100. Then a SESSION_HISTORY for every car on UID 0, and UID 100 carries on at
    the next frame, as in every multiplayer recording (f1_25_mp_coop_race_australia at overall frame 126066).

    Expected: UID 0 is ignored by the gate, so nothing is cleared or saved."""
    await _session_in_progress(manager, packets, UID, session)
    for packet in packets.session_history_burst(laps=[lap_time(92_000, valid=True)], session_uid=0,
                                                overall_frame=manager.injected[-1].m_header.m_overallFrameIdentifier):
        await manager.inject(packet)
    await manager.inject(packets.lap(car(0, lap=1, lap_distance=1100, status=racing_status(session)),
                                     session_uid=UID))

    assert saves.requests == []
    assert handler.m_last_session_uid == UID
    assert state.m_session_info.m_session_uid == UID
    assert state.m_driver_data[0].m_packet_copies.m_packet_lap_data.m_lapDistance == 1100


@allure.story("Session UID change")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("session", ALL_SESSIONS)
# TODO: no capture has UID-0 button events mid-session (only after SEND). Check the UID 0 case against a new
# recording of a pause and menu navigation, and fix its session list and sequence to match.
@pytest.mark.parametrize("button_uid", [0, UID], ids=["UID 0", "session UID"])
@allure.title("Button events while paused don't clear the session (UID {button_uid}, {session}, {packet_format})")
async def test_button_events_while_paused_do_not_clear(manager: InjectingTelemetryManager, packets: Packets,
                                                       state: SessionState, handler: F1TelemetryHandler,
                                                       saves: SaveRecorder, session: SessionType24,
                                                       button_uid: int) -> None:
    """Any session type on UID 100. Then 4 BUTTON_STATUS events on the paused frame, on UID 0 (menus) or on UID 100
    (f1_26_sp_madring_ragequit at overall frame 161042), and UID 100 carries on at the next frame.

    Expected: nothing is cleared or saved."""
    await _session_in_progress(manager, packets, UID, session)
    paused_frame = manager.injected[-1].m_header.m_overallFrameIdentifier
    await button_events(manager, packets, 4, button_uid, paused_frame)
    await manager.inject(packets.lap(car(0, lap=1, lap_distance=1100, status=racing_status(session)),
                                     session_uid=UID))

    assert saves.requests == []
    assert handler.m_last_session_uid == UID
    assert state.m_session_info.m_session_uid == UID
    assert state.m_driver_data[0].m_packet_copies.m_packet_lap_data.m_lapDistance == 1100

# ------------------------- SAME-UID RESTART ---------------------------------------------------------------------------

@allure.story("Same-UID restart")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("session", [RACE])
@title("A race restarted on the same UID is cleared, saved just in case and recorded afresh")
@SAVE_FORMATS
async def test_same_uid_race_restart_clears_and_saves_the_aborted_start(
        player_car: PlayerCar, session: SessionType24, manager: InjectingTelemetryManager, packets: Packets,
        state: SessionState, saves: SaveRecorder) -> None:
    """Race, as in f1_25_mp_coop_race_australia: the aborted start runs to lap 3 on UID 100. Then a SESSION_HISTORY
    burst on UID 0, SEND on UID 100, button events on UID 0 and SSTA on UID 100, all on overall frame 0. The
    restarted race's LAP_DATA starts the overall frame count over.

    Expected: the restart's first LAP_DATA requests a just-in-case JSON and .pngt for UID 100 and clears the state.
    The restarted race's laps are then recorded with their own fuel (lap 1 ends at 48.254 kg, not 47.833)."""
    await player_car.session(session)
    await player_car.baseline(ON_TRACK, -20.4, fuel=49.5, wear=0.0, fitted_idx=FIRST_SOFT_IDX)
    await player_car.drive(ON_TRACK, 1, 2600.0)
    await player_car.car_status(fuel=47.833)
    await player_car.drive(ON_TRACK, 2, 1.2, 2600.0)
    await player_car.car_status(fuel=46.139)
    await player_car.drive(ON_TRACK, 3, 1.0, 1500.0)
    await manager.inject(packets.session_history(car_idx=0, laps=[lap_time(84_000, valid=True)] * 2, session_uid=UID))
    assert set(player_car.completed_laps()) == {1, 2}
    assert player_car.fuel(1) == 47.833

    with allure.step("Back to the grid: SEND, menu buttons and SSTA, on overall frame 0"):
        for packet in packets.session_history_burst(laps=[lap_time(92_000, valid=True)], session_uid=0,
                                                    overall_frame=manager.injected[-1].m_header.m_overallFrameIdentifier):
            await manager.inject(packet)
        await manager.inject(packets.event(PacketEventData.EventPacketType.SESSION_ENDED, None,
                                           session_uid=UID, overall_frame=0))
        await button_events(manager, packets, 3, session_uid=0, overall_frame=0)
        await manager.inject(packets.event(PacketEventData.EventPacketType.SESSION_STARTED, None,
                                           session_uid=UID, overall_frame=0))
    assert saves.requests == []

    packets.restart_frames()
    await player_car.drive(ON_TRACK, 1, -20.4)

    assert saves.requests == JUST_IN_CASE_SAVES
    assert _is_cleared(state)

    await player_car.session(session)
    await player_car.baseline(ON_TRACK, -20.4, fuel=49.5, wear=0.0, fitted_idx=FIRST_SOFT_IDX)
    await player_car.drive(ON_TRACK, 1, 2600.0)
    await player_car.car_status(fuel=48.254)
    await player_car.drive(ON_TRACK, 2, 0.8, 2600.0)
    await player_car.car_status(fuel=46.529)
    await player_car.drive(ON_TRACK, 3, 0.4)

    assert player_car.completed_laps() == {1: [-20.4, -20.4, 2600.0], 2: [0.8, 2600.0]}    # twice on the grid
    assert (player_car.fuel(1), player_car.fuel(2)) == (48.254, 46.529)
    assert saves.requests == JUST_IN_CASE_SAVES


@allure.story("Same-UID restart")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("session", ALL_SESSIONS)
@allure.title("A normal session end isn't taken for a restart ({session}, {packet_format})")
@SAVE_FORMATS
async def test_normal_session_end_does_not_clear_before_final_classification(
        manager: InjectingTelemetryManager, packets: Packets, state: SessionState, saves: SaveRecorder,
        session: SessionType24) -> None:
    """Any session type on UID 100. Then SEND, menu button events on UID 0, a SESSION_HISTORY for every car and
    FINAL_CLASSIFICATION, all on overall frame 0, twice over, as the game repeats them after the end.

    Expected: nothing is cleared. One final classification save is requested, with the session's data."""
    await _session_in_progress(manager, packets, UID, session)
    await _session_end(manager, packets, UID)
    await _session_end(manager, packets, UID)

    assert saves.requests == FINAL_SAVES
    assert state.m_session_info.m_session_uid == UID
    assert state.m_driver_data[0].m_packet_copies.m_packet_lap_data.m_lapDistance == 1000


@allure.story("Same-UID restart")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("session", ALL_SESSIONS)
@allure.title("A late LAP_DATA without SEND isn't a restart ({session}, {packet_format})")
async def test_late_lap_data_without_send_is_not_a_restart(manager: InjectingTelemetryManager, packets: Packets,
                                                           state: SessionState, saves: SaveRecorder,
                                                           session: SessionType24) -> None:
    """Any session type on UID 100. LAP_DATA on overall frames 1000 and 1001, then 999, a UDP packet arriving late.

    Expected: the overall frame went back, but there was no SEND, so nothing is cleared or saved."""
    await _session_in_progress(manager, packets, UID, session)
    for frame, distance in ((1000, 1100), (1001, 1110), (999, 1090)):
        await manager.inject(packets.lap(car(0, lap=1, lap_distance=distance, status=racing_status(session)),
                                         session_uid=UID, overall_frame=frame))

    assert saves.requests == []
    assert state.m_session_info.m_session_uid == UID
    assert state.m_driver_data[0].m_packet_copies.m_packet_lap_data.m_lapDistance == 1090

# ------------------------- FINAL CLASSIFICATION -----------------------------------------------------------------------

@allure.story("Final classification")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("session", ALL_SESSIONS)
@pytest.mark.parametrize("tyre_sets_seen", [False, True], ids=["no tyre sets", "tyre sets seen"])
@allure.title("FINAL_CLASSIFICATION before any LAP_DATA still saves ({session}, tyre sets seen: {tyre_sets_seen}, "
              "{packet_format})")
@SAVE_FORMATS
async def test_final_classification_before_any_lap_data(manager: InjectingTelemetryManager, packets: Packets,
                                                        state: SessionState, saves: SaveRecorder,
                                                        session: SessionType24, tyre_sets_seen: bool) -> None:
    """Any session type with SESSION and PARTICIPANTS only, as when the app starts in the session's last moments, then
    FINAL_CLASSIFICATION with 5 laps. Two cases: without and with the player's TYRE_SETS before it. (Constructed: no
    recording starts there.)

    Expected: the final classification save still works, on its lap count alone. The app saw no car on lap 5, so nothing is finalised for it,
    and no car has a speed trap reading."""
    await manager.inject(packets.session(session_uid=UID, session_type=session.name, track=TrackID.Silverstone,
                                         total_laps=5, track_length=5891))
    await manager.inject(packets.participants(player("Player"), ai("Opponent"), session_uid=UID))
    if tyre_sets_seen:
        await manager.inject(packets.tyre_sets(car_idx=0, fitted_idx=FIRST_SOFT_IDX, session_uid=UID))
    await manager.inject(packets.final_classification(classified(position=1, num_laps=5),
                                                      classified(position=2, num_laps=5), session_uid=UID))

    assert saves.requests == FINAL_SAVES
    assert [state.m_driver_data[index].m_per_lap_snapshots for index in range(2)] == [{}, {}]
    expected = [] if packets.packet_format == 2023 else ["Player", "Opponent"]   # 2023 has no speed trap records
    assert [r["name"] for r in state.buildFinalClassificationJSON()["speed-trap-records"]] == expected


@allure.story("Final classification")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@allure.title("FINAL_CLASSIFICATION before any driver is known skips the save (Race, {packet_format})")
async def test_final_classification_before_any_driver(manager: InjectingTelemetryManager, packets: Packets,
                                                      saves: SaveRecorder, tokens: TokenRecorder) -> None:
    """Race with SESSION only, then FINAL_CLASSIFICATION. (Constructed: in the recordings, SESSION_HISTORY names the
    cars before it.)

    Expected: there is no driver to save, so no save is made, and the launcher is told why."""
    await manager.inject(packets.session(session_uid=UID, session_type="RACE", track=TrackID.Silverstone,
                                         total_laps=5, track_length=5891))
    await manager.inject(packets.final_classification(classified(position=1, num_laps=5),
                                                      classified(position=2, num_laps=5), session_uid=UID))

    assert saves.requests == []
    assert _skipped(tokens) == ["no-session-data"]


@allure.story("Completed laps")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("trigger", AUTOSAVE_TRIGGERS)
# Time trial has no out lap status
@pytest.mark.parametrize("session, ended", [(FP, "garage"), (FP, "out lap"), (FP, "timed lap"),
                                            (QUALI, "garage"), (QUALI, "out lap"), (QUALI, "timed lap"),
                                            (TT, "garage"), (TT, "timed lap")])
@allure.title("No lap completed, ended in the {ended}: nothing saved ({session}, {trigger}, {packet_format})")
async def test_session_without_a_completed_lap_is_not_saved(manager: InjectingTelemetryManager, packets: Packets,
                                                            saves: SaveRecorder, tokens: TokenRecorder,
                                                            session: SessionType24, ended: str, trigger: str) -> None:
    """Practice, quali or time trial, ended on lap 1 in the garage, on the out lap or after sector 1 of the timed lap.
    By a final classification with 0 laps, or a UID change (just in case). In time trial, car 1 isn't in the session
    but has a 1:43.075 lap in its history. The garage case is f1_26_tt_barca_empty (overall frame 486) and
    f1_25_mp_solo_afk_fp_aus. The others are constructed: a recording would need to end partway round lap 1.

    Expected: no car completed a lap, so no save is made, and the launcher is told why."""
    lap_1 = {"garage": car(0, lap=1, lap_distance=-4463.6, status=GARAGE),
             "out lap": car(0, lap=1, lap_distance=-2500.0, status=OUT_LAP),
             "timed lap": car(0, lap=1, lap_distance=1900.0, status=racing_status(session), lap_time_ms=27_333,
                              s1_time_ms=27_333)}[ended]

    with allure.step(f"Lap 1, up to the {ended}"):
        await _session_on_lap_1(manager, packets, session, lap_1)
        if session == TT:
            await manager.inject(packets.session_history(
                car_idx=1, laps=[lap_time(103_075, valid=True), lap_time(0, valid=True)], session_uid=UID))

    with allure.step(f"Session ends with no completed lap ({trigger})"):
        await _autosave(manager, packets, trigger, num_laps=[0])

    assert saves.requests == []
    assert _skipped(tokens) == ["no-lap-data"]


@allure.story("Completed laps")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("trigger", AUTOSAVE_TRIGGERS)
@pytest.mark.parametrize("session", [FP, QUALI, TT])
@allure.title("One completed lap is saved, even if it's invalid ({session}, {trigger}, {packet_format})")
@SAVE_FORMATS
async def test_session_with_only_an_invalid_lap_is_saved(manager: InjectingTelemetryManager, packets: Packets,
                                                         saves: SaveRecorder, tokens: TokenRecorder,
                                                         session: SessionType24, trigger: str) -> None:
    """Practice, quali or time trial in which the player's only completed lap is invalid, ended early on lap 2 by a
    final classification with 1 lap, as in f1_25_mp_fp_jeddah_player_2, or by a UID change (just in case).

    Expected: the session is saved."""

    with allure.step("Lap 1, up to just before the line"):
        await _session_on_lap_1(manager, packets, session,
                                car(0, lap=1, lap_distance=4600.0, status=racing_status(session), lap_time_ms=91_000))

    with allure.step("Over the line to lap 2, with lap 1 timed but invalid"):
        await manager.inject(packets.lap(car(0, lap=2, lap_distance=5.0, status=racing_status(session),
                                             lap_time_ms=100), session_uid=UID))
        await manager.inject(packets.session_history(
            car_idx=0, laps=[lap_time(92_000, valid=False), lap_time(0, valid=True)], session_uid=UID))

    with allure.step(f"Session ends with 1 completed lap ({trigger})"):
        await _autosave(manager, packets, trigger, num_laps=[1])

    assert saves.requests == [SaveRequestRecord(trigger, "json", UID), SaveRequestRecord(trigger, "pngt", UID)]
    assert _skipped(tokens) == []


@allure.story("Completed laps")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("trigger", AUTOSAVE_TRIGGERS)
@pytest.mark.parametrize("session", [FP, QUALI])
@allure.title("A lap completed only by another car is saved ({session}, {trigger}, {packet_format})")
@SAVE_FORMATS
async def test_session_where_only_another_car_completed_a_lap_is_saved(
        manager: InjectingTelemetryManager, packets: Packets, saves: SaveRecorder, tokens: TokenRecorder,
        session: SessionType24, trigger: str) -> None:
    """Practice or quali. The player stays in the garage while the other car completes lap 1. Ended by a final
    classification with 0 laps for the player and 1 for the other car, or by a UID change (just in case).
    (Constructed.)

    Expected: the session is saved."""
    with allure.step("Player in the garage, other car on lap 2"):
        await manager.inject(packets.session(session_uid=UID, session_type=session.name, track=TrackID.Catalunya,
                                             total_laps=5, track_length=4664))
        await manager.inject(packets.participants(player("Player"), ai("Opponent"), session_uid=UID))
        await manager.inject(packets.lap(car(0, lap=1, lap_distance=-4463.6, status=GARAGE),
                                         car(1, lap=2, lap_distance=5.0, status=racing_status(session),
                                             lap_time_ms=100), session_uid=UID))
        untimed = lap_time(0, valid=True)
        await manager.inject(packets.session_history(car_idx=0, laps=[untimed], session_uid=UID))
        await manager.inject(packets.session_history(car_idx=1, laps=[lap_time(92_000, valid=True), untimed],
                                                     session_uid=UID))

    with allure.step(f"Session ends with 1 lap completed, by the other car ({trigger})"):
        await _autosave(manager, packets, trigger, num_laps=[0, 1])

    assert saves.requests == [SaveRequestRecord(trigger, "json", UID), SaveRequestRecord(trigger, "pngt", UID)]
    assert _skipped(tokens) == []


@allure.story("Completed laps")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("trigger", AUTOSAVE_TRIGGERS)
@pytest.mark.parametrize("session", [RACE, SessionType24.RACE_2])
@allure.title("A race ended on lap 1 is saved ({session}, {trigger}, {packet_format})")
@SAVE_FORMATS
async def test_race_ended_on_lap_1_is_saved(manager: InjectingTelemetryManager, packets: Packets,
                                            saves: SaveRecorder, tokens: TokenRecorder,
                                            session: SessionType24, trigger: str) -> None:
    """Race, or Race 2 (the main race after a sprint), ended on lap 1 with no lap completed by any car. By a UID
    change (just in case), as in f1_26_sp_sprint_miami_career's first session, or by a final classification with 0
    laps (constructed: no recording has one).

    Expected: a race is always saved, so this one is too."""
    with allure.step("Race lap 1, sector 1 done"):
        await _session_on_lap_1(manager, packets, session, car(0, lap=1, lap_distance=1900.0, lap_time_ms=27_333,
                                                               s1_time_ms=27_333))
    with allure.step(f"Session ends with no completed lap ({trigger})"):
        await _autosave(manager, packets, trigger, num_laps=[0])

    assert saves.requests == [SaveRequestRecord(trigger, "json", UID), SaveRequestRecord(trigger, "pngt", UID)]
    assert _skipped(tokens) == []


@allure.story("Final classification")
@pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)
@pytest.mark.parametrize("session", ALL_SESSIONS)
@pytest.mark.parametrize("next_packet", ["SESSION", "SSTA"])
@allure.title("The final save keeps its session's name when the next UID arrives first "
              "({session}, next UID on {next_packet}, {packet_format})")
@SAVE_FORMATS
async def test_final_save_keeps_its_session_name_when_the_next_uid_arrives_first(
        manager: InjectingTelemetryManager, packets: Packets, state: SessionState, handler: F1TelemetryHandler,
        saves: SaveRecorder, session: SessionType24, next_packet: str) -> None:
    """Any session type at Silverstone on UID 100 to FINAL_CLASSIFICATION. Before the save tasks run, UID 200
    arrives on a Race SESSION at Austria, or on an SSTA, which carries no event info.

    Expected: UID 200 clears the state, but the saves were named and filled at FINAL_CLASSIFICATION. The JSON has
    UID 100's name, session UID and packet count, and the .pngt UID 100's name."""
    await _session_in_progress(manager, packets, UID, session)
    state.m_pkt_count = 4321        # counted on the raw-packet path, which inject() skips
    await manager.inject(packets.final_classification(classified(position=1, num_laps=5),
                                                      classified(position=2, num_laps=5), session_uid=UID))
    name = state.getEventInfoStr()

    if next_packet == "SESSION":
        await manager.inject(packets.session(session_uid=NEXT_UID, session_type="RACE", track=TrackID.Austria,
                                             total_laps=5, track_length=4318))
    else:
        await manager.inject(packets.event(PacketEventData.EventPacketType.SESSION_STARTED, None,
                                           session_uid=NEXT_UID))
    assert state.m_session_info.m_session_uid in (None, NEXT_UID)
    assert (saves.json_debug, saves.pngt_names) == ([], [])

    await saves_finished(handler)

    assert saves.requests == FINAL_SAVES
    assert [(debug["file-name"].startswith(name), debug["session-uid"], debug["packet-count"])
            for debug in saves.json_debug] == [(True, UID, 4321)]
    assert [pngt.startswith(name) for pngt in saves.pngt_names] == [True]

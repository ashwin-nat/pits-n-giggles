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

"""Reference lap scenarios: what the reference-lap-request handler returns for the personal best and the session
best, built from laps the lap recorder stored and the best lap number Session History reports.
"""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import math
from typing import Any, Dict, List, Optional

import allure
import pytest

from apps.backend.intf_layer.request_handlers import (REFERENCE_STEP_M,
                                                      RequestError,
                                                      RequestResult,
                                                      handleReferenceLapRequest)
from apps.backend.state_mgmt_layer import SessionState
from lib.f1_types import PacketEventData, SessionType24

from .harness import (FP, LAP_TRACK_LENGTHS, QUALI, RACE, TT, PlayerCar,
                      racing_status, title)
from .packet_helpers import (ALL_FORMATS, ai, car, lap_time, player, speed)

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

UID = 100
PLAYER_LAP_MS = 89_000
AI_LAP_MS = 88_000
AI_THROTTLE = 0.25
SAMPLE_STEP_M = 25

pytestmark = [allure.feature("Reference lap"),
              pytest.mark.parametrize("packet_format", ALL_FORMATS, indirect=True)]

# ------------------------- HELPERS ------------------------------------------------------------------------------------

def _distances(track_len: int, start: float = 0.6) -> List[float]:
    """Sample distances from start to 10 m short of the line, SAMPLE_STEP_M apart."""
    first_step = math.ceil(start / SAMPLE_STEP_M) * SAMPLE_STEP_M
    return [start, *[float(d) for d in range(first_step, track_len - 10, SAMPLE_STEP_M) if d > start],
            float(track_len - 10)]


async def _drive(player_car: PlayerCar, session: SessionType24, lap: int, distances: List[float],
                 lap_ms: Dict[int, int]) -> None:
    """One CAR_TELEMETRY then one LAP_DATA per distance, for every car in lap_ms (index -> lap time). The player's
    throttle rises 0 to 1 over the lap, its brake falls 1 to 0 and its steering goes -1 to 1. An AI car holds
    AI_THROTTLE. The lap time advances in step with the distance."""
    track_len = LAP_TRACK_LENGTHS[player_car.track]
    manager, packets = player_car.manager, player_car.packets
    for distance in distances:
        fraction = distance / track_len
        inputs = [speed(index, 200, throttle=fraction, brake=1.0 - fraction, steer=2 * fraction - 1.0)
                  if index == 0 else speed(index, 200, throttle=AI_THROTTLE)
                  for index in lap_ms]
        await manager.inject(packets.car_telemetry(*inputs, session_uid=UID))
        await manager.inject(packets.lap(
            *[car(index, lap=lap, lap_distance=distance, status=racing_status(session),
                  lap_time_ms=int(total_ms * fraction)) for index, total_ms in lap_ms.items()],
            session_uid=UID))


async def _finish_lap(player_car: PlayerCar, session: SessionType24, lap_ms: Dict[int, int],
                      best_lap_num: Optional[int] = 1) -> None:
    """Cross the line into lap 2, then report each car's lap 1 (its time from lap_ms) and best lap number."""
    await player_car.drive(racing_status(session), 2, 0.6)
    for index, total_ms in lap_ms.items():
        await player_car.manager.inject(player_car.packets.session_history(
            car_idx=index, laps=[lap_time(total_ms, True), lap_time(0, False)], session_uid=UID,
            best_lap=best_lap_num or 0))


async def _recorded_player_lap(player_car: PlayerCar, session: SessionType24) -> None:
    """The player drives lap 1 start to finish and the game reports it as the best lap."""
    await player_car.session(session)
    await _drive(player_car, session, 1, _distances(LAP_TRACK_LENGTHS[player_car.track]), {0: PLAYER_LAP_MS})
    await _finish_lap(player_car, session, {0: PLAYER_LAP_MS})


def _error(result: RequestResult) -> Optional[RequestError]:
    return result.error


def _grid_len(track_len: int) -> int:
    return math.ceil(track_len / REFERENCE_STEP_M)


# ------------------------- RESOLVING A LAP ----------------------------------------------------------------------------

@allure.story("Personal best")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@title("The personal best resolves to the recorded lap")
async def test_personal_best_resolves_to_the_recorded_lap(
        player_car: PlayerCar, state: SessionState, session: SessionType24) -> None:
    """Built sequence, not a recording: no capture in test_data/ was checked for how long after the line Session
    History updates its best lap number. The player drives lap 1 from 0.6 m to 10 m short of the line with
    throttle rising, brake falling and steering sweeping, and crosses into lap 2. Session History then names lap 1
    as the best lap.

    Expected: the reply is the player's lap 1 on a 2 m grid. Time rises along it, and throttle, brake and steering
    equal what was driven at the sampled distances."""
    await _recorded_player_lap(player_car, session)
    track_len = LAP_TRACK_LENGTHS[player_car.track]

    result = handleReferenceLapRequest(state, "pb")

    assert result.ok, result.detail
    data: Dict[str, Any] = result.data
    assert (data["mode"], data["driver-index"], data["is-ref-driver"], data["lap-number"]) == ("pb", 0, True, 1)
    assert data["lap-time-ms"] == PLAYER_LAP_MS
    assert (data["track-length-m"], data["step-m"]) == (track_len, REFERENCE_STEP_M)
    for key in ("time-ms", "throttle", "brake", "steering"):
        assert len(data[key]) == _grid_len(track_len)
    assert data["time-ms"] == sorted(data["time-ms"])
    for at_m in (100, 1000, track_len // 2 - track_len // 2 % 2, track_len - 20):
        k = at_m // 2
        fraction = at_m / track_len
        assert data["time-ms"][k] == pytest.approx(PLAYER_LAP_MS * fraction, abs=50)
        assert data["throttle"][k] == pytest.approx(100 * fraction, abs=0.5)
        assert data["brake"][k] == pytest.approx(100 * (1 - fraction), abs=0.5)
        assert data["steering"][k] == pytest.approx(100 * (2 * fraction - 1), abs=0.5)


@allure.story("Session best")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@title("The session best resolves to the fastest car's lap")
async def test_session_best_resolves_to_another_car(
        player_car: PlayerCar, state: SessionState, session: SessionType24) -> None:
    """Built sequence, not a recording. The player and an AI car both drive lap 1, the AI car in 88.0 s against the
    player's 89.0 s, and the game sends a FASTEST_LAP event for the AI car. Session History names lap 1 as both
    cars' best.

    Expected: "sb" gives the AI car's lap, flagged as not the reference driver's, with the AI's inputs. "pb" still
    gives the player's."""
    await player_car.session(session)
    await player_car.manager.inject(player_car.packets.participants(player("Player"), ai("Rival"), session_uid=UID))
    lap_ms = {0: PLAYER_LAP_MS, 1: AI_LAP_MS}
    await _drive(player_car, session, 1, _distances(LAP_TRACK_LENGTHS[player_car.track]), lap_ms)
    await player_car.manager.inject(player_car.packets.event(
        PacketEventData.EventPacketType.FASTEST_LAP,
        PacketEventData.FastestLap.from_values(1, AI_LAP_MS / 1000, player_car.packets.packet_format),
        session_uid=UID))
    await _drive(player_car, session, 2, [0.6], lap_ms)
    for index, total_ms in lap_ms.items():
        await player_car.manager.inject(player_car.packets.session_history(
            car_idx=index, laps=[lap_time(total_ms, True), lap_time(0, False)], session_uid=UID, best_lap=1))

    best = handleReferenceLapRequest(state, "sb")
    personal = handleReferenceLapRequest(state, "pb")

    assert best.ok, best.detail
    assert (best.data["driver-index"], best.data["driver-name"], best.data["is-ref-driver"]) == (1, "Rival", False)
    assert best.data["lap-time-ms"] == AI_LAP_MS
    assert set(best.data["throttle"]) == {AI_THROTTLE * 100}
    assert personal.ok, personal.detail
    assert (personal.data["driver-index"], personal.data["is-ref-driver"]) == (0, True)


@allure.story("Session best")
@pytest.mark.parametrize("session", [FP])
@title("The session best is flagged as the reference driver's when it is the player's")
async def test_session_best_held_by_the_player(
        player_car: PlayerCar, state: SessionState, session: SessionType24) -> None:
    """Built sequence. The player drives the only lap and the game sends a FASTEST_LAP event for them.

    Expected: "sb" gives the player's lap with is-ref-driver set."""
    await _recorded_player_lap(player_car, session)
    await player_car.manager.inject(player_car.packets.event(
        PacketEventData.EventPacketType.FASTEST_LAP,
        PacketEventData.FastestLap.from_values(0, PLAYER_LAP_MS / 1000, player_car.packets.packet_format),
        session_uid=UID))

    result = handleReferenceLapRequest(state, "sb")

    assert result.ok, result.detail
    assert (result.data["driver-index"], result.data["is-ref-driver"]) == (0, True)


@allure.story("Session best")
@pytest.mark.parametrize("session", [TT])
@pytest.mark.parametrize("best_lap_num", [1, 199], ids=["game names the best lap", "game sends 199"])
@title("The time trial session best is the fastest valid lap, best lap number {best_lap_num}")
async def test_time_trial_session_best(player_car: PlayerCar, state: SessionState, session: SessionType24,
                                       best_lap_num: int) -> None:
    """Built sequence. The player drives a valid lap 1, a faster but invalid lap 2 and a slower valid lap 3.
    Session History names lap 1 as the best lap, or sends 199 as in f1_23_tt_silverstone and f1_25_tt_monza.

    Expected: "sb" gives the player's lap 1 both times."""
    laps = [(PLAYER_LAP_MS, True), (PLAYER_LAP_MS - 2000, False), (PLAYER_LAP_MS + 1000, True)]
    await player_car.session(session)
    for lap, (total_ms, _) in enumerate(laps, start=1):
        await _drive(player_car, session, lap, _distances(LAP_TRACK_LENGTHS[player_car.track]), {0: total_ms})
    await player_car.drive(racing_status(session), 4, 0.6)
    await player_car.manager.inject(player_car.packets.session_history(
        car_idx=0, laps=[*[lap_time(total_ms, valid) for total_ms, valid in laps], lap_time(0, False)],
        session_uid=UID, best_lap=best_lap_num))

    result = handleReferenceLapRequest(state, "sb")

    assert result.ok, result.detail
    assert (result.data["driver-index"], result.data["is-ref-driver"]) == (0, True)
    assert (result.data["lap-number"], result.data["lap-time-ms"]) == (1, PLAYER_LAP_MS)


@allure.story("Errors")
@pytest.mark.parametrize("session", [TT])
@title("Time trial with no valid lap gives NO_BEST_LAP")
async def test_time_trial_without_a_valid_lap(
        player_car: PlayerCar, state: SessionState, session: SessionType24) -> None:
    """Built sequence. The player's only lap is invalid and Session History sends 199 as the best lap number.

    Expected: "sb" fails with NO_BEST_LAP."""
    await player_car.session(session)
    await _drive(player_car, session, 1, _distances(LAP_TRACK_LENGTHS[player_car.track]), {0: PLAYER_LAP_MS})
    await player_car.drive(racing_status(session), 2, 0.6)
    await player_car.manager.inject(player_car.packets.session_history(
        car_idx=0, laps=[lap_time(PLAYER_LAP_MS, False), lap_time(0, False)], session_uid=UID, best_lap=199))

    assert _error(handleReferenceLapRequest(state, "sb")) is RequestError.NO_BEST_LAP


# ------------------------- ERRORS -------------------------------------------------------------------------------------

@allure.story("Errors")
@pytest.mark.parametrize("session", [QUALI])
@title("A lap analyzer that is off gives RECORDING_OFF")
async def test_lap_analyzer_off_gives_recording_off(
        player_car: PlayerCar, state: SessionState, session: SessionType24) -> None:
    """Built sequence. A best lap is recorded, then the lap analyzer is turned off.

    Expected: the request fails with RECORDING_OFF."""
    await _recorded_player_lap(player_car, session)
    state.updateLapAnalyzerSettings(state.m_lap_analyzer_settings.model_copy(update={"enable": False}))

    assert _error(handleReferenceLapRequest(state, "pb")) is RequestError.RECORDING_OFF


@allure.story("Errors")
@pytest.mark.parametrize("session", [QUALI])
@pytest.mark.parametrize("mode", ["pb", "sb"])
@pytest.mark.parametrize("best_lap_num", [None, 0], ids=["no session history", "best lap number 0"])
@allure.title("No best lap yet gives NO_BEST_LAP ({mode}, {best_lap_num}, {packet_format})")
async def test_no_best_lap(player_car: PlayerCar, state: SessionState, session: SessionType24, mode: str,
                           best_lap_num: Optional[int]) -> None:
    """Built sequence. The player drives lap 1. Session History either never arrives, or arrives with best lap
    number 0 (the game has not set one yet).

    Expected: the request fails with NO_BEST_LAP."""
    await player_car.session(session)
    await _drive(player_car, session, 1, _distances(LAP_TRACK_LENGTHS[player_car.track]), {0: PLAYER_LAP_MS})
    await player_car.drive(racing_status(session), 2, 0.6)
    if best_lap_num is not None:
        await player_car.manager.inject(player_car.packets.session_history(
            car_idx=0, laps=[lap_time(PLAYER_LAP_MS, True), lap_time(0, False)], session_uid=UID,
            best_lap=best_lap_num))

    assert _error(handleReferenceLapRequest(state, mode)) is RequestError.NO_BEST_LAP


@allure.story("Errors")
@pytest.mark.parametrize("session", [QUALI])
@title("A best lap that was never recorded gives LAP_NOT_RECORDED")
async def test_best_lap_not_recorded(player_car: PlayerCar, state: SessionState, session: SessionType24) -> None:
    """Built sequence. Lap 1 is recorded, but Session History names lap 3 as the best lap, as when it was driven
    before recording started.

    Expected: the request fails with LAP_NOT_RECORDED."""
    await player_car.session(session)
    await _drive(player_car, session, 1, _distances(LAP_TRACK_LENGTHS[player_car.track]), {0: PLAYER_LAP_MS})
    await player_car.drive(racing_status(session), 2, 0.6)
    await player_car.manager.inject(player_car.packets.session_history(
        car_idx=0, laps=[lap_time(PLAYER_LAP_MS, True), lap_time(PLAYER_LAP_MS, True), lap_time(PLAYER_LAP_MS, True),
                         lap_time(0, False)], session_uid=UID, best_lap=3))

    assert _error(handleReferenceLapRequest(state, "pb")) is RequestError.LAP_NOT_RECORDED


@allure.story("Errors")
@pytest.mark.parametrize("session", [QUALI])
@title("A best lap recorded from mid-lap gives LAP_INCOMPLETE")
async def test_best_lap_started_mid_lap(player_car: PlayerCar, state: SessionState, session: SessionType24) -> None:
    """Built sequence. Recording starts 3000 m into lap 1 and runs to the line, and Session History names lap 1
    as the best lap.

    Expected: the request fails with LAP_INCOMPLETE, and the detail says how little of the lap was recorded."""
    await player_car.session(session)
    track_len = LAP_TRACK_LENGTHS[player_car.track]
    await _drive(player_car, session, 1, _distances(track_len, start=1500.0), {0: PLAYER_LAP_MS})
    await _finish_lap(player_car, session, {0: PLAYER_LAP_MS})

    result = handleReferenceLapRequest(state, "pb")

    assert result.error is RequestError.LAP_INCOMPLETE
    assert "m only" in result.detail


@allure.story("Errors")
@pytest.mark.parametrize("mode_arg", [None, "", "fastest", 1])
@allure.title("A mode of {mode_arg!r} gives INVALID_PARAM ({packet_format})")
async def test_invalid_mode(state: SessionState, mode_arg: Any, packet_format: int) -> None:  # pylint: disable=unused-argument
    """A request whose mode is missing, empty, unknown or not a string.

    Expected: the request fails with INVALID_PARAM."""
    assert _error(handleReferenceLapRequest(state, mode_arg)) is RequestError.INVALID_PARAM


@allure.story("Standing start")
@pytest.mark.parametrize("session", [RACE])
@title("A best lap from a standing start is served")
async def test_best_lap_from_a_standing_start(
        player_car: PlayerCar, state: SessionState, session: SessionType24) -> None:
    """Built sequence. The car stands on the grid 160 m past the line on lap 1, lights out arrives, and the car
    drives on to the line. Session History names lap 1 as the best lap.

    Expected: the reply is lap 1 on the full grid; the grid past the line excuses the 160 m never driven."""
    await player_car.session(session)
    track_len = LAP_TRACK_LENGTHS[player_car.track]
    await _drive(player_car, session, 1, [160.0], {0: 0})
    await player_car.lights_out()
    await _drive(player_car, session, 1, _distances(track_len, start=161.0), {0: PLAYER_LAP_MS})
    await _finish_lap(player_car, session, {0: PLAYER_LAP_MS})

    result = handleReferenceLapRequest(state, "pb")

    assert result.ok, result.detail
    assert result.data["lap-number"] == 1
    assert len(result.data["throttle"]) == _grid_len(track_len)


# ------------------------- FLASHBACK ----------------------------------------------------------------------------------

@allure.story("Flashback")
@pytest.mark.parametrize("session", [FP, QUALI, RACE])
@title("A flashback inside the best lap still gives a rising grid")
async def test_flashback_inside_the_best_lap(
        player_car: PlayerCar, state: SessionState, session: SessionType24) -> None:
    """Built sequence, after test_flashback_within_a_lap_truncates_at_the_landing_point. The player drives lap 1 to
    three quarters of the way round, a flashback lands 75 m back, and the lap is driven on from there to the line. Session
    History names lap 1 as the best lap.

    Expected: the reply is on the full grid, with time never going backwards and throttle never leaving 0 to 100."""
    await player_car.session(session)
    track_len = LAP_TRACK_LENGTHS[player_car.track]
    distances = _distances(track_len)
    rewind_from = distances[len(distances) * 3 // 4]
    landing = distances[len(distances) * 3 // 4 - 3]
    await _drive(player_car, session, 1, [d for d in distances if d <= rewind_from], {0: PLAYER_LAP_MS})
    await player_car.flashback(racing_status(session), 1, landing)
    await _drive(player_car, session, 1, [d for d in distances if d >= landing], {0: PLAYER_LAP_MS})
    await _finish_lap(player_car, session, {0: PLAYER_LAP_MS})

    result = handleReferenceLapRequest(state, "pb")

    assert result.ok, result.detail
    assert len(result.data["time-ms"]) == _grid_len(track_len)
    assert result.data["time-ms"] == sorted(result.data["time-ms"])
    assert all(0 <= value <= 100 for value in result.data["throttle"])

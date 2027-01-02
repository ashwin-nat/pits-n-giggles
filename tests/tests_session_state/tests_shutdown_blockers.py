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

"""What the backend says would be lost if the launcher closed now."""

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import asyncio
from pathlib import Path
from typing import Callable, List, Optional

import allure
import pytest

from apps.backend.intf_layer.ipc.command_handlers import handleManualSave
from apps.backend.telemetry_layer.telemetry_handler import F1TelemetryHandler
from lib.config import PngSettings
from lib.f1_types import SessionType24, TrackID
from lib.ipc import ShutdownBlocker

from .harness import (ALL_SESSIONS, FP, QUALI, RACE, SAVE_FORMATS, TT, FakeSubsystem, InjectingTelemetryManager,
                      TokenRecorder, racing_status, saves_finished)
from .packet_helpers import Packets, car, classified, lap_time, player

# ------------------------- CONSTANTS ----------------------------------------------------------------------------------

UID, NEXT_UID = 100, 200
AUTOSAVE = {FP: "post_fp_data_autosave", QUALI: "post_quali_data_autosave", RACE: "post_race_data_autosave",
            TT: "post_tt_data_autosave"}

pytestmark = allure.feature("Shutdown check")

# ------------------------- HELPERS ------------------------------------------------------------------------------------

async def _drive(manager: InjectingTelemetryManager, packets: Packets, session: SessionType24,
                 lap_ms: Optional[int] = 92_000, session_uid: int = UID) -> None:
    """The player's session at Silverstone. lap_ms is lap 1's time, 0 while it is not complete, or None for a
    session whose lap history has not arrived."""
    await manager.inject(packets.session(session_uid=session_uid, session_type=session.name, track=TrackID.Silverstone,
                                         total_laps=5, track_length=5891))
    await manager.inject(packets.participants(player("Player"), session_uid=session_uid))
    await manager.inject(packets.lap(car(0, lap=1, lap_distance=3000.0, status=racing_status(session)),
                                     session_uid=session_uid))
    if lap_ms is not None:
        await manager.inject(packets.session_history(car_idx=0, laps=[lap_time(lap_ms, valid=True)],
                                                     session_uid=session_uid))


async def _finish(manager: InjectingTelemetryManager, packets: Packets, session_uid: int = UID) -> None:
    await manager.inject(packets.final_classification(classified(position=1, num_laps=1), session_uid=session_uid))


async def _wait_until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(2.0):
        while not condition():
            await asyncio.sleep(0.01)


def _codes(handler: F1TelemetryHandler) -> List[str]:
    return [blocker.code for blocker in handler.getShutdownBlockers()]

# ------------------------- UNSAVED SESSION ----------------------------------------------------------------------------

@allure.story("Unsaved session")
@allure.title("Nothing blocks before the first session")
async def test_no_session_yet(handler: F1TelemetryHandler, tokens: TokenRecorder) -> None:
    """The backend just started, no packet has arrived.

    Expected: no blockers, and no save-skipped token."""
    assert handler.getShutdownBlockers() == []
    assert tokens.records == []


@allure.story("Unsaved session")
@pytest.mark.parametrize("session", ALL_SESSIONS)
@allure.title("A session in progress is unsaved ({session})")
async def test_mid_session(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                           tokens: TokenRecorder, session: SessionType24) -> None:
    """One lap completed and no final classification. Asked twice, as the launcher does while it waits.

    Expected: both times one blocker naming the session. Asking reports no save-skipped token."""
    await _drive(manager, packets, session)
    tokens.records.clear()

    for _ in range(2):
        assert handler.getShutdownBlockers() == [ShutdownBlocker("unsaved-session", {
            "session_uid": UID, "session_type": str(session), "circuit": str(TrackID.Silverstone)})]
    assert tokens.records == []


@allure.story("Unsaved session")
@pytest.mark.parametrize("session, lap_ms, blocks", [
    (FP, 0, False), (QUALI, 0, False), (TT, 0, False), (RACE, 0, True), (RACE, None, False)])
@allure.title("With no completed lap (lap time {lap_ms}), {session} blocks: {blocks}")
async def test_no_completed_lap(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                                session: SessionType24, lap_ms: Optional[int], blocks: bool) -> None:
    """The player is on lap 1. In the last case no lap history has arrived yet.

    Expected: only a race with a lap history blocks, which is what a just-in-case save would keep."""
    await _drive(manager, packets, session, lap_ms)

    assert _codes(handler) == (["unsaved-session"] if blocks else [])


@allure.story("Unsaved session")
@pytest.mark.parametrize("session", ALL_SESSIONS)
@pytest.mark.parametrize("own_type", [True, False])
@allure.title("Autosave off (for this session type: {own_type}) during {session}")
async def test_autosave_off(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                            settings: PngSettings, session: SessionType24, own_type: bool) -> None:
    """Autosave is switched off mid-session, for this session type or for every other one.

    Expected: nothing blocks when it is off for this type. The other types make no difference."""
    await _drive(manager, packets, session)
    handler.updateCaptureSettings(settings.Capture.model_copy(update={
        field: False for type_, field in AUTOSAVE.items() if (type_ is session) is own_type}))

    assert _codes(handler) == ([] if own_type else ["unsaved-session"])


@allure.story("Unsaved session")
@pytest.mark.parametrize("just_in_case", [True, False])
@allure.title("A session in progress or left for the menu is unsaved (just-in-case saves: {just_in_case})")
async def test_back_in_the_menu(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                                settings: PngSettings, just_in_case: bool) -> None:
    """A race is quit to the menu, whose packets have session UID 0. Just-in-case saves would keep it once another
    session starts, but only if they are on.

    Expected: it blocks before and after, whatever that setting is, so quitting the app never loses it silently."""
    handler.updateCaptureSettings(settings.Capture.model_copy(update={"just_in_case_autosave": just_in_case}))
    await _drive(manager, packets, RACE)
    assert _codes(handler) == ["unsaved-session"]

    await manager.inject(packets.lap(car(0, lap=1, lap_distance=0), session_uid=0))

    assert _codes(handler) == ["unsaved-session"]

# ------------------------- SAVE IN PROGRESS ---------------------------------------------------------------------------

@allure.story("Save in progress")
@SAVE_FORMATS
@pytest.mark.parametrize("trigger, after", [
    ("final_classification", []), ("just_in_case", []), ("manual", ["unsaved-session"])])
@allure.title("A {trigger} save blocks until it is written (unified: {unified_save})")
async def test_save_in_progress(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                                fake_subsystem: FakeSubsystem, unified_save: bool, trigger: str,
                                after: List[str]) -> None:
    """A race is saved at its final classification, when the next session starts, or by hand mid-session. The
    .pngt write is held, then released.

    Expected: a save in progress and nothing else while it is held. Afterwards nothing, except that a session saved
    by hand is not over, so it is unsaved again."""
    fake_subsystem.block()
    with allure.step("Race in progress"):
        await _drive(manager, packets, RACE)

    with allure.step(f"The race is saved ({trigger}), and its .pngt write is held"):
        if trigger == "final_classification":
            await _finish(manager, packets)
        elif trigger == "just_in_case":
            await manager.inject(packets.lap(car(0, lap=1, lap_distance=10), session_uid=NEXT_UID))
        else:
            await handleManualSave(handler.m_logger, handler.m_session_state_ref, handler)
        await _wait_until(lambda: bool(fake_subsystem.process_calls))
        assert handler.getShutdownBlockers() == [ShutdownBlocker("save-in-progress")]

    with allure.step("The write finishes"):
        fake_subsystem.release()
        await asyncio.wait_for(saves_finished(handler), timeout=2.0)
        assert _codes(handler) == after


@allure.story("Save in progress")
@SAVE_FORMATS
@allure.title("The second of two overlapping saves still blocks once the first is done (unified: {unified_save})")
async def test_overlapping_saves(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                                 fake_subsystem: FakeSubsystem, tokens: TokenRecorder, unified_save: bool) -> None:
    """A race finishes, and a qualifying session after it finishes while the race's .pngt is still being written.
    Then the race's write ends, and later the other one. Constructed: no recording has two sessions this close.

    Expected: a save in progress until the second write is done too, in either save format."""
    fake_subsystem.block()
    with allure.step("The race finishes, and its write is held"):
        await _drive(manager, packets, RACE)
        await _finish(manager, packets)
        await _wait_until(lambda: len(fake_subsystem.process_calls) == 1)

    with allure.step("Qualifying finishes, and its write is held too"):
        await _drive(manager, packets, QUALI, session_uid=NEXT_UID)
        await _finish(manager, packets, session_uid=NEXT_UID)
        await _wait_until(lambda: len(fake_subsystem.process_calls) == 2)

    with allure.step("Only the race's write finishes"):
        fake_subsystem.release_first()
        await _wait_until(lambda: "report_pngt_save_end_from_child" in [name for name, _ in tokens.records])
        await asyncio.sleep(0.05)
        assert _codes(handler) == ["save-in-progress"]

    with allure.step("Qualifying's write finishes"):
        fake_subsystem.release()
        await asyncio.wait_for(saves_finished(handler), timeout=2.0)
        assert _codes(handler) == []


@allure.story("Manual save reply")
@SAVE_FORMATS
@allure.title("A manual save replies with the file to wait for (unified: {unified_save})")
async def test_manual_save_path(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                                fake_subsystem: FakeSubsystem, user_data_dir: Path, unified_save: bool) -> None:
    """A manual save mid-race in each save format.

    Expected: an absolute path in the sessions folder. The separate-files JSON is there already, and the unified
    path is the container being written."""
    await _drive(manager, packets, RACE)

    path = Path((await handleManualSave(handler.m_logger, handler.m_session_state_ref, handler))["path"])
    await asyncio.wait_for(saves_finished(handler), timeout=2.0)

    assert user_data_dir / "data" in path.parents
    if unified_save:
        assert path == fake_subsystem.process_calls[0].args[0]
    else:
        assert path.suffix == ".json" and path.exists()

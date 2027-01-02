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
from typing import Any, Callable, Dict, List, Optional

import allure
import pytest

from apps.backend.intf_layer.ipc.command_handlers import handleManualSave
from apps.backend.state_mgmt_layer.intf.writers import manual_save as manual_save_module
from apps.backend.telemetry_layer.telemetry_handler import F1TelemetryHandler
from lib.config import PngSettings
from lib.f1_types import PacketEventData, SessionType24, TrackID
from lib.ipc import ShutdownBlocker

from .harness import (ALL_SESSIONS, FP, QUALI, RACE, SAVE_FORMATS, TT, FakeSubsystem, InjectingTelemetryManager,
                      TokenRecorder, flashback, racing_status, saves_finished)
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


def _detail(session: SessionType24, session_uid: int = UID) -> Dict[str, Any]:
    return {"session_uid": session_uid, "session_type": str(session), "circuit": str(TrackID.Silverstone)}


def _unsaved(session: SessionType24, session_uid: int = UID, was_saved: bool = False) -> ShutdownBlocker:
    return ShutdownBlocker("unsaved-session", {**_detail(session, session_uid), "was_saved": was_saved})


async def _save_by_hand(handler: F1TelemetryHandler) -> Dict[str, Any]:
    reply = await handleManualSave(handler.m_logger, handler.m_session_state_ref, handler)
    await asyncio.wait_for(saves_finished(handler), timeout=2.0)
    return reply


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
        assert handler.getShutdownBlockers() == [_unsaved(session)]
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

# ------------------------- SAVED BY HAND ------------------------------------------------------------------------------

@allure.story("Saved by hand")
@SAVE_FORMATS
@pytest.mark.parametrize("session", ALL_SESSIONS)
@pytest.mark.parametrize("then, blocks", [
    ("nothing", False), ("paused", False), ("menu", False), ("drives on", True), ("rewinds", True)])
@allure.title("{session} saved by hand, then: {then} (unified: {unified_save})")
async def test_saved_by_hand(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                             unified_save: bool, session: SessionType24, then: str, blocks: bool) -> None:
    """A session in progress is saved by hand. Then no more packets arrive, as when the game is closed, or one of:
    packets whose session clock stands still, as in the pause menu, packets with session UID 0, as in the main menu,
    the car drives on, or it rewinds.

    Expected: it is unsaved again only once it has moved on or back, and then marked as saved before."""
    with allure.step("Save a session in progress"):
        await _drive(manager, packets, session)
        assert handler.getShutdownBlockers() == [_unsaved(session)]
        assert (await _save_by_hand(handler))["status"] == "success"
        assert handler.getShutdownBlockers() == []

    with allure.step(f"Then: {then}"):
        header = manager.injected[-1].m_header
        here = car(0, lap=1, lap_distance=3000.0, status=racing_status(session))
        if then == "paused":
            await manager.inject(packets.lap(here, session_uid=UID, session_time=header.m_sessionTime))
        elif then == "menu":
            await manager.inject(packets.lap(here, session_uid=0))
        elif then == "drives on":
            await manager.inject(packets.lap(car(0, lap=1, lap_distance=3100.0, status=racing_status(session)),
                                             session_uid=UID))
        elif then == "rewinds":
            await flashback(manager, packets, car(0, lap=1, lap_distance=3000.0, status=racing_status(session)), UID)
        assert handler.getShutdownBlockers() == ([_unsaved(session, was_saved=True)] if blocks else [])


@allure.story("Saved by hand")
@SAVE_FORMATS
@allure.title("Driving on while the save is written (unified: {unified_save})")
async def test_drives_on_during_the_save(manager: InjectingTelemetryManager, packets: Packets,
                                         handler: F1TelemetryHandler, fake_subsystem: FakeSubsystem,
                                         unified_save: bool) -> None:
    """A race is saved by hand, and the car drives on while the .pngt is still being written.

    Expected: unsaved again once the write is done, as the file only has the race up to the save."""
    fake_subsystem.block()
    await _drive(manager, packets, RACE)
    await handleManualSave(handler.m_logger, handler.m_session_state_ref, handler)
    await _wait_until(lambda: bool(fake_subsystem.process_calls))
    await manager.inject(packets.lap(car(0, lap=1, lap_distance=3100.0), session_uid=UID))

    fake_subsystem.release()
    await asyncio.wait_for(saves_finished(handler), timeout=2.0)

    assert handler.getShutdownBlockers() == [_unsaved(RACE, was_saved=True)]


@allure.story("Saved by hand")
@pytest.mark.parametrize("unified_save, part", [(True, "pngt"), (False, "pngt"), (False, "json")],
                         indirect=["unified_save"])
@allure.title("A save by hand whose {part} fails does not count (unified: {unified_save})")
async def test_failed_save_by_hand(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                                   fake_subsystem: FakeSubsystem, monkeypatch: pytest.MonkeyPatch,
                                   unified_save: bool, part: str) -> None:
    """A race is saved by hand, but one of its files cannot be written. Then it is saved again, and that works.

    Expected: it stays unsaved, with no mention of an earlier save, until the second one."""
    await _drive(manager, packets, RACE)
    with allure.step("The save fails"), monkeypatch.context() as patch:
        if part == "json":
            async def _raise(*_args: Any) -> str:
                raise OSError("disk full")
            patch.setattr(manual_save_module, "save_json_to_file", _raise)
        else:
            fake_subsystem.fail_with(OSError("disk full"))
        await _save_by_hand(handler)
        assert handler.getShutdownBlockers() == [_unsaved(RACE)]

    with allure.step("The next one works"):
        await _save_by_hand(handler)
        assert handler.getShutdownBlockers() == []


@allure.story("Saved by hand")
@pytest.mark.parametrize("unified_save", [False], indirect=True)
@allure.title("Separate files with the lap analyzer off: the JSON alone counts as saved")
async def test_saved_without_lap_telemetry(manager: InjectingTelemetryManager, packets: Packets,
                                           handler: F1TelemetryHandler, settings: PngSettings,
                                           fake_subsystem: FakeSubsystem) -> None:
    """The lap analyzer is off, so a save by hand in separate files writes no .pngt.

    Expected: nothing is unsaved once the JSON is written."""
    handler.m_session_state_ref.updateLapAnalyzerSettings(settings.LapAnalyzer.model_copy(update={"enable": False}))
    await _drive(manager, packets, RACE)

    await _save_by_hand(handler)

    assert fake_subsystem.process_calls == []
    assert handler.getShutdownBlockers() == []


@allure.story("Saved by hand")
@SAVE_FORMATS
@pytest.mark.parametrize("session_uid", [UID, NEXT_UID], ids=["restarted", "next session"])
@pytest.mark.parametrize("just_in_case", [True, False])
@allure.title("A save does not cover the session after it (UID {session_uid}, just-in-case: {just_in_case}, "
              "unified: {unified_save})")
async def test_next_session_after_a_save(manager: InjectingTelemetryManager, packets: Packets,
                                         handler: F1TelemetryHandler, settings: PngSettings,
                                         fake_subsystem: FakeSubsystem, unified_save: bool,
                                         session_uid: int, just_in_case: bool) -> None:
    """A race is saved by hand. Then it is restarted on the same session UID, or another race starts. A just-in-case
    save of the old race, if they are on, ends after the new one has started.

    Expected: the new race is unsaved, and not marked as saved before."""
    handler.updateCaptureSettings(settings.Capture.model_copy(update={"just_in_case_autosave": just_in_case}))
    await _drive(manager, packets, RACE)
    await _save_by_hand(handler)
    assert handler.getShutdownBlockers() == []

    fake_subsystem.block()
    if session_uid == UID:
        await manager.inject(packets.event(PacketEventData.EventPacketType.SESSION_ENDED, None, session_uid=UID))
        packets.restart_frames()
        # The first LAP_DATA after it is what gives the restart away
        await manager.inject(packets.lap(car(0, lap=1, lap_distance=0), session_uid=UID))
    await _drive(manager, packets, RACE, session_uid=session_uid)
    fake_subsystem.release()
    await asyncio.wait_for(saves_finished(handler), timeout=2.0)

    assert bool(fake_subsystem.process_calls[1:]) is just_in_case
    assert handler.getShutdownBlockers() == [_unsaved(RACE, session_uid)]

# ------------------------- SAVE IN PROGRESS ---------------------------------------------------------------------------

@allure.story("Save in progress")
@SAVE_FORMATS
@pytest.mark.parametrize("trigger, after", [
    ("final_classification", []), ("just_in_case", []), ("manual", [])])
@allure.title("A {trigger} save blocks until it is written (unified: {unified_save})")
async def test_save_in_progress(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                                fake_subsystem: FakeSubsystem, unified_save: bool, trigger: str,
                                after: List[str]) -> None:
    """A race is saved at its final classification, when the next session starts, or by hand mid-session. The
    .pngt write is held, then released.

    Expected: one save in progress while it is held, naming the race even when the next session has started.
    Afterwards nothing, also for the save by hand, as the race has not gone on since."""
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
        assert handler.getShutdownBlockers() == [ShutdownBlocker("save-in-progress", _detail(RACE))]

    with allure.step("The write finishes"):
        fake_subsystem.release()
        await asyncio.wait_for(saves_finished(handler), timeout=2.0)
        assert _codes(handler) == after


@allure.story("Save in progress")
@SAVE_FORMATS
@allure.title("The second of two overlapping saves still blocks once the first is done (unified: {unified_save})")
async def test_overlapping_saves(manager: InjectingTelemetryManager, packets: Packets, handler: F1TelemetryHandler,
                                 fake_subsystem: FakeSubsystem, unified_save: bool) -> None:
    """A race finishes, and a qualifying session after it finishes while the race's .pngt is still being written.
    Then the race's write ends, and later the other one. Constructed: no recording has two sessions this close.

    Expected: one blocker for each session while both are written, then only qualifying's, then none."""
    race = ShutdownBlocker("save-in-progress", _detail(RACE))
    quali = ShutdownBlocker("save-in-progress", _detail(QUALI, NEXT_UID))
    fake_subsystem.block()
    with allure.step("The race finishes, and its write is held"):
        await _drive(manager, packets, RACE)
        await _finish(manager, packets)
        await _wait_until(lambda: len(fake_subsystem.process_calls) == 1)

    with allure.step("Qualifying finishes, and its write is held too"):
        await _drive(manager, packets, QUALI, session_uid=NEXT_UID)
        await _finish(manager, packets, session_uid=NEXT_UID)
        await _wait_until(lambda: len(fake_subsystem.process_calls) == 2)
        assert handler.getShutdownBlockers() == [race, quali]

    with allure.step("Only the race's write finishes"):
        fake_subsystem.release_first()
        # Not the .pngt's end token: with separate files, the race's JSON can still be on its way to disk
        await _wait_until(lambda: handler.getShutdownBlockers() == [quali])

    with allure.step("Qualifying's write finishes"):
        fake_subsystem.release()
        await asyncio.wait_for(saves_finished(handler), timeout=2.0)
        assert _codes(handler) == []


@allure.story("Save in progress")
@pytest.mark.parametrize("unified_save", [False], indirect=True)
@allure.title("A manual save names its own session when the next one starts during its JSON write")
async def test_session_changes_during_a_manual_save(manager: InjectingTelemetryManager, packets: Packets,
                                                    handler: F1TelemetryHandler, fake_subsystem: FakeSubsystem,
                                                    settings: PngSettings, monkeypatch: pytest.MonkeyPatch) -> None:
    """Separate files, just-in-case saves off. A race is saved by hand, and the next session's first packet arrives
    while its JSON is being written. Its .pngt write only starts after that, and is held.

    Expected: the save in progress names the race."""
    async def next_session_starts(*_args: Any) -> str:
        await manager.inject(packets.lap(car(0, lap=1, lap_distance=10), session_uid=NEXT_UID))
        return "race.json"
    monkeypatch.setattr(manual_save_module, "save_json_to_file", next_session_starts)
    handler.updateCaptureSettings(settings.Capture.model_copy(update={"just_in_case_autosave": False}))
    fake_subsystem.block()

    with allure.step("Race in progress"):
        await _drive(manager, packets, RACE)
    with allure.step("The race is saved by hand, and the next session starts meanwhile"):
        await handleManualSave(handler.m_logger, handler.m_session_state_ref, handler)
        await _wait_until(lambda: bool(fake_subsystem.process_calls))
        assert handler.getShutdownBlockers() == [ShutdownBlocker("save-in-progress", _detail(RACE))]
    with allure.step("The write finishes"):
        fake_subsystem.release()
        await asyncio.wait_for(saves_finished(handler), timeout=2.0)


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

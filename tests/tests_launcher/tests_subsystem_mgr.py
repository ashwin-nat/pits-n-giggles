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
"""What the launcher's managers announce about their child process. The children are real, tiny Python processes."""

# pylint: disable=redefined-outer-name,protected-access

import random
import sys
import threading
import time
from typing import Callable, List, Optional
from unittest.mock import Mock

import allure
import pytest
from PySide6.QtCore import Qt

from apps.launcher.subsystems import (BackendAppMgr, BrokerAppMgr, McpAppMgr,
                                      PngAppMgrBase, PngAppMgrConfig, WebAppMgr)
from apps.launcher.subsystems.base_mgr import AppState, SubsystemHealth
from lib.config import PngSettings
from lib.error_status import PNG_ERROR_CODE_UDP_TELEMETRY_PORT_IN_USE
from lib.ipc import IpcServerSync

pytestmark = [pytest.mark.serial, allure.feature("Launcher subsystem managers")]

# ----------------------------------------------------------------------------------------------------------------------

SLEEP = "import time; time.sleep(30)"
TIMEOUT_S = 15.0
# Run the slot on the emitting thread: there is no event loop here to deliver a queued one
DIRECT = Qt.ConnectionType.DirectConnection
# Managers and recorders live until the worker exits, as in the launcher. Freeing one while its monitor thread
# still emits a signal is an access violation
KEEP_ALIVE: List[object] = []


class Recorder:
    """Records a manager's health at every change, and its crash signals."""

    def __init__(self, mgr: PngAppMgrBase) -> None:
        self.health: List[SubsystemHealth] = []
        self.crashes: List[bool] = []
        self._changed = threading.Condition()
        self._mgr = mgr
        KEEP_ALIVE.extend((mgr, self))
        mgr.health_changed.connect(self._on_health, DIRECT)
        mgr.crashed.connect(self._on_crash, DIRECT)

    def _on_health(self) -> None:
        with self._changed:
            self.health.append(self._mgr.health)
            self._changed.notify_all()

    def _on_crash(self, _title: str, _message: str, will_restart: bool) -> None:
        with self._changed:
            self.crashes.append(will_restart)
            self._changed.notify_all()

    def wait_for_crashes(self, count: int) -> List[bool]:
        """Block until that many crashes were announced, and return whether each one restarts."""
        with self._changed:
            assert self._changed.wait_for(lambda: len(self.crashes) >= count, TIMEOUT_S), self.crashes
            return list(self.crashes)

    def wait_for(self, predicate: Callable[[SubsystemHealth], bool]) -> SubsystemHealth:
        """Block until the latest health matches, and return it."""
        with self._changed:
            assert self._changed.wait_for(lambda: self.health and predicate(self.health[-1]), TIMEOUT_S), self.health
            return self.health[-1]


def _config(**overrides) -> PngAppMgrConfig:
    return PngAppMgrConfig(window=Mock(closing=threading.Event()), settings=PngSettings(), args=[], **{"restart_delay": 0.0, **overrides})


def _backend(child_code: str, **overrides) -> BackendAppMgr:
    """A BackendAppMgr whose child process runs child_code. Its buttons are mocks."""
    mgr = BackendAppMgr(_config(**overrides), replay_server=False)
    KEEP_ALIVE.append(mgr)
    mgr.get_launch_command = lambda: [sys.executable, "-c", child_code]
    mgr.get_buttons()
    return mgr


@allure.story("Crash")
@allure.title("A crash says whether a restart follows")
def test_crash_says_whether_a_restart_follows():
    """The child exits with code 1 every time, and one restart is allowed.

    Expected: the first crash announces a restart. The second says the launcher gave up. Neither is ever announced as
    the other, since the banner would flash the wrong message."""
    mgr = _backend("raise SystemExit(1)", max_restart_attempts=1)
    recorder = Recorder(mgr)

    mgr.start("test")
    final = recorder.wait_for(lambda health: health.gave_up)

    assert final.state is AppState.CRASHED
    assert [(health.state, health.will_restart, health.gave_up) for health in recorder.health] == [
        (AppState.STARTING, False, False),
        (AppState.CRASHED, True, False),
        (AppState.RESTARTING, True, False),
        (AppState.STARTING, False, False),
        (AppState.CRASHED, False, True),
    ]
    assert recorder.wait_for_crashes(2) == [True, False]


@allure.story("Crash")
@allure.title("A port conflict gives up at once and names the setting")
def test_port_conflict_names_the_setting():
    """The child exits with the code for a UDP port that is in use, which a restart cannot fix.

    Expected: the launcher gives up without a restart, and the reason points at the port setting."""
    mgr = _backend(f"raise SystemExit({PNG_ERROR_CODE_UDP_TELEMETRY_PORT_IN_USE})")
    recorder = Recorder(mgr)

    mgr.start("test")
    final = recorder.wait_for(lambda health: health.gave_up)

    assert recorder.wait_for_crashes(1) == [False]
    assert final.exit_reason.settings_path == "Network.telemetry_port"
    assert not any(health.will_restart for health in recorder.health)


@allure.story("Crash")
@allure.title("A child that cannot be launched counts as given up")
def test_failed_launch_gives_up():
    """The launch command names a program that does not exist.

    Expected: CRASHED, given up, with no exit reason since there was no process."""
    mgr = _backend("")
    mgr.get_launch_command = lambda: ["png-no-such-program"]
    recorder = Recorder(mgr)

    mgr.start("test")

    assert recorder.health == [SubsystemHealth(AppState.CRASHED, gave_up=True)]


@allure.story("Stop")
@pytest.mark.parametrize("stopped_by", ["user", "missed heartbeats"])
@allure.title("A stop by {stopped_by} can be told from the other kind")
def test_stop_says_whether_it_gave_up(monkeypatch: pytest.MonkeyPatch, stopped_by: str):
    """A child that never answers is stopped, either by the user or by the launcher after missed heartbeats, with
    restarts turned off.

    Expected: both end as STOPPED. Only the heartbeat one is marked as given up."""
    monkeypatch.setattr(random, "uniform", lambda *_args: 0.0)
    mgr = _backend(SLEEP, auto_restart=False)
    mgr.heartbeat_interval = 0.05 if stopped_by == "missed heartbeats" else 60.0
    recorder = Recorder(mgr)

    mgr.start("test")
    if stopped_by == "user":
        mgr.stop("test")
    final = recorder.wait_for(lambda health: health.state is AppState.STOPPED)

    assert final == SubsystemHealth(AppState.STOPPED, gave_up=stopped_by == "missed heartbeats")


@allure.story("Restart")
@pytest.mark.parametrize("after_failure", [True, False])
@allure.title("A restart can be told from one that applies settings (after_failure={after_failure})")
def test_restart_says_why(after_failure: bool):
    """A running child is restarted, because it stopped responding or to apply new settings.

    Expected: will_restart is set on the way down only after a failure, since the banner calls that a crash."""
    mgr = _backend(SLEEP)
    recorder = Recorder(mgr)

    mgr.start("test")
    mgr.restart("test", after_failure=after_failure)
    mgr.stop("test")

    assert [(health.state, health.will_restart) for health in recorder.health[:4]] == [
        (AppState.STARTING, False),
        (AppState.STOPPING, after_failure),
        (AppState.RESTARTING, after_failure),
        (AppState.STARTING, False),
    ]


@allure.story("Restart")
@allure.title("A restart does not start the child again once the launcher is closing")
def test_no_start_while_closing():
    """The launcher starts to close while a running child is being restarted.

    Expected: the child is stopped and no new one is started, since nothing would stop that one."""
    mgr = _backend(SLEEP)
    recorder = Recorder(mgr)
    mgr.start("test")

    mgr.window.closing.set()
    mgr.restart("test")

    assert not mgr.is_running
    assert [health.state for health in recorder.health].count(AppState.STARTING) == 1


@allure.story("Stop")
@allure.title("Health is announced for a subsystem that has no card")
def test_hidden_subsystem_announces_health():
    """The broker is not displayed, so it has never announced its status.

    Expected: health_changed still fires. Nothing works without the broker, so the banner has to know."""
    mgr = BrokerAppMgr(_config())
    mgr.get_launch_command = lambda: [sys.executable, "-c", SLEEP]
    recorder = Recorder(mgr)

    mgr.start("test")
    mgr.stop("test")

    assert [health.state for health in recorder.health] == [AppState.STARTING, AppState.STOPPING, AppState.STOPPED]


@allure.story("Receiving data")
@allure.title("A stop clears the receiving flag, and a late token cannot set it again")
def test_receiving_follows_the_process():
    """The child reports that data is arriving, and is then stopped. Another token arrives afterwards, as the last
    lines of a dead process can.

    Expected: receiving is None, then True while it runs, then None. The late token is claimed but changes nothing."""
    mgr = _backend(f"print('<<PNG_RECEIVING:1>>', flush=True); {SLEEP}")
    arrived = threading.Event()
    mgr.receiving_changed.connect(arrived.set, DIRECT)
    assert mgr.receiving is None

    mgr.start("test")
    assert arrived.wait(TIMEOUT_S)
    assert mgr.receiving is True

    mgr.stop("test")
    assert mgr.receiving is None
    assert mgr._handle_receiving_notification("<<PNG_RECEIVING:1>>") is True
    assert mgr.receiving is None


@allure.story("Saves")
@allure.title("A failed save is remembered until the next save starts")
def test_failed_save_is_remembered():
    """A save starts, fails and ends, as the backend reports it. Then another starts and ends.

    Expected: last_save_failed stays set after the first one's end token, and clears when the second starts."""
    mgr = _backend("")

    mgr._handle_pngt_write_notification("<<PNG_PNGT_SAVE_START:a.pngt>>")
    assert (mgr.is_saving, mgr.last_save_failed) == (True, False)
    assert mgr._handle_save_failed_notification("<<PNG_SESSION_SAVE_FAILED:a.pngt>>")
    mgr._handle_pngt_write_notification("<<PNG_PNGT_SAVE_END:a.pngt>>")
    assert (mgr.is_saving, mgr.last_save_failed) == (False, True)

    mgr._handle_pngt_write_notification("<<PNG_PNGT_SAVE_START:b.pngt>>")
    assert (mgr.is_saving, mgr.last_save_failed) == (True, False)


@allure.story("Sessions")
@allure.title("The web manager keeps the last sessions summary")
def test_web_manager_keeps_the_summary():
    """A log line, then a sessions summary token.

    Expected: the log line is left for the log. The token is claimed and its summary kept."""
    mgr = WebAppMgr(_config())

    assert not mgr._handle_sessions_summary("a log line")
    assert mgr.sessions_summary is None
    assert mgr._handle_sessions_summary('<<PNG_SESSIONS_SUMMARY:{"count": 0, "latest": null}>>')
    assert mgr.sessions_summary == {"count": 0, "latest": None}


@allure.story("Settings")
@allure.title("Every exit reason that names a setting points at a real one")
def test_exit_reason_settings_exist():
    """Collects the exit reasons of every manager.

    Expected: a reason has a settings_path whenever it has the display text, and the path is a PngSettings field."""
    settings = PngSettings()
    mgrs = [BackendAppMgr(_config(), replay_server=False), WebAppMgr(_config()), BrokerAppMgr(_config()),
            McpAppMgr(_config())]
    reasons = [reason for mgr in mgrs for reason in mgr.exit_reasons.values() if reason.settings_field]

    assert len(reasons) == 6
    for reason in reasons:
        section, field = reason.settings_path.split(".")
        assert field in type(getattr(settings, section)).model_fields


# ------------------------- SHUTDOWN CHECK -----------------------------------------------------------------------------

class FakeChild:
    """Answers a manager's shutdown checks over real IPC, each with the next of replies. None is no answer in time."""

    def __init__(self, mgr: PngAppMgrBase, replies: List[Optional[dict]]) -> None:
        self.reasons: List[str] = []
        self._replies = replies
        self._server = IpcServerSync(name="fake-child")
        self._server.on_shutdown_check(self._reply)
        self._thread = self._server.serve_in_thread(timeout=0.1)
        mgr._run = Mock(ipc_port=self._server.port)
        mgr.shutdown_check_timeout_ms = 600

    def _reply(self, args: dict) -> dict:
        self.reasons.append(args["reason"])
        reply = self._replies.pop(0)
        if reply is None:
            time.sleep(0.7)     # Just past the first timeout, which leaves the retry most of its own
            return {"status": "success", "blockers": []}
        return reply

    def stop(self) -> None:
        """End the server's thread and close its socket."""
        self._server._running = False
        self._thread.join(TIMEOUT_S)
        # Not close(), which does nothing once the server stopped serving. Freeing it later hangs or crashes
        self._server.sock.close(linger=0)
        self._server.ctx.term()


BAKU_RACE = {"session_uid": 1, "session_type": "Race", "circuit": "Baku"}
UNSAVED = {"code": "unsaved-session", "detail": {**BAKU_RACE, "was_saved": False}}
CHANGED = {"code": "unsaved-session", "detail": {**BAKU_RACE, "was_saved": True}}
SAVING = {"code": "save-in-progress", "detail": BAKU_RACE}


@allure.story("Shutdown check")
@pytest.mark.parametrize("case, replies, expected", [
    ("safe", [{"status": "success", "blockers": []}], []),
    ("unsaved session", [{"status": "success", "blockers": [UNSAVED]}], [("Race at Baku has not been saved.", False)]),
    ("changed since a save", [{"status": "success", "blockers": [CHANGED]}],
     [("Race at Baku has changed since it was last saved.", False)]),
    ("save running", [{"status": "success", "blockers": [SAVING]}], [("Saving Race at Baku...", True)]),
    ("unknown code", [{"status": "success", "blockers": [{"code": "new", "detail": {}}]}], []),
    ("error", [{"status": "error", "message": "boom"}], []),
    ("busy once", [None, {"status": "success", "blockers": [UNSAVED]}], [("Race at Baku has not been saved.", False)]),
    ("stuck", [None, None], []),
])
@allure.title("The manager's reading of a shutdown check: {case}")
def test_shutdown_check(case: str, replies: List[Optional[dict]], expected: List[tuple]):
    """Core answers the check with no blocker, a known or unknown one, an error, or not in time.

    Expected: each known blocker with its text and whether to wait for it. One late answer is asked for again. Two
    late ones, an error or an unknown code count as safe, so a stuck child cannot keep the launcher open. The log
    warns when there was no usable answer."""
    mgr = _backend("")
    mgr.warning_log = Mock()
    child = FakeChild(mgr, list(replies))
    try:
        blockers = mgr.query_shutdown_blockers("launcher-exit")
    finally:
        child.stop()

    assert [(handler.describe(blocker.detail), handler.wait) for blocker, handler in blockers] == expected
    assert set(child.reasons) == {"launcher-exit"}
    assert mgr.warning_log.called is (case in ("error", "stuck"))


@allure.story("Shutdown check")
@allure.title("A subsystem that is not running blocks nothing")
def test_shutdown_check_not_running():
    """Asks a manager that never started its child.

    Expected: no blockers, straight away."""
    assert _backend("").query_shutdown_blockers("launcher-exit") == []

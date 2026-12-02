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

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import asyncio
import logging
from typing import List

import allure
import pytest

from lib.periodic_task import PeriodicClock, periodic_task

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

pytestmark = [allure.epic("Utilities"), allure.feature("Periodic task")]

# -------------------------------------- FIXTURES -----------------------------------------------------------------------

@pytest.fixture
def logger():
    log = logging.getLogger("tests_periodic_task")
    log.addHandler(logging.NullHandler())
    return log


class FakeClock(PeriodicClock):
    """A PeriodicClock moved only by the task and by sleeps. Sleeps still yield to the loop.
    Set late_by to make the next sleep wake that many seconds late, as a busy loop would."""

    def __init__(self) -> None:
        self.now = 0.0
        self.late_by = 0.0

    def time(self) -> float:
        """Current fake time in seconds."""
        return self.now

    async def sleep(self, delay: float) -> None:
        """Advance by delay (plus late_by, once) and yield."""
        self.now += max(delay, 0.0) + self.late_by
        self.late_by = 0.0
        await asyncio.sleep(0)


@pytest.fixture
def clock() -> FakeClock:
    """A fake clock to pass to periodic_task. Its random start stagger moves the clock, so compare start times
    relative to the first run."""
    return FakeClock()


def _relative(starts: List[float]) -> List[float]:
    """Start times relative to the first run."""
    return [start - starts[0] for start in starts]

# -------------------------------------- TESTS --------------------------------------------------------------------------

@allure.story("Lifecycle")
@allure.title("Runs the task repeatedly until shutdown")
async def test_runs_task_coro_repeatedly_until_shutdown(logger):
    """The task sets the shutdown event on its third run.

    Expected: exactly three runs, in order.
    """
    shutdown_event = asyncio.Event()
    calls = []

    async def tick():
        calls.append(len(calls))
        if len(calls) >= 3:
            shutdown_event.set()

    await periodic_task(10, shutdown_event, logger, tick)

    assert calls == [0, 1, 2]


@allure.story("Lifecycle")
@allure.title("Passes args and kwargs through to the task")
async def test_passes_through_args_and_kwargs(logger):
    """periodic_task is given positional and keyword arguments for the task.

    Expected: the task receives them unchanged.
    """
    shutdown_event = asyncio.Event()
    received = []

    async def tick(a, b, kw=None):
        received.append((a, b, kw))
        shutdown_event.set()

    await periodic_task(10, shutdown_event, logger, tick, 1, 2, kw="x")

    assert received == [(1, 2, "x")]


@allure.story("Lifecycle")
@allure.title("Shutdown set before start runs the task zero times")
async def test_shutdown_event_already_set_runs_zero_iterations(logger):
    """The shutdown event is set before periodic_task starts.

    Expected: the task never runs.
    """
    shutdown_event = asyncio.Event()
    shutdown_event.set()
    calls = []

    async def tick():
        calls.append(1)

    await periodic_task(10, shutdown_event, logger, tick)

    assert calls == []


@allure.story("Lifecycle")
@allure.title("An exception in the task is logged and the loop continues")
async def test_exception_in_task_coro_is_swallowed_and_loop_continues(logger):
    """The task raises on its first run and sets shutdown on its second.

    Expected: both runs happen.
    """
    shutdown_event = asyncio.Event()
    calls = []

    async def tick():
        calls.append(len(calls))
        if len(calls) == 1:
            raise RuntimeError("boom")
        if len(calls) >= 2:
            shutdown_event.set()

    await periodic_task(10, shutdown_event, logger, tick)

    assert calls == [0, 1]


@allure.story("Scheduling")
@allure.title("Runs start on the interval grid")
async def test_runs_start_on_the_grid(logger, clock: FakeClock):
    """A 10 ms task whose runs take 8 ms (more than half the interval), stopped after four runs, on a fake clock.

    Expected: runs start at 0, 10, 20 and 30 ms. The run time neither shifts the grid nor causes skips.
    """
    shutdown_event = asyncio.Event()
    starts: List[float] = []

    async def tick():
        starts.append(clock.now)
        clock.now += 0.008
        if len(starts) >= 4:
            shutdown_event.set()

    await periodic_task(10, shutdown_event, logger, tick, clock=clock)

    assert _relative(starts) == pytest.approx([0.0, 0.010, 0.020, 0.030])


@allure.story("Scheduling")
@allure.title("A run that overruns by {overrun_ms} ms skips the missed slot(s) and next starts at {next_start_ms} ms")
@pytest.mark.parametrize(("overrun_ms", "next_start_ms"), [(15, 20), (21, 30), (25, 30)])
async def test_missed_slot_is_skipped_not_run_late(logger, clock: FakeClock, overrun_ms: int, next_start_ms: int):
    """A 10 ms task whose first run takes overrun_ms, on a fake clock. Later runs take no time.

    Expected: the next run starts on the first grid slot after the overrun ends, never straight after it.
    """
    shutdown_event = asyncio.Event()
    starts: List[float] = []

    async def tick():
        starts.append(clock.now)
        if len(starts) == 1:
            clock.now += overrun_ms / 1000
        if len(starts) >= 3:
            shutdown_event.set()

    await periodic_task(10, shutdown_event, logger, tick, clock=clock)

    assert _relative(starts) == pytest.approx([0.0, next_start_ms / 1000, (next_start_ms + 10) / 1000])


@allure.story("Scheduling")
@allure.title("A run that wakes {late_ms} ms late keeps the next slot")
@pytest.mark.parametrize("late_ms", [4, 8])
async def test_late_run_keeps_the_next_slot(logger, clock: FakeClock, late_ms: int):
    """A 10 ms task whose runs take no time, on a fake clock. The sleep before the second run wakes late_ms late,
    so the second run starts at 10 + late_ms ms, before the 20 ms slot has passed.

    Expected: the third run keeps the 20 ms slot. Only slots that have passed are skipped.
    """
    shutdown_event = asyncio.Event()
    starts: List[float] = []

    async def tick():
        starts.append(clock.now)
        if len(starts) == 1:
            clock.late_by = late_ms / 1000
        if len(starts) >= 3:
            shutdown_event.set()

    await periodic_task(10, shutdown_event, logger, tick, clock=clock)

    assert _relative(starts) == pytest.approx([0.0, (10 + late_ms) / 1000, 0.020])


@allure.story("Scheduling")
@allure.title("A task that always overruns still yields and does not pile up")
async def test_constant_overrun_does_not_pile_up(logger):
    """Every run takes 20 ms against a 1 ms interval, on the real clock.

    Expected: three runs finish well inside the 2 s timeout.
    """
    shutdown_event = asyncio.Event()
    calls = []

    async def tick():
        calls.append(len(calls))
        await asyncio.sleep(0.02)
        if len(calls) >= 3:
            shutdown_event.set()

    await asyncio.wait_for(
        periodic_task(1, shutdown_event, logger, tick),
        timeout=2.0,
    )

    assert calls == [0, 1, 2]

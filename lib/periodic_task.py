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
import random
from abc import ABC, abstractmethod
from typing import Any, Awaitable, Callable, Optional

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class PeriodicClock(ABC):
    """Time source for periodic_task: monotonic seconds, and an async sleep."""

    @abstractmethod
    def time(self) -> float:
        """Current time in seconds."""

    @abstractmethod
    async def sleep(self, delay: float) -> None:
        """Sleep for delay seconds."""


class LoopClock(PeriodicClock):
    """The running event loop's clock and asyncio.sleep. periodic_task's default."""

    def time(self) -> float:
        """Current loop time in seconds."""
        return asyncio.get_running_loop().time()

    async def sleep(self, delay: float) -> None:
        """asyncio.sleep(delay)."""
        await asyncio.sleep(delay)

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

async def periodic_task(
    interval_ms: int,
    shutdown_event: asyncio.Event,
    logger: logging.Logger,
    task_coro: Callable[..., Awaitable[Any]],
    *args,
    clock: Optional[PeriodicClock] = None,
    **kwargs) -> None:
    """Utility to run a periodic task with deadline scheduling. Runs start on a fixed grid of interval_ms.
    A slot that has already passed when the previous run finishes is skipped, not run late.

    Args:
        interval_ms (int): Interval in milliseconds
        shutdown_event (asyncio.Event): Event to signal shutdown
        logger (logging.Logger): Logger
        task_coro: Coroutine function to run periodically
        *args: Positional arguments to pass to task_coro
        clock (Optional[PeriodicClock]): Time source. Defaults to LoopClock
        **kwargs: Keyword arguments to pass to task_coro
    """
    clock = clock or LoopClock()
    await clock.sleep(random.uniform(0, 0.2)) # Stagger start times
    interval = interval_ms / 1000.0
    next_tick = clock.time()

    task = asyncio.current_task()
    task_name = task.get_name() if task else "<unknown>"

    logger.debug("%s: Starting periodic task", task_name)

    while not shutdown_event.is_set():
        next_tick += interval
        try:
            await task_coro(*args, **kwargs)
        except Exception as e: # pylint: disable=broad-except
            logger.exception("%s: Error running periodic task %s", task_name, e)

        now = clock.time()
        if interval and next_tick < now:
            # Skip missed slots rather than run them back to back. A 0 interval just runs back to back
            next_tick += (int((now - next_tick) // interval) + 1) * interval
        await clock.sleep(next_tick - now)

    logger.debug("%s: Shutting down periodic task", task_name)

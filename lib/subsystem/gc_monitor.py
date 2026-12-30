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

import gc
import time
from lib.logger import PngLogger
from typing import Any, Dict

from lib.event_counter import EventCounter
from lib.event_counter.base import Stat

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class GcMonitor:
    """Times every garbage collection in this process and logs the slow ones.

    Usage:
        monitor = GcMonitor(logger)
        monitor.start()
        ...
        stats = monitor.get_stats()
        monitor.stop()
    """

    PAUSE = "__PAUSE__"
    SLOW = "__SLOW__"
    TRACKED_OBJECTS = "__TRACKED_OBJECTS__"
    TOTAL = "__TOTAL__"
    SLOW_PAUSE_MS = 100.0

    def __init__(self, logger: PngLogger, slow_pause_ms: float = SLOW_PAUSE_MS) -> None:
        """
        Args:
            logger (PngLogger): Gets a warning for every collection slower than slow_pause_ms
            slow_pause_ms (float): Pause in ms from which a collection is logged and counted as slow
        """
        self._logger = logger
        self._slow_pause_ns = int(slow_pause_ms * 1_000_000)
        self._started_ns = 0
        self._stats = EventCounter()

    def start(self) -> None:
        """Start timing collections. Call once, paired with stop()."""
        gc.callbacks.append(self._on_gc)

    def stop(self) -> None:
        """Stop timing collections. The stats gathered so far are kept."""
        gc.callbacks.remove(self._on_gc)

    def get_stats(self) -> Dict[str, Any]:
        """EventCounter stats, with one subcategory per generation ("gen0", "gen1", "gen2"):
            __PAUSE__: each collection's pause, as a latency (count, min/max/avg, percentiles, in ns)
            __SLOW__: collections at or over the slow threshold
            __TRACKED_OBJECTS__/__TOTAL__: how many objects the collector tracks now

        Counting the tracked objects walks every one of them, so call this rarely (the launcher asks once, at
        shutdown). A category with nothing recorded yet is absent.

        Returns:
            Dict[str, Any]: category -> subcategory -> stat
        """
        stats = self._stats.get_stats()
        stats[self.TRACKED_OBJECTS] = {self.TOTAL: Stat(count=len(gc.get_objects())).to_dict()}
        return stats

    def _on_gc(self, phase: str, info: Dict[str, int]) -> None:
        if phase == "start":
            self._started_ns = time.perf_counter_ns()
            return
        started_ns, stopped_ns = self._started_ns, time.perf_counter_ns()
        generation = f"gen{info['generation']}"
        self._stats.track_packet_latency(self.PAUSE, generation, started_ns, stopped_ns)
        if stopped_ns - started_ns >= self._slow_pause_ns:
            self._stats.track_event(self.SLOW, generation)
            self._logger.silent_warning("Slow garbage collection: %s took %.1f ms", generation,
                                 (stopped_ns - started_ns) / 1_000_000)

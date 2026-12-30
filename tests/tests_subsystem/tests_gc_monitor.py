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
# pylint: skip-file

import gc
import logging
from typing import Iterator

import allure
import pytest

from lib.subsystem.gc_monitor import GcMonitor
from lib.logger import SILENT_WARNING_LEVEL

pytestmark = [allure.epic("Utilities"), allure.feature("GC monitor")]

LOGGER = logging.getLogger("tests_gc_monitor")


def _full_collections(stats: dict) -> int:
    return stats.get(GcMonitor.PAUSE, {}).get("gen2", {}).get("count", 0)

# ----------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def monitor() -> Iterator[GcMonitor]:
    """A started GcMonitor, stopped at teardown so no callback outlives the test."""
    gc_monitor = GcMonitor(LOGGER)
    gc_monitor.start()
    yield gc_monitor
    gc_monitor.stop()


@allure.story("Timing")
@allure.title("A full collection is counted and timed")
def test_full_collection_is_counted(monitor: GcMonitor):
    """Forces a full collection.

    Expected: at least one more gen2 pause, with a maximum of at least its minimum, and a positive tracked-object
    count."""
    before = _full_collections(monitor.get_stats())

    gc.collect()

    stats = monitor.get_stats()
    pause = stats[GcMonitor.PAUSE]["gen2"]
    assert pause["count"] >= before + 1
    assert pause["max_ns"] >= pause["min_ns"] >= 0
    assert stats[GcMonitor.TRACKED_OBJECTS][GcMonitor.TOTAL]["count"] > 0


@allure.story("Slow collections")
@allure.title("A collection at or over the threshold is logged and counted as slow")
def test_slow_collection_is_logged(caplog: pytest.LogCaptureFixture):
    """A monitor whose slow threshold is 0 ms, then a full collection.

    Expected: a "Slow garbage collection" warning for generation 2, and a slow generation-2 collection."""
    slow = GcMonitor(LOGGER, slow_pause_ms=0.0)
    slow.start()
    try:
        with caplog.at_level(SILENT_WARNING_LEVEL, logger=LOGGER.name):
            gc.collect()
    finally:
        slow.stop()

    assert slow.get_stats()[GcMonitor.SLOW]["gen2"]["count"] >= 1
    assert any("Slow garbage collection: gen2" in record.getMessage() for record in caplog.records)


@allure.story("Slow collections")
@allure.title("A collection under the threshold is not logged")
def test_fast_collection_is_not_logged(caplog: pytest.LogCaptureFixture):
    """A monitor with a 60 s slow threshold, then a full collection.

    Expected: no warning and no slow collection."""
    patient = GcMonitor(LOGGER, slow_pause_ms=60_000.0)
    patient.start()
    try:
        with caplog.at_level(SILENT_WARNING_LEVEL, logger=LOGGER.name):
            gc.collect()
    finally:
        patient.stop()

    assert GcMonitor.SLOW not in patient.get_stats()
    assert not caplog.records


@allure.story("Lifecycle")
@allure.title("A stopped monitor keeps its stats and counts nothing more")
def test_stop_keeps_stats():
    """Starts a monitor, forces a full collection, stops it, then forces another.

    Expected: the second collection leaves the stats as the first one left them."""
    gc_monitor = GcMonitor(LOGGER)
    gc_monitor.start()
    gc.collect()
    gc_monitor.stop()
    counted = _full_collections(gc_monitor.get_stats())
    gc.collect()

    assert gc_monitor._on_gc not in gc.callbacks
    assert counted >= 1
    assert _full_collections(gc_monitor.get_stats()) == counted

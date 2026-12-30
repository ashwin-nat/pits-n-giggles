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

from collections import defaultdict
from typing import Dict, Optional

import time

from .base import Stat
from .frame_render import FrameTimingStat
from .latency import LabelledLatencyStat, LatencyStat
from .packet import PacketStat
from .present_smoothness import PresentSmoothnessStat

# -------------------------------------- CLASS DEFINITIONS -------------------------------------------------------------


class EventCounter:
    """
    Generic hierarchical stats tracker.

    Structure:
        category -> subcategory -> Stat

    Caller is responsible for using the correct API:
        - track_event()
        - track_packet()
        - track_packet_latency()
        - track_labelled_latency()
        - track_frame_render()
        - track_present()
    """

    def __init__(self) -> None:
        """Initialize an empty hierarchical stats store."""
        # Only outer level uses defaultdict
        self._stats: Dict[str, Dict[str, Stat]] = defaultdict(dict)

    # --------------------------------------------------
    # Tracking APIs
    # --------------------------------------------------

    def track_event(self, category: str, subcategory: str, count: int = 1) -> None:
        """Record count-only event occurrences under `category/subcategory`.

        Args:
            category: Top-level group name.
            subcategory: Nested stat name.
            count: Number of occurrences to add to the counter.
        """
        bucket = self._stats[category]

        stat = bucket.get(subcategory)
        if stat is None:
            stat = Stat()
            bucket[subcategory] = stat

        stat.increment(count)

    def track_packet(self, category: str, subcategory: str, size: int) -> None:
        """Record a packet event and accumulate its payload size in bytes."""
        bucket = self._stats[category]

        stat = bucket.get(subcategory)
        if stat is None:
            stat = PacketStat()
            bucket[subcategory] = stat

        stat.increment_with_size(size)

    def track_packet_latency(self, category: str, subcategory: str, send_ts_ns: int,
                             recv_ts_ns: Optional[int] = None) -> None:
        """Record a packet latency sample under `category/subcategory`.

        Args:
            category: Top-level group name (for example, `udp`).
            subcategory: Nested stat name (for example, `ingest`).
            send_ts_ns: Sender timestamp in nanoseconds.
            recv_ts_ns: Receiver timestamp in nanoseconds (Optional).
        """
        if recv_ts_ns is None:
            recv_ts_ns = time.time_ns()

        bucket = self._stats[category]

        stat = bucket.get(subcategory)
        if stat is None:
            stat = LatencyStat()
            bucket[subcategory] = stat

        stat.observe_packet(send_ts_ns, recv_ts_ns)

    def track_labelled_latency(self, category: str, subcategory: str, start_ns: int, end_ns: int,
                               label: str) -> None:
        """Record a duration under `category/subcategory`, keeping the label of the longest one.

        Args:
            category: Top-level group name.
            subcategory: Nested stat name.
            start_ns: Start timestamp in nanoseconds.
            end_ns: End timestamp in nanoseconds, from the same clock.
            label: What was timed, such as a file name.
        """
        bucket = self._stats[category]

        stat = bucket.get(subcategory)
        if stat is None:
            stat = LabelledLatencyStat()
            bucket[subcategory] = stat

        stat.observe_packet(start_ns, end_ns, label)

    def track_frame_render(self, category: str, subcategory: str, now_ns: int,
                           fps: int) -> None:
        """Record a frame timestamp sample under `category/subcategory`.

        Args:
            category: Top-level group name (for example, `qml_overlay`).
            subcategory: Nested stat name (for example, `hud`).
            now_ns: Current frame timestamp in nanoseconds.
            fps: Target frames per second used to derive frame budget.
        """
        bucket = self._stats[category]

        stat = bucket.get(subcategory)
        if stat is None:
            stat = FrameTimingStat(frame_budget_ns=1_000_000_000 // fps)
            bucket[subcategory] = stat

        stat.observe_frame(now_ns)

    def track_present(self, category: str, subcategory: str, now_ns: int,
                      period_ns: int) -> None:
        """Record a presented-frame timestamp sample under `category/subcategory`.

        Unlike track_frame_render(), presents have no rate contract: intervals
        are recorded only inside active bursts, long gaps count as idle
        boundaries, and intervals beyond the hitch threshold count as hitches.

        Args:
            category: Top-level group name (for example, `qml_overlay`).
            subcategory: Nested stat name (for example, `hud`).
            now_ns: Presentation timestamp in nanoseconds (captured at emission).
            period_ns: Display period of the window's current screen in nanoseconds.
        """
        bucket = self._stats[category]

        stat = bucket.get(subcategory)
        if stat is None:
            stat = PresentSmoothnessStat()
            bucket[subcategory] = stat

        stat.observe_present(now_ns, period_ns)

    def reset_frame_timing(self, category: str, subcategory: str) -> None:
        """Reset the frame timing baseline for the given category/subcategory.

        Discards the last-seen timestamp so the next observed frame starts a
        fresh interval, preventing hidden-period gaps from inflating frame
        interval statistics.

        It is the caller's responsibility to ensure that the category/subcategory
        exists before calling this function.

        Args:
            category: Top-level group name (for example, `qml_overlay`).
            subcategory: Nested stat name (for example, `hud`).
        """
        stat: Optional[FrameTimingStat] = self._stats.get(category, {}).get(subcategory)
        if stat is not None:
            stat.last_ts_ns = 0

    # --------------------------------------------------
    # Access
    # --------------------------------------------------

    def get_stats(self) -> dict:
        """Return a serialized snapshot of all tracked stats."""
        return {
            category: {
                subcategory: stat.to_dict()
                for subcategory, stat in bucket.items()
            }
            for category, bucket in self._stats.items()
        }

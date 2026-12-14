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

from logging import Logger
from typing import Dict, Optional, Set

from lib.f1_types import F1PacketBase, F1PacketType

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class SessionFrameGate:
    """
    Enforces monotonic ordering and per-frame packet-type uniqueness
    based on (sessionUID, overallFrameIdentifier, packetId).

    If disabled, all packets are accepted.

    Rules:
        - First packet is accepted.
        - New sessionUID resets internal ordering.
        - overallFrameIdentifier == 0 resets ordering.
        - Frame must be monotonic (no backward frames).
        - Only one packet per packet type is allowed per frame, except for EVENT and SESSION_HISTORY.
    """

    __slots__ = (
        "_enabled",
        "_last_session_uid",
        "_last_frame",
        "_seen_packet_types",
        "_last_drop_reason",
    )

    _OOO_REASON = "OUT_OF_ORDER_PKT"
    _DUP_REASON = "DUPLICATE_PACKET_TYPE"

    # The game sends several of these in one frame: events in bursts (BUTN then FLBK), and
    # session history for every car at once
    _MULTI_PER_FRAME_TYPES = frozenset({F1PacketType.EVENT, F1PacketType.SESSION_HISTORY})

    def __init__(self, enabled: bool = True) -> None:
        """
        Initialize the SessionFrameGate.

        Args:
            enabled: If False, all packets are accepted without validation.
        """
        self._enabled: bool = enabled
        self._last_session_uid: Optional[int] = None
        self._last_frame: Optional[int] = None
        self._seen_packet_types: Set[F1PacketType] = set()
        self._last_drop_reason: Optional[str] = None

    def should_accept(self, packet: F1PacketBase) -> bool:
        """
        Determine whether a packet should be accepted.

        Rules enforced:
            - Packets must arrive in non-decreasing overallFrameIdentifier order.
            - Only one packet per packet type is allowed per overall frame, except for EVENT and
              SESSION_HISTORY packets.
            - Session changes reset internal state.
            - overallFrameIdentifier == 0 is treated as a reset and always accepted.

        Args:
            packet: Parsed telemetry packet.

        Returns:
            True if packet should be processed.
            False if packet should be dropped.
        """

        self._last_drop_reason = None
        if not self._enabled:
            return True

        header = packet.m_header
        session_uid = header.m_sessionUID
        frame = header.m_overallFrameIdentifier
        packet_type = header.m_packetId

        # First packet
        if self._last_session_uid is None:
            self._last_session_uid = session_uid
            self._last_frame = frame
            self._seen_packet_types = set() if frame == 0 else {packet_type}
            return True

        # Session change
        if session_uid != self._last_session_uid:
            self._last_session_uid = session_uid
            self._last_frame = frame
            self._seen_packet_types = set() if frame == 0 else {packet_type}
            return True

        # ---- Special Case: frame == 0 ----
        if frame == 0:
            # Treat as reset / unstable state.
            # Always accept. Do not enforce uniqueness.
            self._last_frame = 0
            self._seen_packet_types = set()
            return True

        # ---- From here on, frame > 0 ----
        # Backward frame
        if self._last_frame is not None and frame < self._last_frame:
            self._last_drop_reason = self._OOO_REASON
            return False

        # New forward frame
        if self._last_frame is None or frame > self._last_frame:
            self._last_frame = frame
            self._seen_packet_types = {packet_type}
            return True

        # Same frame -> enforce uniqueness
        if packet_type in self._seen_packet_types and packet_type not in self._MULTI_PER_FRAME_TYPES:
            self._last_drop_reason = self._DUP_REASON
            return False

        self._seen_packet_types.add(packet_type)
        return True

    def should_drop(self, packet: F1PacketBase) -> bool:
        """
        Determine whether a packet should be dropped.

        Args:
            packet: Parsed telemetry packet.

        Returns:
            True if packet should be dropped.
            False if packet should be processed.
        """
        return not self.should_accept(packet)

    @property
    def last_drop_reason(self) -> Optional[str]:
        """Can be none if packet was not dropped. It is the caller's responsibility to check."""
        return self._last_drop_reason

class LapDataFrameHoles:
    """Counts holes in the LAP_DATA overall-frame sequence: packets lost before they could be parsed.

    Usage:
        holes = LapDataFrameHoles(logger)
        holes.track(packet)     # every accepted packet; anything but LAP_DATA is ignored
        holes.get_stats()
    """

    __slots__ = ("_logger", "_session_uid", "_last_frame", "_holes", "_missing_frames", "_largest_step")

    # Clean recordings step 1 to 3 frames between LAP_DATA packets
    HOLE_MIN_STEP = 5
    # Half a second at 60 Hz
    WARN_MIN_STEP = 30

    def __init__(self, logger: Optional[Logger]) -> None:
        """
        Args:
            logger (Optional[Logger]): Gets a warning for every step of WARN_MIN_STEP frames or more
        """
        self._logger = logger
        self._session_uid: Optional[int] = None
        self._last_frame: Optional[int] = None
        self._holes = 0
        self._missing_frames = 0
        self._largest_step = 0

    def track(self, packet: F1PacketBase) -> None:
        """Check one packet's overall frame against the last LAP_DATA's. A new session, frame 0 or a step back
        restarts the sequence without counting a hole.

        Args:
            packet (F1PacketBase): Parsed telemetry packet
        """
        header = packet.m_header
        if header.m_packetId != F1PacketType.LAP_DATA:
            return
        frame = header.m_overallFrameIdentifier
        prev_frame = self._last_frame
        self._last_frame = frame
        if header.m_sessionUID != self._session_uid:
            self._session_uid = header.m_sessionUID
            return
        if prev_frame is None or frame <= prev_frame:
            return

        step = frame - prev_frame
        if step < self.HOLE_MIN_STEP:
            return
        self._holes += 1
        self._missing_frames += step - 1
        self._largest_step = max(self._largest_step, step)
        if step >= self.WARN_MIN_STEP and self._logger:
            self._logger.warning("LAP_DATA frame hole: %d frames missing before overall frame %d "
                                 "(session time %.2f s, player lap %s)",
                                 step - 1, frame, header.m_sessionTime, self._player_lap(packet))

    def get_stats(self) -> Dict[str, int]:
        """
        Returns:
            Dict[str, int]: holes, missing_frames and largest_step since start
        """
        return {
            "holes": self._holes,
            "missing_frames": self._missing_frames,
            "largest_step": self._largest_step,
        }

    @staticmethod
    def _player_lap(packet: F1PacketBase) -> Optional[int]:
        idx = packet.m_header.m_playerCarIndex
        lap_data = packet.m_lapData
        return lap_data[idx].m_currentLapNum if idx < len(lap_data) else None

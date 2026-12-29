# MIT License
#
# Copyright (c) [2025] [Ashwin Natarajan]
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

import os
from time import perf_counter_ns
from typing import Any, Callable, Dict, Optional, Tuple, Type

from pydantic import ValidationError
from PySide6.QtCore import (QDeadlineTimer, QMetaObject, QMutex, QMutexLocker,
                            QObject, QPoint, Qt, QTimer, QtMsgType,
                            QWaitCondition, Signal, Slot,
                            qInstallMessageHandler)
from PySide6.QtWidgets import QApplication

from lib.config import OverlayId, PngSettings
from lib.event_counter import EventCounter
from lib.logger import PngLogger
from lib.mailbox import LatestSlot

from ..hf_types import HighFreqBase
from ..overlays import BaseOverlay
from .overlay_popover import OverlayPopover
from .settings_store import SettingsStore

# -------------------------------------- CONSTANTS ----------------------------------------------------------------------

# Topics carrying an idempotent full-state snapshot: coalescing to the latest value is safe.
# Everything else is an imperative command (e.g. toggle/step actions) where every message must
# be processed in order, so it is excluded from coalescing.
STATE_TOPICS = frozenset({
    "race_table_update",
    "stream_overlay_update",
})

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class _TopicSignal(QObject):
    """Per-topic command signal proxy. One instance per event type; only overlays that
    actually handle that event type are connected, instead of every command fanning out
    to every registered overlay."""
    # object, not str: a str signal would hand the slot a plain str instead of the OverlayId
    signal = Signal(object, bool, str, object)  # recipient (None = broadcast), priority, event, data


class WindowManager(QObject):

    mgmt_request_signal = Signal(object, int, str, object)  # recipient, request_id, request_type, request_data
    mgmt_response_signal = Signal(int, str, object)         # request_id, request_type, response_data

    def __init__(self,
                 logger: PngLogger,
                 settings: PngSettings,
                 post_init_cb: Optional[Callable[[], None]] = None):
        """Initialize window manager.

        Args:
            logger: Logger
            settings: App settings
            post_init_cb: Called once the event loop is running
        """
        # Every Qt environment variable is resolved here, in one place and before QApplication
        # exists - Qt reads them while constructing it and ignores later changes.
        if settings.Display.use_cpu_acceleration:
            os.environ["QT_QUICK_BACKEND"] = "software"

        # The threaded loop is the one #273 measured, but the software backend renders
        # incorrectly under it: image textures intermittently fail to materialise, leaving SVG
        # icons as blank boxes at the correct layout size. Which icons drop out varies by run and
        # by machine - a race, not an unsupported feature. Read back off QT_QUICK_BACKEND rather
        # than the config flag so an externally exported backend is covered too. Shipped blank
        # icons on the software backend from v4.1.0 to v4.4.0-beta.3.
        software_backend = os.environ.get("QT_QUICK_BACKEND") == "software"
        os.environ.setdefault("QSG_RENDER_LOOP", "basic" if software_backend else "threaded")

        self.app = QApplication()
        super().__init__()
        self.logger = logger
        self.logger.silent("Using %s Qt Quick backend",
                           "software (CPU)" if software_backend else "hardware (GPU)")
        self.logger.silent("QSG_RENDER_LOOP = %s", os.environ.get("QSG_RENDER_LOOP", "(not set)"))
        self.overlays: Dict[OverlayId, BaseOverlay] = {}
        self._hf_slots: Dict[str, LatestSlot[HighFreqBase]] = {}  # hf_type -> mailbox; only created for subscribed types
        self._hf_last_seq: Dict[str, int] = {}                    # write-site seq/loss accounting
        self.stats = EventCounter()
        self._state_slots: Dict[str, LatestSlot[Dict[str, Any]]] = {
            topic: LatestSlot(topic, self.stats) for topic in STATE_TOPICS
        }
        self._state_cursors: Dict[Tuple[OverlayId, str], int] = {}  # (overlay_id, topic) -> last-read seq
        self._topic_signals: Dict[str, _TopicSignal] = {}  # cmd -> proxy; only created for handled topics
        self._overlay_popover: Optional[OverlayPopover] = None  # one shared instance, built on first use
        self._settings_store = SettingsStore(settings)

        qInstallMessageHandler(self._qt_message_handler)

        # Request/response infrastructure
        self._response_mutex = QMutex()
        self._response_condition = QWaitCondition()
        self._request_id = 0  # id of the latest request; only its reply is accepted
        self._response_data: Optional[Any] = None
        self._response_received = False

        # Connect signals
        self.mgmt_response_signal.connect(self._store_response)
        self.mgmt_request_signal.connect(self._handle_request)

        if post_init_cb:
            # Will be called once the event loop is running
            QTimer.singleShot(0, post_init_cb)

    def run(self):
        """Start the Qt event loop."""
        self.app.exec()

    def stop(self):
        """Request the Qt event loop to stop (thread-safe)."""
        QMetaObject.invokeMethod(self.app, "quit", Qt.ConnectionType.QueuedConnection)

    def _qt_message_handler(self, mode: QtMsgType, _, message: str):
        if mode in (QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            self.logger.error("[Qt] %s", message)
        elif mode == QtMsgType.QtWarningMsg:
            self.logger.warning("[Qt] %s", message)
        else:
            self.logger.debug("[Qt] %s", message)

    def register_overlay(self, overlay_id: OverlayId, overlay: BaseOverlay):
        """Register an overlay and connect signals to its slots."""
        assert overlay_id not in self.overlays, f"Overlay ID {overlay_id} is already registered"
        self.logger.debug("Registering overlay %s", overlay_id)
        self.overlays[overlay_id] = overlay

        # Connect the overlay only to the per-topic proxies for events it actually handles
        # (its handler set is complete by now: default handlers register in __init__,
        # before this method ever runs) - not every command to every overlay.
        for cmd in overlay.get_handled_event_types():
            if cmd not in self._topic_signals:
                self._topic_signals[cmd] = _TopicSignal(self)
            self._topic_signals[cmd].signal.connect(overlay._handle_cmd)

        self.mgmt_request_signal.connect(overlay._handle_request)

        # Connect overlay's response signal back to manager
        overlay.response_signal.connect(self.mgmt_response_signal.emit)

        # Let the overlay pull HF data straight from this manager's mailbox instead
        # of receiving it via a per-sample queued signal.
        overlay.set_window_manager(self)
        for hf_type in overlay._hf_subscriptions:
            if hf_type not in self._hf_slots:
                self._hf_slots[hf_type] = LatestSlot(hf_type, self.stats)
            self.logger.debug("Overlay %s subscribed to HF type '%s'", overlay_id, hf_type)

    def open_overlay_popover(self, overlay: BaseOverlay, global_pos: QPoint):
        """Open overlay's settings popover at global_pos. GUI thread only."""
        if self._overlay_popover is None:
            self.logger.debug("Creating overlay popover")
            self._overlay_popover = OverlayPopover(self.logger, self.commit_settings)
        self._overlay_popover.open_for(overlay, global_pos)

    def refresh_overlay_popover(self, overlay: BaseOverlay):
        """Rebuild the popover if it is open on overlay. GUI thread only."""
        if self._overlay_popover is not None:
            self._overlay_popover.refresh(overlay)

    def rebuild_overlay_popover(self, overlay: BaseOverlay):
        """Render the popover again if it is open on overlay, whose list of settings changed. GUI thread only."""
        if self._overlay_popover is not None:
            self._overlay_popover.rebuild(overlay)

    def close_overlay_popover(self):
        """Close the overlay popover if open. GUI thread only."""
        if self._overlay_popover is not None and self._overlay_popover.isVisible():
            self.logger.debug("Closing overlay popover on lock")
            self._overlay_popover.hide()

    @property
    def settings(self) -> PngSettings:
        """The current settings, with the popover edits. Safe to read from any thread."""
        return self._settings_store.settings

    def commit_settings(self, changes: Dict[str, Any]):
        """Apply HUD field values and tell every overlay. GUI thread only.

        Args:
            changes: HUD field name to new value. An invalid set is rejected as a whole
        """
        try:
            changed = self._settings_store.commit(changes)
        except ValidationError as e:
            self.logger.error("Rejected overlay settings %s: %s", changes, e)
            # Send the stored values again, to undo any preview of the rejected ones
            changed = frozenset(changes)
        if changed:
            self.logger.debug("Overlay settings changed: %s", ", ".join(sorted(changed)))
            self.emit_event("__settings_changed__",
                            {"settings": self._settings_store.settings}, high_prio=True)

    def get_edited_settings(self) -> Optional[Dict[str, Any]]:
        """The HUD fields edited since startup, by name. Blocks like request(); None on timeout."""
        return self.request(None, "get_edited_settings")

    @Slot(object, int, str, object)
    def _handle_request(self, recipient: Optional[OverlayId], request_id: int, request_type: str, _data: object):
        """Answer the requests addressed to the manager itself (no recipient)."""
        if recipient is None and request_type == "get_edited_settings":
            self.mgmt_response_signal.emit(request_id, request_type, self._settings_store.edited_fields())

    @Slot(int, str, object)
    def _store_response(self, request_id: int, request_type: str, response_data: Any):
        """Store response and wake waiting thread. A reply to an earlier request is dropped."""
        with QMutexLocker(self._response_mutex):
            if request_id != self._request_id:
                self.logger.warning("Dropping late reply: %s", request_type)
                self.stats.track_event("__REQUEST_STALE_REPLY__", request_type)
                return
            self._response_data = response_data
            self._response_received = True
            self.logger.debug("Received response: %s. Reponse=%s", request_type, response_data)
            self._response_condition.wakeAll()

    def request(self, recipient: Optional[OverlayId], request_type: str,
                request_data: Dict[str, Any] = None, timeout_ms: int = 5000) -> Dict[str, Any]:
        """
        Make a blocking request and wait for response. Call from one thread only.

        Args:
            recipient: Target overlay ID, or None for the manager itself
            request_type: Type of request (e.g., "get_window_info")
            request_data: Optional request parameters
            timeout_ms: Maximum time to wait for response

        Returns:
            Response data or None on timeout
        """
        with QMutexLocker(self._response_mutex):
            # Reset response state
            self._request_id += 1
            self._response_data = None
            self._response_received = False

            # Emit request
            self.mgmt_request_signal.emit(recipient, self._request_id, request_type, request_data)

            # Wait for response. One deadline, so another wake-up cannot extend the timeout
            deadline = QDeadlineTimer(timeout_ms)
            while not self._response_received:
                if not self._response_condition.wait(self._response_mutex, deadline):
                    break

            if self._response_received:
                self.stats.track_event("__REQUEST_OK__", request_type)
                return self._response_data
            self.logger.warning("Request timeout: %s to %s", request_type, recipient)
            self.stats.track_event("__REQUEST_TIMEOUT__", request_type)
            return None

    # Keep existing methods for GUI thread use
    def emit_event(self, cmd: str, data: Dict[str, Any], high_prio: bool = False):
        """Emit event data to every overlay that handles cmd.

        Skips everything - marshaling, mailbox publish, signal emission - if no
        registered overlay handles cmd at all.

        For a state topic (STATE_TOPICS), the marshaled payload is published to that
        topic's mailbox slot and the signal carries no data - just a doorbell telling
        overlays to pull the latest snapshot (take_state_topic()), coalescing any
        backlog to the newest value. Every other command still carries its payload
        directly on the signal, so it is processed in order, once per message.

        Args:
            cmd (str): Command
            data (Dict[str, Any]): Command data
            high_prio (bool): If True, command is high-priority and should be processed even if overlay is not visible
        """
        proxy = self._topic_signals.get(cmd)
        if proxy is None:
            self.stats.track_event("__BROADCAST_DROP__", cmd)
            return

        self.stats.track_event("__BROADCAST__", cmd)
        slot = self._state_slots.get(cmd)
        if slot is not None:
            slot.publish(self._marshal_data(data))
            proxy.signal.emit(None, high_prio, cmd, None)
        else:
            proxy.signal.emit(None, high_prio, cmd, self._marshal_data(data))

    def take_state_topic(self, overlay_id: OverlayId, cmd: str) -> Optional[Dict[str, Any]]:
        """Pull cmd's mailbox slot for overlay_id, coalescing anything that overlay has
        already seen. Tracks each overlay's read position internally; the caller never
        deals with sequence numbers.

        Callers are expected to only pass a cmd already known to be a state topic (as
        BaseOverlay._handle_cmd does, calling this only when the doorbell signal carried
        no payload) - anything else is a wiring bug, not a runtime condition to handle.

        Returns:
            The marshaled payload, or None if nothing has been published yet or the value
            is unchanged since this overlay's last read.
        """
        slot = self._state_slots.get(cmd)
        assert slot is not None, f"take_state_topic called for non-state topic '{cmd}'"
        key = (overlay_id, cmd)
        pulled = slot.take_if_new(self._state_cursors.get(key, 0))
        if pulled is None:
            return None
        marshaled, seq = pulled
        self._state_cursors[key] = seq
        return marshaled

    def replay_state_topic(self, overlay_id: OverlayId, cmd: str) -> Optional[Dict[str, Any]]:
        """Unconditionally read cmd's mailbox slot for overlay_id and update its read
        position to match, regardless of what it has already seen.

        Used for replay-on-show: a freshly visible overlay gets the current value even
        if it is the same one it processed before going invisible, and the cursor update
        means the next ordinary take_state_topic() doesn't redeliver it a second time.

        Returns:
            The marshaled payload, or None if cmd is not a state topic or nothing has
            been published yet.
        """
        slot = self._state_slots.get(cmd)
        if slot is None:
            return None
        pulled = slot.take()
        if pulled is None:
            return None
        marshaled, seq = pulled
        self._state_cursors[(overlay_id, cmd)] = seq
        return marshaled

    def unicast_event(self, overlay_id: OverlayId, event: str, data: Dict[str, Any], high_prio: bool = False):
        """Unicast event data to a specific overlay using signal.

        Args:
            overlay_id (OverlayId): Overlay ID
            event (str): Command
            data (Dict[str, Any]): Command data
            high_prio (bool): If True, command is high-priority and should be processed even if overlay is not visible
        """
        assert overlay_id
        proxy = self._topic_signals.get(event)
        if proxy is None:
            self.stats.track_event("__UNICAST_DROP__", event)
            return

        self.stats.track_event("__UNICAST__", event)
        proxy.signal.emit(overlay_id, high_prio, event, self._marshal_data(data))

    def send_high_freq_data(self, hf_cls: Type[HighFreqBase], json_data: Dict[str, Any]) -> None:
        """Construct high-frequency data and publish it to its mailbox slot, but only if some
        overlay is subscribed to its type (skips the from_json() construction entirely otherwise,
        since that work would otherwise be discarded).

        Called from the IPC thread. LatestSlot.publish() is a single reference swap - atomic
        under the GIL - with no cross-thread signal. Overlay render ticks pull the latest value
        directly via get_latest_hf_data(); there is no per-sample delivery to coalesce.

        Args:
            hf_cls (Type[HighFreqBase]): High-frequency data class to construct via from_json()
            json_data (Dict[str, Any]): Raw payload passed to hf_cls.from_json()
        """
        hf_type = hf_cls.__hf_type__
        slot = self._hf_slots.get(hf_type)
        if slot is None:
            self.stats.track_event("__HF_DROP__", hf_type)
            return

        data = hf_cls.from_json(json_data)
        self._track_hf_write_seq(hf_type, data.__seq__)
        slot.publish(data)

    def get_latest_hf_data(self, hf_type: str) -> Optional[HighFreqBase]:
        """Pull the latest published snapshot for hf_type, or None if nothing has been published yet."""
        slot = self._hf_slots.get(hf_type)
        if slot is None:
            return None
        snapshot = slot.take()
        return snapshot[0] if snapshot is not None else None

    def _track_hf_write_seq(self, hf_type: str, curr_seq: int) -> None:
        """Write-site seq/loss accounting - a single pass per hf_type instead of one per subscriber."""
        prev_seq = self._hf_last_seq.get(hf_type)
        if prev_seq is not None and curr_seq > prev_seq + 1:
            lost = curr_seq - prev_seq - 1
            self.stats.track_event("__HF_LOSS__", "__TOTAL__", count=lost)
            self.stats.track_event("__HF_LOSS__", hf_type, count=lost)
        self._hf_last_seq[hf_type] = curr_seq

    def _marshal_data(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Add timestamp to payload."""
        return {
            "__meta__" : {
                "__timestamp__" : perf_counter_ns(),
            },
            "__payload__": payload
        }

    def get_stats(self) -> dict:
        return self.stats.get_stats()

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

import threading
from typing import Any, Callable, Dict, List, Optional, Type

from lib.assets_loader import load_fonts
from lib.config import OverlayId, OverlayPosition, PngSettings, ReferenceMode
from lib.ipc import IpcDealerClient
from lib.logger import PngLogger
from lib.rate_limiter import RateLimiter
from lib.subsystem import PngSubsysId
from lib.wdt import WatchDogTimerSync

from ...common import get_ref_row, get_ref_row_index, is_tt_session
from ...reference_tracker import ReferenceFetch, ReferenceTracker
from ..hf_types import (HudOverlayData, InputTelemetryData,
                        LiveSessionMotionInfo, CircuitPosData)
from ..overlays import (BaseOverlay, CircuitInfoOverlay, HudOverlay,
                        InputTelemetryOverlay, LapTimerOverlay, MfdOverlay,
                        PuOverlay, TimingTowerOverlay, TrackRadarOverlay)
from ..overlays.base.overlay_ctx import OverlayCtx
from ..overlays.base.overlays_icons import OverlaysIcons
from ..overlays.mfd.pages import (FuelInfoPage, LapTimesPage,
                                  LastCornerStatsPage, MfdPageBase,
                                  PaceCompPage, PitRejoinPredictionPage,
                                  RivalsStatusPage, StandalonePageHost,
                                  TrafficMonitorPage, TyreInfoPage,
                                  TyreSetsPage, TyresStatusPage,
                                  WeatherForecastPage)
from .window_mgr import WindowManager

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class OverlaysMgr:

    OVERLAY_CLASSES: List[Type[BaseOverlay]] = [
        LapTimerOverlay, TimingTowerOverlay, InputTelemetryOverlay, TrackRadarOverlay,
        HudOverlay, CircuitInfoOverlay, PuOverlay, MfdOverlay,
    ]
    STANDALONE_PAGE_CLASSES: List[Type[MfdPageBase]] = [
        FuelInfoPage, TyreInfoPage, LapTimesPage, WeatherForecastPage,
        PitRejoinPredictionPage, TyreSetsPage, PaceCompPage, TrafficMonitorPage,
        LastCornerStatsPage, RivalsStatusPage, TyresStatusPage,
    ]

    def __init__(self,
                 logger: PngLogger,
                 settings: PngSettings,
                 dealer: IpcDealerClient,
                 on_ready: Callable[[], None],
                 debug: bool = False):
        """Construct a new OverlaysMgr object. Ctor will init config files and windows

        Args:
            logger (PngLogger): Logger object
            settings (PngSettings): App Settings
            dealer (IpcDealerClient): Router/dealer client, used to fetch the input overlay reference lap
            on_ready (Callable[[], None]): Called by WindowManager once the overlay windows
                are actually shown. The HUD is only genuinely up at that point, not when its
                the subsystem is constructed, so it owns the timing of the init-complete token.
            debug (bool, optional): Debug mode. Defaults to False.
        """
        self.logger = logger
        self.debug_mode = debug
        self.running = False
        self.rate_limiter = RateLimiter(interval_ms=settings.Display.refresh_interval)
        self._local_wdt_ok: bool = False
        self._auto_hide_in_menu: bool = settings.HUD.auto_hide_in_menu
        self._telemetry_active: Optional[bool] = None
        self._session_uid: Optional[int] = None
        self._dealer = dealer
        self._ref_tracker = ReferenceTracker()
        # Held from a mode change until its events are sent, so the overlay gets them in seq order
        self._ref_mode_lock = threading.Lock()
        self.wdt = WatchDogTimerSync(
            status_callback=self._wdt_status_callback,
            timeout=settings.Display.wdt_timeout,
        ) if settings.Display.wdt_timeout is not None else None

        assert settings.HUD.enabled, "HUD must be enabled to run overlays manager"
        self.window_manager = WindowManager(logger, settings, on_ready)
        ctx = OverlayCtx(settings, logger, OverlaysIcons(settings))
        load_fonts(debug_log_printer=self.logger.debug, error_log_printer=self.logger.error)

        enabled = settings.HUD.enabled_overlays_by_id()

        for cls in self.OVERLAY_CLASSES:
            assert cls.OVERLAY_ID is not None, f"{cls.__name__} must define OVERLAY_ID"
            if cls.OVERLAY_ID in enabled:
                self.window_manager.register_overlay(cls.OVERLAY_ID, cls(ctx))
            else:
                self.logger.debug("%s overlay is disabled", cls.OVERLAY_ID)

        for page_cls in self.STANDALONE_PAGE_CLASSES:
            assert page_cls.OVERLAY_ID is not None, f"{page_cls.__name__} must define OVERLAY_ID"
            if page_cls.OVERLAY_ID in enabled:
                page = page_cls.from_ctx(ctx)
                host = StandalonePageHost(page, ctx)
                self.window_manager.register_overlay(page_cls.OVERLAY_ID, host)
            else:
                self.logger.debug("%s overlay is disabled", page_cls.OVERLAY_ID)

        # The enabled set is the first thing needed to make sense of a user's bug report,
        # so it goes to the log file as one line rather than being spread over per-overlay
        # debug lines. Silent, not info: info reaches the user-facing console.
        self.logger.silent(
            "Overlays manager initialized. %d overlay(s) enabled: %s",
            len(self.window_manager.overlays),
            ", ".join(sorted(self.window_manager.overlays)) or "(none)",
        )

    def run(self):
        """Start the overlays manager"""
        self.running = True
        if self.wdt:
            self.wdt.start()
        self.window_manager.run()

    def stop(self):
        """Stop the overlays manager"""
        self.running = False
        if self.wdt:
            self.wdt.stop()
        self.window_manager.stop()

    # ------------------------------------- CONTROL REQUESTS -----------------------------------------------------------

    def get_overlay_stats(self) -> Dict[OverlayId, Optional[Dict[str, Any]]]:
        """Get current stats for all overlays

        Returns:
            Dict[OverlayId, Optional[Dict[str, Any]]]: Stats for each overlay, None for one that did not reply
        """
        return {
            overlay_id: self._get_overlay_stats(overlay_id)
            for overlay_id in self.window_manager.overlays
        }

    def get_window_mgr_stats(self) -> Dict[str, Any]:
        """Get current stats for all overlays

        Returns:
            Dict[str, Any]: A dictionary containing stats for each overlay
        """
        return self.window_manager.get_stats()

    # -------------------------------------- DATA EVENTS ---------------------------------------------------------------

    def race_table_update(self, data: Dict[str, Any]):
        """Handle race table update"""
        if self.wdt:
            self.wdt.kick()
        self._handle_session_change(data)
        self._prep_race_table_data(data)
        self.window_manager.emit_event('race_table_update', data)
        self._handle_in_menu_status(data)

    def stream_overlays_update(self, data):
        """Handle the stream overlay update event"""
        self._input_telemetry_update(data)
        self._motion_update(data)
        self._hud_overlay_update(data)
        self._track_positions_update(data)
        if self.rate_limiter.allows("stream-overlay-update"):
            self.window_manager.emit_event('stream_overlay_update', data)

    def reference_laps_update(self, data: Dict[str, Any]):
        """Handle the reference laps update: fetch the reference lap again if it is no longer the best one, or is for
        a car no longer followed"""
        with self._ref_mode_lock:
            if fetch := self._ref_tracker.follow_car(data["ref-driver-index"]):
                self._start_reference_mode(fetch)
        if fetch := self._ref_tracker.check_laps(data):
            self.logger.silent("Input overlay reference lap (%s) is now %s (seq %d)", fetch.mode, fetch.lap, fetch.seq)
            self._start_reference_fetch(fetch)

    # -------------------------------------- CONTROL EVENTS ------------------------------------------------------------

    def toggle_overlays_visibility(self, oid: Optional[OverlayId] = None):
        """Toggle one overlay's visibility, or every overlay's if oid is None"""

        self.logger.silent("Toggling overlays visibility. oid=%s", oid or "(all)")
        if oid is not None:
            self.window_manager.unicast_event(oid, '__toggle_visibility__', {}, high_prio=True)
        else:
            self.window_manager.emit_event('__toggle_visibility__', {}, high_prio=True)

    def on_locked_state_change(self, args: Dict[str, bool]):
        """Handle locked state change."""
        rsp = {
            "status": "success",
            "message": "lock-widgets handler executed.",
        }

        # --------------------------------------------------
        # 1. Validate input
        # --------------------------------------------------
        locked_value = args.get("new-value")
        if not isinstance(locked_value, bool):
            rsp["status"] = "error"
            rsp["message"] = "Invalid or missing 'new-value' in args"
            return rsp

        # --------------------------------------------------
        # 2. Broadcast locked state
        # --------------------------------------------------
        try:
            self.window_manager.emit_event("__set_locked_state__", args, high_prio=True)
        except Exception as e:  # pylint: disable=broad-exception-caught
            self.logger.exception("Failed to broadcast locked state")
            rsp["status"] = "error"
            rsp["message"] = "Failed to apply locked state to overlays"
            rsp["error"] = str(e)
            return rsp

        # If unlocking, nothing to persist
        if not locked_value:
            return rsp

        # --------------------------------------------------
        # 3. Capture layout (transactional)
        # --------------------------------------------------
        layout = {}

        for overlay_id in list(self.window_manager.overlays.keys()):
            try:
                curr_params = self._get_window_info(overlay_id)
                self.logger.debug(
                    "Current config for overlay '%s' is %s",
                    overlay_id,
                    curr_params,
                )
                if curr_params is None:
                    raise TimeoutError("no reply to get_window_info")
                layout[overlay_id] = curr_params.toJSON()

            except Exception as e:  # pylint: disable=broad-exception-caught
                self.logger.exception(
                    "Aborting layout capture; failed for overlay '%s'",
                    overlay_id,
                )
                rsp["status"] = "error"
                rsp["message"] = "Failed to capture overlay layout"
                rsp["error"] = f"{overlay_id}: {e}"
                return rsp

        # --------------------------------------------------
        # 4. Capture the settings edited in the popovers
        # --------------------------------------------------
        edited_settings = self.window_manager.get_edited_settings()
        # A timeout must fail the whole capture, not save the layout without these edits
        if edited_settings is None:
            rsp["status"] = "error"
            rsp["message"] = "Failed to capture overlay settings"
            return rsp

        # --------------------------------------------------
        # 5. Finalise response
        # --------------------------------------------------
        rsp["layout"] = layout
        rsp["overlay_settings"] = edited_settings
        return rsp

    def set_global_opacity(self, opacity: int):
        """Set the global opacity, used by every overlay without an override"""
        self.logger.debug("Setting global opacity to %s%%", opacity)
        self.window_manager.emit_event('__set_global_opacity__', {'opacity': opacity}, high_prio=True)

    def next_page(self):
        """Go to the next page in MFD overlay"""
        self.logger.silent("MFD next page requested")
        self.window_manager.unicast_event(MfdOverlay.OVERLAY_ID, 'next_page', {})

    def prev_page(self):
        """Go to the previous page in MFD overlay"""
        self.logger.silent("MFD prev page requested")
        self.window_manager.unicast_event(MfdOverlay.OVERLAY_ID, 'prev_page', {})

    def mfd_interact(self):
        """Interact with MFD overlay"""
        self.logger.silent("MFD interaction requested")
        self.window_manager.emit_event('mfd_interact', {})

    def cycle_input_reference(self):
        """Advance the input overlay reference mode (off, PB, SB) and fetch the lap for the new one.

        Runs on the dealer thread, so the fetch gets its own thread: request() must not block it. A result
        from an older press is dropped by its seq, so overlapping fetches are harmless.
        """
        with self._ref_mode_lock:
            self._start_reference_mode(self._ref_tracker.next_mode())

    def set_overlays_layout(self, layout: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        """Apply overlays layout to specified overlays

        Args:
            layout (Dict[str, Dict[str, Any]]): A dictionary mapping overlay IDs to their
                new layout parameters (x, y, scale_factor)

        Returns:
            Dict[str, Any]: A response dictionary indicating success or failure
        """
        rsp = {
            "status": "success",
            "message": "Overlays layout applied successfully.",
        }

        if not isinstance(layout, dict):
            rsp["status"] = "error"
            rsp["message"] = "Failed to apply overlays layout."
            rsp["error"] = "Invalid layout payload (expected dict)"
            return rsp

        # Convert every key before applying any, so a bad one leaves all overlays untouched
        try:
            parsed_layout = {OverlayId(key): value for key, value in layout.items()}
        except ValueError as e:
            self.logger.error("Not applying overlays layout: %s", e)
            rsp["status"] = "error"
            rsp["message"] = "Failed to apply overlays layout."
            rsp["error"] = str(e)
            return rsp

        for overlay_id, overlay_layout in parsed_layout.items():
            try:
                self.window_manager.unicast_event(
                    overlay_id,
                    "__set_config__",
                    overlay_layout,
                    high_prio=True,
                )
            except Exception as e:  # pylint: disable=broad-exception-caught
                self.logger.exception(
                    "Failed to apply layout for overlay '%s'",
                    overlay_id,
                )
                rsp["status"] = "error"
                rsp["message"] = "Failed to apply overlays layout."
                rsp["error"] = f"{overlay_id}: {e}"
                return rsp

        # Enable all overlays so that the user can see the new layout
        self._set_overlays_visibility(True)
        return rsp

    # -------------------------------------- HELPERS -------------------------------------------------------------------

    def _get_window_info(self, overlay_id: OverlayId, timeout_ms: int = 5000) -> Optional[OverlayPosition]:
        """Thread-safe query for specific window info."""
        self.logger.debug("Requesting window info for %s", overlay_id)
        ret = self.window_manager.request(overlay_id, "get_window_info", timeout_ms=timeout_ms)
        if not ret:
            return None
        return OverlayPosition.fromJSON(ret)

    def _get_overlay_stats(self, overlay_id: OverlayId, timeout_ms: int = 5000) -> Optional[Dict[str, Any]]:
        """Thread-safe query for specific window info."""
        self.logger.debug("Requesting window stats for %s", overlay_id)
        return self.window_manager.request(overlay_id, "get_window_stats", timeout_ms=timeout_ms)

    def _start_reference_mode(self, fetch: ReferenceFetch):
        """Show the new mode in the input overlay, and fetch its lap unless it is off. Call with _ref_mode_lock held."""
        self.logger.silent("Input overlay reference mode -> %s (seq %d)", fetch.mode, fetch.seq)
        self.window_manager.unicast_event(
            OverlayId.INPUT_TELEMETRY,
            "set_reference_mode",
            {"mode": fetch.mode, "seq": fetch.seq},
            high_prio=True)
        if fetch.mode != ReferenceMode.OFF:
            self._start_reference_fetch(fetch)

    def _start_reference_fetch(self, fetch: ReferenceFetch):
        threading.Thread(
            target=self._fetch_reference, args=(fetch,), daemon=True, name=f"HUD RefLap {fetch.seq}").start()

    def _fetch_reference(self, fetch: ReferenceFetch):
        """Fetch the reference lap from the backend and hand it to the input overlay. Runs on its own thread."""
        try:
            rsp = self._dealer.request(str(PngSubsysId.BACKEND), "reference-lap-request", {"mode": str(fetch.mode)})
        except Exception:  # pylint: disable=broad-exception-caught
            self.logger.exception("Reference lap request failed (mode=%s)", fetch.mode)
            rsp = {}
        if not self._ref_tracker.finish(fetch, rsp):
            self.logger.silent("Not showing the reference lap reply (seq %d, ok=%s, error=%s)",
                               fetch.seq, rsp.get("ok"), rsp.get("error_code"))
            return
        if rsp.get("ok") is True:
            lap = rsp["data"]
            self.logger.silent("Input overlay reference lap sent to the overlay: %s, %s lap %s, %s ms (seq %d)",
                               fetch.mode, lap["driver-name"], lap["lap-number"], lap["lap-time-ms"], fetch.seq)
        self.window_manager.unicast_event(
            OverlayId.INPUT_TELEMETRY,
            "reference_lap",
            {"seq": fetch.seq, "rsp": rsp},
            high_prio=True)

    def _input_telemetry_update(self, data: Dict[str, Any]):
        """Send input telemetry data to input telemetry overlay."""
        self.window_manager.send_high_freq_data(InputTelemetryData, data)

    def _motion_update(self, data: Dict[str, Any]):
        """Send motion data to motion overlay."""
        self.window_manager.send_high_freq_data(LiveSessionMotionInfo, data)

    def _hud_overlay_update(self, data: Dict[str, Any]):
        """Send HUD data to HUD overlay."""
        self.window_manager.send_high_freq_data(HudOverlayData, data)

    def _track_positions_update(self, data: Dict[str, Any]):
        """Send every car's lap position to the circuit info overlay."""
        self.window_manager.send_high_freq_data(CircuitPosData, data)

    def _set_overlays_visibility(self, visible: bool):
        self.window_manager.emit_event("__set_visibility__", {"visible": visible}, high_prio=True)

    def _set_telemetry_active(self, active: bool):
        if active == self._telemetry_active:
            return
        self._telemetry_active = active
        self.window_manager.emit_event("__set_telemetry_active__", {"active": active}, high_prio=True)

    def _wdt_status_callback(self, active: bool):
        """Watchdog status callback. Tracks local WDT (data arriving from core)."""
        self.logger.debug("Local WDT status: %s", active)
        self._local_wdt_ok = active
        self._update_telemetry_active()

    def _handle_session_change(self, data: Dict[str, Any]):
        """On a new session, drop user hide requests made in the previous one."""
        # None is seen when the core has not received any packets from the game yet
        # 0 is seen on button press events in menus -> skip these two
        uid = data.get("session-uid")
        if not uid or uid == self._session_uid:
            return
        self._reset_reference(is_tt_session(data["event-type"]))
        if self._session_uid is not None:
            self.logger.silent("Session UID changed %s -> %s. Clearing user hidden flags", self._session_uid, uid)
            self.window_manager.emit_event(
                "__clear_user_hidden__",
                {"reason": "session UID change"},
                high_prio=True)
        self._session_uid = uid

    def _reset_reference(self, is_tt: bool):
        """New session: record whether it is Time Trial, reset the input overlay and start its default reference
        mode. The seq bump makes any fetch still in flight stale."""
        # With the overlay disabled, any other mode would keep fetching laps that nothing shows
        mode = self.window_manager.settings.HUD.input_overlay_default_reference \
            if OverlayId.INPUT_TELEMETRY in self.window_manager.overlays else ReferenceMode.OFF
        with self._ref_mode_lock:
            fetch = self._ref_tracker.reset(is_tt, mode)
            self.window_manager.unicast_event(OverlayId.INPUT_TELEMETRY, "session_reset", {"seq": fetch.seq},
                                              high_prio=True)
            # The reset leaves the overlay in off, without the "Reference off" tag a press shows
            if fetch.mode != ReferenceMode.OFF:
                self._start_reference_mode(fetch)

    def _handle_in_menu_status(self, data: Dict[str, Any]):
        """Hide overlays when backend reports in-menu state; restore when session resumes."""
        if not self._auto_hide_in_menu:
            return
        if data.get("in-menu", False):
            self._set_telemetry_active(False)
            return

        if not data.get("is-spectating", False):
            session_type = data["event-type"]
            driver_status = None
            if is_tt_session(session_type):
                driver_status = data.get("tt-data", {}).get("driver-status")
            else:
                ref_row = get_ref_row(data)
                # In FP/Quali the player may be parked in garage and navigating menus
                # while periodic data keeps arriving — hide overlays in that case
                if ref_row:
                    lap_info = ref_row.get("lap-info", {})
                    curr_lap = lap_info.get("curr-lap", {})
                    driver_status = curr_lap.get("driver-status")

            if driver_status == "IN_GARAGE":
                self._set_telemetry_active(False)
                return

        self._update_telemetry_active()

    def _update_telemetry_active(self):
        """Set telemetry active state based on local WDT."""
        self._set_telemetry_active(True if self.wdt is None else self._local_wdt_ok)

    def _prep_race_table_data(self, data: Dict[str, Any]):
        """Prepare race table data for overlays."""
        table_entries: List[Dict[str, Any]] = data.get("table-entries", [])
        table_entries.sort(key=lambda x: x["driver-info"]["position"])
        ref_row_idx = get_ref_row_index(data)
        data["ref-row-index"] = ref_row_idx

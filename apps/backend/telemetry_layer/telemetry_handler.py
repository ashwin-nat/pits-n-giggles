"""
MIT License

Copyright (c) 2024 Ashwin Natarajan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import asyncio
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import (Any, Awaitable, Callable, Coroutine, Dict, List, Optional,
                    Set, Tuple)

from apps.backend.app_ctx import AppCtx
from apps.backend.state_mgmt_layer import SessionState
from apps.backend.state_mgmt_layer.intf import ManualSaveRsp
from apps.backend.state_mgmt_layer.lap_telemetry_export import (
    build_lap_telemetry_write_args, selected_sensors)
from apps.backend.state_mgmt_layer.save_request import (SaveReason,
                                                        SaveRequest,
                                                        build_save_request,
                                                        release_claim)
from lib.button_debouncer import ButtonDebouncer
from lib.child_proc_mgmt import (report_pngt_save_end_from_child,
                                 report_pngt_save_start_from_child,
                                 report_session_save_skipped_from_child,
                                 report_session_saved_from_child)
from lib.config import CaptureSettings, OverlayId
from lib.event_counter import EventCounter
from lib.f1_types import (F1PacketBase, F1PacketType, PacketCarDamageData,
                          PacketCarSetupData, PacketCarStatusData,
                          PacketCarTelemetry2Data, PacketCarTelemetryData,
                          PacketEventData, PacketFinalClassificationData,
                          PacketLapData, PacketLapPositionsData,
                          PacketMotionData, PacketParticipantsData,
                          PacketSessionData, PacketSessionHistoryData,
                          PacketTimeTrialData, PacketTyreSetsData,
                          SafetyCarType)
from lib.file_path import resolve_user_file
from lib.logger import PngLogger
from lib.packet_forwarder import AsyncUDPForwarder
from lib.pngt import write_container, write_session
from lib.save_to_disk import save_json_to_file
from lib.subsystem import AsyncSubsystem, PngSubsysId, SubsystemTask
from lib.telemetry_manager import (AsyncF1TelemetryManager,
                                   F1TelemetryManagerBase,
                                   telemetry_transport_factory)
from lib.wdt import WatchDogTimerAsync

# -------------------------------------- UTIL CLASSES ------------------------------------------------------------------

@dataclass
class UdpActionCodes:
    custom_marker: Optional[int] = None
    tyre_delta: Optional[int] = None
    toggle_all_overlays: Optional[int] = None
    mfd_next_page: Optional[int] = None
    mfd_prev_page: Optional[int] = None
    toggle_lap_timer_overlay: Optional[int] = None
    toggle_timing_tower_overlay: Optional[int] = None
    toggle_mfd_overlay: Optional[int] = None
    toggle_track_radar_overlay: Optional[int] = None
    toggle_input_overlay: Optional[int] = None
    mfd_interaction: Optional[int] = None
    toggle_hud_overlay: Optional[int] = None
    toggle_circuit_info_overlay: Optional[int] = None
    toggle_pu_overlay: Optional[int] = None

    _MAP = {
        "udp_tyre_delta_action_code": "tyre_delta",
        "udp_custom_action_code": "custom_marker",
        "toggle_overlays_udp_action_code": "toggle_all_overlays",
        "lap_timer_toggle_udp_action_code": "toggle_lap_timer_overlay",
        "timing_tower_toggle_udp_action_code": "toggle_timing_tower_overlay",
        "mfd_toggle_udp_action_code": "toggle_mfd_overlay",
        "cycle_mfd_udp_action_code": "mfd_next_page",
        "prev_mfd_page_udp_action_code": "mfd_prev_page",
        "track_radar_overlay_toggle_udp_action_code": "toggle_track_radar_overlay",
        "input_overlay_toggle_udp_action_code": "toggle_input_overlay",
        "mfd_interaction_udp_action_code": "mfd_interaction",
        "hud_overlay_toggle_udp_action_code": "toggle_hud_overlay",
        "circuit_info_toggle_udp_action_code": "toggle_circuit_info_overlay",
        "pu_toggle_udp_action_code": "toggle_pu_overlay",
    }

    def update(self, key: str, value: int):
        """Update the value of a UDP action code.

        Raises:
            KeyError: If the key is not found
        """
        attr = self._MAP[key]
        setattr(self, attr, value)

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def setupTelemetryTask(
        ctx: AppCtx,
        replay_server: bool,
        session_state: SessionState,
        packet_forward_queue: asyncio.Queue) -> "F1TelemetryHandler":
    """Entry point to start the F1 telemetry server.

    Args:
        ctx (AppCtx): Backend app context (logger, settings, subsystem). The subsystem's
            add_task registers rather than starts the telemetry tasks, and fire_and_forget
            dispatches frontend/HUD notifications and the dealer.
        replay_server (bool): Whether to enable the TCP replay debug server.
        session_state (SessionState): Handle to the session state
        packet_forward_queue (asyncio.Queue): Queue the forwarding task drains - kept as a
            plain queue (not fire-and-forget) so per-packet forwarding doesn't spawn a task
            per packet

    Returns:
        F1TelemetryHandler: Telemetry handler server
    """

    settings = ctx.settings
    transport = telemetry_transport_factory(
        settings.Network.telemetry_port, replay_server, ctx.logger
    )
    manager = AsyncF1TelemetryManager(
        transport=transport,
        logger=ctx.logger,
        frame_gate_enabled=settings.Network.enable_pkt_ordering
    )
    telemetry_server = F1TelemetryHandler(
        ctx=ctx,
        session_state=session_state,
        manager=manager,
        packet_forward_queue=packet_forward_queue,
    )
    telemetry_server.register_tasks(ctx.subsystem)
    return telemetry_server

# -------------------------------------- TELEMETRY PACKET HANDLERS -----------------------------------------------------

class F1TelemetryHandler:
    """
    Handles incoming F1 telemetry data. Handles the various types of incoming packets

    Attributes:
    - m_manager (F1TelemetryManager): The telemetry manager instance.
    """

    def __init__(self,
        ctx: AppCtx,
        session_state: SessionState,
        manager: F1TelemetryManagerBase,
        packet_forward_queue: asyncio.Queue,
        save_task_stop_timeout_s: float = 5.0) -> None:
        """
        Initialize F1TelemetryHandler. Registers the any-packet and typed callbacks on manager.
        register_tasks() wires handleRawPacket and the receive loop, which only the async manager has.

        Parameters:
            - ctx (AppCtx): Backend app context (logger, settings, subsystem). The subsystem
                is used for fire_and_forget (frontend/HUD notification dispatch) and its dealer.
            - session_state (SessionState): Handle to the session state
            - manager (F1TelemetryManagerBase): Telemetry manager to register callbacks on
            - packet_forward_queue (asyncio.Queue): Queue the forwarding task drains
            - save_task_stop_timeout_s (float): How long stop() waits for each save task before cancelling it
        """
        settings = ctx.settings
        logger = ctx.logger

        self.m_manager: F1TelemetryManagerBase = manager
        self.m_logger: PngLogger = logger
        self.m_session_state_ref: SessionState = session_state
        self.m_subsystem: AsyncSubsystem = ctx.subsystem
        self.m_packet_forward_queue: asyncio.Queue = packet_forward_queue
        self.m_save_task_stop_timeout_s: float = save_task_stop_timeout_s

        self.m_last_session_uid: Optional[int] = None
        self.m_session_ended: bool = False                      # SEND seen for the current UID
        self.m_last_lap_data_frame: Optional[int] = None        # overall frame of the last LAP_DATA
        self.m_final_classification_processed: bool = False
        self.m_capture_settings: CaptureSettings = settings.Capture
        self.m_button_debouncer: ButtonDebouncer = ButtonDebouncer(
            debounce_time=settings.Network.udp_action_debounce_sec)
        self.m_udp_action_stats: EventCounter = EventCounter()

        self.m_should_forward: bool = bool(settings.Forwarding.forwarding_targets)
        self.m_udp_forwarder: Optional[AsyncUDPForwarder] = None
        self.m_version: str = ctx.subsystem.version
        self.m_wdt: WatchDogTimerAsync = WatchDogTimerAsync(
            status_callback=self.m_session_state_ref.setConnectedToSim,
            timeout=float(settings.Network.wdt_interval_sec),
        )
        self.m_menu_wdt: WatchDogTimerAsync = WatchDogTimerAsync(
            status_callback=lambda active: self.m_session_state_ref.setInMenu(not active),
            timeout=float(settings.HUD.menu_silence_threshold_sec),
        )

        self.m_udp_action_codes = UdpActionCodes(
            custom_marker=settings.Network.udp_custom_action_code,
            tyre_delta=settings.Network.udp_tyre_delta_action_code,
            toggle_all_overlays=settings.HUD.toggle_overlays_udp_action_code,
            mfd_next_page=settings.HUD.cycle_mfd_udp_action_code,
            mfd_prev_page=settings.HUD.prev_mfd_page_udp_action_code,
            toggle_lap_timer_overlay=settings.HUD.lap_timer_toggle_udp_action_code,
            toggle_timing_tower_overlay=settings.HUD.timing_tower_toggle_udp_action_code,
            toggle_mfd_overlay=settings.HUD.mfd_toggle_udp_action_code,
            toggle_track_radar_overlay=settings.HUD.track_radar_overlay_toggle_udp_action_code,
            toggle_input_overlay=settings.HUD.input_overlay_toggle_udp_action_code,
            mfd_interaction=settings.HUD.mfd_interaction_udp_action_code,
            toggle_hud_overlay=settings.HUD.hud_overlay_toggle_udp_action_code,
            toggle_circuit_info_overlay=settings.HUD.circuit_info_toggle_udp_action_code,
            toggle_pu_overlay=settings.HUD.pu_toggle_udp_action_code,
        )

        self.m_manager_task: Optional[SubsystemTask] = None
        # Task handles because asyncio expects a handle to be saved, otherwise it is not
        # guaranteed to be run to completion without being garbage collected. Separate
        # slots per format -- JSON and lap telemetry are independent writes (see
        # _shouldSaveJsonData()/shouldSaveLapTelemetry()), so one can be in flight, timed
        # out, or cancelled without affecting the other.
        self.m_json_save_task: Optional[asyncio.Task] = None
        self.m_lap_telemetry_save_task: Optional[asyncio.Task] = None
        # With Capture.unified_save_format on, both halves go into one container written by one task
        # instead, so the two slots above stay empty.
        # Unified saves in flight. Several can overlap (manual during an auto-save, etc.)
        self.m_save_tasks: Set[asyncio.Task] = set()
        self.registerCallbacks()

    def register_tasks(self, subsys: AsyncSubsystem) -> None:
        """Wire handleRawPacket and register this layer's three long-lived tasks with the subsystem.
        Needs the handler to have been built with an AsyncF1TelemetryManager, whose run() is the receive loop.

        The receive loop's handle is kept because stop() cancels it - run() is a socket receive
        loop with no cooperative exit.

        Args:
            subsys: Async subsystem handle

        Raises:
            TypeError: If the handler's manager has no transport
        """
        manager = self.m_manager
        if not isinstance(manager, AsyncF1TelemetryManager):
            raise TypeError(f"register_tasks needs an AsyncF1TelemetryManager, got {type(manager).__name__}")
        manager.on_raw_packet()(self.handleRawPacket)
        self.m_manager_task = subsys.add_task(manager.run(), name="Game Telemetry Listener Task")
        subsys.add_task(self.getWatchdogTask(), name="Watchdog Timer Task")
        subsys.add_task(self.getMenuWatchdogTask(), name="Menu Silence WDT Task")

    def updateUdpActionCode(self, key: str, val: int) -> None:
        """
        Update UDP action code.

        Args:
            key (str): Action code key
            val (int): Action code value

        Raises:
            KeyError: If the key is not found
        """
        self.m_udp_action_codes.update(key, val)
        self.m_logger.debug("Updated UDP action code %s to %s", key, val)

    def updateCaptureSettings(self, settings: CaptureSettings) -> None:
        """
        Apply the capture settings owned by this layer.

        Fields are assigned one by one on purpose - only the ones listed here are hot swappable.
        Any capture field not assigned here still requires a backend restart to take effect.

        Args:
            settings (CaptureSettings): The new capture settings.
        """
        self.m_capture_settings.post_race_data_autosave = settings.post_race_data_autosave
        self.m_capture_settings.post_quali_data_autosave = settings.post_quali_data_autosave
        self.m_capture_settings.post_fp_data_autosave = settings.post_fp_data_autosave
        self.m_capture_settings.post_tt_data_autosave = settings.post_tt_data_autosave
        self.m_capture_settings.just_in_case_autosave = settings.just_in_case_autosave

    def set_udp_forwarder(self, forwarder: AsyncUDPForwarder) -> None:
        """Wire the forwarder instance created by setupForwarder into this handler.

        Args:
            forwarder (AsyncUDPForwarder): Forwarder to use for hot-reload target updates
        """
        self.m_udp_forwarder = forwarder

    def update_forwarding_targets(self, targets: List[Tuple[str, int]]) -> None:
        """Update forwarding destinations at runtime without restarting the backend.

        Args:
            targets (List[Tuple[str, int]]): Complete new list of (host, port) destinations
        """
        self.m_should_forward = bool(targets)
        if self.m_udp_forwarder:
            self.m_udp_forwarder.update_targets(targets)
        self.m_logger.info("Updated forwarding targets: %s", targets)

    async def handleRawPacket(self, packet: bytes) -> None:
        """Handle a raw telemetry packet, before parsing.

        Args:
            packet (bytes): The raw telemetry packet.
        """
        self.m_wdt.kick()
        self.m_session_state_ref.m_pkt_count += 1
        if self.m_should_forward:
            await self.m_packet_forward_queue.put(packet)

    def _kick_periodic_packet_timer(self) -> None:
        """Kick the menu-detection watchdog. Called on every periodic (non-EVENT) packet."""
        self.m_menu_wdt.kick()

    async def stop(self) -> None:
        """
        Stop the telemetry manager and watchdog timer.
        """
        if self.m_manager_task:
            self.m_manager_task.cancel()
        self.m_wdt.stop()
        self.m_menu_wdt.stop()
        await self._waitForSaveTask(self.m_json_save_task, "JSON")
        await self._waitForSaveTask(self.m_lap_telemetry_save_task, "lap_telemetry")
        await asyncio.gather(*(self._waitForSaveTask(task, "unified") for task in list(self.m_save_tasks)))
        self.m_logger.debug("Telemetry handler stopped. manager and wdt stopped.")

    async def _waitForSaveTask(self, task: Optional[asyncio.Task], label: str) -> None:
        """Waits up to m_save_task_stop_timeout_s for a save task to finish, cancelling it if it doesn't.
        No-op if task is None (nothing was in flight)."""
        if not task:
            return
        self.m_logger.debug("Waiting for %s save task to complete...", label)
        try:
            await asyncio.wait_for(task, timeout=self.m_save_task_stop_timeout_s)
            self.m_logger.debug("%s save task completed.", label)
        except asyncio.TimeoutError:
            self.m_logger.debug("%s save task timed out. Cancelling...", label)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.m_logger.debug("%s save task cancelled.", label)

    def getWatchdogTask(self) -> Coroutine:
        """
        Get the watchdog task.

        Returns:
        Coroutine: The watchdog task.
        """
        return self.m_wdt.run()

    def getMenuWatchdogTask(self) -> Coroutine:
        """Get the menu-silence watchdog task.

        Returns:
            Coroutine: The menu silence watchdog task.
        """
        return self.m_menu_wdt.run()

    def registerCallbacks(self) -> None:
        """
        Register callback functions for different types of telemetry packets.
        """

        @self.m_manager.on_any_packet()
        async def handleSessionUidGate(packet: F1PacketBase) -> None:
            """Detect a session UID change on any packet, ahead of that packet's own typed
            callback, and clear before anything merges it into per-type state. A restart that
            keeps the UID is detected here too, by _checkSessionRestart().

            # TODO: this clears on the first packet carrying a new UID, with no debounce.
            # A single corrupt/stale header could in theory trigger a false clear - validate
            # against the recorded multi-version replay captures in test_data/ before relying
            # on this in the field, and reinstate a debounce (see session-uid-clearing-plan.md)
            # if that turns up false clears.

            Args:
                packet: The parsed packet, of any type the manager is set up to dispatch.
            """
            new_uid = packet.m_header.m_sessionUID
            old_uid = self.m_last_session_uid
            if new_uid == 0:
                return  # menu packet
            if new_uid == old_uid:
                self._checkSessionRestart(packet)
                return

            self.m_logger.warning("Session UID changed %s -> %s on a %s packet. Clearing data structures.",
                                  old_uid, new_uid, packet.m_header.m_packetId.name)

            if old_uid is not None:
                # Known limitation: loading a mid-session save also gives a new UID, so the laps before
                # the load end up in this Just-in-case save, separate from the rest of the session
                self._saveJustInCaseIfNeeded(old_uid)

            self.m_last_session_uid = new_uid
            self.clearAllDataStructures(f"Session UID changed to {new_uid}")

        @self.m_manager.on_packet(F1PacketType.SESSION)
        async def handleSessionData(packet: PacketSessionData) -> None:
            """
            Handle session data telemetry packet.

            Parameters:
                packet (PacketSessionData): The session data telemetry packet.
            """

            self._kick_periodic_packet_timer()
            if packet.m_sessionDuration == 0:
                self.m_logger.info("Session duration is 0. clearing data structures. UID %d",
                                   packet.m_header.m_sessionUID)
                self.clearAllDataStructures("Session duration is 0")
                return

            prev_sc_status = self.m_session_state_ref.m_session_info.m_safety_car_status
            if prev_sc_status != packet.m_safetyCarStatus: # Safety car status changed
                if packet.m_safetyCarStatus == SafetyCarType.FORMATION_LAP:
                    # Diagnostic only - no clear here, just a marker to pair with the end-of-formation-lap
                    # log below when checking the two land at the expected points in a replay.
                    self.m_logger.silent("Formation lap started (safety car status %s -> %s). UID %d",
                                    prev_sc_status, packet.m_safetyCarStatus, packet.m_header.m_sessionUID)
                elif prev_sc_status == SafetyCarType.FORMATION_LAP:
                    # Formation lap just ended - none of it belongs in the race data that follows.
                    self.m_logger.silent("Formation lap ended (safety car status %s -> %s). "
                                         "Clearing data structures. UID %d",
                                    prev_sc_status, packet.m_safetyCarStatus, packet.m_header.m_sessionUID)
                    self.clearAllDataStructures("Formation lap ended")

            await self.m_session_state_ref.processSessionUpdate(packet)

        @self.m_manager.on_packet(F1PacketType.LAP_DATA)
        async def processLapDataUpdate(packet: PacketLapData) -> None:
            """Update the data structures with lap data

            Args:
                packet (PacketLapData): Lap Data packet
            """

            self._kick_periodic_packet_timer()
            if self.m_session_state_ref.m_session_info.m_total_laps is not None:
                self.m_session_state_ref.processLapDataUpdate(packet)
                self.m_session_state_ref.setRaceOngoing()

        @self.m_manager.on_packet(F1PacketType.EVENT)
        async def handleEvent(packet: PacketEventData) -> None:
            """Handle the Event packet

            Args:
                packet (PacketEventData): The parsed object containing the event data packet's contents
            """

            # Define the handler functions in a dictionary
            event_handler: Dict[PacketEventData.EventPacketType, Callable[[PacketEventData], Awaitable[None]]] = {
                PacketEventData.EventPacketType.BUTTON_STATUS: handleButtonStatus,
                PacketEventData.EventPacketType.FASTEST_LAP: processFastestLapUpdate,
                PacketEventData.EventPacketType.SESSION_STARTED: handleSessionStartEvent,
                PacketEventData.EventPacketType.RETIREMENT: processRetirementEvent,
                PacketEventData.EventPacketType.OVERTAKE: processOvertakeEvent,
                PacketEventData.EventPacketType.COLLISION: processCollisionsEvent,
                PacketEventData.EventPacketType.FLASHBACK: handleFlashBackEvent,
                PacketEventData.EventPacketType.START_LIGHTS: handleStartLightsEvent,
                PacketEventData.EventPacketType.CHEQUERED_FLAG: handleChequeredFlagEvent,
            }.get(packet.m_eventCode)

            if event_handler:
                await event_handler(packet)

            self.m_session_state_ref.handleEvent(packet)

        @self.m_manager.on_packet(F1PacketType.PARTICIPANTS)
        async def processParticipantsUpdate(packet: PacketParticipantsData) -> None:
            """Update the data strucutre with participants information

            Args:
                packet (PacketParticipantsData): The pariticpants info packet
            """

            self._kick_periodic_packet_timer()
            self.m_session_state_ref.processParticipantsUpdate(packet)

        @self.m_manager.on_packet(F1PacketType.CAR_TELEMETRY)
        async def processCarTelemetryUpdate(packet: PacketCarTelemetryData) -> None:
            """Update the data structure with the car telemetry information

            Args:
                packet (PacketCarTelemetryData): The car telemetry update packet
            """

            self._kick_periodic_packet_timer()
            self.m_session_state_ref.processCarTelemetryUpdate(packet)
            self.m_session_state_ref.setRaceOngoing()

        @self.m_manager.on_packet(F1PacketType.CAR_STATUS)
        async def processCarStatusUpdate(packet: PacketCarStatusData) -> None:
            """Update the data structures with car status information

            Args:
                packet (PacketCarStatusData): The car status update packet
            """

            self._kick_periodic_packet_timer()
            self.m_session_state_ref.processCarStatusUpdate(packet)
            self.m_session_state_ref.setRaceOngoing()

        @self.m_manager.on_packet(F1PacketType.FINAL_CLASSIFICATION)
        async def handleFinalClassification(packet: PacketFinalClassificationData) -> None:
            """
            Handle and process the final classification packet. This is sent out at the end of the event when the game
                displays the final classification table

            Arguments
                packet - PacketCarStatusData object
            """

            # After end of session, the game will periodically send FINAL_CLASSIFICATION.
            # But for the purposes of auto hiding menu, lets not treat it as periodic
            if self.m_final_classification_processed:
                self.m_logger.debug('Session UID %d final classification already processed.', packet.m_header.m_sessionUID)
                return
            if not self.m_session_state_ref.m_session_info.is_valid:
                self.m_logger.error('Final classification event. Session data not available. Not saving data.')
                return
            self.m_logger.info('Received Final Classification Packet. UID = %d', packet.m_header.m_sessionUID)
            final_json = self.m_session_state_ref.processFinalClassificationUpdate(packet)
            self.m_final_classification_processed = True

            # Tracked via m_json_save_task/m_lap_telemetry_save_task (not fire_and_forget) so
            # stop() can wait for them - a lap telemetry write especially is heavy enough (a
            # full session's telemetry) to still be running when the app is closed,
            # and an untracked task would just be killed mid-write with no error, no
            # log, and no file. JSON and lap telemetry are independent decisions and independent
            # tasks -- one being off/slow/failing must not affect the other.
            if self.m_capture_settings.unified_save_format:
                self.startUnifiedSave(
                    SaveReason.AUTO,
                    include_session_data=self._shouldSaveJsonData(),
                    include_lap_telemetry=self.shouldSaveLapTelemetry(),
                    final_json=final_json)
            else:
                if self._shouldSaveJsonData():
                    # Named now: the next session's UID change can clear the state before the task runs
                    if json_file_name := self.prepareJsonWrite(final_json):
                        self.m_json_save_task = asyncio.create_task(
                            self._autoSaveJsonTask(final_json, json_file_name, packet.m_header.m_sessionUID),
                            name="Auto-save Session Data (JSON)",
                        )
                if self.shouldSaveLapTelemetry():
                    lap_telemetry_write = self.prepareLapTelemetryWrite()
                    if lap_telemetry_write is not None:
                        dest_path, args = lap_telemetry_write
                        self.m_lap_telemetry_save_task = asyncio.create_task(
                            self._autoSaveLapTelemetryTask(dest_path, args, packet.m_header.m_sessionUID),
                            name="Auto-save Session Data (lap telemetry)",
                        )

            # Notify the frontend about the final classification
            session_type = self.m_session_state_ref.m_session_info.m_session_type
            player_info = self.m_session_state_ref.getPlayerDriverInfo()

            if session_type and (session_type.isRaceTypeSession() or session_type.isQualiTypeSession()) and player_info:
                player_position = player_info.m_driver_info.position
                self._notifyFrontend(
                    "final-classification-notification",
                    {"player-position": player_position})

        @self.m_manager.on_packet(F1PacketType.CAR_DAMAGE)
        async def processCarDamageUpdate(packet: PacketCarDamageData):
            """Update the data strucutres with car damage information

            Args:
                packet (PacketCarDamageData): The car damage update packet
            """

            self._kick_periodic_packet_timer()
            self.m_session_state_ref.processCarDamageUpdate(packet)
            self.m_session_state_ref.setRaceOngoing()

        @self.m_manager.on_packet(F1PacketType.SESSION_HISTORY)
        async def processSessionHistoryUpdate(packet: PacketSessionHistoryData):
            """Update the data structures with session history information

            Args:
                packet (PacketSessionHistoryData): The session history update packet
            """

            if packet.m_header.m_sessionUID == 0:
                # Observed in the wild: a well-formed SESSION_HISTORY packet mid-session with
                # UID 0 and m_carIdx/player index pointing at no real car - a placeholder the
                # game emits in some states (e.g. spectating). Some of these have been linked
                # to reports of bogus lap data, so drop rather than merge it into a real
                # session's history.
                # Make this silent because it seems to be very common in the game.
                self.m_logger.silent_warning(
                    "Dropping SESSION_HISTORY packet with UID 0. Car index %d, frame %d, num laps: %d",
                    packet.m_carIdx, packet.m_header.m_frameIdentifier, packet.m_numLaps)
                return

            # After end of session, the game will periodically send SESSION_HISTORY.
            # But for the purposes of auto hiding menu, lets not treat it as periodic
            self.m_session_state_ref.processSessionHistoryUpdate(packet)
            self.m_session_state_ref.setRaceOngoing()

        @self.m_manager.on_packet(F1PacketType.TYRE_SETS)
        async def processTyreSetsUpdate(packet: PacketTyreSetsData) -> None:
            """Update the data structures with tyre history information

            Args:
                packet (PacketTyreSetsData): The tyre history update packet
            """

            self._kick_periodic_packet_timer()
            self.m_session_state_ref.processTyreSetsUpdate(packet)
            self.m_session_state_ref.setRaceOngoing()

        @self.m_manager.on_packet(F1PacketType.MOTION)
        async def processMotionUpdate(packet: PacketMotionData) -> None:
            """Update the data structures with motion information

            Args:
                packet (PacketMotionData): The motion update packet
            """

            self._kick_periodic_packet_timer()
            self.m_session_state_ref.processMotionUpdate(packet)

        # Register the car setup handler if and only if user has allowed this
        if self.m_session_state_ref.m_process_car_setups:
            self.m_logger.debug("Processing car setups")
            @self.m_manager.on_packet(F1PacketType.CAR_SETUPS)
            async def processCarSetupsUpdate(packet: PacketCarSetupData) -> None:
                """Update the data structures with car setup information

                Args:
                    packet (PacketCarSetupData): The car setup update packet
                """

                self._kick_periodic_packet_timer()
                self.m_session_state_ref.processCarSetupsUpdate(packet)
        else:
            self.m_logger.debug("Not processing car setups")

        @self.m_manager.on_packet(F1PacketType.TIME_TRIAL)
        async def processTimeTrialUpdate(packet: PacketTimeTrialData) -> None:
            """Update the data structures with time trial information

            Args:
                packet (PacketTimeTrialData): The time trial update packet
            """

            self._kick_periodic_packet_timer()
            self.m_session_state_ref.processTimeTrialUpdate(packet)

        @self.m_manager.on_packet(F1PacketType.LAP_POSITIONS)
        async def processLapPositionsUpdate(packet: PacketLapPositionsData) -> None:
            """Update the data structures with lap positions information

            Args:
                packet (PacketLapPositionsData): The lap positions update packet
            """

            self.m_session_state_ref.processLapPositionsUpdate(packet)

        @self.m_manager.on_packet(F1PacketType.CAR_TELEMETRY_2)
        async def processCarTelemetry2Update(packet: PacketCarTelemetry2Data) -> None:
            """Update the data structures with car telemetry 2 information

            Args:
                packet (PacketCarTelemetry2Data): The car telemetry 2 update packet
            """

            self._kick_periodic_packet_timer()
            self.m_session_state_ref.processCarTelemetry2Update(packet)

        async def handleSessionStartEvent(packet: PacketEventData) -> None:
            """
            Handle and process the session start event

            SSTA is unreliable - it can fire well before FINAL_CLASSIFICATION for the session
            it is meant to end (the known F1 25 bug this exists to work around), and can be
            missed entirely. Diagnostic logging only: clearing is owned solely by the
            UID-change gate now, and so is the just-in-case autosave, which fires there off
            the UID actually changing rather than off this unreliable event.

            Args:
                packet (PacketEventData): The parsed object containing the session start packet's contents.
            """

            self.m_logger.info("SESSION_START event received. %d", packet.m_header.m_sessionUID)

        async def handleButtonStatus(packet: PacketEventData) -> None:
            """
            Handle and process the button press event

            Args:
                packet (PacketEventData): The parsed object containing the button status packet's contents.
            """

            buttons: PacketEventData.Buttons = packet.mEventDetails
            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.custom_marker,
                                    'Custom Marker',
                                    self._processCustomMarkerCreate)

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.tyre_delta,
                                    'Tyre Delta',
                                    self._processTyreDeltaSound)

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.toggle_all_overlays,
                                    'Toggle all overlays',
                                    self._processToggleHud)

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.mfd_next_page,
                                    'Cycle MFD',
                                    self._processCycleMFD)

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.mfd_prev_page,
                                    'Previous MFD page',
                                    self._processPrevPageMFD)

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.toggle_lap_timer_overlay,
                                    'Toggle lap timer overlay',
                                    lambda: self._processToggleHud(OverlayId.LAP_TIMER))

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.toggle_timing_tower_overlay,
                                    'Toggle timing tower overlay',
                                    lambda: self._processToggleHud(OverlayId.TIMING_TOWER))

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.toggle_mfd_overlay,
                                    'Toggle MFD overlay',
                                    lambda: self._processToggleHud(OverlayId.MFD))

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.toggle_track_radar_overlay,
                                    'Toggle track radar overlay',
                                    lambda: self._processToggleHud(OverlayId.TRACK_RADAR))

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.toggle_input_overlay,
                                    'Toggle input overlay',
                                    lambda: self._processToggleHud(OverlayId.INPUT_TELEMETRY))

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.mfd_interaction,
                                    'MFD interaction',
                                    self._processMFDInteraction)

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.toggle_hud_overlay,
                                    'Toggle HUD overlay',
                                    lambda: self._processToggleHud(OverlayId.HUD))

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.toggle_circuit_info_overlay,
                                    'Toggle circuit info overlay',
                                    lambda: self._processToggleHud(OverlayId.CIRCUIT_INFO))

            await self._handle_udp_action(buttons,
                                    self.m_udp_action_codes.toggle_pu_overlay,
                                    'Toggle PU overlay',
                                    lambda: self._processToggleHud(OverlayId.PU))

        async def handleFlashBackEvent(packet: PacketEventData) -> None:
            """
            Handle and process the flashback event

            Args:
                packet (PacketEventData): The parsed object containing the flashback packet's contents.
            """
            flashback_info: PacketEventData.Flashback = packet.mEventDetails
            self.m_logger.info("Flashback event received. Frame ID = %s "
                               "UID = %s", flashback_info.flashbackFrameIdentifier, packet.m_header.m_sessionUID)
            self.m_session_state_ref.processFlashbackEvent()

        async def handleStartLightsEvent(packet: PacketEventData) -> None:
            """
            Handle and process the start lights event

            Diagnostic only - clearing is owned solely by the UID-change gate now.

            Args:
                packet (PacketEventData): The parsed object containing the start lights packet's contents.
            """
            start_lights_info: PacketEventData.StartLights = packet.mEventDetails
            self.m_logger.debug("Start lights event received. Lights = %s", start_lights_info.numLights)

        async def processFastestLapUpdate(packet: PacketEventData) -> None:
            """Update the data structures with the fastest lap

            Args:
                packet (PacketEventData): Fastest lap Event packet
            """

            self.m_session_state_ref.processFastestLapUpdate(packet.mEventDetails)

        async def processRetirementEvent(packet: PacketEventData) -> None:
            """Update the data structures with the driver retirement udpate

            Args:
                packet (PacketEventData): Retirement event packet
            """

            self.m_session_state_ref.processRetirement(packet.mEventDetails)

        async def processCollisionsEvent(packet: PacketEventData) -> None:
            """Update the data structures with collisions event udpate.

            Args:
                packet (PacketEventData): The event packet
            """

            record: PacketEventData.Collision = packet.mEventDetails
            self.m_session_state_ref.processCollisionEvent(record)

        async def processOvertakeEvent(packet: PacketEventData) -> None:
            """Add the overtake event to the tracker

            Args:
                packet (PacketEventData): Incoming event packet
            """
            record: PacketEventData.Overtake = packet.mEventDetails
            self.m_session_state_ref.processOvertakeEvent(record)

        async def handleChequeredFlagEvent(packet: PacketEventData) -> None:
            """Handle the chequered flag event

            Args:
                packet (PacketEventData): The event packet
            """
            self.m_logger.info("Chequered flag waved. UID = %d", packet.m_header.m_sessionUID)
            self.m_session_state_ref.setChequeredFlagState(flag_val=True)

    def clearAllDataStructures(self, reason: str) -> None:
        """Clear all the data structures

        Args:
            reason (str): Reason for clearing
        """
        self.m_session_state_ref.clear(reason)
        self.m_session_state_ref.setRaceOngoing()
        self.m_final_classification_processed = False
        self.m_session_ended = False
        self.m_last_lap_data_frame = None

    def _checkSessionRestart(self, packet: F1PacketBase) -> None:
        """Clear the session if it was restarted. Call for every packet carrying the current session UID.

        Args:
            packet (F1PacketBase): The parsed packet
        """
        header = packet.m_header
        if header.m_packetId == F1PacketType.EVENT:
            if packet.m_eventCode == PacketEventData.EventPacketType.SESSION_ENDED:
                self.m_session_ended = True
            return
        if header.m_packetId != F1PacketType.LAP_DATA:
            return

        frame = header.m_overallFrameIdentifier
        prev_frame = self.m_last_lap_data_frame
        self.m_last_lap_data_frame = frame
        # A restart keeps the UID, but its LAP_DATA starts the overall frame count over. Only after SEND,
        # so a packet arriving a frame or two late isn't mistaken for one
        if not self.m_session_ended or prev_frame is None or frame >= prev_frame:
            return

        uid = header.m_sessionUID
        self.m_logger.warning("Session %d restarted: LAP_DATA overall frame %d -> %d after SEND. "
                              "Clearing data structures.", uid, prev_frame, frame)
        self._saveJustInCaseIfNeeded(uid)
        self.clearAllDataStructures(f"Session {uid} restarted")
        self.m_last_lap_data_frame = frame

    @property
    def unified_save_enabled(self) -> bool:
        """Whether saves go into one container (Capture.unified_save_format). Needs a restart to change."""
        return self.m_capture_settings.unified_save_format

    def startUnifiedSave(
        self,
        reason: SaveReason,
        include_session_data: bool,
        include_lap_telemetry: bool,
        final_json: Optional[Dict[str, Any]] = None,
    ) -> Optional[SaveRequest]:
        """Snapshots the session and writes it as one container in the background, for
        Capture.unified_save_format. The caller decides what to include, since each half has its own
        gate (session data: Capture autosave settings, lap telemetry: LapAnalyzer ones) and the
        manual save skips the first. Synchronous up to the task creation, and must run before any
        await in the caller, since the state may be cleared next.

        Args:
            reason (SaveReason): Why the save is happening.
            include_session_data (bool): Save the session data.
            include_lap_telemetry (bool): Save the lap telemetry.
            final_json (Optional[Dict]): The session data, if the caller already built it.

        Returns:
            Optional[SaveRequest]: What is being written, or None if there was nothing to write.
        """
        request = build_save_request(
            self.m_session_state_ref, reason,
            include_session_data=include_session_data,
            include_lap_telemetry=include_lap_telemetry,
            logger=self.m_logger,
            final_json=final_json)
        if request is None:
            return None
        task = asyncio.create_task(self._runSave(request), name=f"Save Session Data ({reason.name})")
        self.m_save_tasks.add(task)
        task.add_done_callback(self.m_save_tasks.discard)
        return request

    async def _runSave(self, request: SaveRequest) -> None:
        """Writes one SaveRequest as a single container, via a .tmp file and one atomic replace.
        Run as a task in m_save_tasks. Must not read session_state: request is already a snapshot.

        Args:
            request (SaveRequest): What to write.
        """
        report_pngt_save_start_from_child(str(request.dest_path))
        try:
            start_time = time.perf_counter()
            session_data = await asyncio.to_thread(request.session_data_entry)
            await self.m_subsystem.run_in_process(
                write_container, request.dest_path, request.lap_telemetry_args, session_data)
            self.m_logger.info("Wrote %s [%s]. Session UID %d. took %.3f sec", request.dest_path, request,
                               request.session_uid, time.perf_counter() - start_time)
            if request.session_data is not None:
                report_session_saved_from_child(str(request.dest_path))
        except Exception: # pylint: disable=broad-exception-caught
            # No need to crash the app just because write failed
            self.m_logger.exception("Failed to write %s [%s]", request.dest_path, request)
        finally:
            report_pngt_save_end_from_child(str(request.dest_path))
            release_claim(request.dest_path)

    async def _autoSaveJsonTask(self, final_json: Dict[str, Any], file_name: str, session_uid: int) -> None:
        """Writes the auto-save JSON for one session. Run as m_json_save_task from the
        ingress task -- see handleFinalClassification().

        Args:
            final_json (Dict): Dictionary containing JSON data after final classification
            file_name (str): File name from prepareJsonWrite()
            session_uid (int): Session UID for which the final classification was received.
        """
        await self.postGameDumpToFile(final_json, file_name, session_uid=session_uid)
        self.m_json_save_task = None

    async def _autoSaveLapTelemetryTask(self, dest_path: Path, args: tuple, session_uid: int) -> None:
        """Writes the .pngt telemetry dump for one session. Run as m_lap_telemetry_save_task --
        shared by handleFinalClassification() and _saveJustInCaseIfNeeded(), since
        both just need prepareLapTelemetryWrite()'s result written and the slot cleared after.

        Args:
            dest_path (Path): Where to write -- from prepareLapTelemetryWrite().
            args (tuple): write_session()'s args -- from prepareLapTelemetryWrite().
            session_uid (int): Session UID, for the write's own log messages.
        """
        await self.postGameDumpLapTelemetry(dest_path, args, session_uid=session_uid)
        self.m_lap_telemetry_save_task = None

    def prepareJsonWrite(self, final_json: Dict[str, Any]) -> Optional[str]:
        """Fills final_json's debug block and picks its file name, from the session as it is now.
        Synchronous, and must run before any await in the caller, the same as prepareLapTelemetryWrite().

        Arguments:
            final_json (Dict): Dictionary containing JSON data after final classification

        Returns:
            Optional[str]: The file name, or None if the session has no event info to name it by
        """

        event_str = self.m_session_state_ref.getEventInfoStr()
        if not event_str:
            return None

        now = datetime.now().astimezone()
        # Save the JSON data
        # Get timestamp in the format - year_month_day_hour_minute_second
        timestamp_str = now.strftime("%Y_%m_%d_%H_%M_%S")
        final_json_file_name = event_str + timestamp_str + '.json'

        # Insert extra debug info
        final_json["debug"] = final_json.get("debug", {})
        final_json["debug"].update({
            "session-uid" : self.m_session_state_ref.m_session_info.m_session_uid,
            "timestamp" : now.strftime("%Y-%m-%d %H:%M:%S %Z"),
            "timezone" : now.tzinfo.key if hasattr(now.tzinfo, "key") else str(now.tzinfo),
            "utc-offset-seconds" : int(now.utcoffset().total_seconds()),
            "reason": "Auto-save after final classification",
            "packet-count": self.m_session_state_ref.m_pkt_count,
            "file-name": final_json_file_name,
        })
        return final_json_file_name

    async def postGameDumpToFile(self, final_json: Dict[str, Any], file_name: str, session_uid: int) -> None:
        """
        Write the contents of final_json and player recorded events to a file.

        Arguments:
            final_json (Dict): JSON data after final classification, already filled by prepareJsonWrite()
            file_name (str): File name from prepareJsonWrite()
            session_uid (int): Session UID for which the final classification was received.
        """
        try:
            await save_json_to_file(final_json, file_name)
            self.m_logger.info("Wrote race info to %s. Num pkts %d. Session UID %d", file_name,
                               final_json["debug"]["packet-count"], session_uid)
        except Exception: # pylint: disable=broad-exception-caught
            # No need to crash the app just because write failed
            self.m_logger.exception("Failed to write race info to %s [UID: %d]", file_name, session_uid)

    def prepareLapTelemetryWrite(self) -> Optional[Tuple[Path, tuple]]:
        """Captures everything postGameDumpLapTelemetry() needs from session_state.
        Synchronous, and must run before any await in the caller. Does NOT check
        shouldSaveLapTelemetry() -- that's the caller's job (same as JSON autosave's
        _shouldSaveJsonData()), so a caller that wants to attempt a lap telemetry write
        unconditionally (or has already decided) isn't forced through it.

        Returns:
            Optional[Tuple[Path, tuple]]: (dest_path, write_session()'s args), or None if
                session data isn't available to build a filename from, or no sensors are selected.
        """
        event_str = self.m_session_state_ref.getEventInfoStr()
        if not event_str:
            return None

        now = datetime.now().astimezone()
        timestamp_str = now.strftime("%Y_%m_%d_%H_%M_%S")
        date_str = now.strftime("%Y_%m_%d")
        dir_path = Path(resolve_user_file("data")) / date_str
        dir_path.mkdir(parents=True, exist_ok=True)
        dest_path = dir_path / f"{event_str}{timestamp_str}.pngt"

        args = build_lap_telemetry_write_args(self.m_session_state_ref, dest_path,
                                              self.m_session_state_ref.m_lap_analyzer_settings)
        if not args[2]:
            # Settings were hot-swapped to no sensors after the caller's shouldSaveLapTelemetry()
            return None
        return dest_path, args

    def fireLapTelemetryWrite(self, lap_telemetry_write: Optional[Tuple[Path, tuple]], session_uid: int) -> None:
        """Writes the .pngt in the background via fire_and_forget()

        Args:
            lap_telemetry_write (Optional[Tuple[Path, tuple]]): prepareLapTelemetryWrite()'s result, or
                None if there was nothing to write.
            session_uid (int): Session UID, for the write's own log messages.
        """
        if lap_telemetry_write is None:
            return
        dest_path, args = lap_telemetry_write
        self.m_subsystem.fire_and_forget(
            self.postGameDumpLapTelemetry(dest_path, args, session_uid=session_uid),
            name="Manual Save Lap Telemetry Write",
        )

    async def postGameDumpLapTelemetry(self, dest_path: Path, args: tuple, session_uid: int) -> None:
        """
        Write the session's recorded telemetry to a .pngt file, from args
        prepareLapTelemetryWrite() already captured synchronously. Must not read session_state
        itself

        Arguments:
            dest_path (Path): Where to write -- from prepareLapTelemetryWrite().
            args (tuple): write_session()'s args -- from prepareLapTelemetryWrite().
            session_uid (int): Session UID for which the final classification was received.
        """

        report_pngt_save_start_from_child(str(dest_path))
        try:
            start_time = time.perf_counter()
            await self.m_subsystem.run_in_process(write_session, *args)
            elapsed_sec = time.perf_counter() - start_time
            self.m_logger.info("Wrote telemetry to %s. Session UID %d. took %.3f sec",
                               dest_path, session_uid, elapsed_sec)
        except Exception: # pylint: disable=broad-exception-caught
            # No need to crash the app just because write failed
            self.m_logger.exception("Failed to write telemetry to %s", dest_path)
        finally:
            report_pngt_save_end_from_child(str(dest_path))

    def getStats(self) -> Dict[str, Any]:
        """Get telemetry handler stats.

        Returns:
            Dict[str, Any]: The telemetry handler stats.
        """
        return {
            "__UDP_ACTION_BUTTONS__": self.m_udp_action_stats.get_stats(),
            "manager": self.m_manager.getStats(),
        }

    def _shouldSaveJsonData(self) -> bool:
        """
        Check if the race-info JSON should be auto-saved, based on Capture settings
        for the current session type.

        Returns:
            bool: True if the JSON should be saved, False otherwise.
        """

        curr_session_type = self.m_session_state_ref.m_session_info.m_session_type
        if not curr_session_type:
            self.m_logger.warning("Session type is None. Not saving data. Ignore if first session.")
            report_session_save_skipped_from_child("session-type-unknown")
            return False

        if curr_session_type.isFpTypeSession() and self.m_capture_settings.post_fp_data_autosave:
            return True
        if curr_session_type.isQualiTypeSession() and self.m_capture_settings.post_quali_data_autosave:
            return True
        if curr_session_type.isRaceTypeSession() and self.m_capture_settings.post_race_data_autosave:
            return True
        if curr_session_type.isTimeTrialTypeSession() and self.m_capture_settings.post_tt_data_autosave:
            return True

        # Either autosave is off for this session type, or it is a mode we never save (movie,
        # story). Announce it, so a consumer can tell a deliberate skip from a failed save.
        self.m_logger.debug("Not autosaving %s data - disabled for this session type", curr_session_type)
        report_session_save_skipped_from_child(f"autosave-disabled:{curr_session_type}")
        return False

    def shouldSaveLapTelemetry(self) -> bool:
        """
        Check if the .pngt telemetry dump should be saved, based on LapAnalyzer
        settings for the current session type. Deliberately separate from
        _shouldSaveJsonData(): lap telemetry saving has its own settings, not the Capture
        (JSON) autosave-by-session-type ones. Public (unlike _shouldSaveJsonData())
        -- callers outside this class (e.g. command_handlers.handleManualSave) decide
        with it too, the same way they already call prepareLapTelemetryWrite() directly.

        Returns:
            bool: True if the .pngt should be saved, False otherwise.
        """
        settings = self.m_session_state_ref.m_lap_analyzer_settings
        if not settings.enable:
            return False

        if not selected_sensors(settings):
            self.m_logger.info("Not saving lap telemetry - no sensors selected")
            return False

        curr_session_type = self.m_session_state_ref.m_session_info.m_session_type
        if not curr_session_type:
            self.m_logger.warning("Session type is None. Not saving lap telemetry. Ignore if first session.")
            return False

        if curr_session_type.isFpTypeSession() and settings.record_in_fp:
            return True
        if curr_session_type.isQualiTypeSession() and settings.record_in_quali:
            return True
        if curr_session_type.isRaceTypeSession() and settings.record_in_race:
            return True
        if curr_session_type.isTimeTrialTypeSession() and settings.record_in_tt:
            return True

        # Either recording is off for this session type, or it is a mode we never
        # record (movie, story). Announce it, so a consumer can tell a deliberate
        # skip from a failed save.
        self.m_logger.debug("Not saving lap telemetry for %s - disabled for this session type", curr_session_type)
        return False

    def _isUdpActionButtonPressed(self,
                                       buttons_event: PacketEventData.Buttons,
                                       action_code: Optional[int]
                                       ) -> bool:
        """Check if the UDP action button is pressed. (handles None action code and debouncing)

        Args:
            buttons_event (PacketEventData.Buttons): The buttons event packet.
            action_code (Optional[int]): The UDP action code to check.
        """
        return (
            action_code is not None
            and buttons_event.isUDPActionPressed(action_code)
            and self.m_button_debouncer.onButtonPress(action_code)
        )

    def _notifyFrontend(self, message_type: str, message: Dict[str, Any]) -> None:
        """Fire the frontend notification at apps/web, untracked.

        Args:
            message_type (str): The "message-type" field apps/frontend/js/app.js switches on
            message (Dict[str, Any]): The already-JSON payload
        """
        self.m_subsystem.fire_and_forget(
            self.m_subsystem.dealer.fire(str(PngSubsysId.WEB), "frontend-update",
                                         {"message-type": message_type, "message": message}),
            name=f"Frontend notify: {message_type}")

    def _notifyHud(self, message_type: str, message: Dict[str, Any]) -> None:
        """Fire the HUD notification at apps/hud, untracked.

        Args:
            message_type (str): The dealer topic - apps/hud/ipc/dealer.py routes on this exact
                string
            message (Dict[str, Any]): The already-JSON payload
        """
        self.m_subsystem.fire_and_forget(
            self.m_subsystem.dealer.fire(str(PngSubsysId.HUD), message_type,
                                         {"message-type": message_type, "message": message}),
            name=f"HUD notify: {message_type}")

    async def _processCustomMarkerCreate(self) -> None:
        """Update the data structures with custom marker information
        """

        if custom_marker_obj := self.m_session_state_ref.getInsertCustomMarkerEntryObj():
            self._notifyFrontend("custom-marker", custom_marker_obj.toJSON())

    async def _processTyreDeltaSound(self) -> None:
        """Send the tyre delta notification to the frontend."""
        if messages := self.m_session_state_ref.getTyreDeltaNotificationMessages():
            self._notifyFrontend("tyre-delta-v2", {
                "curr-tyre-type": str(messages[0].m_curr_tyre_type),
                "tyre-delta-messages": [message.toJSON() for message in messages]
            })

    async def _processToggleHud(self, oid: Optional[OverlayId] = None) -> None:
        """Send the toggle HUD notification to the HUD manager.

        Args:
            oid (Optional[OverlayId]): The overlay to toggle, or None for every overlay.
        """
        self._notifyHud("hud-toggle-notification", {"oid": oid})

    async def _processCycleMFD(self) -> None:
        """Send the cycle MFD notification to the HUD manager."""
        self._notifyHud("hud-cycle-mfd-notification", {})

    async def _processPrevPageMFD(self) -> None:
        """Send the previous page MFD notification to the HUD manager."""
        self._notifyHud("hud-prev-page-mfd-notification", {})

    async def _processMFDInteraction(self) -> None:
        """Send the MFD interaction notification to the HUD manager."""
        self._notifyHud("hud-mfd-interaction-notification", {})

    async def _handle_udp_action(self,
                                 buttons: PacketEventData.Buttons,
                                 code: int,
                                 name: str,
                                 coro: Callable[[], Awaitable[None]]) -> None:
        """Handle a UDP action.

        Args:
            buttons (PacketEventData.Buttons): The buttons event packet.
            code (int): The UDP action code.
            name (str): The name of the UDP action.
            coro (Callable[[], Awaitable[None]]): The coroutine to execute.
        """
        if self._isUdpActionButtonPressed(buttons, code):
            self.m_udp_action_stats.track_event('__UDP_ACTIONS__', name)
            self.m_logger.silent('UDP action %d pressed - %s', code, name)
            await coro()

    def _saveJustInCaseIfNeeded(self, outgoing_session_uid: int) -> None:
        """Save the outgoing session's data before the UID-change gate clears it, if that
        session never received a FINAL_CLASSIFICATION packet - the same data-loss risk the
        F1 25 SSTA-before-final-classification bug caused, but detected directly instead of
        guessed at from race-progress heuristics.

        Caller's responsibility: only call this for a genuine UID change (i.e. there was a
        prior session - not on the very first UID the app ever sees) or a restart on the same UID. Must be called before
        m_last_session_uid is overwritten and before clearAllDataStructures runs, since both
        ManualSaveRsp and prepareLapTelemetryWrite() snapshot session_state synchronously here, at
        construction/call time.

        Args:
            outgoing_session_uid (int): UID of the session about to be cleared.
        """

        if not self.m_capture_settings.just_in_case_autosave:
            return

        if self.m_final_classification_processed:
            return

        # JSON and lap telemetry are independent decisions -- one being off for this session
        # type must not silently skip the other.
        should_save_json = self._shouldSaveJsonData()
        should_save_lap_telemetry = self.shouldSaveLapTelemetry()
        if not should_save_json and not should_save_lap_telemetry:
            return

        # A UID change fires on any packet, so an outgoing "session" can be a lead-in blip of
        # a dozen packets that never got a SESSION_HISTORY. That saves a file whose per-driver
        # history is null throughout - nothing a real save would preserve, and the real
        # session's own save follows seconds later anyway.
        if not self.m_session_state_ref.has_lap_data:
            self.m_logger.debug("Session %d has no lap data. Not saving just in case.", outgoing_session_uid)
            report_session_save_skipped_from_child("no-lap-data")
            return

        # A unified save owns its snapshot, so one already running (e.g. a manual save) is no reason to skip
        unified = self.unified_save_enabled
        if not unified and (self.m_json_save_task or self.m_lap_telemetry_save_task):
            self.m_logger.debug("A save task is already running.")
            return

        self.m_logger.warning(
            "Session %d ended without a final classification. Saving data just in case.",
            outgoing_session_uid)

        if unified:
            self.startUnifiedSave(SaveReason.JUST_IN_CASE, should_save_json, should_save_lap_telemetry)
            return

        if should_save_json:
            try:
                save_rsp = ManualSaveRsp(
                    logger=self.m_logger,
                    session_state=self.m_session_state_ref,
                    reason="Just_in_case")
                self.m_json_save_task = asyncio.create_task(
                    self._saveJustInCaseJsonTask(outgoing_session_uid, save_rsp),
                    name="Just in case save task (JSON)")
            except ValueError as e:
                self.m_logger.warning("Not saving just in case data for session %d: %s", outgoing_session_uid, e)

        if should_save_lap_telemetry:
            # Captured now, synchronously - not inside the task, since
            # clearAllDataStructures() runs right after this method returns.
            lap_telemetry_write = self.prepareLapTelemetryWrite()
            if lap_telemetry_write is not None:
                dest_path, args = lap_telemetry_write
                self.m_lap_telemetry_save_task = asyncio.create_task(
                    self._autoSaveLapTelemetryTask(dest_path, args, outgoing_session_uid),
                    name="Just in case save task (lap telemetry)")

    async def _saveJustInCaseJsonTask(self, session_uid: int, save_rsp: ManualSaveRsp) -> None:
        """Writes the just-in-case JSON via the pre-built ManualSaveRsp. Run as
        m_json_save_task -- see _saveJustInCaseIfNeeded().

        Args:
            session_uid (int): The session UID for which the suspicious session start event was received.
            save_rsp (ManualSaveRsp): Already-prepared save response (data captured
                before task creation).
        """
        try:
            rsp = await save_rsp.saveToDisk()
            self.m_logger.info("Saving just in case data. Session UID %d. status=%s", session_uid, rsp)
        except Exception as e: # pylint: disable=broad-exception-caught
            self.m_logger.error(
                "Error occurred while saving just in case data for session %d: %s", session_uid, str(e))
        self.m_json_save_task = None

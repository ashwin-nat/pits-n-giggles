# MIT License
#
# Copyright (c) [2024] [Ashwin Natarajan]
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

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from apps.backend.app_ctx import AppCtx
from apps.backend.state_mgmt_layer.data_per_driver import DataPerDriver
from apps.backend.state_mgmt_layer.data_per_driver.telemetry_recorder.telemetry_recorder import (
    F1_ENVIRONMENT_SENSORS, EnvironmentSnapshot)
from apps.backend.state_mgmt_layer.external_api import handleExternalApiUpdate
from apps.backend.state_mgmt_layer.overtakes import (GetOvertakesStatus,
                                                     OvertakesHistory)
from apps.backend.state_mgmt_layer.session_info import SessionInfo
from apps.backend.state_mgmt_layer.tyre_delta import TyreDeltaMessage
from lib.collisions_analyzer import (CollisionAnalyzer, CollisionAnalyzerMode,
                                     CollisionRecord)
from lib.config import CaptureSettings, LapAnalyzerSettings
from lib.custom_marker_tracker import CustomMarkerEntry, CustomMarkersHistory
from lib.f1_types import (MAX_DRIVERS, CarStatusData, F1Utils,
                          FinalClassificationData, LapData,
                          PacketCarDamageData, PacketCarSetupData,
                          PacketCarStatusData, PacketCarTelemetry2Data,
                          PacketCarTelemetryData, PacketEventData,
                          PacketFinalClassificationData, PacketLapData,
                          PacketLapPositionsData, PacketMotionData,
                          PacketParticipantsData, PacketSessionData,
                          PacketSessionHistoryData, PacketTimeTrialData,
                          PacketTyreSetsData, ResultStatus)
from lib.overtake_analyzer import (OvertakeAnalyzer, OvertakeAnalyzerMode,
                                   OvertakeRecord)
from lib.pngt import EnvironmentTelemetryRecorder
from lib.race_analyzer import getFastestTimesJson, getTyreStintRecordsDict
from lib.race_ctrl import (DriverAiStatusChange, MessageType,
                           OvertakeRaceCtrlMsg, SessionRaceControlManager,
                           race_ctrl_event_msg_factory)
from lib.subsystem import AsyncSubsystem
from lib.track_segments_classifier import TrackSegmentsDatabase
from lib.tyre_wear_extrapolator import TyreWearPerLap

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# A lap timer reset just after the line. In recordings the late ones come within 18 m and land at 50 ms or less
_LATE_TIMER_RESET_MAX_DISTANCE_M = 100
_LATE_TIMER_RESET_MAX_LANDING_MS = 1000

# -------------------------------------- CLASS DEFINITIONS -------------------------------------------------------------

class SessionState:
    """
    Enter ye this holy state,
    Where only the CPU may operate.
    Do thy deeds with fervent rate.
    For in this realm, none dare await.

    No I/O, nor DB, nor HTTP,
    Shall stain this land of purity.
    Should such burdens tempt thy fate,
    Cast them forth - communicate.

    TLDR: only CPU bound operations allowed here. If you need to perform any I/O bound operation,
    dispatch it via the subsystem's fire_and_forget instead
    """

    __slots__ = (
        'm_logger',
        'm_pkt_count',
        'm_overall_frame',
        'm_driver_data',
        'm_player_index',
        'm_fastest_index',
        'm_num_active_cars',
        'm_num_dnf_cars',
        'm_race_completed',
        'm_is_player_dnf',
        'm_ideal_pit_stop_window',
        'm_collision_records',
        'm_fastest_s1_ms',
        'm_fastest_s2_ms',
        'm_fastest_s3_ms',
        'm_time_trial_packet',
        'm_overtakes_history',
        'm_session_info',
        'm_process_car_setups',
        'm_save_race_ctrl_msgs',
        'm_weather_aware_prediction',
        'm_tyre_wear_window_size',
        'm_power_filter_window_size',
        'm_custom_markers_history',
        'm_first_session_update_received',
        'm_png_version',
        'm_pkt_fmt',
        'm_game_version',
        'm_connected_to_sim',
        'm_race_ctrl',
        'm_flashback_occurred',
        'm_in_menu',
        'm_track_segments_db',
        'm_subsystem',
        'm_lap_analyzer_settings',
        'm_env_tel_rec',
    )

    def __init__(self, ctx: AppCtx) -> None:
        """Init the DriverData object

        Args:
            ctx (AppCtx): Backend app context (logger, settings, subsystem). The subsystem is
                kept only to fire_and_forget the (I/O-bound) external API lookup on a session
                change - see _notifyExternalApiTask.
        """

        self.m_logger = ctx.logger
        self.m_pkt_count: int = 0
        self.m_overall_frame: Optional[int] = None  # Of the packet being processed
        self.m_driver_data: List[Optional[DataPerDriver]] = [None] * MAX_DRIVERS
        self.m_player_index: Optional[int] = None
        self.m_fastest_index: Optional[int] = None
        self.m_num_active_cars: Optional[int] = None
        self.m_num_dnf_cars: Optional[int] = None
        self.m_race_completed: Optional[bool] = None
        self.m_is_player_dnf : Optional[bool] = None
        self.m_ideal_pit_stop_window : Optional[int] = None
        self.m_collision_records : List[CollisionRecord] = []
        self.m_fastest_s1_ms: Optional[int] = None
        self.m_fastest_s2_ms: Optional[int] = None
        self.m_fastest_s3_ms: Optional[int] = None
        self.m_time_trial_packet : Optional[PacketTimeTrialData] = None
        self.m_overtakes_history = OvertakesHistory()
        self.m_session_info: SessionInfo = SessionInfo(ctx.settings, self.m_logger)
        self.m_first_session_update_received: bool = False
        self.m_png_version: str = ctx.subsystem.version
        self.m_pkt_fmt: Optional[int] = None
        self.m_game_version: Optional[str] = None

        # Config params
        self.m_process_car_setups: bool = ctx.settings.Privacy.process_car_setup
        self.m_save_race_ctrl_msgs: bool = ctx.settings.Capture.save_race_ctrl_msg
        self.m_weather_aware_prediction: bool = ctx.settings.Prediction.weather_aware_prediction
        self.m_tyre_wear_window_size: Optional[int] = ctx.settings.Prediction.tyre_wear_window_size
        self.m_power_filter_window_size: int = ctx.settings.Prediction.harvest_power_window_size
        self.m_lap_analyzer_settings: LapAnalyzerSettings = ctx.settings.LapAnalyzer
        self.m_env_tel_rec: EnvironmentTelemetryRecorder[EnvironmentSnapshot] = \
            EnvironmentTelemetryRecorder(F1_ENVIRONMENT_SENSORS)

        self.m_custom_markers_history = CustomMarkersHistory()
        self.m_connected_to_sim: bool = False
        self.m_in_menu: bool = True

        self.m_race_ctrl: SessionRaceControlManager = SessionRaceControlManager()
        self.m_flashback_occurred: bool = False
        self.m_track_segments_db = TrackSegmentsDatabase(
            Path(__file__).parents[3] / "assets/track-segments", cache=False
        )
        self.m_subsystem: AsyncSubsystem = ctx.subsystem

    ####### Control Methods ########

    def clear(self, reason: str) -> None:
        """Clears the DriverData object members. Objects require explicit clearing, primitives can just be set to None

        Args:
            reason (str): Why the data structures should be cleared. Used for logging
        """
        self.m_driver_data = [None] * MAX_DRIVERS
        self.m_player_index = None
        self.m_fastest_index = None
        self.m_num_active_cars = None
        self.m_num_dnf_cars = None
        self.m_race_completed = None
        self.m_is_player_dnf = None
        self.m_ideal_pit_stop_window = None
        self.m_collision_records.clear()
        self.m_fastest_s1_ms = None
        self.m_fastest_s2_ms = None
        self.m_fastest_s3_ms = None
        self.m_overtakes_history.clear()
        self.m_first_session_update_received = False
        self.m_session_info.clear()
        self.m_custom_markers_history.clear()
        self.m_race_ctrl.clear()
        self.m_flashback_occurred = False
        self.m_env_tel_rec = EnvironmentTelemetryRecorder(F1_ENVIRONMENT_SENSORS)

        self.m_pkt_count = 0
        self.m_pkt_fmt = None
        self.m_game_version = None

        # No need to clear config params

        self.m_logger.info("Clearing all internals. Reason: %s", reason)

    @property
    def ref_index(self) -> Optional[int]:
        """Index of the car the overlays follow: the spectated car while spectating, else the player's.
        None when the game hasn't named one."""
        if self.m_session_info.m_is_spectating:
            return self.m_session_info.m_spectator_car_index
        return self.m_player_index

    @property
    def is_data_available(self) -> bool:
        """Checks if data is available for at least one driver
        """
        return (
            self.m_session_info.is_valid and
            self.m_num_active_cars and
            any(obj and obj.is_valid for obj in self.m_driver_data)
        )

    @property
    def has_lap_data(self) -> bool:
        """Checks if at least one driver has a recorded lap history.

        A session fragment can satisfy is_data_available and still carry no lap history at
        all - e.g. the handful of packets an outgoing session UID gets before the real
        session's UID takes over. Every driver's session-history is None in that case, so
        the fragment is worth nothing to a save.
        """
        return any(
            obj and obj.m_packet_copies.m_packet_session_history
            for obj in self.m_driver_data
        )

    def updateCaptureSettings(self, settings: CaptureSettings) -> None:
        """Apply the capture settings owned by this layer.

        Fields are assigned one by one on purpose - only the ones listed here are hot swappable.
        Any capture field not assigned here still requires a backend restart to take effect.

        Args:
            settings (CaptureSettings): The new capture settings
        """
        self.m_save_race_ctrl_msgs = settings.save_race_ctrl_msg

    def updateLapAnalyzerSettings(self, settings: LapAnalyzerSettings) -> None:
        """Swap in the new lap analyzer settings.

        Args:
            settings (LapAnalyzerSettings): The new lap analyzer settings
        """
        if self.m_lap_analyzer_settings.enable and not settings.enable:
            # Re-enabling within the same lap would otherwise splice both periods into one lap
            for driver_obj in self.m_driver_data:
                if driver_obj is not None:
                    driver_obj.m_tel_rec.discard_in_progress_lap()
        self.m_lap_analyzer_settings = settings

    def setRaceOngoing(self) -> None:
        """
        Set the race as ongoing.
        """
        self.m_race_completed = False

    def setRaceCompleted(self) -> None:
        """
        Set the race as completed.
        """
        self.m_race_completed = True

    def setInMenu(self, in_menu: bool) -> None:
        """Set whether the player is currently in a menu (no periodic packets flowing).

        Args:
            in_menu (bool): True if in menu, False if in an active session
        """
        if in_menu != self.m_in_menu:
            self.m_logger.debug("In-menu status: [%s]->[%s]", self.m_in_menu, in_menu)
            self.m_in_menu = in_menu

    def setSessionTime(self, session_time: float) -> None:
        """Set the session time. Call for every packet, before it's processed.

        Args:
            session_time (float): The packet's session time (seconds)
        """
        self.m_race_ctrl.session_time = session_time

    def setFrame(self, frame: int, overall_frame: int) -> None:
        """Set the packet's frames. Call for every packet of a session, before it's processed.

        Args:
            frame (int): The packet's frame identifier, which goes back on a rewind
            overall_frame (int): The packet's overall frame identifier
        """
        self.m_env_tel_rec.on_frame(frame, overall_frame)

    def setConnectedToSim(self, connected: bool) -> None:
        """Set whether the client is connected to the simulator. Based on WDT

        Args:
            connected (bool): Whether the client is connected to the simulator
        """
        self.m_logger.debug("WDT: Connected to sim: [%s]->[%s]", self.m_connected_to_sim, connected)
        self.m_connected_to_sim = connected

    ##### Packet event entry points #####

    def processLapDataUpdate(self, packet: PacketLapData) -> None:
        """Process the lap data packet and update the necessary fields

        Args:
            packet (PacketLapData): Lap data object
        """

        num_active_cars = 0
        should_recompute_fastest_lap = False
        record_laps = self.m_lap_analyzer_settings.enable
        ref_index = self.ref_index
        for index, lap_data in enumerate(packet.m_lapData):

            driver_obj = self._getObjectByIndex(index, reason="Lap data update")
            # Before the inactive skip, so the filter still switches while the car's slot is empty
            driver_obj.updatePowerFilterState(ref_index)
            driver_obj.m_lap_info.m_result_status = lap_data.m_resultStatus
            if lap_data.m_resultStatus.isInactive():
                continue

            num_active_cars += 1
            # Update driver position and timing data
            self._updateDriverPositionData(driver_obj, lap_data)

            # Handle lap changes, flashbacks and snapshots
            rewound = False
            if driver_obj.m_lap_info.m_current_lap is not None:
                rewound = self._handleLapChangeLogic(driver_obj, lap_data)
            if not rewound:
                # A rewind can change the driver status too, which isn't a lap boundary
                self._handleLapBoundaries(driver_obj, lap_data)

            # Update current lap and process driver status
            self._updateDriverStatus(driver_obj, lap_data, index)

            if self.m_session_info.m_track:
                driver_obj.updateLastCornerStatsTracker(self.m_session_info.m_track, lap_data.m_lapDistance)

            if record_laps:
                driver_obj.addTelemetrySnapshot(packet.m_header.m_frameIdentifier)

            # Update packet copy and check for fastest lap recomputation
            driver_obj.updateLapDataPacketCopy(lap_data, self.m_session_info.m_track_len)
            # Only the PU overlay reads these, for its reference car.
            # A lap timer of 0 (stationary/garage/not started) would reset the filter's rolling window
            if driver_obj.m_power_filter_enabled and lap_data.m_currentLapTimeInMS > 0:
                driver_obj.m_car_info.updatePowerEstimators(lap_data.m_currentLapTimeInMS)

            if not should_recompute_fastest_lap:
                should_recompute_fastest_lap = self._shouldRecomputeFastestLap(driver_obj)

        self.m_num_active_cars = num_active_cars
        if self.m_flashback_occurred:
            # After the cars are processed: landing back in the pits reads as a pit entry, and that goes too
            self.m_race_ctrl.on_flashback(packet.m_header.m_sessionTime)
        self.m_flashback_occurred = False # Reset flashback flag since it must've been processed by now

        if should_recompute_fastest_lap:
            self._recomputeFastestLap()

    def _updateDriverPositionData(self, driver_obj: DataPerDriver, lap_data: LapData) -> None:
        """Update driver position and timing information

        Args:
            driver_obj: Driver object to update
            lap_data: Lap data containing position and timing information
        """
        driver_obj.m_driver_info.position = lap_data.m_carPosition
        driver_obj.m_driver_info.grid_position = lap_data.m_gridPosition
        driver_obj.m_lap_info.processLapDataUpdate(lap_data, self.m_session_info.m_track_len)

    def _handleLapChangeLogic(self, driver_obj: DataPerDriver, lap_data: LapData) -> bool:
        """Handle lap change detection and snapshot capture

        Args:
            driver_obj: Driver object to check for lap changes
            lap_data: Lap data containing current lap number

        Returns:
            bool: True if this packet rewound the car
        """
        # Capture zeroth lap snapshot if needed
        if self.m_session_info.curr_weather is not None and driver_obj.shouldCaptureZerothLapSnapshot(self.m_pkt_fmt):
            driver_obj.onLapChange(old_lap_number=0)

        current_lap = driver_obj.m_lap_info.m_current_lap
        new_lap = lap_data.m_currentLapNum

        rewound = False
        if self.m_flashback_occurred:
            # This packet is where the rewind landed, possibly back across the line
            driver_obj.onFlashback(new_lap, lap_data.m_lapDistance, lap_data.m_currentLapTimeInMS)
            rewound = True
        elif new_lap > current_lap:
            if self._isLapSkip(driver_obj, lap_data):
                self.m_logger.debug('Driver %s. Lap %d -> %d without crossing the line. Laps skipped',
                                    driver_obj, current_lap, new_lap)
                driver_obj.onLapSkip(new_lap)
            else:
                driver_obj.onLapChange(old_lap_number=current_lap)
        elif new_lap == current_lap - 1 and new_lap >= 1:
            # The sim can rewind the session without a FLBK (practice, f1_26_sp_career_fp_singapore)
            self.m_logger.debug('Driver %s. Lap count went back without a FLBK (lap %d -> %d). Handling as a flashback',
                                driver_obj, current_lap, new_lap)
            driver_obj.onFlashback(new_lap, lap_data.m_lapDistance, lap_data.m_currentLapTimeInMS)
            rewound = True
        elif new_lap < current_lap:
            # A flashback goes back one lap at most, so this isn't one. Its history is kept, except the unfinished lap
            driver_obj.dropUnfinishedLapSnapshot()
            self.m_logger.debug('Driver %s. Lap count went back without a FLBK (lap %d -> %d). Not a rewind, ignored',
                                driver_obj, current_lap, new_lap)

        if current_lap != new_lap:
            driver_obj.m_lap_info.m_current_lap = new_lap
            driver_obj.notifyLapChanged()
        return rewound

    def _isLapSkip(self, driver_obj: DataPerDriver, lap_data: LapData) -> bool:
        """Whether the sim moved the car to a later lap without it crossing the line, as it does when a session is
        simulated to its end. A crossing wraps the lap distance from about the track length to about 0. In a race, the
        car's result status is no longer ACTIVE either.

        Args:
            driver_obj: Driver object, with the previous LAP_DATA copy still in place
            lap_data: Lap data for this packet, whose lap number is higher than the previous one

        Returns:
            bool: True if the car was moved to the new lap, not driven to it
        """
        session_type = self.m_session_info.m_session_type
        track_len = self.m_session_info.m_track_len
        prev = driver_obj.m_packet_copies.m_packet_lap_data
        if not session_type or not track_len or prev is None:
            return False
        # Race only: in quali, some cars are still ACTIVE when they jump (f1_25_mp_coop_quali_australia)
        if session_type.isRaceTypeSession() and lap_data.m_resultStatus == ResultStatus.ACTIVE:
            return False
        # Crossing the line drops the distance by about a full lap, a skip barely moves it. Half a lap tells them apart,
        # with room for the car's movement between packets
        return (prev.m_lapDistance - lap_data.m_lapDistance) <= (track_len / 2)

    def _handleLapBoundaries(self, driver_obj: DataPerDriver, lap_data: LapData) -> None:
        """Report the lap boundaries the sim's lap number doesn't show: going into the garage, out lap -> flying lap,
        and the lap timer resetting just after the line. Races don't need them, so they're skipped.

        Args:
            driver_obj: Driver object to check
            lap_data: Lap data for this packet
        """
        session_type = self.m_session_info.m_session_type
        if self.m_flashback_occurred or (session_type and session_type.isRaceTypeSession()):
            return

        prev = driver_obj.m_packet_copies.m_packet_lap_data  # not replaced with this packet yet
        prev_status = prev.m_driverStatus if prev else None
        status = lap_data.m_driverStatus
        if status == LapData.DriverStatus.IN_GARAGE:
            if prev_status != LapData.DriverStatus.IN_GARAGE:
                driver_obj.onGarageEntry()
        elif prev_status == LapData.DriverStatus.OUT_LAP and status == LapData.DriverStatus.FLYING_LAP:
            # Flips on the packet that crosses the line
            driver_obj.onLapStart()
        elif prev and self._isLateTimerReset(prev, lap_data):
            # Online practice and quali: another car's out lap timer runs on for a few frames into its flying lap.
            # Without a new start here, the recorder drops the whole lap: its timer stays below the out lap's
            driver_obj.onLapStart()

    def _isLateTimerReset(self, prev: LapData, lap_data: LapData) -> bool:
        """Whether a car's lap timer reset between these two packets, with the car already just past the line.

        Args:
            prev: The car's previous lap data
            lap_data: Lap data for this packet

        Returns:
            bool: True if the lap starts at this packet
        """
        return (lap_data.m_currentLapNum == prev.m_currentLapNum
                and lap_data.m_currentLapTimeInMS <= _LATE_TIMER_RESET_MAX_LANDING_MS < prev.m_currentLapTimeInMS
                and 0 <= prev.m_lapDistance < _LATE_TIMER_RESET_MAX_DISTANCE_M
                and 0 <= lap_data.m_lapDistance < _LATE_TIMER_RESET_MAX_DISTANCE_M)

    def _updateDriverStatus(self,
                            driver_obj: DataPerDriver,
                            lap_data: LapData,
                            driver_index: int) -> None:
        """Update driver's current status including DNF status

        Args:
            driver_obj: Driver object to update
            lap_data: Lap data containing status information
            driver_index: Index of the driver in the race
        """
        # Update current lap number
        driver_obj.m_lap_info.m_current_lap = lap_data.m_currentLapNum

        # Process pitting status
        driver_obj.processPittingStatus(lap_data)

        # Update DNF status
        driver_obj.m_driver_info.m_dnf_status_code = lap_data.m_resultStatus.dnfStatusCode()

        # Check if player is DNF
        if (driver_index == self.m_player_index and
            driver_obj.m_driver_info.m_dnf_status_code):
            self.m_is_player_dnf = True

        # Speed trap
        driver_obj.m_lap_info.m_speed_trap_record = lap_data.m_speedTrapFastestSpeed

        # Delta. DO NOT check for driver status. let the UI component handle that
        driver_obj.m_delta_mgr.record_data_point(
            lap_num=lap_data.m_currentLapNum,
            curr_distance=lap_data.m_lapDistance,
            curr_time_ms=lap_data.m_currentLapTimeInMS
        )

    def processFastestLapUpdate(self, packet: PacketEventData.FastestLap) -> None:
        """Process the fastest lap update event notification

        Args:
            packet (PacketEventData.FastestLap): The fastest lap update object
        """

        if not (obj_to_be_updated := self._getObjectByIndex(packet.vehicleIdx, create=False)):
            self.m_logger.debug("Fastest lap update event. Driver object not found for index %s"
                                ". Skipping", packet.vehicleIdx)
            return
        obj_to_be_updated.m_lap_info.m_best_lap_ms = int(packet.lapTime * 1000) # Convert to int ms, since everything is in int ms
        obj_to_be_updated.m_lap_info.m_best_lap_tyre = obj_to_be_updated.m_tyre_info.tyre_vis_compound
        self.m_fastest_index = packet.vehicleIdx

    def processRetirement(self, packet: PacketEventData.Retirement) -> None:
        """Process the retirement update event notification

        Args:
            packet (PacketEventData.Retirement): The retirement update object
        """

        if not (obj_to_be_updated := self._getObjectByIndex(packet.vehicleIdx, create=False)):
            self.m_logger.debug("Retirement update event. Driver object not found for index %s"
                                ". Skipping", packet.vehicleIdx)
            return

        obj_to_be_updated.m_driver_info.m_dnf_status_code = 'DNF'
        if packet.vehicleIdx == self.m_player_index:
            self.m_is_player_dnf = True

    def processParticipantsUpdate(self, packet: PacketParticipantsData) -> None:
        """Process the participants update packet and update the necessary fields

        Args:
            packet (PacketParticipantsData): Participants update packet
        """

        self.m_player_index = packet.m_header.m_playerCarIndex if packet.m_header.m_playerCarIndex != 255 else None
        for index, participant in enumerate(packet.m_participants):
            obj_to_be_updated = self._getObjectByIndex(index, reason='Participants update')
            obj_to_be_updated.m_driver_info.name = participant.name
            obj_to_be_updated.m_driver_info.team = str(participant.m_teamId)
            obj_to_be_updated.m_driver_info.driver_number = participant.m_raceNumber
            obj_to_be_updated.m_driver_info.is_player = (index == packet.m_header.m_playerCarIndex)
            obj_to_be_updated.m_driver_info.telemetry_setting = participant.m_yourTelemetry
            obj_to_be_updated.m_driver_info.nationality = participant.m_nationality
            obj_to_be_updated.m_driver_info.platform = participant.m_platform
            obj_to_be_updated.m_tyre_info.m_tyre_wear_extrapolator.name = participant.name

            if obj_to_be_updated.m_packet_copies.m_packet_particpant_data:
                # Capture all AI state transitions
                old_ai = obj_to_be_updated.m_packet_copies.m_packet_particpant_data.m_aiControlled
                new_ai = participant.m_aiControlled
                if old_ai != new_ai:
                    self.m_logger.debug("%s AI state changed from %s to %s", obj_to_be_updated, old_ai, new_ai)
                    msg = DriverAiStatusChange(
                        timestamp=time.time(),
                        driver_index=index,
                        lap_number=obj_to_be_updated.m_lap_info.m_current_lap,
                        old_state=old_ai,
                        new_state=new_ai,
                        frame_id=self.m_overall_frame,
                        car_laps=[obj_to_be_updated.m_lap_info.m_current_lap],
                    )
                    if obj_to_be_updated.m_packet_copies.m_packet_lap_data:
                        _lap_data = obj_to_be_updated.m_packet_copies.m_packet_lap_data
                        msg.lap_distance = _lap_data.m_lapDistance
                        msg.segment_info = self._lookup_segment_info(msg.lap_distance)
                        msg.sector = str(_lap_data.m_sector)
                    obj_to_be_updated.m_race_ctrl.add_message(msg)

            # Update pkt copy
            obj_to_be_updated.m_packet_copies.m_packet_particpant_data = participant

    def processCarTelemetryUpdate(self, packet: PacketCarTelemetryData) -> None:
        """Process the car telemetry update packet and update the necessary fields

        Args:
            packet (PacketCarTelemetryData): Car telemetry update packet
        """

        for index, car_telemetry_data in enumerate(packet.m_carTelemetryData):
            obj_to_be_updated = self._getObjectByIndex(index, reason='Car Telemetry update')
            obj_to_be_updated.m_car_info.m_drs_activated = bool(car_telemetry_data.m_drs)
            obj_to_be_updated.m_tyre_info.tyre_surface_temp_arr = car_telemetry_data.m_tyresSurfaceTemperature
            obj_to_be_updated.m_tyre_info.tyre_inner_temp_arr = car_telemetry_data.m_tyresInnerTemperature
            obj_to_be_updated.m_tyre_info.brake_temp_arr = car_telemetry_data.m_brakesTemperature
            obj_to_be_updated.m_lap_info.m_top_speed_kmph_this_lap = (
                car_telemetry_data.m_speed
                if obj_to_be_updated.m_lap_info.m_top_speed_kmph_this_lap is None
                else max(car_telemetry_data.m_speed, obj_to_be_updated.m_lap_info.m_top_speed_kmph_this_lap)
            )
            obj_to_be_updated.m_lap_info.m_top_speed_kmph_overall = (
                obj_to_be_updated.m_lap_info.m_top_speed_kmph_this_lap
                if obj_to_be_updated.m_lap_info.m_top_speed_kmph_overall is None
                else max(obj_to_be_updated.m_lap_info.m_top_speed_kmph_overall,
                         obj_to_be_updated.m_lap_info.m_top_speed_kmph_this_lap)
            )
            obj_to_be_updated.m_packet_copies.m_packet_car_telemetry = car_telemetry_data
            obj_to_be_updated.m_packet_copies.m_car_telemetry_frame = packet.m_header.m_frameIdentifier

    def processCarStatusUpdate(self, packet: PacketCarStatusData) -> None:
        """Process the car status update packet and update the necessary fields

        Args:
            packet (PacketCarStatusData): Car status update packet
        """

        for index, car_status_data in enumerate(packet.m_carStatusData):
            obj_to_be_updated = self._getObjectByIndex(index, reason='Car Status update')
            obj_to_be_updated.m_car_info.m_ers_perc = (car_status_data.m_ersStoreEnergy/CarStatusData.MAX_ERS_STORE_ENERGY) * 100.0
            obj_to_be_updated.m_tyre_info.tyre_age = car_status_data.m_tyresAgeLaps
            obj_to_be_updated.m_tyre_info.tyre_vis_compound = car_status_data.m_visualTyreCompound
            obj_to_be_updated.m_tyre_info.tyre_act_compound = car_status_data.m_actualTyreCompound
            obj_to_be_updated.m_car_info.m_drs_allowed = bool(car_status_data.m_drsAllowed)
            obj_to_be_updated.m_car_info.m_drs_distance = car_status_data.m_drsActivationDistance
            obj_to_be_updated.m_packet_copies.m_packet_car_status = car_status_data
            obj_to_be_updated.m_packet_copies.m_car_status_frame = packet.m_header.m_frameIdentifier

            obj_to_be_updated.m_car_info.m_curr_lap_ers_deployed_j = self._safeMax(
                obj_to_be_updated.m_car_info.m_curr_lap_ers_deployed_j,
                car_status_data.m_ersDeployedThisLap
            )

            obj_to_be_updated.m_car_info.m_curr_lap_ers_harv_mguk_j = self._safeMax(
                obj_to_be_updated.m_car_info.m_curr_lap_ers_harv_mguk_j,
                car_status_data.m_ersHarvestedThisLapMGUK
            )

            obj_to_be_updated.m_car_info.m_curr_lap_ers_harv_mguh_j = self._safeMax(
                obj_to_be_updated.m_car_info.m_curr_lap_ers_harv_mguh_j,
                car_status_data.m_ersHarvestedThisLapMGUH
            )

            # F1 2026 onwards
            obj_to_be_updated.m_car_info.m_ers_harv_limit_per_lap_j = car_status_data.m_ersHarvestedLimitPerLap
            obj_to_be_updated.updateLapMetadata()

    def processFinalClassificationUpdate(self, packet: PacketFinalClassificationData) -> Optional[Dict[str, Any]]:
        """
        Updates internal state with data from final classification packet.

        Args:
            packet (PacketFinalClassificationData): The incoming final classification packet.
        """

        self.finalClassificationEventUpdater(packet)
        return self.buildFinalClassificationJSON()

    def finalClassificationEventUpdater(self, packet: PacketFinalClassificationData) -> None:
        """Updates internal state with data from final classification packet.

        Args:
            packet (PacketFinalClassificationData): The incoming final classification packet.
        """
        self.m_session_info.m_packet_final_classification = packet

        for index, data in enumerate(packet.m_classificationData):
            driver = self._getObjectByIndex(index, create=False)
            if driver is None:
                # The app started so late in the session that no packet has named this car
                self.m_logger.silent("No driver at index %d for the final classification", index)
                continue

            # Only the lap in progress at the flag. An earlier one was finalised at its lap change or never driven, and
            # a later one was only simulated (the player retired): the lap in progress stays unfinished
            current_lap = driver.m_lap_info.m_current_lap
            if current_lap is not None and current_lap == driver.m_lap_info.m_skipped_to_lap:
                # A race simulated to its end leaves lead-lap cars on their classified lap, which they never drove
                self.m_logger.debug("Driver %s - lap %d was skipped to, not driven. Classified lap %d not finalised",
                                    driver, current_lap, data.m_numLaps)
            elif data.m_numLaps == current_lap:
                # The session ended with the car on its last lap, at the line or still short of it. Its lap number stays
                # there, so no lap change has finalised that lap
                driver.onLapChange(old_lap_number=data.m_numLaps)
            else:
                self.m_logger.silent("Driver %s - final classification lap %d is not the current lap %s, not finalised",
                                    driver, data.m_numLaps, current_lap)

            if data.m_position and data.m_position != 255:
                driver.m_driver_info.position = data.m_position
                if snapshot := driver.getLapSnapshot(data.m_numLaps):
                    snapshot.m_track_position = data.m_position
                else:
                    self.m_logger.debug("Driver %s - no lap %d snapshot for final classification position %d",
                                        driver, data.m_numLaps, data.m_position)

            driver.m_packet_copies.m_packet_final_classification = data
            driver.m_lap_info.m_total_race_time = data.m_totalRaceTime

            if data.m_position and data.m_position != 255:
                driver.m_driver_info.position = data.m_position

        self.setRaceCompleted()

    def _computePenaltyAdjustedPositions(self) -> Dict[int, int]:
        """Compute penalty-adjusted positions using total distance and accumulated time penalties.

        Returns:
            Dict[int, int]: Mapping of car index to penalty-adjusted position (1-based).
                            Cars with no lap data are excluded.
        """
        entries = []
        for index, driver in enumerate(self.m_driver_data):
            if driver and driver.is_valid and driver.m_packet_copies.m_packet_lap_data:
                lap_data = driver.m_packet_copies.m_packet_lap_data
                entries.append((index, lap_data.m_totalDistance, lap_data.m_penalties))
        entries.sort(key=lambda x: (-x[1], x[2]))
        return {car_index: pos + 1 for pos, (car_index, _, _) in enumerate(entries)}

    def _getDummyFinalClassificationPacket(self) -> PacketFinalClassificationData:
        """Build a placeholder final classification packet for a session that never received a real
        FINAL_CLASSIFICATION packet (e.g. a just-in-case save).

        Returns:
            PacketFinalClassificationData: A dummy final classification packet
        """
        packet = PacketFinalClassificationData.from_values(None, 0, [])
        packet.m_numCars = self.m_num_active_cars
        # Field values don't matter - buildFinalClassificationJSON only iterates over
        # m_classificationData for its length; all real data comes from DataPerDriver. Hence the
        # bare from_values call: every field but the packet format defaults to empty/unknown.
        packet.m_classificationData = [
            FinalClassificationData.from_values(packet_format=self.m_session_info.m_packet_format)
            for _ in range(self.m_num_active_cars)
        ]
        return packet

    def buildFinalClassificationJSON(self) -> Optional[Dict[str, Any]]:
        """
        Constructs the final classification JSON from internal state.
        If no final classification packet is available, uses an empty skeleton object and fills it.

        Returns:
            Optional[Dict[str, Any]]: JSON-compatible dict with full final classification info. None if no
                driver has data to put in it.
        """
        # --- Determine session info and packet format
        session_info = self.m_session_info
        # Use dummy packet if final classification has not been received yet
        packet = session_info.m_packet_final_classification or self._getDummyFinalClassificationPacket()

        packet_format = session_info.m_packet_format
        is_old_format = packet_format == 2023
        is_new_format = packet_format > 2023
        is_position_history_supported = self.isPositionHistorySupported()
        is_speed_trap_supported = is_new_format  # Only supported in F1 2024+

        # --- Start constructing base JSON from packet
        final_json = {
            "classification-data" : []
        }

        speed_trap_records = []
        driver_info_dict = self._getRaceCtrlHelperDict() if self.m_save_race_ctrl_msgs else None
        is_dummy = session_info.m_packet_final_classification is None
        adjusted_positions = self._computePenaltyAdjustedPositions() if is_dummy else {}

        # --- Initialize optional structures
        if is_position_history_supported:
            final_json["position-history"] = []
            if is_old_format:
                final_json["tyre-stint-history"] = []

        # --- Loop through all drivers in the final classification
        for index, _ in enumerate(packet.m_classificationData):
            driver = self._getObjectByIndex(index, create=False)
            if driver and driver.is_valid:
                # Add driver's classification info
                final_json["classification-data"].append(driver.toJSON(index=index,
                                                                       include_race_ctrl_msgs=self.m_save_race_ctrl_msgs,
                                                                       driver_info_dict=driver_info_dict,
                                                                       position_override=adjusted_positions.get(index)))
                # Collect speed trap info
                speed_trap_records.append(driver.getSpeedTrapRecordJSON())

                # Add position history if supported
                if is_position_history_supported:
                    final_json["position-history"].append(driver.getPositionHistoryJSON())
                    if is_old_format:
                        final_json["tyre-stint-history"].append(driver.getTyreStintHistoryJSON())

        # --- Handle speed trap records
        if is_speed_trap_supported:
            # A driver with no LAP_DATA yet has no speed trap reading (None) - those sort last
            final_json["speed-trap-records"] = sorted(
                speed_trap_records,
                key=lambda x: (x["speed-trap-record-kmph"] is not None, x["speed-trap-record-kmph"] or 0.0),
                reverse=True
            )
        else:
            final_json["speed-trap-records"] = []

        # --- Add core metadata (game year, format, session info)
        final_json["game-year"] = session_info.m_game_year
        final_json["packet-format"] = session_info.m_packet_format
        final_json["session-info"] = (
            session_info.m_packet_session.toJSON() if session_info.m_packet_session else None
        )

        # --- Add tyre stint history (v2) if supported
        if is_position_history_supported:
            if is_new_format:
                final_json["tyre-stint-history-v2"] = self.getTyreStintHistoryJSONv2()
            else:
                final_json["tyre-stint-history"].sort(key=lambda x: x["position"])

        # --- Mark race as completed and add any final annotations
        self.setRaceCompleted()
        final_json["custom-markers"] = self.m_custom_markers_history.getJSONList()

        # Add the overtakes as well
        final_json['overtakes'] = {
            'records': [record.toJSON() for record in self.m_overtakes_history.getRecords()]
        }

        # Next, fastest lap and sector records
        final_json['records'] = {
            'fastest' : getFastestTimesJson(final_json),
            'tyre-stats' : getTyreStintRecordsDict(final_json)
        }

        # Finally, race control messages and app version
        if self.m_save_race_ctrl_msgs:
            final_json['race-control'] = self.getRaceControlMessagesJSON(driver_info_dict)
        final_json['version'] = self.m_png_version
        final_json['game-version'] = self.m_game_version
        return final_json if final_json["classification-data"] else None

    def processCarDamageUpdate(self, packet: PacketCarDamageData) -> None:
        """Process the car damage update packet and update the necessary fields

        Args:
            packet (PacketCarDamageData): The car damage update packet
        """
        for index, car_damage in enumerate(packet.m_carDamageData):
            obj_to_be_updated = self._getObjectByIndex(index, reason='Car damage update')
            obj_to_be_updated.addCarDamageRaceCtrlMsg(car_damage)
            tyre_set_key = obj_to_be_updated._getCurrentTyreSetKey()
            obj_to_be_updated.m_packet_copies.m_packet_car_damage = car_damage
            obj_to_be_updated.m_tyre_info.tyre_wear.push(TyreWearPerLap.from_car_damage(
                car_damage,
                desc=f"curr tyre wear {tyre_set_key}",
                weather_id=self.m_session_info.curr_weather,
            ))
            obj_to_be_updated.m_car_info.updateDamage(car_damage)

            # Update delayed tyre change data if a change is pending
            obj_to_be_updated.notifyCarDamageUpdated()

    def processSessionHistoryUpdate(self, packet: PacketSessionHistoryData) -> None:
        """Process the session history update packet and update the necessary fields

        Args:
            packet (PacketSessionHistoryData): The session history update packet
        """

        # Update the fastest lap variable
        obj_to_be_updated = self._getObjectByIndex(packet.m_carIdx, reason='Session history update')
        obj_to_be_updated.m_packet_copies.m_packet_session_history = packet
        if (packet.m_bestLapTimeLapNum > 0) and (packet.m_bestLapTimeLapNum <= packet.m_numLaps):
            obj_to_be_updated.m_lap_info.m_best_lap_ms = packet.m_lapHistoryData[packet.m_bestLapTimeLapNum-1].m_lapTimeInMS
            tyre_set_info_at_best_lap = obj_to_be_updated.getTyreSetInfoAtLap(packet.m_bestLapTimeLapNum-1)
            obj_to_be_updated.m_lap_info.m_best_lap_tyre = tyre_set_info_at_best_lap.m_visual_tyre_compound \
                if tyre_set_info_at_best_lap else None

        # Recompute fastest lap if required
        if self._shouldRecomputeFastestLap(obj_to_be_updated):
            self._recomputeFastestLap()

        # Update fastest sector times and personal best sector times
        if (packet.m_bestSector1LapNum > 0) and (packet.m_bestSector1LapNum <= packet.m_numLaps):
            obj_to_be_updated.m_lap_info.m_pb_s1_ms = packet.m_lapHistoryData[packet.m_bestSector1LapNum-1].s1TimeMS
            self.m_fastest_s1_ms = self._safeMin(obj_to_be_updated.m_lap_info.m_pb_s1_ms, self.m_fastest_s1_ms)
        if (packet.m_bestSector2LapNum > 0) and (packet.m_bestSector2LapNum <= packet.m_numLaps):
            obj_to_be_updated.m_lap_info.m_pb_s2_ms = packet.m_lapHistoryData[packet.m_bestSector2LapNum-1].s2TimeMS
            self.m_fastest_s2_ms = self._safeMin(obj_to_be_updated.m_lap_info.m_pb_s2_ms, self.m_fastest_s2_ms)
        if (packet.m_bestSector3LapNum > 0) and (packet.m_bestSector3LapNum <= packet.m_numLaps):
            obj_to_be_updated.m_lap_info.m_pb_s3_ms = packet.m_lapHistoryData[packet.m_bestSector3LapNum-1].s3TimeMS
            self.m_fastest_s3_ms = self._safeMin(obj_to_be_updated.m_lap_info.m_pb_s3_ms, self.m_fastest_s3_ms)

        # Update last lap sector time
        last_lap_obj = packet.getLastLapData()
        if last_lap_obj:
            obj_to_be_updated.m_lap_info.m_last_lap_ms = last_lap_obj.m_lapTimeInMS
            obj_to_be_updated.m_lap_info.m_last_lap_obj = last_lap_obj
        else:
            # Clear the best lap obj (can linger if flashback is used or practice programme is restarted)
            if obj_to_be_updated.m_lap_info.m_last_lap_obj:
                self.m_logger.debug("Clearing lingering last lap obj for car "
                                 "%s - %s", packet.m_carIdx, obj_to_be_updated.m_driver_info.name)
                obj_to_be_updated.m_lap_info.m_last_lap_obj = None
            obj_to_be_updated.m_lap_info.m_last_lap_ms = None

        # Update best lap sector time
        best_lap_obj = packet.getBestLapData()
        if best_lap_obj:
            obj_to_be_updated.m_lap_info.m_best_lap_ms = best_lap_obj.m_lapTimeInMS
            obj_to_be_updated.m_lap_info.m_best_lap_obj = best_lap_obj
            obj_to_be_updated.m_lap_info.m_best_lap_tyre = obj_to_be_updated.m_tyre_info.tyre_vis_compound
        else:
            # Clear the last lap obj (can linger if flashback is used or practice programme is restarted)
            if obj_to_be_updated.m_lap_info.m_best_lap_obj:
                self.m_logger.debug("Clearing lingering best lap obj for car %s - "
                                 "%s", packet.m_carIdx, obj_to_be_updated.m_driver_info.name)
                obj_to_be_updated.m_lap_info.m_best_lap_obj = None
            obj_to_be_updated.m_lap_info.m_best_lap_ms = None
            obj_to_be_updated.m_lap_info.m_best_lap_tyre = None
            if packet.m_carIdx == self.m_fastest_index:
                self.m_fastest_index = None
                self.m_logger.debug("Cleared fastest_index f%s", packet.m_carIdx)

        delta_ref_lap_num = packet.m_bestLapTimeLapNum
        session_type = self.m_session_info.m_session_type
        if not best_lap_obj and session_type and session_type.isTimeTrialTypeSession():
            # Time trial can send 199 as the best lap number all session, despite valid laps
            valid_laps = [(lap.m_lapTimeInMS, lap_num) for lap_num, lap in enumerate(packet.m_lapHistoryData, start=1)
                          if lap.m_lapTimeInMS and lap.isLapValid()]
            delta_ref_lap_num = min(valid_laps)[1] if valid_laps else None
        if delta_ref_lap_num:
            obj_to_be_updated.m_delta_mgr.set_best_lap(delta_ref_lap_num)

    def processTyreSetsUpdate(self, packet: PacketTyreSetsData) -> None:
        """Process the tyre sets update packet and update the necessary fields

        Args:
            packet (PacketTyreSetsData): The tyre sets update packet
        """

        obj_to_be_updated = self._getObjectByIndex(packet.m_carIdx, reason='Tyre sets update')
        obj_to_be_updated.m_packet_copies.m_packet_tyre_sets = packet
        obj_to_be_updated.m_tyre_info.tyre_life_remaining_laps = packet.m_tyreSetData[packet.m_fittedIdx].m_lifeSpan

        # Update the tyre set history
        obj_to_be_updated.updateTyreSetData(fitted_index=packet.m_fittedIdx, track=self.m_session_info.m_track)

    def processMotionUpdate(self, packet: PacketMotionData) -> None:
        """Process the motion update packet and update the necessary fields

        Args:
            packet (PacketMotionData): The motion update packet
        """

        for index, motion_data in enumerate(packet.m_carMotionData):
            obj_to_be_updated = self._getObjectByIndex(index, reason='Motion update')
            obj_to_be_updated.m_packet_copies.m_packet_motion = motion_data
            obj_to_be_updated.m_packet_copies.m_motion_frame = packet.m_header.m_frameIdentifier

    def processCarSetupsUpdate(self, packet: PacketCarSetupData) -> None:
        """Process the car setup update packet and update the necessary fields

        Args:
            packet (PacketCarSetupData): The car setup update packet
        """

        for index, car_setup in enumerate(packet.m_carSetups):
            obj_to_be_updated = self._getObjectByIndex(index, reason='Car setup update')
            obj_to_be_updated.m_packet_copies.m_packet_car_setup = car_setup

    def processTimeTrialUpdate(self, packet: PacketTimeTrialData) -> None:
        """Process the time trial update packet and update the necessary fields

        Args:
            packet (PacketTimeTrialData): The time trial update packet
        """

        self.m_time_trial_packet = packet

    def processLapPositionsUpdate(self, packet: PacketLapPositionsData) -> None:
        """Process the lap positions update packet and update the necessary fields

        Args:
            packet (PacketLapPositionsData): The lap positions update packet
        """

        if not self.isPositionHistorySupported():
            return

        position_hist_by_index = F1Utils.transposeLapPositions(packet.m_lapPositions)
        for index, position_hist in enumerate(position_hist_by_index):
            if obj_to_be_updated := self._getObjectByIndex(index, create=False):
                obj_to_be_updated.processPositionsHistoryUpdate(packet, position_hist)

    def processCarTelemetry2Update(self, packet: PacketCarTelemetry2Data) -> None:
        """Process the car telemetry v2 update packet and update the necessary fields

        Args:
            packet (PacketCarTelemetry2Data): The car telemetry v2 update packet
        """

        for index, car_telemetry_data in enumerate(packet.m_carTelemetry2Data):
            obj_to_be_updated = self._getObjectByIndex(index, reason='Car Telemetry v2 update')
            obj_to_be_updated.m_packet_copies.m_packet_car_telemetry_2 = car_telemetry_data

            obj_to_be_updated.m_car_info.m_active_aero_mode = car_telemetry_data.m_activeAeroMode
            obj_to_be_updated.m_car_info.m_active_aero_avlb = car_telemetry_data.m_activeAeroAvailable
            obj_to_be_updated.m_car_info.m_active_aero_dist = car_telemetry_data.m_activeAeroActivationDistance
            obj_to_be_updated.m_car_info.m_overtake_avlb = car_telemetry_data.m_overtakeAvailable
            obj_to_be_updated.m_car_info.m_overtake_active = car_telemetry_data.m_overtakeActive
            obj_to_be_updated.m_car_info.m_overtake_dist = car_telemetry_data.m_overtakeActivationDistance
            obj_to_be_updated.m_car_info.m_2026_regs = car_telemetry_data.m_2026Regulations
            obj_to_be_updated.updateLapMetadata()

    async def processSessionUpdate(self, packet: PacketSessionData) -> None:
        """Update the data strctures with session data.

        A session UID change is detected and cleared centrally, ahead of this call - see
        F1TelemetryHandler's on_any_packet-registered UID gate. This method only populates
        fields from the packet; it must not clear anything itself, or it wipes the very
        fields m_session_info.processSessionUpdate() just populated from this packet.

        Args:
            packet (PacketSessionData): Session data packet
        """

        session_changed = self._processSessionUpdateHelper(packet)
        self.m_session_info.processSessionUpdate(packet)
        if self.m_lap_analyzer_settings.enable:
            self.m_env_tel_rec.update(EnvironmentSnapshot.from_packet(packet))
        if session_changed:
            self._notifyExternalApiTask()

    def processCollisionEvent(self, packet: PacketEventData.Collision) -> None:
        """Process the collision event update packet and update the necessary fields

        Args:
            packet (PacketEventData.Collision): The collision event update packet
        """

        collision_obj = self._getCollisionObj(packet.m_vehicle_1_index, packet.m_vehicle_2_index)
        if collision_obj:
            self.m_driver_data[packet.m_vehicle_1_index].m_collision_records.append(collision_obj)
            self.m_driver_data[packet.m_vehicle_2_index].m_collision_records.append(collision_obj)
            self.m_collision_records.append(collision_obj)

    def processOvertakeEvent(self, record: PacketEventData.Overtake) -> None:
        """Processes an overtake event and adds it to the overtake history

        Args:
            record (PacketEventData.Overtake): The overtake event packet
        """

        if (overtake_obj := self._getOvertakeObj(record.overtakingVehicleIdx,
                                                 record.beingOvertakenVehicleIdx)):
            self.m_overtakes_history.insert(overtake_obj)

    def processFlashbackEvent(self) -> None:
        """Record that a flashback has happened"""

        self.m_flashback_occurred = True
        for driver_obj in self.m_driver_data:
            if driver_obj:
                driver_obj.m_car_info.resetPowerEstimators()

    def processStartLightsEvent(self) -> None:
        """Start lights or lights out: every car's current lap starts from the grid"""

        for driver_obj in self.m_driver_data:
            if driver_obj:
                driver_obj.m_tel_rec.on_start_lights()

    def handleEvent(self, packet: PacketEventData):
        """Handle an event packet."""

        leader = self.getDriverInfoByPosition(1)
        lap_num = leader.m_lap_info.m_current_lap if leader else None

        msg = race_ctrl_event_msg_factory(packet, lap_number=lap_num)
        if not msg:
            return

        if msg.message_type == MessageType.OVERTAKE:
            otk_msg: OvertakeRaceCtrlMsg = msg
            overtaker = self._getObjectByIndex(msg.involved_drivers[0], create=False)
            overtaken = self._getObjectByIndex(msg.involved_drivers[1], create=False)

            otk_msg.overtaker_pitting = overtaker.m_lap_info.m_is_pitting if overtaker else None
            otk_msg.overtaken_pitting = overtaken.m_lap_info.m_is_pitting if overtaken else None

            self.m_logger.debug(
                "Overtake event: %s overtakes %s. Pit status: %s, %s",
                overtaker.m_driver_info.name if overtaker else "Unknown",
                overtaken.m_driver_info.name if overtaken else "Unknown",
                otk_msg.overtaker_pitting,
                otk_msg.overtaken_pitting,
            )

        msg.frame_id = self.m_overall_frame
        involved_cars = [self._getObjectByIndex(index, create=False) for index in msg.involved_drivers]
        msg.car_laps = [car.m_lap_info.m_current_lap if car else None for car in involved_cars]

        if msg.involved_drivers:
            driver = self._getObjectByIndex(msg.involved_drivers[0], create=False)
            lap_data = driver.m_packet_copies.m_packet_lap_data if driver else None
            if lap_data:
                msg.lap_distance = lap_data.m_lapDistance
                msg.segment_info = self._lookup_segment_info(msg.lap_distance)
                msg.sector = str(lap_data.m_sector)

        self.m_race_ctrl.add_message(msg)

    def setChequeredFlagState(self, flag_val: bool) -> None:
        """Set the chequered flag status

        Args:
            flag_val (bool): The value to set for the chequered flag status
        """
        self.m_session_info.m_chequered_flag = flag_val

    ##### Public Getters #####

    def getDriverInfoJsonByIndex(self, index: int) -> Optional[Dict[str, Any]]:
        """Get the driver info JSON for the specified index.

        Args:
            index (int): Index of the driver

        Returns:
            Optional[Dict[str, Any]]: Driver info JSON. None if invalid index or data not yet available
        """

        driver_info_obj = self._getObjectByIndex(index, create=False)
        if not driver_info_obj:
            return None
        if self.m_race_completed:
            include_wear_prediction = False
            selected_pit_stop_lap = None
        else:
            include_wear_prediction = True
            # Update the pit window for the player if valid
            if driver_info_obj.m_driver_info.is_player and self.m_ideal_pit_stop_window >= driver_info_obj.m_lap_info.m_current_lap:
                selected_pit_stop_lap = self.m_ideal_pit_stop_window
            else:
                selected_pit_stop_lap = None
        driver_info_dict = self._getRaceCtrlHelperDict()
        final_json = driver_info_obj.toJSON(index, include_wear_prediction, selected_pit_stop_lap,
                                            include_race_ctrl_msgs=True, driver_info_dict=driver_info_dict)
        final_json["circuit"] = str(self.m_session_info.m_track)
        final_json["session-type"] = str(self.m_session_info.m_session_type)
        final_json["is-finish-line-after-pit-garage"] = F1Utils.isFinishLineAfterPitGarage(self.m_session_info.m_track) \
            if self.m_session_info.m_track is not None else None

        return final_json

    def getRaceInfoJSON(self) -> Dict[str, Any]:
        """Get the race info JSON.

        Returns:
            Dict[str, Any]: Race info JSON
        """

        return {
            "classification-data" : self._getClassificationDataListJSON(),
            "collisions" : self.getCollisionStatsJSON(),
            "session-info" : self.m_session_info.m_packet_session.toJSON() \
                if self.m_session_info.m_packet_session else None,
            "race-control" : self.getRaceControlMessagesJSON()
            # "race-control" : self.getRaceControlMessagesJSON() if self.m_save_race_ctrl_msg else None
        }

    def getCollisionStatsJSON(self) -> Dict[str, Any]:
        """Get the collision stats JSON.

        Returns:
            Dict[str, Any]: Collision stats JSON
        """

        collision_analyzer = CollisionAnalyzer(
            input_mode=CollisionAnalyzerMode.INPUT_MODE_LIST_COLLISION_RECORDS,
            input_data=self.m_collision_records)
        return collision_analyzer.toJSON()

    def getOvertakeJSON(self, driver_name: str=None) -> Tuple[GetOvertakesStatus, Dict[str, Any]]:
        """Get the JSON value containing key overtake information

        Arguments:
            driver_name (str) - Name of the driver if specific overtake info is required

        Returns:
            Tuple[GetOvertakesStatus, Dict]: Status, JSON value (may be empty)
        """
        final_classification_received = bool(self.m_session_info.m_packet_final_classification)
        if not final_classification_received:
            if len(self.m_overtakes_history.m_overtakes_history) == 0:
                return GetOvertakesStatus.NO_DATA, {}
            return GetOvertakesStatus.RACE_ONGOING, OvertakeAnalyzer(
                input_mode=OvertakeAnalyzerMode.INPUT_MODE_LIST_OVERTAKE_RECORDS,
                input_data=self.m_overtakes_history.m_overtakes_history).toJSON(
                    driver_name=driver_name,
                    is_case_sensitive=True)
        return GetOvertakesStatus.RACE_COMPLETED, OvertakeAnalyzer(
            input_mode=OvertakeAnalyzerMode.INPUT_MODE_LIST_OVERTAKE_RECORDS,
            input_data=self.m_overtakes_history.m_overtakes_history).toJSON(
                driver_name=driver_name,
                is_case_sensitive=True)

    def getTyreDeltaNotificationMessages(self) -> List[TyreDeltaMessage]:
        """Returns a list of tyre delta notification messages

        Returns:
            List[TyreDeltaMessage]: A list of tyre delta notification messages
        """

        # sourcery skip: assign-if-exp, extract-method
        # N/A for spectating or after race - maybe support this later
        if (self.m_session_info.m_is_spectating or
            self.m_session_info.m_packet_final_classification or
            str(self.m_session_info.m_session_type) == "Time Trial"):
            return []

        # If player ded, not applicable
        if (self.m_player_index is None) or (self.m_is_player_dnf):
            return []
        # Need tyre set packet info
        tyre_sets = self.m_driver_data[self.m_player_index].m_packet_copies.m_packet_tyre_sets
        if not tyre_sets :
            return []

        fitted_tyre = tyre_sets.m_fitted_tyre_set
        if not fitted_tyre:
            self.m_logger.error("Invalid fitted tyre index: %s", json.dumps(tyre_sets.toJSON()))

        # First find the fitted tyre
        if fitted_tyre.m_visualTyreCompound.isWets():
            curr_tyre_type = TyreDeltaMessage.TyreType.WET
        elif fitted_tyre.m_visualTyreCompound.isInters():
            curr_tyre_type = TyreDeltaMessage.TyreType.INTER
        else:
            curr_tyre_type = TyreDeltaMessage.TyreType.SLICK

        if TyreDeltaMessage.TyreType.SLICK == curr_tyre_type:
            # Search for the first wet tyre
            other_tyre_1 = next((tyre_set for tyre_set in reversed(tyre_sets.m_tyreSetData) \
                                if tyre_set.m_visualTyreCompound.isWets()), None)
            other_tyre_1_type = TyreDeltaMessage.TyreType.WET

            # Search for the first inter tyre
            other_tyre_2 = next((tyre_set for tyre_set in reversed(tyre_sets.m_tyreSetData) \
                                if tyre_set.m_visualTyreCompound.isInters()), None)
            other_tyre_2_type = TyreDeltaMessage.TyreType.INTER

        elif TyreDeltaMessage.TyreType.INTER == curr_tyre_type:
            # Search for the first wet tyre
            other_tyre_1 = next((tyre_set for tyre_set in reversed(tyre_sets.m_tyreSetData) \
                                if tyre_set.m_visualTyreCompound.isWets()), None)
            other_tyre_1_type = TyreDeltaMessage.TyreType.WET

            # Search for the first slick tyre
            other_tyre_2 = next((tyre_set for tyre_set in tyre_sets.m_tyreSetData \
                                if tyre_set.m_visualTyreCompound.isSlicks()), None)
            other_tyre_2_type = TyreDeltaMessage.TyreType.SLICK

        else:
            # Search for the first slick tyre
            other_tyre_1 = next((tyre_set for tyre_set in tyre_sets.m_tyreSetData \
                                if tyre_set.m_visualTyreCompound.isSlicks()), None)
            other_tyre_1_type = TyreDeltaMessage.TyreType.SLICK

            # Search for the first inter tyre
            other_tyre_2 = next((tyre_set for tyre_set in tyre_sets.m_tyreSetData \
                                if tyre_set.m_visualTyreCompound.isInters()), None)
            other_tyre_2_type = TyreDeltaMessage.TyreType.INTER

        assert other_tyre_1
        assert other_tyre_2
        assert other_tyre_1 != other_tyre_2
        assert other_tyre_1_type != other_tyre_2_type

        if (not other_tyre_1) or (not other_tyre_2):
            self.m_logger.error("Invalid other tyre index: %s", json.dumps(tyre_sets.toJSON()))
            return []

        return [
            TyreDeltaMessage(
                curr_tyre_type=curr_tyre_type,
                other_tyre_type=other_tyre_1_type,
                delta=(other_tyre_1.m_lapDeltaTime / 1000)),
            TyreDeltaMessage(
                curr_tyre_type=curr_tyre_type,
                other_tyre_type=other_tyre_2_type,
                delta=(other_tyre_2.m_lapDeltaTime / 1000)),
        ]

    def getInsertCustomMarkerEntryObj(self) -> Optional[CustomMarkerEntry]:
        """
        Retrieves the custom marker entry object for the player.

        Returns:
            CustomMarkerEntry: The custom marker entry object for the player. None if any data points is not available
        """
        # Check if player data is available
        if self.m_player_index is None:
            self.m_logger.debug("Player index is None. Cannot generate player_recorded_event_str")
            return None

        if player_data := self._getObjectByIndex(self.m_player_index, create=False):
            # CSV string - <track>,<event-type>,<lap-num>,<sector-num>
            lap_num = player_data.m_lap_info.m_current_lap
            sector = player_data.m_packet_copies.m_packet_lap_data.m_sector
            curr_lap_time = F1Utils.millisecondsToMinutesSecondsMilliseconds(
                player_data.m_packet_copies.m_packet_lap_data.m_currentLapTimeInMS)
            curr_lap_dist = player_data.m_packet_copies.m_packet_lap_data.m_lapDistance

            track = str(self.m_session_info.m_track)
            event_type = str(self.m_session_info.m_session_type)
            curr_lap_percent = (
                f"{F1Utils.formatFloat(float(curr_lap_dist) / float(self.m_session_info.m_track_len) * 100.0)}%"
                if curr_lap_dist is not None
                else None
            )

        else:
            lap_num = None
            sector = None
            curr_lap_time = None
            curr_lap_dist = None

            track = None
            event_type = None
            curr_lap_percent = None

        mandatory_vars = [track, event_type, lap_num, sector, curr_lap_time, curr_lap_percent]
        if any(var is None for var in mandatory_vars):
            self.m_logger.warning("Unable to generate player_recorded_event_str")
            return None

        obj = CustomMarkerEntry(
            track=track,
            event_type=event_type,
            lap=lap_num,
            sector=sector,
            curr_lap_time=curr_lap_time,
            curr_lap_perc=curr_lap_percent
        )
        self.m_custom_markers_history.insert(obj)
        return obj

    def getDriverInfoByPosition(self, position: int) -> Optional[DataPerDriver]:
        """
        Get the driver data by position

        Args:
            position (int): The position of the driver

        Returns:
            Optional[DataPerDriver]: The driver data object
        """
        return next(
            (
                driver_data
                for driver_data in self.m_driver_data
                if (driver_data and driver_data.is_valid) and(driver_data.m_driver_info.position == position)
            ),
            None,
        )

    def getPlayerDriverInfo(self) -> Optional[DataPerDriver]:
        """
        Get the player driver data

        Returns:
            Optional[DataPerDriver]: The player driver data object
        """
        if self.m_player_index is None:
            return None
        return self._getObjectByIndex(self.m_player_index, create=False)

    def getEventInfoStr(self) -> Optional[str]:
        """Returns a string with the following format
                <event-type> _ <circuit> _

        Returns:
            Optional[str]: The event type string (ends with an underscore), or None if no data is available
        """

        if self.m_session_info.m_track and self.m_session_info.m_session_type:
            session_type = str(self.m_session_info.m_session_type)
            track = str(self.m_session_info.m_track)
            return f"{session_type}_{track}".replace(' ', '_') + '_'
        return None

    def getRaceInfo(self) -> Dict[str, Any]:
        """
        Returns the race information as a dictionary with string keys and any values.
        """

        final_json = self.getRaceInfoJSON()
        final_json['records'] = {
            'fastest' : getFastestTimesJson(final_json),
            'tyre-stats' : getTyreStintRecordsDict(final_json),
        }
        return final_json

    def isPositionHistorySupported(self) -> bool:
        """Returns whether the position history is supported for the given event type
            Position history is only supported in race events

        Returns:
            bool: True if the position history is supported, False otherwise
        """
        return bool(self.m_session_info.m_session_type and "Race" in str(self.m_session_info.m_session_type))

    def getTyreStintHistoryJSONv2(self) -> List[Dict[str, Any]]:
        """Get tyre stint history.

        Returns:
            List[Dict[str, Any]]: The tyre stint history JSON
        """

        ret = [
            driver_data.getTyreStintHistoryJSONv2()
            for driver_data in self.m_driver_data
            if driver_data and driver_data.is_valid
        ]
        ret.sort(key=lambda x: x['position'])
        return ret

    def getSaveDataJSON(self) -> Dict[str, Any]:
        """Get the save data JSON."""
        return self.buildFinalClassificationJSON() if self.is_data_available else None

    def getRaceControlMessagesJSON(self, driver_info_dict: Optional[Dict[int, dict]] = None) -> List[Dict[str, Any]]:
        """Get the race control messages JSON."""

        if not driver_info_dict:
            driver_info_dict = self._getRaceCtrlHelperDict()
        return self.m_race_ctrl.toJSON(driver_info_dict)

    ##### Utils #####

    def isIndexValid(self, index: int) -> bool:
        """Check if the given index is a valid driver index

        Args:
            index (int): Index of the driver

        Returns:
            bool: True if valid
        """

        return  (0 <= index < len(self.m_driver_data)) and \
                (self.m_driver_data[index] and self.m_driver_data[index].is_valid)

    ##### Internal Helpers #####

    def _lookup_segment_info(self, lap_distance: float) -> Optional[Dict[str, Any]]:
        """Return rendered segment info for the current track at lap_distance, or None."""
        if self.m_session_info.m_track is None:
            return None
        seg = self.m_track_segments_db.get_segment_info(self.m_session_info.m_track.value, lap_distance)
        return seg.to_dict() if seg else None

    def _getRaceCtrlHelperDict(self) -> Dict[str, Any]:
        """Get the race control messages helper dictionary. This is a mapping of index against driver info JSON,
        which contains the following keys: `name`, `team`, `driver-number`."""
        return {
            index: {
                'name': driver.m_driver_info.name,
                'team': driver.m_driver_info.team,
                'driver-number': driver.m_driver_info.driver_number,
            }
            for index, driver in enumerate(self.m_driver_data)
            if driver and driver.is_valid
        }

    def _getObjectByIndex(self, index: int, create: bool = True, reason: str = None) -> DataPerDriver:
        """Looks up and retrieves the object at the specified index.
            If not found and create is True, creates the object, inserts into the list, and returns it.

        Args:
            index (int): The driver index
            create (bool, optional): Whether to create the object if not found. Defaults to True.
            reason (str, optional): The reason for creating the object. Defaults to None.

        Returns:
            DataPerDriver: The data object associated with the given index
        """

        assert index is not None, "Index cannot be None"

        if not (obj := self.m_driver_data[index]) and create:
            self.m_logger.debug("Creating new DataPerDriver for index %s. Reason: %s", index, reason)
            obj = DataPerDriver(
                index=index,
                logger=self.m_logger,
                total_laps=self.m_session_info.m_total_laps,
                state_ref=self,
                weather_aware_prediction=self.m_weather_aware_prediction,
                tyre_wear_window_size=self.m_tyre_wear_window_size,
                harvest_power_window_size=self.m_power_filter_window_size,
                track_segments_db=self.m_track_segments_db)
            self.m_driver_data[index] = obj
            self.m_race_ctrl.register_driver(index, obj.m_race_ctrl)
        return obj

    def _recomputeFastestLap(self) -> None:
        """
        Recomputes the fastest lap and updates the necessary fields
        """

        self.m_fastest_index = None
        fastest_time_ms = 500000000000 # cant be slower than this, right?
        for index, driver_data in enumerate(self.m_driver_data):
            if not driver_data or not driver_data.is_valid:
                continue
            if (driver_data.m_lap_info.m_best_lap_ms) and driver_data.m_lap_info.m_best_lap_ms < fastest_time_ms:
                fastest_time_ms = driver_data.m_lap_info.m_best_lap_ms
                self.m_fastest_index = index

    def _shouldRecomputeFastestLap(self, driver_data: DataPerDriver) -> bool:
        """
        Check if the fastest lap needs to be recomputed based on a given driver's data.

        Args:
            driver_data (DataPerDriver): The data for the driver.

        Returns:
            bool: True if the fastest lap needs to be recomputed, False otherwise.
        """

        # False if no data is available
        if self.m_num_active_cars is None or self.m_num_active_cars == 0:
            return False

        # Driver data is not available
        if driver_data.m_lap_info.m_best_lap_ms == 0:
            return False

        # True if fastest lap has not been determined yet
        if self.m_fastest_index is None:
            return True

        # Determine this guy's best lap
        driver_best_lap_ms = None
        if driver_data.m_packet_copies.m_packet_session_history:
            # First option, session history data
            best_lap_index: int = driver_data.m_packet_copies.m_packet_session_history.m_bestLapTimeLapNum - 1
            # sourcery skip: merge-nested-ifs
            if 0 <= best_lap_index < len(driver_data.m_packet_copies.m_packet_session_history.m_lapHistoryData):
                if driver_data.m_packet_copies.m_packet_session_history.m_lapHistoryData[best_lap_index].isLapValid():
                    driver_best_lap_ms = \
                        driver_data.m_packet_copies.m_packet_session_history.m_lapHistoryData[best_lap_index].m_lapTimeInMS
        if driver_best_lap_ms is None:
            # Second option, from the object itself
            driver_best_lap_ms = driver_data.m_lap_info.m_best_lap_ms

        # False if this guy does not have a valid best lap
        if driver_data.m_lap_info.m_best_lap_ms is None:
            return False

        # Check if this guy's lap is faster than the best lap
        return self.m_driver_data[self.m_fastest_index].m_lap_info.m_best_lap_ms > driver_best_lap_ms

    def _processSessionUpdateHelper(self, packet: PacketSessionData) -> bool:
        """Process the Session Update packet. Update the total laps and ideal pit window for the player

        Args:
            packet (PacketSessionData): The incoming parsed packet object

        Returns:
            bool: True if all data needs to be reset
        """

        session_changed = False
        self.m_game_version = packet.m_header.game_version
        self.m_pkt_fmt = packet.m_header.m_packetFormat
        if not self.m_first_session_update_received:
            # This is the first session update for this session. log the session info only once
            self.m_first_session_update_received = True
            session_changed = True
            self.m_logger.info("Session update received: "
                               f"Game Year: {packet.m_header.m_gameYear}, "
                               f"ID: {packet.m_header.m_sessionUID}, "
                               f"Formula: {packet.m_formula}, "
                               f"Game mode: {packet.m_gameMode}, "
                               f"Track: {str(packet.m_trackId)}, "
                               f"Session Type: {str(packet.m_sessionType)}, "
                               f"Weather: {str(packet.m_weather)}, "
                               f"Total Laps: {packet.m_totalLaps}, "
                               f"Game Version: {packet.m_header.game_version}, ")
            if packet.m_formula.is_unknown():
                # The game has started sending a formula type we don't recognise. Treated as
                # UNKNOWN everywhere, but log the raw value so it can be added to the enum
                self.m_logger.warning("Unrecognised formula type from game: %d. "
                                      "Treating as UNKNOWN", packet.m_formula.raw_value)
            if packet.m_trackId.is_unknown():
                # Same for the track. Track-specific logic (e.g. pit garage before the finish line) falls back to
                # the default path for an unknown track
                self.m_logger.warning("Unrecognised track ID from game: %d. "
                                      "Treating as UNKNOWN", packet.m_trackId.raw_value)

        self.m_ideal_pit_stop_window = packet.m_pitStopWindowIdealLap

        # First time total laps notification has arrived after driver info (out of order)
        if packet.m_totalLaps:

            # First update the total laps
            self.m_session_info.m_total_laps = packet.m_totalLaps

        # Update the max SC status for all drivers
        for obj_to_be_updated in self.m_driver_data:
            if not obj_to_be_updated or not obj_to_be_updated.is_valid:
                continue
            obj_to_be_updated.m_driver_info.m_curr_lap_max_sc_status = self._safeMax(
                obj_to_be_updated.m_driver_info.m_curr_lap_max_sc_status, packet.m_safetyCarStatus)
            obj_to_be_updated.updateTotalLaps(packet.m_totalLaps)

        return session_changed

    def _notifyExternalApiTask(self) -> None:
        """Dispatch the (I/O-bound) external API lookup in the background via fire_and_forget."""
        self.m_subsystem.fire_and_forget(
            handleExternalApiUpdate(
                self.m_logger,
                self.m_session_info.m_track,
                self.m_session_info.m_session_type,
                self.m_session_info.m_formula,
                self),
            name="External API Update "
                f"{str(self.m_session_info.m_formula)} | "
                f"{str(self.m_session_info.m_session_type)} | "
                f"{str(self.m_session_info.m_track)}")

    def _getCollisionObj(self, driver_1_index: int, driver_2_index: int) -> Optional[CollisionRecord]:
        """Returns a collision object containing collision information

        Args:
            driver_1_index (int): The index of the first driver
            driver_2_index (int): The index of the second driver

        Returns:
            Optional[CollisionRecord]: A collision object containing collision information
        """

        if not self.m_driver_data:
            return None
        driver_1_obj = self._getObjectByIndex(driver_1_index, create=False)
        driver_2_obj = self._getObjectByIndex(driver_2_index, create=False)
        if driver_1_obj is None or driver_2_obj is None:
            return None

        if driver_1_obj.m_driver_info.name is None or \
            driver_1_obj.m_lap_info.m_current_lap is None or \
                driver_2_obj.m_driver_info.name is None or \
                    driver_2_obj.m_lap_info.m_current_lap is None:
            return None

        return CollisionRecord(
            driver_1_name=driver_1_obj.m_driver_info.name,
            driver_1_lap=driver_1_obj.m_lap_info.m_current_lap,
            driver_1_index=driver_1_index,
            driver_2_name=driver_2_obj.m_driver_info.name,
            driver_2_lap=driver_2_obj.m_lap_info.m_current_lap,
            driver_2_index=driver_2_index
        )

    def _getClassificationDataListJSON(self):
        """
        Return a list of dictionaries containing index, driver name, position, and participant data.
        """
        driver_info_dict = self._getRaceCtrlHelperDict()
        return [driver_data.toJSON(index, include_race_ctrl_msgs=True, driver_info_dict=driver_info_dict) \
                for index, driver_data in enumerate(self.m_driver_data) if driver_data and driver_data.is_valid]

    def _safeMin(self, arg1: int, arg2: Optional[int]) -> int:
        """
        Returns the minimum of two arguments. One is guaranteed to be an integer,
        and the other may be None. If one argument is None, returns the other.

        :param arg1: An integer value (guaranteed).
        :param arg2: An integer or None.
        :return: The smaller of the two integers, or the non-None value if one is None.
        """
        return arg1 if arg2 is None else min(arg1, arg2)

    def _getOvertakeObj(self, overtaking_car_index: int, being_overtaken_index: int) -> Optional[OvertakeRecord]:
        """Returns an overtake object containing overtake information

        Args:
            overtaking_car_index (int): The index of the overtaking car
            being_overtaken_index (int): The index of the car being overtaken

        Returns:
            str: CSV-formatted string containing 4 values
                - Current Lap number of overtaking car
                - Name of driver of overtaking car
                - Current Lap number of car being overtaken
                - Name of driver of car being overtaken
        """
        if not self.m_driver_data:
            return None
        overtaking_car_obj = self._getObjectByIndex(overtaking_car_index, create=False)
        being_overtaken_car_obj = self._getObjectByIndex(being_overtaken_index, create=False)
        if overtaking_car_obj is None or being_overtaken_car_obj is None:
            return None

        # Prepare data for CSV writing
        if overtaking_car_obj.m_driver_info.name is None or \
            overtaking_car_obj.m_lap_info.m_current_lap is None or \
                being_overtaken_car_obj.m_driver_info.name is None or \
                    being_overtaken_car_obj.m_lap_info.m_current_lap is None:
            return None
        return OvertakeRecord(
            overtaking_driver_name=overtaking_car_obj.m_driver_info.name,
            overtaking_driver_lap=overtaking_car_obj.m_lap_info.m_current_lap,
            overtaken_driver_name=being_overtaken_car_obj.m_driver_info.name,
            overtaken_driver_lap=being_overtaken_car_obj.m_lap_info.m_current_lap,
        )

    def _safeMax(self, curr: Optional[Any], new: Optional[Any]):
        """Returns the maximum of two values, where curr value may be None.
            If curr value is None, returns the other value."""
        return new if curr is None else max(curr, new)

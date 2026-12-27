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

import logging
import time
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Dict, Iterator, List, Optional, Tuple

from lib.collisions_analyzer import (CollisionAnalyzer, CollisionAnalyzerMode,
                                     CollisionRecord)
from lib.delta import LapDeltaManager
from lib.f1_types import (CarDamageData, CarStatusData,
                          F1Utils, LapData, PacketLapPositionsData,
                          TrackID, VisualTyreCompound)
from lib.last_corner_stats import LastCornerTracker, TelemetrySample
from lib.pngt import CompletedLap, DriverExportData, DriverTelemetryRecorder, LapMetadata
from lib.race_ctrl import (CarDamageRaceControlMessage,
                           DriverPittingRaceCtrlMsg, DriverRaceControlManager,
                           TyreChangeRaceControlMessage, WingChangeRaceCtrlMsg)
from lib.track_segments_classifier import TrackSegmentsDatabase
from lib.tyre_wear_extrapolator import TyreWearPerLap

from .car_info import CarInfo
from .driver_info import DriverInfo
from .lap_info import LapInfo
from .packet_copies import PacketCopies
from .per_lap_snapshot import LapStartSnapshot, PerLapSnapshotEntry
from .pit_info import PitInfo
from .telemetry_recorder.telemetry_recorder import F1_SENSORS, TelemetrySnapshot
from .tyre_info import TyreInfo, TyreSetHistoryEntry, TyreSetInfo
from .warns_pens_info import WarningPenaltyHistory

if TYPE_CHECKING:
    from apps.backend.state_mgmt_layer.session_state import SessionState

# -------------------------------------- GLOBALS -----------------------------------------------------------------------

# -------------------------------------- CLASS DEFINITIONS -------------------------------------------------------------

@dataclass
class PendingTyreChange:
    """A tyre set change that has been detected but cannot be processed yet.

    The game's packet emitter is periodic and packet ordering is not guaranteed, so the change is held here until
    the packets carrying the new stint's data have arrived.

    Attributes:
        is_stop_before_line (bool): True for a race stop on a track whose pit garage is before the finish line.
                                    The last stint's final wear is rewritten before the new stint is started.
        awaiting_lap_change (bool): True while a lap change is still awaited. Only ever True if is_stop_before_line.
        target_idx (int): The fitted tyre set index this change is for. Used to spot the set changing again
                          before this change settled.
        detected_lap_num (int): Lap the new set was first seen fitted on.
        detected_lap_time_ms (int): Lap timer when the new set was first seen fitted.
        awaiting_car_dmg (bool): True while the next car damage packet (new tyre's wear) is still awaited.
    """

    is_stop_before_line: bool
    awaiting_lap_change: bool
    target_idx: int
    detected_lap_num: int
    detected_lap_time_ms: int
    awaiting_car_dmg: bool = True

    @property
    def is_ready(self) -> bool:
        """Whether every awaited packet has arrived

        Returns:
            bool: True if the change can be processed now
        """

        return not (self.awaiting_lap_change or self.awaiting_car_dmg)

class DataPerDriver:
    """
    Class that models the data stored per race driver.

    Attributes:
        m_index (int): The index of the driver.
        m_logger (logging.Logger): Logger object
        m_driver_info (DriverInfo): Contains driver's position, name, and team.
        m_lap_info (LapInfo): Details regarding the driver's lap times.
        m_tyre_info (TyreInfo): Information about the driver's tire usage and condition.
        m_pit_info (PitInfo): Information about the driver's pit stops.
        m_car_info (CarInfo): Data related to the driver's car performance.
        m_collision_records (List[CollisionRecord]): List of collision records involving the driver.
        m_warning_penalty_history (WarningPenaltyHistory): History of warnings and penalties received by the driver.
        m_packet_copies (PacketCopies): Copies of various data packets related to the driver's performance.
        m_per_lap_snapshots (Dict[int, PerLapSnapshotEntry]): Snapshots of the driver's performance per lap,
                    the lap in progress included. Read a completed lap's with getLapSnapshot()
        m_lap_start_snapshots (Dict[int, LapStartSnapshot]): The car's state when each lap started at the line
        m_position_history (Dict[int, int]): Game-sent position at the start of each lap index (0 = grid)
        m_pending_tyre_change (Optional[PendingTyreChange]): Tyre set change awaiting further packets, if any.
        m_current_set_last_seen_lap (Optional[int]): Lap at which a tyre sets packet last confirmed the fitted
                                                    set already recorded in the stint history.
        m_race_ctrl (DriverRaceControlManager): Manager for race control messages specific to the driver.
        m_delta_mgr (LapDeltaManager): Lap delta manager
        m_last_corner_tracker (LastCornerTracker): Tracks stats regarding last corner
        m_tel_rec (DriverTelemetryRecorder): Telemetry recorder for the driver
        m_cut_off_lap (Optional[LapMetadata]): The lap a race's simulated finish cut off, as it was driven.
        m_power_filter_enabled (bool): Whether the harvest power estimators are fed (only for the reference car)
    """

    __slots__ = (
        "m_index",
        "m_logger",
        "m_driver_info",
        "m_lap_info",
        "m_tyre_info",
        "m_pit_info",
        "m_car_info",
        "m_collision_records",
        "m_warning_penalty_history",
        "m_packet_copies",
        "m_per_lap_snapshots",
        "m_lap_start_snapshots",
        "m_position_history",
        "m_pending_tyre_change",
        "m_current_set_last_seen_lap",
        "m_race_ctrl",
        "m_delta_mgr",
        "m_last_corner_tracker",
        "m_state_ref",
        "m_tel_rec",
        "m_cut_off_lap",
        "m_power_filter_enabled",
    )

    CAR_DMG_RACE_CTRL_MSG_INTERESTED_FIELDS = [
        "m_frontLeftWingDamage",
        "m_frontRightWingDamage",
        "m_rearWingDamage",
    ]

    def __repr__(self) -> str:
        """Get the string representation of this object

        Returns:
            str: The string representation
        """

        return  f"DataPerDriver([{self.m_index}]|{self.m_driver_info.position}|" \
                f"{self.m_driver_info.name}|{self.m_driver_info.team})"

    def __str__(self) -> str:
        """Get the string representation of this object

        Returns:
            str: The string representation
        """

        return self.__repr__()

    def __init__(self,
                 index: int,
                 logger: logging.Logger,
                 total_laps: Optional[int],
                 state_ref: "SessionState",
                 weather_aware_prediction: bool,
                 tyre_wear_window_size: Optional[int],
                 harvest_power_window_size: int,
                 track_segments_db: TrackSegmentsDatabase) -> None:
        """
        Init the data per driver fields

        Args:
            index (int): The index of the driver.
            logger (logging.Logger): Logger object
            total_laps (Optional[int]): The total number of laps. May be None
            state_ref (SessionState): Reference to the session state
            weather_aware_prediction (bool): Enable weather-aware tyre wear prediction
            tyre_wear_window_size (Optional[int]): Sliding window size for tyre wear regression
            harvest_power_window_size (int): Sliding window size for power harvest
            track_segments_db (TrackSegmentsDatabase): Database for track segments classification
        """

        self.m_index = index
        self.m_logger = logger

        self.m_driver_info: DriverInfo = DriverInfo()
        self.m_lap_info: LapInfo = LapInfo()
        self.m_tyre_info: TyreInfo = TyreInfo(
            total_laps, self.m_logger,
            weather_aware=weather_aware_prediction,
            window_size=tyre_wear_window_size,
        )
        self.m_pit_info: PitInfo = PitInfo()
        self.m_car_info: CarInfo = CarInfo(total_laps, harvest_power_window_size)

        self.m_collision_records: List[CollisionRecord] = []
        self.m_warning_penalty_history: WarningPenaltyHistory = WarningPenaltyHistory()

        # packet copies
        self.m_packet_copies: PacketCopies = PacketCopies()

        # Per lap snapshot
        self.m_per_lap_snapshots: Dict[int, PerLapSnapshotEntry] = {}
        self.m_lap_start_snapshots: Dict[int, LapStartSnapshot] = {}

        # Positions history (F1 25+)
        self.m_position_history: Dict[int, int] = {}

        # Tyre set change awaiting further packets
        self.m_pending_tyre_change: Optional[PendingTyreChange] = None
        self.m_current_set_last_seen_lap: Optional[int] = None

        # Race control manager
        self.m_race_ctrl: DriverRaceControlManager = DriverRaceControlManager(index)

        # Lap delta
        self.m_delta_mgr: LapDeltaManager = LapDeltaManager()

        # Last corner tracker
        self.m_last_corner_tracker: LastCornerTracker = LastCornerTracker(seg_db=track_segments_db)

        # State/parent ref
        self.m_state_ref: "SessionState" = state_ref

        self.m_tel_rec: DriverTelemetryRecorder = DriverTelemetryRecorder(
            driver_index=index,
            sensors=F1_SENSORS.values(),
        )
        self.m_cut_off_lap: Optional[LapMetadata] = None

        self.m_power_filter_enabled: bool = False

    def updatePowerFilterState(self, ref_index: Optional[int]) -> None:
        """Enable the harvest power filter if this is the reference car.

        Args:
            ref_index (Optional[int]): Index of the reference car. This method does not know/care about whether it is
                player or spectator mode. just whether it is ref or not
        """
        should_enable = ref_index == self.m_index

        if should_enable == self.m_power_filter_enabled:
            # Already in the correct state, no need to change anything
            return

        self.m_power_filter_enabled = should_enable

        if should_enable:
            self.m_logger.debug("%s - power filter enabled", self)
        else:
            # Empty on disable so the next enable never reads samples from this stint
            self.m_car_info.resetPowerEstimators()
            self.m_logger.debug("%s - power filter disabled", self)

    @property
    def is_valid(self) -> bool:
        """Check if this DataPerDriver entry is valid. Reuse the same fields as __repr__

        Returns:
            bool: True if valid
        """

        # AI cars that have not been added to the race will have invalid/inactive result status
        result_status = self.m_lap_info.m_result_status
        if result_status is not None and result_status.isInactive():
            return False

        has_valid_position = (
            self.m_driver_info.position is not None and
            1 <= self.m_driver_info.position <= 24
        )

        # In FP/quali, if someone has finished their laps, retired and disconnected, their participants data will
        # be removed. Hence we need to also look into their lap time history
        history = self.m_packet_copies.m_packet_session_history
        has_driver_info = (
            self.m_driver_info.name or
            self.m_driver_info.team or
            (history and history.is_valid)
        )

        return has_valid_position and bool(has_driver_info)

    def toJSON(self,
               index: Optional[int] = None,
               include_tyre_wear_prediction : Optional[bool] = False,
               selected_pit_stop_lap : Optional[int] = None,
               include_race_ctrl_msgs : Optional[bool] = False,
               driver_info_dict: Optional[Dict[int, dict]] = None,
               position_override: Optional[int] = None) -> Dict[str, Any]:
        """Get a JSON representation of this DataPerDriver object

        Args:
            index (int): The index number. Defaults to None.
            include_tyre_wear_prediction (Optional[bool]): Whether to include the tyre wear prediction
            selected_pit_stop_lap (Optional[int]): The lap number of the selected pit stop
            include_race_ctrl_msgs (Optional[bool]): Whether to include race control messages
            driver_info_dict (Optional[Dict[int, dict]]): Dictionary of driver info
            position_override (Optional[int]): Override track position (e.g. penalty-adjusted). Uses live position if None.

        Returns:
            Dict[str, Any]: The JSON dict
        """
        final_json = {}

        # Add the primary data
        if index is not None:
            final_json["index"] = index
        final_json["is-player"] = self.m_driver_info.is_player
        final_json["driver-name"] = self.m_driver_info.name
        final_json["track-position"] = position_override if position_override is not None else self.m_driver_info.position
        final_json["team"] = self.m_driver_info.team
        final_json["telemetry-settings"] = str(self.m_driver_info.telemetry_setting)
        final_json["current-lap"] = self.m_lap_info.m_current_lap
        final_json["top-speed-kmph"] = self.m_lap_info.m_top_speed_kmph_overall

        # Insert packet copies if available
        final_json["car-damage"] = self.m_packet_copies.m_packet_car_damage.toJSON() if self.m_packet_copies.m_packet_car_damage else None
        final_json["car-status"] = self.m_packet_copies.m_packet_car_status.toJSON() if self.m_packet_copies.m_packet_car_status else None
        final_json["participant-data"] = self.m_packet_copies.m_packet_particpant_data.toJSON() if self.m_packet_copies.m_packet_particpant_data else None
        final_json["tyre-sets"] = self.m_packet_copies.m_packet_tyre_sets.toJSON() if self.m_packet_copies.m_packet_tyre_sets else None
        final_json["session-history"] = self.m_packet_copies.m_packet_session_history.toJSON() if self.m_packet_copies.m_packet_session_history else None
        final_json["final-classification"] = self.m_packet_copies.m_packet_final_classification.toJSON() if self.m_packet_copies.m_packet_final_classification else None
        final_json["lap-data"] = self.m_packet_copies.m_packet_lap_data.toJSON() if self.m_packet_copies.m_packet_lap_data else None
        final_json["car-setup"] = self.m_packet_copies.m_packet_car_setup.toJSON() if self.m_packet_copies.m_packet_car_setup else None
        final_json["warning-penalty-history"] = [entry.toJSON() for entry in self.m_warning_penalty_history.getEntries()]

        # Insert the tyre set history
        final_json["tyre-set-history"]= self._getTyreSetHistoryJSON()

        # Insert the per lap snapshot
        final_json["per-lap-info"] = []
        for lap_number, snapshot_entry in self._getNextLapSnapshot():
            final_json["per-lap-info"].append(snapshot_entry.toJSON(lap_number))

        if include_tyre_wear_prediction:
            final_json["tyre-wear-predictions"] = self.getFullTyreWearPredictions(selected_pit_stop_lap)

        # Insert the lap time history against tyre used
        final_json["lap-time-history"] = self._getLapTimeHistoryJSON() # can be None, handled in frontend

        # Collisions data
        final_json["collisions"] = self.getCollisionStatsJSON()

        # Race control
        if include_race_ctrl_msgs:
            final_json["race-control"] = self.m_race_ctrl.toJSON(driver_info_dict)

        # Return this fully prepped JSON
        return final_json

    def getFullTyreWearPredictions(self, selected_pit_stop_lap: Optional[int] = None) -> Dict[str, Any]:
        """Get a JSON list with the tyre wear predictions for all remaining laps

        Args:
            selected_pit_stop_lap (Optional[int], optional): The next pit window lap number.

        Returns:
            List[Dict[str, Any]]: List of JSON objects, each containing tyre wear predictions for a specific lap
        """

        tyre_wear_rate = {
            "front-left" : self.m_tyre_info.m_tyre_wear_extrapolator.fl_rate,
            "front-right" : self.m_tyre_info.m_tyre_wear_extrapolator.fr_rate,
            "rear-left" : self.m_tyre_info.m_tyre_wear_extrapolator.rl_rate,
            "rear-right" : self.m_tyre_info.m_tyre_wear_extrapolator.rr_rate,
        }

        if self.m_tyre_info.m_tyre_wear_extrapolator.isDataSufficient():
            return {
                "status" : True,
                "desc" : "Data is sufficient for extrapolation",
                "predictions": [item.toJSON() for item in self.m_tyre_info.m_tyre_wear_extrapolator.predicted_tyre_wear],
                "rate" : tyre_wear_rate,
                "selected-pit-stop-lap": selected_pit_stop_lap
            }
        return {
            "status" : False,
            "desc" : "Insufficient data for extrapolation",
            "predictions": [],
            "rate" : tyre_wear_rate,
            "selected-pit-stop-lap": None
        }

    def getTyrePredictionsJSONList(self, next_pit_window: Optional[int] = None) -> List[Dict[str, Any]]:
        """Get a JSON list with the tyre wear predictions for next stop/mid point and end of race

        Args:
            next_pit_window (Optional[int], optional): The next pit window lap number.
                If None, then returns the predictions for final lap and half way through between current and final lap

        Returns:
            List[Dict[str, Any]]: List of JSON objects, each containing tyre wear predictions for a specific lap
        """

        if not self.m_tyre_info.m_tyre_wear_extrapolator.isDataSufficient():
            # Data unavailable, return empty list
            return []

        predictions_list = []

        # Input sanitization
        if next_pit_window is None or (next_pit_window == 0) or (next_pit_window < self.m_lap_info.m_current_lap):
            # Lets return the lap midway between current lap and final lap
            next_pit_window = (self.m_lap_info.m_current_lap + self.m_tyre_info.m_tyre_wear_extrapolator.total_laps) // 2

        # NOTE: Flashbacks or delayed telemetry starts can cause the prediction to not be available.
        # This happens in the last lap
        if next_pit_window == self.m_tyre_info.m_tyre_wear_extrapolator.total_laps:
            # We are already in the final lap, so return the final prediction
            if predicted_tyre_wear := self.m_tyre_info.m_tyre_wear_extrapolator.getTyreWearPrediction():
                predictions_list.append(predicted_tyre_wear.toJSON())
        else:

            # Add prediction for next window if available
            pit_lap_prediction = self.m_tyre_info.m_tyre_wear_extrapolator.getTyreWearPrediction(next_pit_window)
            if pit_lap_prediction and next_pit_window:
                predictions_list.append(pit_lap_prediction.toJSON())

            # Add final lap prediction if available
            final_lap_prediction = self.m_tyre_info.m_tyre_wear_extrapolator.getTyreWearPrediction()
            if final_lap_prediction:
                predictions_list.append(final_lap_prediction.toJSON())
        return predictions_list

    def getCurrentTyreWearJSON(self) -> Dict[str, Any]:
        """Get the current tyre wear in JSON format

        Returns:
            JSON object: JSON object containing the current tyre wear
        """

        wear = self.m_tyre_info.tyre_wear.latest
        if not wear:
            return None
        return wear.toJSON()

    def _getTyreSetHistoryJSON(self, include_wear_history: Optional[bool] = True) -> List[Dict[str, Any]]:
        """Get the list of tyre sets used in JSON format

        Args:
            include_wear_history (Optional[bool]): Whether to include the tyre wear history. Defaults to True.

        Returns:
            JSON list: JSON list containing multiple JSON objects, each representing one set of tyres used, in order.
        """

        # Can be None for a session fragment that ended before any (non-dropped) SESSION_HISTORY
        # packet arrived for this driver - e.g. several session UIDs in quick succession.
        session_history = self.m_packet_copies.m_packet_session_history
        return self.m_tyre_info.m_tyre_set_history_manager.toJSON(include_wear_history,
                                                    self.m_packet_copies.m_packet_tyre_sets,
                                                    session_history.m_numLaps if session_history else None)

    def _getTyreWearHistoryJSON(self, start_lap : int, end_lap : int):
        """
        Generate JSON data for tyre wear history within specified lap range.

        Args:
            start_lap (int): The starting lap number.
            end_lap (int): The ending lap number.

        Returns:
            list: A list of dictionaries containing lap number and tyre wear data.
        """

        range_of_laps = range(start_lap, end_lap + 1)
        tyre_wear_history = []
        if start_lap == 1:
            tyre_wear_history.append({
                'lap-number': 0,
                'front-right-wear': self.m_per_lap_snapshots[0].m_car_damage_packet.m_tyresWear[F1Utils.INDEX_FRONT_RIGHT],
                'front-left-wear': self.m_per_lap_snapshots[0].m_car_damage_packet.m_tyresWear[F1Utils.INDEX_FRONT_LEFT],
                'rear-right-wear': self.m_per_lap_snapshots[0].m_car_damage_packet.m_tyresWear[F1Utils.INDEX_REAR_RIGHT],
                'rear-left-wear': self.m_per_lap_snapshots[0].m_car_damage_packet.m_tyresWear[F1Utils.INDEX_REAR_LEFT],
            })
        for lap_number in range_of_laps:
            if snapshot := self.getLapSnapshot(lap_number):
                if car_damage_data := snapshot.m_car_damage_packet:
                    tyre_wear_history.append({
                        'lap-number': lap_number,
                        'front-right-wear': car_damage_data.m_tyresWear[F1Utils.INDEX_FRONT_RIGHT],
                        'front-left-wear': car_damage_data.m_tyresWear[F1Utils.INDEX_FRONT_LEFT],
                        'rear-right-wear': car_damage_data.m_tyresWear[F1Utils.INDEX_REAR_RIGHT],
                        'rear-left-wear': car_damage_data.m_tyresWear[F1Utils.INDEX_REAR_LEFT],
                    })
                else:
                    self.m_logger.debug('car damage data not available for lap %d driver %s', lap_number,
                        self.m_driver_info.name)
            else:
                self.m_logger.debug('per lap snapshot not available for lap %d driver %s', lap_number,
                    self.m_driver_info.name)
        return tyre_wear_history

    def _getLapTimeHistoryJSON(self) -> Dict[str, Any]:
        """Get the lap time history in JSON format

        Returns:
            JSON object: JSON object containing the lap time history and tyre info for each lap
        """

        if not self.m_packet_copies.m_packet_session_history:
            return None

        per_lap_tyre_info = self._getPerLapTyreInfoJSON()
        lap_history_data = []
        for index, entry in enumerate(self.m_packet_copies.m_packet_session_history.m_lapHistoryData):
            # Get tyre set history at start of lap (i.e.) end of previous lap
            lap_number = index + 1
            snapshot = self.getLapSnapshot(lap_number)
            top_speed_kmph = snapshot.m_top_speed_kmph if snapshot else None
            # Find the tyre set at the specified lap
            tyre_set_info = next((obj for obj in per_lap_tyre_info if obj.get("lap-number") == lap_number), None)
            lap_history_data.append({
                "lap-time-in-ms": entry.m_lapTimeInMS,
                "lap-time-str": F1Utils.millisecondsToMinutesSecondsMilliseconds(entry.m_lapTimeInMS),
                "sector-1-time-in-ms": entry.m_sector1TimeInMS,
                "sector-1-time-minutes": entry.m_sector1TimeMinutes,
                "sector-1-time-str" : F1Utils.getLapTimeStrSplit(entry.m_sector1TimeMinutes,
                    entry.m_sector1TimeInMS),
                "sector-2-time-in-ms": entry.m_sector2TimeInMS,
                "sector-2-time-minutes": entry.m_sector2TimeMinutes,
                "sector-2-time-str": F1Utils.getLapTimeStrSplit(entry.m_sector2TimeMinutes,
                    entry.m_sector2TimeInMS),
                "sector-3-time-in-ms": entry.m_sector3TimeInMS,
                "sector-3-time-minutes": entry.m_sector3TimeMinutes,
                "sector-3-time-str": F1Utils.getLapTimeStrSplit(entry.m_sector3TimeMinutes,
                    entry.m_sector3TimeInMS),
                "lap-valid-bit-flags": entry.m_lapValidBitFlags,
                "tyre-set-info" : tyre_set_info,
                "top-speed-kmph" : top_speed_kmph,
            })
        return {
            "best-lap-time-lap-num": self.m_packet_copies.m_packet_session_history.m_bestLapTimeLapNum,
            "best-sector-1-lap-num": self.m_packet_copies.m_packet_session_history.m_bestSector1LapNum,
            "best-sector-2-lap-num": self.m_packet_copies.m_packet_session_history.m_bestSector2LapNum,
            "best-sector-3-lap-num": self.m_packet_copies.m_packet_session_history.m_bestSector3LapNum,
            "lap-history-data": lap_history_data,
        }

    def _getPerLapTyreInfoJSON(self) -> List[Dict[str, Any]]:
        """Get the per lap tyre info in JSON format

        Returns:
            JSON list: JSON list containing multiple JSON objects, each representing one lap time, in order.
        """

        ret = []
        for tyre_set_meta_data in self.m_tyre_info.m_tyre_set_history_manager.getEntries():
            for tyre_wear in tyre_set_meta_data.m_tyre_wear_history:
                lap_snapshot = self.getLapSnapshot(tyre_wear.lap_number)
                tyre_set_data = None

                if not lap_snapshot:
                    self.m_logger.debug("%s - No lap snapshot found for lap number %s. Possible red flag",
                        str(self), tyre_wear.lap_number)
                elif not lap_snapshot.m_tyre_sets_packet:
                    self.m_logger.warning("%s - No tyre sets packet found for lap number %s",
                                        str(self), tyre_wear.lap_number)
                elif not (0 <= tyre_set_meta_data.m_fitted_index < len(lap_snapshot.m_tyre_sets_packet.m_tyreSetData)):
                    self.m_logger.warning("%s - Tyre set index %s out of bounds for lap number %s (array size: %s)",
                        str(self), tyre_set_meta_data.m_fitted_index,tyre_wear.lap_number,
                        len(lap_snapshot.m_tyre_sets_packet.m_tyreSetData))
                else:
                    tyre_set_data = lap_snapshot.m_tyre_sets_packet.m_tyreSetData[tyre_set_meta_data.m_fitted_index]

                ret.append({
                    'tyre-wear' : tyre_wear.toJSON(),
                    'lap-number' : tyre_wear.lap_number,
                    'tyre-set' : tyre_set_data.toJSON() if tyre_set_data else None,
                })
        return ret

    def updateTotalLaps(self, total_laps: int) -> None:
        """Update the total number of laps in all relevant members

        Args:
            total_laps (int): The total number of laps.
        """

        self.m_tyre_info.m_tyre_wear_extrapolator.total_laps = total_laps
        self.m_car_info.m_fuel_rate_recommender.total_laps   = total_laps

    def _handleFlashBack(self, old_lap_number: int) -> None:
        """Handle a flashback. Remove data from the histories

        Args:
            old_lap_number (int): The old lap number.
        """

        outdated_laps = [lap_num for lap_num, _ in self._getNextLapSnapshot() if lap_num >= old_lap_number]

        # Remove outdated laps from snapshot history. The redone lap is in progress again, and keeps its own values
        redone = self.getLapSnapshot(old_lap_number)
        self.m_per_lap_snapshots = {lap_num: snapshot for lap_num, snapshot in self.m_per_lap_snapshots.items()
                                    if lap_num <= old_lap_number}
        if redone:
            redone.m_completed = False

        # Remove outdated laps from managed objects. Race control messages aren't per lap:
        #   SessionState has their manager remove those by session time
        self.m_tyre_info.handleFlashback(outdated_laps)
        self.m_car_info.m_fuel_rate_recommender.remove(outdated_laps)

        self.m_logger.debug("Driver %s - detected flashback. outdated_laps: %s", str(self), outdated_laps)

    def onFlashback(self, lap_number: int, lap_distance: float, lap_time_ms: int) -> None:
        """The sim rewound, and this packet is where the car landed. Drops everything recorded past that point.

        Args:
            lap_number (int): Lap the car landed in
            lap_distance (float): Raw lap distance the car landed at
            lap_time_ms (int): Lap timer the car landed at
        """
        if lap_number < self.m_lap_info.m_current_lap:
            # Rewound back across the line: the laps from here on are being redone
            self._handleFlashBack(lap_number)
        snapshot = self.m_per_lap_snapshots.get(lap_number)
        if self.m_lap_info.m_curr_status == LapData.DriverStatus.IN_GARAGE:
            # As in onGarageEntry(): the out lap can be on another set
            self.dropUnfinishedLapSnapshot()
        elif snapshot and self.m_lap_info.m_curr_sector is LapData.Sector.SECTOR1:
            # Sector 1 is being redone, so a stop just after the line can be too
            snapshot.m_locked = False
        # A stop undone on the same lap: its stint goes, or the old set coming back reads as another change
        if dropped := self.m_tyre_info.handleFlashbackLanding(lap_number, lap_time_ms):
            self.m_logger.debug("Driver %s - flashback landed at lap %d %d ms. Dropped the stints detected after it "
                                "(set, lap, ms): %s", str(self), lap_number, lap_time_ms,
                                [(stint.m_fitted_index, stint.m_detected_lap_num, stint.m_detected_lap_time_ms)
                                 for stint in dropped])

        # Abandon a tyre set change still waiting on packets, over the line or not: its wear state was rewound.
        # Detection re-fires on the next TYRE_SETS if the new set is still on.
        # Game issue: after a rewind past a stop, TYRE_SETS reports the undone set for 1-3 s more, recorded as a
        #   change then a revert. Not worked around, since nothing marks those packets as stale.
        self.m_pending_tyre_change = None

        self.m_delta_mgr.handle_flashback(lap_number, lap_distance)
        self.m_tel_rec.on_flashback(lap_number, lap_time_ms)

    def onLapStart(self) -> None:
        """The car crossed the line onto a new lap without the sim changing the lap number (out lap -> flying lap).
        Re-baselines everything measured per lap to here. Safe to call again for the same lap."""
        lap_number = self.m_lap_info.m_current_lap
        self.m_tel_rec.discard_in_progress_lap()
        self.m_car_info.resetPowerEstimators()

        # Lap 0 is only a baseline, so it can be taken again. A later run's lap N-1 is a real lap's end
        if lap_number == 1 and self.getLapSnapshot(0) and not self.getLapSnapshot(1):
            del self.m_per_lap_snapshots[0]
            self._completeLapSnapshot(0)
        # After a garage visit the lap starts here, not where lap N-1 ended
        self._recordLapStart(lap_number)

        self._rebaselineFreshTyreStint(lap_number)
        self._resetPerLapStats()
        self.m_logger.debug("Driver %s - lap %d started at the line. Re-baselined", str(self), lap_number)

    def _rebaselineFreshTyreStint(self, lap_number: int) -> None:
        """Move the current stint's starting wear to here, while no lap has been completed on it
        (lap 1, or a run on a new set).

        Args:
            lap_number (int): The lap that just started
        """
        history_mgr = self.m_tyre_info.m_tyre_set_history_manager
        car_dmg = self.m_packet_copies.m_packet_car_damage
        if not history_mgr.length or not car_dmg or self.m_pending_tyre_change:
            return
        stint_wear = history_mgr.getLastEntry().m_tyre_wear_history
        if len(stint_wear) != 1:
            # A run on a used set keeps its in-lap and out-lap wear: the last point is a real lap's end
            return

        start_wear = TyreWearPerLap.from_car_damage(
            car_dmg,
            lap_number=stint_wear[0].lap_number,
            is_racing_lap=True,
            desc=f"lap {lap_number} start at the line. {self._getCurrentTyreSetKey()}",
            weather_id=self.m_state_ref.m_session_info.curr_weather
        )
        history_mgr.overwriteTyreWear(start_wear)

    def onGarageEntry(self) -> None:
        """The car is back in the garage, so the lap it was on won't be finished"""
        self.m_tel_rec.discard_in_progress_lap()
        # The out lap can have the same lap number, on another set
        self.dropUnfinishedLapSnapshot()

    def onLapSkip(self, new_lap_number: int) -> None:
        """The sim moved the car to new_lap_number without it crossing the line, as when a session is simulated to its
        end. The lap it was on won't be finished, and nothing is finalised for it. In a race it stays the recorder's
        lap in progress, in practice and quali it is discarded."""
        self.m_lap_info.m_skipped_to_lap = new_lap_number
        # Completing it would overwrite the stint's last wear entry, which belongs to an earlier, driven lap
        self.m_pending_tyre_change = None
        if self._isRace():
            # Its tyres and overtake mode are still the driven ones: the simulated ones come in later packets
            if cut_off_lap := self.m_tel_rec.export().in_progress_lap:
                self.m_cut_off_lap = self._withCurrentLapDetails(cut_off_lap.metadata)
        else:
            self.m_tel_rec.discard_in_progress_lap(next_lap_number=new_lap_number)
        self.dropUnfinishedLapSnapshot()

    def _isRace(self) -> bool:
        """Whether this is a race session, False while the session type is unknown"""
        session_type = self.m_state_ref.m_session_info.m_session_type
        return bool(session_type and session_type.isRaceTypeSession())

    def onLapChange(self, old_lap_number: int) -> None:
        """
        Perform snapshot and projection updates for the given lap change.

        This method is triggered when a lap change is detected. It handles
        per-lap bookkeeping and projection logic for tyre wear and fuel usage.
        Flashbacks are handled separately, by onFlashback().

        Args:
            old_lap_number (int): The completed lap number.

        Behavior:
            - Can be safely called multiple times for the same lap. If data for the lap
            has already been captured, the method will skip processing.

        Operations performed:
            - **Per-Lap Bookkeeping**:
                - Car damage and car status packet copies.
                - Driver's track position at the end of the lap.
                - Top speed achieved during the lap.
                - Maximum safety car status encountered.
                - Tyre sets in use.

            - **Tyre Set History**:
                - Tyre set ID and wear (FL/FR/RL/RR) are recorded into the tyre set history for this lap.

            - **Tyre Wear Projection**:
                - Record tyre wear and racing status of current lap and recompute

            - **Fuel Usage Projection**:
                - Record fuel usage and racing status of current lap and recompute

            - **Cleanup for Next Lap**:
                - Resets temporary per-lap metrics like top speed and safety car status
                to prepare for the next lap.
        """

        # Regardless, always reset the power estimators
        self.m_car_info.resetPowerEstimators()

        # Must run before m_tel_rec.on_lap_change() below -- finalClassificationEventUpdater()
        # re-calls onLapChange() for the last lap at session end, which would otherwise
        # double-record that lap in the telemetry recorder too.
        if self.getLapSnapshot(old_lap_number):
            self.m_logger.debug("Driver %s - lap %d already in per_lap_snapshots", str(self), old_lap_number)
            return

        # skip zeroth lap
        if old_lap_number > 0:
            pit_in_lap, pit_out_lap = self._getPitLapFlags(old_lap_number)
            self.m_tel_rec.on_lap_change(LapMetadata(
                lap_number=old_lap_number,
                # lap_time_ms/valid are not known yet here, will be filled at export time from Session History pkt
                lap_time_ms=None,
                valid=False,
                pit_in_lap=pit_in_lap,
                pit_out_lap=pit_out_lap,
                **self._getLapMetadataFields(old_lap_number),
            ))

        # Store the snapshot data for the old lap
        self._completeLapSnapshot(old_lap_number)
        self._recordLapStart(old_lap_number + 1)

        self._startStintIfSetChangedUnseen(old_lap_number)

        # Add the tyre wear data into the tyre stint history
        tyre_set_key = self._getCurrentTyreSetKey()
        if old_lap_number and self.m_tyre_info.m_tyre_set_history_manager.length:
            wear = TyreWearPerLap.from_car_damage(
                self.m_packet_copies.m_packet_car_damage,
                lap_number=old_lap_number,
                is_racing_lap=self.m_driver_info.is_curr_lap_racing,
                desc=f"end of lap {old_lap_number} snapshot. {tyre_set_key}",
                weather_id=self.m_state_ref.m_session_info.curr_weather
            )
            self.m_tyre_info.m_tyre_set_history_manager.addTyreWear(wear)

        # Add the tyre wear data into the extrapolator
        if tyre_set_id := self._getCurrentTyreSetKey():
            self.m_tyre_info.m_tyre_wear_extrapolator.add(TyreWearPerLap.from_car_damage(
                self.m_packet_copies.m_packet_car_damage,
                lap_number=old_lap_number,
                is_racing_lap=self.m_driver_info.is_curr_lap_racing,
                desc=tyre_set_id,
                weather_id=self.m_state_ref.m_session_info.curr_weather
            ))

        # Fuel stuff
        if self.m_packet_copies.m_packet_car_status:
            lap_start = self.m_lap_start_snapshots.get(old_lap_number)
            fuel_at_start = lap_start.m_fuel_in_tank if lap_start else None
            self.m_car_info.m_fuel_rate_recommender.add(
                self.m_packet_copies.m_packet_car_status.m_fuelInTank,
                old_lap_number,
                self.m_driver_info.is_curr_lap_racing,
                desc=f"end of lap {old_lap_number} snapshot {tyre_set_key}",
                fuel_at_start=fuel_at_start
            )

        self._resetPerLapStats()
        self.m_logger.debug("Driver %s - lap %d added to per_lap_snapshots", str(self), old_lap_number)

    def _startStintIfSetChangedUnseen(self, old_lap_number: int) -> None:
        """Start the fitted set's stint on old_lap_number if the history doesn't have it, with no change pending.

        Args:
            old_lap_number (int): The lap that just ended
        """

        history = self.m_tyre_info.m_tyre_set_history_manager
        tyre_sets = self.m_packet_copies.m_packet_tyre_sets
        if not (old_lap_number and history.length and tyre_sets and not self.m_pending_tyre_change):
            return
        if tyre_sets.m_fittedIdx == history.getLastEntry().m_fitted_index:
            return

        # A flashback over the stop's lap drops the new set's stint, but the set stays fitted. The line can be crossed
        #   again before the tyre sets packet reports it, which would file its wear under the old stint.
        fitted_key = tyre_sets.getFittedTyreSetKey()
        self.m_logger.debug("Driver %s - lap %d ended on set %s, which has no stint. Starting it on this lap",
                            str(self), old_lap_number, fitted_key)
        self.onTyreSetChange(
            fitted_index=tyre_sets.m_fittedIdx,
            fitted_tyre_set_key=fitted_key,
            lap_number=old_lap_number,
            initial_tyre_wear=TyreWearPerLap.from_car_damage(
                self.m_packet_copies.m_packet_car_damage,
                lap_number=old_lap_number - 1,
                is_racing_lap=True,
                desc=f"tyre set change found at the line. key={fitted_key}",
                weather_id=self.m_state_ref.m_session_info.curr_weather
            ),
            detected_lap_num=old_lap_number + 1,
            detected_lap_time_ms=0)

    def _getPitLapFlags(self, lap_number: int) -> Tuple[bool, bool]:
        """(pit_in_lap, pit_out_lap) for lap_number, as it stands now: an in-lap ends in the pits, an out-lap
        begins in them. Without a snapshot of the previous lap, it isn't an out-lap."""
        previous = self.getLapSnapshot(lap_number - 1)
        return bool(self.m_lap_info.m_is_pitting), bool(previous and previous.m_in_pits)

    def _getMgukHarvLimitPerLapJ(self) -> Optional[float]:
        """The MGU-K harvest limit for the current lap in joules, None outside F1 (no ERS)"""
        formula = self.m_state_ref.m_session_info.m_formula
        if not formula or not formula.is_f1():
            return None
        if self.m_car_info.m_2026_regs:
            # The 2026 regs have a dynamic harv limit per lap
            # Varies on whether OT is available and per track as well
            return self.m_car_info.m_ers_harv_limit_per_lap_j
        # Pre 2026 cars had a fixed limit
        return CarStatusData.MAX_MGUK_HARV_PER_LAP

    def getLapSnapshot(self, lap_number: int) -> Optional[PerLapSnapshotEntry]:
        """A completed lap's snapshot. None if there isn't one, or if the lap is still in progress."""
        snapshot = self.m_per_lap_snapshots.get(lap_number)
        if snapshot and snapshot.m_completed:
            return snapshot
        return None

    def getLapTyreCompound(self, lap_number: int) -> Optional[VisualTyreCompound]:
        """The visual compound lap_number was driven on, the lap in progress included. None if it isn't known."""
        # Not getLapSnapshot(): the last lap is only completed by the final classification, up to 30 s after the line
        snapshot = self.m_per_lap_snapshots.get(lap_number)
        return snapshot.m_tyre_compound if snapshot else None

    def dropUnfinishedLapSnapshot(self) -> None:
        """Forget the lap in progress's snapshot. The next updateLapMetadata() starts a new one."""
        self.m_per_lap_snapshots = dict(self._getNextLapSnapshot())

    def _completeLapSnapshot(self, lap_number: int) -> None:
        """Complete lap_number's snapshot, with the car's state right now as the end of the lap"""
        snapshot = self.m_per_lap_snapshots.setdefault(lap_number, PerLapSnapshotEntry())
        if snapshot.m_ers_harv_limit_mguk_j is None:
            snapshot.m_ers_harv_limit_mguk_j = self._getMgukHarvLimitPerLapJ()
        snapshot.m_car_damage_packet = self.m_packet_copies.m_packet_car_damage
        snapshot.m_car_status_packet = self.m_packet_copies.m_packet_car_status
        snapshot.m_max_sc_status = self.m_driver_info.m_curr_lap_max_sc_status
        snapshot.m_tyre_sets_packet = self.m_packet_copies.m_packet_tyre_sets
        snapshot.m_track_position = self.m_driver_info.position
        snapshot.m_top_speed_kmph = self.m_lap_info.m_top_speed_kmph_this_lap
        snapshot.m_ers_deployed_j = self.m_car_info.m_curr_lap_ers_deployed_j
        snapshot.m_ers_harv_mguh_j = self.m_car_info.m_curr_lap_ers_harv_mguh_j
        snapshot.m_ers_harv_mguk_j = self.m_car_info.m_curr_lap_ers_harv_mguk_j
        snapshot.m_in_pits = bool(self.m_lap_info.m_is_pitting)
        snapshot.m_lap_start = self.m_lap_start_snapshots.get(lap_number)
        snapshot.m_completed = True

    def updateLapMetadata(self) -> None:
        """Fill in the current lap's metadata: the values that hold for the whole lap. Call after every packet that
        carries one. To add a value, add it to PerLapSnapshotEntry, here, and in _getLapMetadataFields()."""
        lap_number = self.m_lap_info.m_current_lap
        if lap_number is None:
            return
        if self.m_lap_info.m_curr_status == LapData.DriverStatus.IN_GARAGE:
            # It can report sector 2 in here, then leave on the same lap number, already locked
            return
        # The last value in sector 1 wins: it can still be the previous lap's just after the line. Locked from sector 2
        # on, since the next lap's can come before the line, or past the flag, where the sector goes back to 1
        lap = self.m_per_lap_snapshots.setdefault(lap_number, PerLapSnapshotEntry())
        sector = self.m_lap_info.m_curr_sector
        if sector is LapData.Sector.SECTOR2:
            lap.m_locked = True
        elif sector is LapData.Sector.SECTOR1 and not (lap.m_locked or lap.m_completed):
            lap.m_tyre_compound = self.m_tyre_info.tyre_vis_compound
            lap.m_tyre_actual_compound = self.m_tyre_info.tyre_act_compound
            lap.m_tyre_age = self.m_tyre_info.tyre_age
            lap.m_tyre_set_id = self._getCurrentTyreSetID()
            lap.m_ers_harv_limit_mguk_j = self._getMgukHarvLimitPerLapJ()
            lap.m_overtake_active = self.m_car_info.m_overtake_active if self.m_car_info.m_2026_regs else None

    def _getLapMetadataFields(self, lap_number: int) -> Dict[str, Any]:
        """lap_number's metadata, as LapMetadata fields. One not seen in sector 1 is the car's current one, except
        overtake mode, which is None."""
        lap = self.m_per_lap_snapshots.get(lap_number) or PerLapSnapshotEntry()
        tyres_seen = lap.m_tyre_compound is not None
        limit = lap.m_ers_harv_limit_mguk_j
        return {
            "tyre_compound": str(lap.m_tyre_compound) if tyres_seen else self._getCurrentTyreCompoundStr(),
            "tyre_laps": lap.m_tyre_age if tyres_seen else self._getCurrentTyreAgeLaps(),
            "ers_harvest_limit_j": limit if limit is not None else self._getMgukHarvLimitPerLapJ(),
            "overtake_active": lap.m_overtake_active,
        }

    def _recordLapStart(self, lap_number: int) -> None:
        """Record the car's state now as lap_number's start, once a car status packet has been seen"""
        if car_status := self.m_packet_copies.m_packet_car_status:
            self.m_lap_start_snapshots[lap_number] = LapStartSnapshot(m_fuel_in_tank=car_status.m_fuelInTank)

    def _resetPerLapStats(self) -> None:
        """Clear the stats accumulated over the lap, for the lap that starts now"""
        self.m_lap_info.m_top_speed_kmph_this_lap = None
        self.m_driver_info.m_curr_lap_max_sc_status = None
        self.m_car_info.onLapChange()
        self.dropUnfinishedLapSnapshot()

    def shouldCaptureZerothLapSnapshot(self, pkt_fmt: int) -> bool:
        """
        Checks if the zeroth lap snapshot should be captured.

        Returns:
            bool - True if the zeroth lap snapshot should be captured
        """

        return (
            self.m_lap_info.m_current_lap == 1 and
            self.isZerothLapSnapshotDataAvailable(pkt_fmt) and
            not self.isZerothLapSnapshotAlreadyCaptured()
        )

    def isZerothLapSnapshotDataAvailable(self, pkt_fmt: int) -> bool:
        """
        Checks if zeroth lap snapshot data is available.

        Args:
            pkt_fmt (int): Packet format

        Returns:
            bool - True if zeroth lap snapshot data is available
        """

        old_status = bool(
            self.m_packet_copies.m_packet_car_damage and
            self.m_packet_copies.m_packet_car_status and
            self.m_packet_copies.m_packet_tyre_sets and
            self.m_driver_info.position and
            (self.m_lap_info.m_top_speed_kmph_this_lap is not None) and
            (self.m_driver_info.m_curr_lap_max_sc_status is not None)
        )
        if pkt_fmt < 2026:
            return old_status
        # Car Telemetry 2 packet will be sent regardless of formula type
        return old_status and self.m_packet_copies.m_packet_car_telemetry_2

    def isZerothLapSnapshotAlreadyCaptured(self) -> bool:
        """
        Checks if zeroth lap snapshot data has already been captured

        Returns:
            bool - True if zeroth lap snapshot data is available
        """

        return bool(self.getLapSnapshot(0))

    def updateTyreSetData(self, fitted_index: int, track: TrackID) -> None:
        """Update the current tyre set in the history list, if required.
               NOTE: The tyre history is ignored if the player has disabled telemetry

        Args:
            fitted_index (int): The fitted tyre set index
            track (TrackID): The track ID enum
        """

        # If telemetry restrictions is none, that means participants packet has not yet arrived. it eventuall will
        # and we can process this then.
        # doing this because some fields in the player obj may be none and handling this is a mess
        # several none checks will be required to handle players that have disabled telemetry. not worth it
        if not self.m_driver_info.telemetry_setting:
            return

        # This can happen if tyre sets packets arrives before lap data packet
        fitted_tyre_set_key = self._getCurrentTyreSetKey()
        if self.m_lap_info.m_current_lap is not None:
            if not self.m_tyre_info.m_tyre_set_history_manager.length:
                if zeroth_lap_snapshot := self.getLapSnapshot(0):
                    if car_dmg_pkt := zeroth_lap_snapshot.m_car_damage_packet:
                        # Start of race, enter the tyre wear data along with starting value
                        initial_tyre_wear = TyreWearPerLap.from_car_damage(
                            car_dmg_pkt,
                            lap_number=0,
                            is_racing_lap=True,
                            desc=f"end of zeroth lap data point {fitted_tyre_set_key}",
                            weather_id=self.m_state_ref.m_session_info.curr_weather
                        )
                        entry = TyreSetHistoryEntry(
                            start_lap=self.m_lap_info.m_current_lap,
                            index=fitted_index,
                            tyre_set_key=fitted_tyre_set_key,
                            initial_tyre_wear=initial_tyre_wear,
                        )
                        self.m_tyre_info.m_tyre_set_history_manager.add(entry)
                    else:
                        self.m_logger.debug("Driver %s - zeroth lap snapshot available but no car damage packet. "
                                         "Hence clearing the zeroth lap snapshot to trigger it to happen again",
                                            str(self))
                        del self.m_per_lap_snapshots[0]

            elif fitted_index != self.m_tyre_info.m_tyre_set_history_manager.getLastEntry().m_fitted_index:
                # Tyre set change detected. It cannot be processed right away:
                #
                # The game's telemetry emitting task is periodic. It cycles through all types of packets, and
                #   sleeping between emits based on configured frequency
                # This means that even the following sequence of events is possible
                #       1. Car dmg pkt emitted (old tyre value)
                #       2. Tyre set change event emitted and processed (new tyre set, but old tyre wear value)
                #       3. Car dmg pkt emitted again (new tyre value)
                # Without delaying the tyre change event on our end, the new stint's extrapolator could be
                #   initialised on old tyre's wear value. This means the slope of the new stint's extrapolator
                #   could be negative, fully breaking the extrapolation logic
                # Simple fix - delay tyre change event until new car dmg pkt arrives. This will contain the new
                #   tyre's wear data
                #
                # On weird tracks (pit garage before the finish line), a race stop changes the set before lap
                #   completion, so the prev lap's tyre wear data could get lost. There, the lap change is awaited
                #   as well, and the last stint's final wear is rewritten on completion. Not outside races (below)
                # Track is always known here: tyre history only starts after a session packet has named it
                pending = self.m_pending_tyre_change
                if pending and pending.target_idx != fitted_index:
                    # The fitted set moved on before the previous change settled. Whether that is a
                    #   genuine second stop or a change whose awaited packets never arrived (driver
                    #   retired or disconnected), holding the stale one would suppress every later
                    #   change for the rest of the session. Re-arm on the set actually fitted now.
                    self.m_logger.debug("Driver %s - fitted set moved %d -> %d while a change was still "
                                        "pending. Re-arming on the current set",
                                        str(self), pending.target_idx, fitted_index)
                    pending = None

                if pending is None:
                    # An unknown track is treated as non weird
                    is_weird = F1Utils.isFinishLineAfterPitGarage(track)
                    session_type = self.m_state_ref.m_session_info.m_session_type
                    is_race = session_type is not None and session_type.isRaceTypeSession()
                    # Outside races the set changes in the garage, after the in lap was dropped: no lap to close out
                    stop_before_line = is_weird and is_race

                    # The weird-track lap wait exists so the rewrite happens after onLapChange has
                    #   closed out the old stint's final lap. If the line has already been crossed
                    #   since a tyre sets packet last confirmed the old set, that boundary is behind
                    #   us and waiting again would stall the change a full lap - long enough for
                    #   onLapChange to append a second entry, leaving the rewrite patching the wrong
                    #   lap and the new stint starting a lap late.
                    # This ordering is routine, not an edge case: the tyre sets packet is per-car
                    #   index cycled, so on a weird track (garage seconds before the line) the change
                    #   is often noticed only after the car has already crossed.
                    line_crossed_since_old_set_seen = (
                        self.m_current_set_last_seen_lap is not None and
                        self.m_current_set_last_seen_lap < self.m_lap_info.m_current_lap
                    )
                    self.m_pending_tyre_change = PendingTyreChange(
                        is_stop_before_line=stop_before_line,
                        awaiting_lap_change=stop_before_line and not line_crossed_since_old_set_seen,
                        target_idx=fitted_index,
                        detected_lap_num=self.m_lap_info.m_current_lap,
                        detected_lap_time_ms=self.m_lap_info.m_curr_lap_ms,
                    )
                    self.m_logger.debug("Driver %s - lap %d tyre set change detected. Registering for delayed "
                                        "handling. weird=%s race=%s line already crossed=%s", str(self),
                                        self.m_lap_info.m_current_lap, is_weird, is_race,
                                        line_crossed_since_old_set_seen)

            else:
                # Same set still fitted. Remember the lap, so that when a change is eventually
                # detected we can tell whether the finish line has been crossed since.
                self.m_current_set_last_seen_lap = self.m_lap_info.m_current_lap

    def onTyreSetChange(self, fitted_index: int, fitted_tyre_set_key: str, lap_number: int,
                        initial_tyre_wear: TyreWearPerLap, detected_lap_num: int,
                        detected_lap_time_ms: int) -> None:
        """Update the tyre set history list, if required.

        Args:
            fitted_index (int): The fitted tyre set index
            fitted_tyre_set_key (str): The fitted tyre set key
            lap_number (int): The lap number
            initial_tyre_wear (TyreWearPerLap): The initial tyre wear
            detected_lap_num (int): Lap the set was first seen fitted on
            detected_lap_time_ms (int): Lap timer when the set was first seen fitted
        """

        entry = TyreSetHistoryEntry(
                                    start_lap=lap_number,
                                    index=fitted_index,
                                    tyre_set_key=fitted_tyre_set_key,
                                    initial_tyre_wear=initial_tyre_wear,
                                    detected_lap_num=detected_lap_num,
                                    detected_lap_time_ms=detected_lap_time_ms,
        )
        self.m_tyre_info.m_tyre_set_history_manager.add(entry)

        # Tyre set change detected. clear the extrapolation data
        self.m_tyre_info.m_tyre_wear_extrapolator.clear()
        self.m_tyre_info.m_tyre_wear_extrapolator.add(initial_tyre_wear)

        # Race control message - needs an old set to change from, so at least 2 history entries
        history = self.m_tyre_info.m_tyre_set_history_manager
        tyre_sets_packet = self.m_packet_copies.m_packet_tyre_sets
        if history.length < 2 or not tyre_sets_packet:
            return

        # The new set was just added, so it is the last entry and the old set the one before it
        new_index = history.getLastEntry().m_fitted_index
        old_index = history.getEntry(index=-2).m_fitted_index
        new_set = tyre_sets_packet.getTyreSet(new_index)
        old_set = tyre_sets_packet.getTyreSet(old_index)
        if not (new_set and old_set):
            return

        self.m_logger.debug("Driver %s - tyre set change detected. old tyre set: %s, new tyre set: %s",
                            str(self), str(old_set), str(new_set))
        self.m_race_ctrl.add_message(TyreChangeRaceControlMessage(
            timestamp=time.time(),
            driver_index=self.m_index,
            lap_number=lap_number,
            old_tyre_compound=str(old_set.m_visualTyreCompound),
            old_tyre_index=old_index,
            new_tyre_compound=str(new_set.m_visualTyreCompound),
            new_tyre_index=new_index,
            frame_id=self.m_state_ref.m_overall_frame,
            car_laps=[lap_number]))

    def processPittingStatus(self, lap_data: LapData) -> None:
        """Process the pit status data

        Args:
            lap_data (LapData): The lap data
        """

        curr_is_pitting = lap_data.m_pitStatus.isInPits()
        if not self.m_lap_info.m_is_pitting and curr_is_pitting:
            # entering pits
            self.m_logger.debug("Driver %s - entering pits.", str(self))
            self.m_race_ctrl.add_message(DriverPittingRaceCtrlMsg(
                timestamp=time.time(),
                driver_index=self.m_index,
                lap_number=lap_data.m_currentLapNum,
                frame_id=self.m_state_ref.m_overall_frame,
                car_laps=[lap_data.m_currentLapNum]))
        elif self.m_lap_info.m_is_pitting and not curr_is_pitting:
            # leaving pits
            self.m_logger.debug("Driver %s - leaving pits.", str(self))

        self.m_lap_info.m_is_pitting = curr_is_pitting
        self.m_pit_info.m_num_stops = lap_data.m_numPitStops

        self.m_pit_info.m_pit_lane_timer_active = lap_data.m_pitLaneTimerActive
        self.m_pit_info.m_pit_lane_timer_ms = lap_data.m_pitLaneTimeInLaneInMS

    def _getDelayedTyreChangeDataWeird(self) -> Optional[TyreWearPerLap]:
        """Get the initial tyre wear data for the delayed tyre set change handling"""
        idx, max_wear_sample = self.m_tyre_info.tyre_wear.get_max_average_with_index()
        if not max_wear_sample:
            self.m_logger.warning("Driver %s - unable to process delayed tyre set "
                                  "change since initial wear data is unavailable", str(self))
            return None

        # Copy before mutating. get_max_average_with_index() hands back the live instance still
        #   held in the rolling buffer, and the caller goes on to store this object into the stint
        #   history - leaving one mutable object with two owners. A later tyre change that picked
        #   the same sample as its max would then silently rewrite an already recorded stint entry.
        initial_tyre_wear = replace(max_wear_sample, lap_number=self.m_lap_info.m_current_lap - 1)
        self.m_logger.debug("Driver %s - delayed tyre set change. initial tyre wear data: %s. index: %s",
                            str(self), str(initial_tyre_wear), idx)
        return initial_tyre_wear

    def notifyLapChanged(self) -> None:
        """Notify that this driver's lap counter has moved on. Completes a pending tyre change if it was the last
        thing being awaited"""

        if pending := self.m_pending_tyre_change:
            pending.awaiting_lap_change = False
            self._completePendingTyreChangeIfReady()

    def notifyCarDamageUpdated(self) -> None:
        """Notify that a new car damage packet has been applied to this driver. Completes a pending tyre change if
        it was the last thing being awaited"""

        if pending := self.m_pending_tyre_change:
            pending.awaiting_car_dmg = False
            self._completePendingTyreChangeIfReady()

    def _completePendingTyreChangeIfReady(self) -> None:
        """Process the pending tyre set change, if every awaited packet has arrived"""

        pending = self.m_pending_tyre_change
        if not pending.is_ready:
            return
        self.m_pending_tyre_change = None

        self.m_logger.debug("Driver %s - processing delayed tyre set change. stop before line: %s",
                            str(self), pending.is_stop_before_line)
        fitted_tyre_set_key = self.m_packet_copies.m_packet_tyre_sets.getFittedTyreSetKey()

        if pending.is_stop_before_line:
            # The tyre change landed before lap completion, so overwrite the end of the last stint's wear history
            # with the old tyre's final value before the new stint is started
            if last_stint_max_wear := self._getDelayedTyreChangeDataWeird():
                last_stint_max_wear.desc = f"Delayed tyre set change weird. old tyre val. key={fitted_tyre_set_key}"
                self.m_tyre_info.m_tyre_set_history_manager.overwriteTyreWear(last_stint_max_wear, stint_index=-1)

        initial_tyre_wear = TyreWearPerLap.from_car_damage(
            self.m_packet_copies.m_packet_car_damage,
            lap_number=self.m_lap_info.m_current_lap-1, # -1 because this is the end of last lap value
            is_racing_lap=True,
            desc=f"tyre set change detected. key={str(fitted_tyre_set_key)}",
            weather_id=self.m_state_ref.m_session_info.curr_weather
        )
        self.onTyreSetChange(
            fitted_index=self.m_packet_copies.m_packet_tyre_sets.m_fittedIdx,
            fitted_tyre_set_key=fitted_tyre_set_key,
            lap_number=self.m_lap_info.m_current_lap,
            initial_tyre_wear=initial_tyre_wear,
            detected_lap_num=pending.detected_lap_num,
            detected_lap_time_ms=pending.detected_lap_time_ms,
        )
        self.m_logger.debug("Driver %s - completed processing delayed tyre set change. New tyre wear: [%s]. "
                            "History: [%s]", str(self), str(initial_tyre_wear),
                            str(self.m_tyre_info.m_tyre_set_history_manager))

    def _getCurrentTyreCompoundStr(self) -> str:
        """Get the current tyre compound for pngt export. "" if not yet known (e.g. no
        car status packet received yet), never the literal string "None" -- tyre_vis_compound
        is Optional and str(None) == "None" would otherwise leak into the exported lap.

        Returns:
            str: The tyre compound, or "" if unknown
        """
        compound = self.m_tyre_info.tyre_vis_compound
        return str(compound) if compound is not None else ""

    def _getCurrentTyreAgeLaps(self) -> int:
        """Get the current tyre set's age in laps for pngt export. 0 if not yet known (e.g. no
        car status packet received yet).

        Returns:
            int: The tyre age in laps, or 0 if unknown
        """
        age = self.m_tyre_info.tyre_age
        return age if age is not None else 0

    def _getCurrentTyreSetKey(self) -> Optional[str]:
        """Get the unique ID key for the currently equipped tyre set

        Returns:
            Optional[str]: The tyre set key
        """

        return self.m_packet_copies.m_packet_tyre_sets.getFittedTyreSetKey() \
            if self.m_packet_copies.m_packet_tyre_sets else None

    def _getCurrentTyreSetID(self) -> Optional[int]:
        """Get the ID/index for the currently equipped tyre set

        Returns:
            Optional[int]: The tyre set ID
        """

        return self.m_packet_copies.m_packet_tyre_sets.m_fittedIdx if self.m_packet_copies.m_packet_tyre_sets else None

    def _getNextLapSnapshot(self) -> Iterator[Tuple[int, PerLapSnapshotEntry]]:
        """Yields (lap number, snapshot) for each completed lap in chronological order."""
        for lap_number in sorted(self.m_per_lap_snapshots):
            if snapshot := self.getLapSnapshot(lap_number):
                yield lap_number, snapshot

    def getTyreSetInfoAtLap(self, lap_num: Optional[int] = None) -> Optional[TyreSetInfo]:
        """Get the tyre set the specified lap was driven on. If that isn't known, the current set for the current lap,
        or the one fitted at the end of a completed lap.

        Args:
            lap_num (Optional[int]): The lap number. If None, uses current lap number

        Returns:
            Optional[TyreSetInfo]: The tyre set info. None if data not found or invalid lap num
        """

        if self.m_lap_info.m_current_lap is None:
            return None

        if lap_num is None:
            lap_num = self.m_lap_info.m_current_lap

        lap = self.m_per_lap_snapshots.get(lap_num)
        if lap and lap.m_tyre_compound is not None:
            return TyreSetInfo(
                actual_tyre_compound=lap.m_tyre_actual_compound,
                visual_tyre_compound=lap.m_tyre_compound,
                tyre_set_id=lap.m_tyre_set_id,
                tyre_age_laps=lap.m_tyre_age
            )

        if lap_num == self.m_lap_info.m_current_lap and self.m_packet_copies.m_packet_car_status:
            return TyreSetInfo(
                actual_tyre_compound=self.m_packet_copies.m_packet_car_status.m_actualTyreCompound,
                visual_tyre_compound=self.m_packet_copies.m_packet_car_status.m_visualTyreCompound,
                tyre_set_id=self._getCurrentTyreSetID(),
                tyre_age_laps=self.m_packet_copies.m_packet_car_status.m_tyresAgeLaps
            )
        snapshot_at_lap = self.getLapSnapshot(lap_num)
        if (lap_num < self.m_lap_info.m_current_lap) and snapshot_at_lap:
            snapshot_car_status   = snapshot_at_lap.m_car_status_packet
            snapshot_tyre_sets    = snapshot_at_lap.m_tyre_sets_packet
            if not snapshot_car_status or not snapshot_tyre_sets:
                return None
            return TyreSetInfo(
                actual_tyre_compound=snapshot_car_status.m_actualTyreCompound,
                visual_tyre_compound=snapshot_car_status.m_visualTyreCompound,
                tyre_set_id=snapshot_tyre_sets.m_fittedIdx,
                tyre_age_laps=snapshot_car_status.m_tyresAgeLaps
            )

        return None

    def getCollisionStatsJSON(self) -> Dict[str, Any]:
        """Get the collision stats JSON.

        Returns:
            Dict[str, Any]: Collision stats JSON
        """

        collision_analyzer = CollisionAnalyzer(
            input_mode=CollisionAnalyzerMode.INPUT_MODE_LIST_COLLISION_RECORDS,
            input_data=self.m_collision_records)
        return collision_analyzer.toJSON()

    def getFuelStatsJSON(self) -> Dict[str, Any]:
        """Get the fuel stats JSON.

        Returns:
            Dict[str, Any]: Fuel stats JSON
        """

        if self.m_packet_copies.m_packet_car_status:
            return {
                "fuel-capacity" : self.m_packet_copies.m_packet_car_status.m_fuelCapacity,
                "fuel-mix" : str(self.m_packet_copies.m_packet_car_status.m_fuelMix),
                "fuel-remaining-laps" : self.m_packet_copies.m_packet_car_status.m_fuelRemainingLaps,
                "fuel-in-tank" : self.m_packet_copies.m_packet_car_status.m_fuelInTank,
                "curr-fuel-rate" :self.m_car_info.m_fuel_rate_recommender.curr_fuel_rate,
                "last-lap-fuel-used" : self.m_car_info.m_fuel_rate_recommender.fuel_used_last_lap,
                "target-fuel-rate-average" : self.m_car_info.m_fuel_rate_recommender.target_fuel_rate,
                "target-fuel-rate-next-lap" : self.m_car_info.m_fuel_rate_recommender.target_next_lap_fuel_usage,
                "surplus-laps-png" : self.m_car_info.m_fuel_rate_recommender.surplus_laps,
                "surplus-laps-game" : self.m_packet_copies.m_packet_car_status.m_fuelRemainingLaps,
            }

        return {
            "fuel-capacity" : 0.0,
            "fuel-mix" : 0,
            "fuel-remaining-laps" : 0.0,
            "fuel-in-tank" : 0.0,
            "curr-fuel-rate" : 0.0,
            "last-lap-fuel-used" : 0.0,
            "target-fuel-rate-average" : 0.0,
            "target-fuel-rate-next-lap" : 0.0,
            "surplus-laps-png" : 0.0,
            "surplus-laps-game" : 0.0,
        }

    def getPitInfoJSON(self) -> Dict[str, Any]:
        """Get the pit info JSON.

        Returns:
            Dict[str, Any]: Pit info JSON
        """
        return self.m_pit_info.toJSON()

    def getPositionHistoryJSON(self) -> Dict[str, Any]:
        """Get the position history JSON.

        Returns:
            Dict[str, Any]: Position history JSON
        """
        if self.m_position_history:
            history = [
                {"lap-number": lap, "position": position}
                for lap, position in sorted(self.m_position_history.items())
            ]
        else:
            history = [
                {"lap-number": lap, "position": snapshot.m_track_position}
                for lap, snapshot in self._getNextLapSnapshot()
            ]

        return {
            "name": self.m_driver_info.name,
            "team": self.m_driver_info.team,
            "driver-number": self.m_driver_info.driver_number,
            "driver-position-history": history,
        }

    def getSpeedTrapRecordJSON(self) -> Dict[str, Any]:
        """Get the speed trap record JSON.

        Returns:
            Dict[str, Any]: Speed trap record JSON
        """

        return {
            "name": self.m_driver_info.name,
            "team": self.m_driver_info.team,
            "driver-number": self.m_driver_info.driver_number,
            "speed-trap-record-kmph": self.m_lap_info.m_speed_trap_record,
        }

    def getTyreStintHistoryJSON(self) -> Dict[str, Any]:
        """Get the tyre stint history JSON.

        Returns:
            Dict[str, Any]: Tyre stint history JSON
        """

        return {
            "name": self.m_driver_info.name,
            "team": self.m_driver_info.team,
            "telemetry-settings" : str(self.m_driver_info.telemetry_setting),
            "driver-number": self.m_driver_info.driver_number,
            "index": self.m_index,
            "delta-to-leader" : self.m_lap_info.m_delta_to_leader,
            "position" : self.m_driver_info.position,
            "tyre-stint-history": self._getTyreSetHistoryJSON(include_wear_history=False),
        }

    def getTyreStintHistoryJSONv2(self) -> Dict[str, Any]:
        """Get the tyre stint history JSON.

        Returns:
            Dict[str, Any]: Tyre stint history JSON
        """

        return {
            "name": self.m_driver_info.name,
            "team": self.m_driver_info.team,
            "telemetry-settings" : str(self.m_driver_info.telemetry_setting),
            "driver-number": self.m_driver_info.driver_number,
            "index": self.m_index,
            "delta-to-leader" : self.m_lap_info.m_delta_to_leader,
            "race-time" : self.m_lap_info.m_total_race_time,
            "result-status" : self.m_driver_info.m_dnf_status_code,
            "position" : self.m_driver_info.position,
            "grid-position" : self.m_driver_info.grid_position,
            "tyre-stint-history": self._getTyreSetHistoryJSON(include_wear_history=False),
        }

    def get2026RegsInfoJSON(self) -> Dict[str, Any]:
        """Get the 2026 regulations info JSON.

        Returns:
            Dict[str, Any]: 2026 regulations info JSON
        """

        return {
            "2026-regs-enabled": bool(self.m_car_info.m_2026_regs),
            "active-aero-mode": str(self.m_car_info.m_active_aero_mode),
            "active-aero-avlb": self.m_car_info.m_active_aero_avlb,
            "active-aero-dist": self.m_car_info.m_active_aero_dist,
            "overtake-avlb": self.m_car_info.m_overtake_avlb,
            "overtake-active": self.m_car_info.m_overtake_active,
            "overtake-dist": self.m_car_info.m_overtake_dist,
            "harv-limit-j": self.m_car_info.m_ers_harv_limit_per_lap_j,
        }

    def updateLapDataPacketCopy(self, lap_data: LapData, full_lap_distance: int) -> None:
        """Add to the warning/penalty history if required and update the lap data packet copy

        Args:
            lap_data (LapData): The incoming lap data packet
            full_lap_distance (int): The distance of the entire lap in metres
        """

        # Update the history and packet copy
        self.m_warning_penalty_history.update(lap_data, full_lap_distance, self.m_packet_copies.m_packet_lap_data)
        self.m_packet_copies.m_packet_lap_data = lap_data

    def getSectorStatus(self,
                        sector_1_best_ms: Optional[int],
                        sector_2_best_ms: Optional[int],
                        sector_3_best_ms: Optional[int],
                        for_best_lap: bool) -> List[Optional[int]]:

        """
        Determine sector status for either best or last lap.

        Args:
            sector_1_best_ms: Best sector 1 time in milliseconds
            sector_2_best_ms: Best sector 2 time in milliseconds
            sector_3_best_ms: Best sector 3 time in milliseconds
            for_best_lap: Whether to analyze best lap or last lap

        Returns:
            List of sector statuses (purple, green, yellow, invalid, or NA)
        """
        default_val = [
            F1Utils.SECTOR_STATUS_NA,
            F1Utils.SECTOR_STATUS_NA,
            F1Utils.SECTOR_STATUS_NA
        ]

        # Validate input/reference data
        if (not self.m_lap_info.m_pb_s1_ms or
            not self.m_lap_info.m_pb_s2_ms or
            not self.m_lap_info.m_pb_s3_ms or
            not sector_1_best_ms or
            not sector_2_best_ms or
            not sector_3_best_ms):
            return default_val

        # Validate driver's data. For best/last lap, all relevant fields must be present
        if for_best_lap and not self.m_lap_info.m_best_lap_obj:
            return default_val
        if not self.m_lap_info.m_last_lap_obj:
            return default_val

        # Select lap object
        lap_obj = self.m_lap_info.m_best_lap_obj if for_best_lap else self.m_lap_info.m_last_lap_obj
        if not lap_obj:
            return default_val

        return [
            self._get_sector_status(
                sector_time=lap_obj.s1TimeMS,
                sector_best_ms=sector_1_best_ms,
                is_personal_best_sector_lap=(lap_obj.s1TimeMS == self.m_lap_info.m_pb_s1_ms),
                sector_valid_flag=lap_obj.isSector1Valid()),
            self._get_sector_status(
                sector_time=lap_obj.s2TimeMS,
                sector_best_ms=sector_2_best_ms,
                is_personal_best_sector_lap=(lap_obj.s2TimeMS == self.m_lap_info.m_pb_s2_ms),
                sector_valid_flag=lap_obj.isSector2Valid()),
            self._get_sector_status(
                sector_time=lap_obj.s3TimeMS,
                sector_best_ms=sector_3_best_ms,
                is_personal_best_sector_lap=(lap_obj.s3TimeMS == self.m_lap_info.m_pb_s3_ms),
                sector_valid_flag=lap_obj.isSector3Valid()),
        ] if lap_obj else default_val

    def getCurrLapSectorStatus(self, s1_best_ms: int, s2_best_ms: int) -> list[Optional[int]]:
        """
        Determine sector status for the current lap.

        Note:
            - Sector 3 is not considered because once it's finished, the lap becomes
            the last lap, not the current lap. Hence, its status is always N/A.
            - A finished sector is N/A until this car's session history has its time.

        Args:
            s1_best_ms: Best sector 1 time in milliseconds
            s2_best_ms: Best sector 2 time in milliseconds

        Returns:
            List of sector statuses (purple, green, yellow, invalid, or N/A)
        """

        # If lap hasn't started or still in sector 1
        if not self.m_lap_info.m_curr_lap_ms or self.m_lap_info.m_curr_sector == LapData.Sector.SECTOR1:
            return [
                F1Utils.SECTOR_STATUS_NA,
                F1Utils.SECTOR_STATUS_NA,
                F1Utils.SECTOR_STATUS_NA,
            ]

        # The bests come from the session history too, so before it arrives a new best would look like a slow sector
        history_s1_ms, history_s2_ms = self._getCurrLapHistorySectorTimes()

        # Calculate S1 status (needed for both SECTOR2 and SECTOR3)
        s1_status = F1Utils.SECTOR_STATUS_NA
        if self.m_lap_info.m_curr_lap_s1_ms and self.m_lap_info.m_curr_lap_s1_ms == history_s1_ms:
            s1_status = self._get_sector_status(
                sector_time=self.m_lap_info.m_curr_lap_s1_ms,
                sector_best_ms=s1_best_ms,
                is_personal_best_sector_lap=(self.m_lap_info.m_curr_lap_s1_ms == self.m_lap_info.m_pb_s1_ms),
                sector_valid_flag=not self.m_lap_info.m_curr_lap_invalid
            )

        # Sector 2 is ongoing
        if self.m_lap_info.m_curr_sector == LapData.Sector.SECTOR2:
            return [s1_status, F1Utils.SECTOR_STATUS_NA, F1Utils.SECTOR_STATUS_NA]

        # Sector 3 (final sector) is ongoing
        s2_status = F1Utils.SECTOR_STATUS_NA
        if self.m_lap_info.m_curr_lap_s2_ms and self.m_lap_info.m_curr_lap_s2_ms == history_s2_ms:
            s2_status = self._get_sector_status(
                sector_time=self.m_lap_info.m_curr_lap_s2_ms,
                sector_best_ms=s2_best_ms,
                is_personal_best_sector_lap=(self.m_lap_info.m_curr_lap_s2_ms == self.m_lap_info.m_pb_s2_ms),
                sector_valid_flag=not self.m_lap_info.m_curr_lap_invalid
            )
        return [s1_status, s2_status, F1Utils.SECTOR_STATUS_NA]

    def _getCurrLapHistorySectorTimes(self) -> Tuple[Optional[int], Optional[int]]:
        """The current lap's S1 and S2 times in ms from the latest session history. 0 for a sector it has as
        unfinished, None if it doesn't have the lap."""
        history = self.m_packet_copies.m_packet_session_history
        lap_num = self.m_lap_info.m_current_lap
        if not history or not lap_num or lap_num > len(history.m_lapHistoryData):
            return None, None
        lap = history.m_lapHistoryData[lap_num - 1]
        return lap.s1TimeMS, lap.s2TimeMS

    def _get_sector_status(
        self,
        sector_time: int,
        sector_best_ms: int,
        is_personal_best_sector_lap: bool,
        sector_valid_flag: bool
    ) -> int:
        """
        Determine the status of a single sector.

        Args:
            sector_time: Time of the current sector
            sector_best_ms: Best time for the sector
            is_personal_best_sector_lap: Whether this is the best lap for this sector
            sector_valid_flag: Whether the sector is valid

        Returns:
            Sector status (purple, green, yellow, invalid)
        """
        if sector_time == sector_best_ms:
            # Session best
            return F1Utils.SECTOR_STATUS_PURPLE
        if is_personal_best_sector_lap:
            # Personal best
            return F1Utils.SECTOR_STATUS_GREEN
        if not sector_valid_flag:
            # Invalidated
            return F1Utils.SECTOR_STATUS_INVALID
        # Meh sector
        return F1Utils.SECTOR_STATUS_YELLOW

    def processPositionsHistoryUpdate(self, packet: PacketLapPositionsData, position_history: List[int]) -> None:
        """Merge a lap positions packet into the position history, keyed by lap index.

        Args:
            packet (PacketLapPositionsData): The incoming lap positions packet
            position_history (List[int]): The position history
        """

        for offset, position in enumerate(position_history):
            if position: # 0 = no record for this lap
                self.m_position_history[packet.m_lapStart + offset] = position

    def addCarDamageRaceCtrlMsg(self, car_damage: CarDamageData) -> None:
        """Add race control messages for car damage changes

        Args:
            car_damage (CarDamageData): The car damage data
        """

        prev_damage = self.m_packet_copies.m_packet_car_damage
        if not prev_damage:
            return

        changed_fields = prev_damage.diff_fields(
            car_damage,
            self.CAR_DMG_RACE_CTRL_MSG_INTERESTED_FIELDS
        )

        wing_change_emitted = False

        for field, diff in changed_fields.items():
            old = diff["old_value"]
            new = diff["new_value"]

            # ------------------------------------------------------------------
            # Case 1: Damage increased - always report
            # ------------------------------------------------------------------
            if new > old:
                msg = CarDamageRaceControlMessage(
                    timestamp=time.time(),
                    driver_index=self.m_index,
                    lap_number=self.m_lap_info.m_current_lap,
                    damaged_part=field,
                    old_value=old,
                    new_value=new,
                    frame_id=self.m_state_ref.m_overall_frame,
                    car_laps=[self.m_lap_info.m_current_lap]
                )
                if self.m_packet_copies.m_packet_lap_data:
                    _lap_data = self.m_packet_copies.m_packet_lap_data
                    msg.lap_distance = _lap_data.m_lapDistance
                    msg.segment_info = self.m_state_ref._lookup_segment_info(msg.lap_distance)
                    msg.sector = str(_lap_data.m_sector)
                self.m_race_ctrl.add_message(msg)

                self.m_logger.debug(
                    "Driver %s - %s damage increased %s - %s. Added CAR_DAMAGE message",
                    str(self), field, old, new
                )
                continue

            # ------------------------------------------------------------------
            # Case 2: Wing damage reset to 0 - wing change (only once)
            # ------------------------------------------------------------------
            if new == 0 and old > 0:
                if not wing_change_emitted:
                    msg = WingChangeRaceCtrlMsg(
                        timestamp=time.time(),
                        driver_index=self.m_index,
                        lap_number=self.m_lap_info.m_current_lap,
                        frame_id=self.m_state_ref.m_overall_frame,
                        car_laps=[self.m_lap_info.m_current_lap]
                    )
                    self.m_race_ctrl.add_message(msg)
                    wing_change_emitted = True

                    self.m_logger.debug(
                        "Driver %s - %s reset %s - 0. Added WING_CHANGE message",
                        str(self), field, old
                    )
                else:
                    self.m_logger.debug(
                        "Driver %s - %s reset %s - 0. Wing change already handled",
                        str(self), field, old
                    )
                continue

            # ------------------------------------------------------------------
            # Case 3: Damage decreased but not to zero (unexpected)
            # ------------------------------------------------------------------
            if new < old:
                self.m_logger.warning(
                    "Driver %s - unexpected damage decrease for %s: %s - %s",
                    str(self), field, old, new
                )

    def updateLastCornerStatsTracker(self, track_id: TrackID, lap_dist: float) -> None:
        """Update the last corner stats tracker

        Args:
            track_id (TrackID): The track ID
            lap_dist (float): The lap distance
        """

        if pkt := self.m_packet_copies.m_packet_car_telemetry:
            self.m_last_corner_tracker.update(TelemetrySample(
                circuit_num=track_id.value,
                circuit_pos_m=lap_dist,
                speed_kmph=pkt.m_speed
            ))

    def addTelemetrySnapshot(self, frame_id: int):
        """Record the snapshot at this point

        Args:
            frame_id (int): Frame ID
        """
        if self.m_lap_info.m_curr_status == LapData.DriverStatus.IN_GARAGE:
            # No driving here, and the lap distance is the garage spot (positive on frame 0, negative after)
            return
        if self._isRace() and (self.m_lap_info.m_current_lap == self.m_lap_info.m_skipped_to_lap):
            # Simulated, not driven. The recorder's timer check misses it if the cut-off lap has no samples yet, or
            # only one at the line
            return
        session_type = self.m_state_ref.m_session_info.m_session_type
        if session_type and session_type.isTimeTrialTypeSession() and not self.m_lap_info.m_curr_lap_ms:
            # A restart sends no event: it zeroes the timer and puts the car back before the line, on the same lap.
            # Not for races, where the game zeroes the AI cars' timers at the end of their last lap
            self.m_tel_rec.discard_in_progress_lap()
            return

        car_status_pkt = self.m_packet_copies.m_packet_car_status
        car_telemetry_pkt = self.m_packet_copies.m_packet_car_telemetry
        motion_pkt = self.m_packet_copies.m_packet_motion
        # A copy newer than this LAP_DATA is from before a flashback; its own frame's copies come after it
        if self.m_packet_copies.has_copy_newer_than(frame_id):
            copies = self.m_packet_copies
            self.m_logger.debug("Driver %s - skipping telemetry snapshot on frame %d, copies are newer "
                                "(telemetry %s, status %s, motion %s)", str(self), frame_id,
                                copies.m_car_telemetry_frame, copies.m_car_status_frame, copies.m_motion_frame)
            return
        tyre_wear = self.m_tyre_info.tyre_wear.latest
        ers_store_energy_j = car_status_pkt.m_ersStoreEnergy if car_status_pkt else None
        surface_temps = self.m_tyre_info.getSurfaceTempsJSON()
        inner_temps = self.m_tyre_info.getInnerTempsJSON()

        raw_lap_distance = self.m_lap_info.m_lap_dist_raw

        snapshot = TelemetrySnapshot(
            # Raw, not wrapped: pngt treats negative samples as before the line (out lap)
            lap_distance=raw_lap_distance,
            lap_time_ms=self.m_lap_info.m_curr_lap_ms,
            # Not the frame_id argument, which goes back in a flashback
            frame_id=self.m_state_ref.m_overall_frame,

            throttle=(car_telemetry_pkt.m_throttle*100.0 if car_telemetry_pkt else None),
            brake=(car_telemetry_pkt.m_brake*100.0 if car_telemetry_pkt else None),
            steering=(car_telemetry_pkt.m_steer*100.0 if car_telemetry_pkt else None),

            speed=(car_telemetry_pkt.m_speed if car_telemetry_pkt else None),
            gear=(car_telemetry_pkt.m_gear if car_telemetry_pkt else None),
            engine_rpm=(car_telemetry_pkt.m_engineRPM if car_telemetry_pkt else None),

            ers_deploy_mode=(car_status_pkt.m_ersDeployMode.value if car_status_pkt else None),
            ers_store_energy_j=ers_store_energy_j,
            ers_store_energy_perc=((ers_store_energy_j / CarStatusData.MAX_ERS_STORE_ENERGY) * 100.0) \
                if ers_store_energy_j is not None else None,
            ers_deployed_j=(car_status_pkt.m_ersDeployedThisLap if car_status_pkt else None),
            ers_harvested_mguk_j=(car_status_pkt.m_ersHarvestedThisLapMGUK if car_status_pkt else None),
            ers_harvested_mguh_j=(car_status_pkt.m_ersHarvestedThisLapMGUH if car_status_pkt else None),

            tyre_wear_fl=tyre_wear.fl_tyre_wear if tyre_wear else None,
            tyre_wear_fr=tyre_wear.fr_tyre_wear if tyre_wear else None,
            tyre_wear_rl=tyre_wear.rl_tyre_wear if tyre_wear else None,
            tyre_wear_rr=tyre_wear.rr_tyre_wear if tyre_wear else None,

            tyre_surface_temp_fl=surface_temps["fl"] if surface_temps else None,
            tyre_surface_temp_fr=surface_temps["fr"] if surface_temps else None,
            tyre_surface_temp_rl=surface_temps["rl"] if surface_temps else None,
            tyre_surface_temp_rr=surface_temps["rr"] if surface_temps else None,
            tyre_inner_temp_fl=inner_temps["fl"] if inner_temps else None,
            tyre_inner_temp_fr=inner_temps["fr"] if inner_temps else None,
            tyre_inner_temp_rl=inner_temps["rl"] if inner_temps else None,
            tyre_inner_temp_rr=inner_temps["rr"] if inner_temps else None,
            tyre_pressure_fl=(car_telemetry_pkt.m_tyresPressure[F1Utils.INDEX_FRONT_LEFT] if car_telemetry_pkt else None),
            tyre_pressure_fr=(car_telemetry_pkt.m_tyresPressure[F1Utils.INDEX_FRONT_RIGHT] if car_telemetry_pkt else None),
            tyre_pressure_rl=(car_telemetry_pkt.m_tyresPressure[F1Utils.INDEX_REAR_LEFT] if car_telemetry_pkt else None),
            tyre_pressure_rr=(car_telemetry_pkt.m_tyresPressure[F1Utils.INDEX_REAR_RIGHT] if car_telemetry_pkt else None),
            surface_type_fl=(car_telemetry_pkt.m_surfaceType[F1Utils.INDEX_FRONT_LEFT].raw_value if car_telemetry_pkt else None),
            surface_type_fr=(car_telemetry_pkt.m_surfaceType[F1Utils.INDEX_FRONT_RIGHT].raw_value if car_telemetry_pkt else None),
            surface_type_rl=(car_telemetry_pkt.m_surfaceType[F1Utils.INDEX_REAR_LEFT].raw_value if car_telemetry_pkt else None),
            surface_type_rr=(car_telemetry_pkt.m_surfaceType[F1Utils.INDEX_REAR_RIGHT].raw_value if car_telemetry_pkt else None),

            motion_pos_x=(motion_pkt.m_worldPositionX if motion_pkt else None),
            motion_pos_y=(motion_pkt.m_worldPositionY if motion_pkt else None),
            motion_pos_z=(motion_pkt.m_worldPositionZ if motion_pkt else None),
            motion_yaw=(motion_pkt.m_yaw if motion_pkt else None),
        )
        self.m_tel_rec.update(snapshot, self.m_lap_info.m_current_lap)

    @staticmethod
    def _sectorEndsMs(hist_lap) -> Optional[Tuple[int, int]]:
        """Elapsed time at the end of sectors 1 and 2, or None if the splits are missing or
        cannot be real (a partial lap copies a sector into its lap time)."""
        sector1 = hist_lap.m_sector1TimeInMS + hist_lap.m_sector1TimeMinutes * 60000
        sector2 = hist_lap.m_sector2TimeInMS + hist_lap.m_sector2TimeMinutes * 60000
        if sector1 > 0 and sector2 > 0 and sector1 + sector2 < hist_lap.m_lapTimeInMS:
            return (sector1, sector1 + sector2)
        return None

    def _withCurrentLapDetails(self, metadata: LapMetadata) -> LapMetadata:
        """The lap in progress's metadata with its own values and its pit flags as they are now"""
        pit_in_lap, pit_out_lap = self._getPitLapFlags(metadata.lap_number)
        return replace(
            metadata,
            # Unfinished: one still in the pit lane it began in hasn't ended there
            pit_in_lap=pit_in_lap and not pit_out_lap,
            pit_out_lap=pit_out_lap,
            **self._getLapMetadataFields(metadata.lap_number),
        )

    def exportTelemetry(self) -> DriverExportData:
        """Exports recorded telemetry, reconciling lap_time_ms/valid against Session
        History (onLapChange() can't know either -- only Session History reports them)
        and filling the in-progress lap's tyre/pit facts from current state, or from
        m_cut_off_lap (the recorder has only telemetry samples). A completed
        lap with no matching Session History entry yet is left unreconciled."""
        export = self.m_tel_rec.export()

        completed_laps = export.completed_laps
        history = self.m_packet_copies.m_packet_session_history
        if history is not None:
            lap_history = history.m_lapHistoryData[:history.m_numLaps]
            reconciled_laps = []
            for lap in completed_laps:
                idx = lap.metadata.lap_number - 1
                if 0 <= idx < len(lap_history):
                    hist_lap = lap_history[idx]
                    reconciled_laps.append(CompletedLap(
                        metadata=replace(
                            lap.metadata,
                            lap_time_ms=hist_lap.m_lapTimeInMS or None,
                            valid=hist_lap.isLapValid(),
                            sector_ends_ms=self._sectorEndsMs(hist_lap),
                        ),
                        telemetry=lap.telemetry,
                    ))
                else:
                    reconciled_laps.append(lap)
            completed_laps = reconciled_laps

        in_progress_lap = export.in_progress_lap
        if in_progress_lap is not None:
            in_progress_lap = CompletedLap(
                metadata=self.m_cut_off_lap or self._withCurrentLapDetails(in_progress_lap.metadata),
                telemetry=in_progress_lap.telemetry,
            )

        return DriverExportData(
            driver_index=export.driver_index,
            completed_laps=completed_laps,
            in_progress_lap=in_progress_lap,
        )

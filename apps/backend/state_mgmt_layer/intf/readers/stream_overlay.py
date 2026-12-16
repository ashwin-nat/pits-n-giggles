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

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

from typing import Any, Dict, List, Optional

from apps.backend.state_mgmt_layer.data_per_driver import DataPerDriver
from apps.backend.state_mgmt_layer.session_state import SessionState
from lib.f1_types import CarStatusData

from ..base import BaseAPI
from .helpers.lap_time_history import LapTimeHistory

# ------------------------- API - CLASSES ------------------------------------------------------------------------------

class StreamOverlayData(BaseAPI):
    """
    Player telemetry overlay update class.
    """

    def __init__(self,
                 session_state: SessionState,
                 export_hud_data: bool = False,
                 export_pu_data: bool = False) -> None:
        """Initialse the member variables by fetching necessary data from the data store

        Args:
            session_state (SessionState): Handle to the session state data structure
            export_hud_data (bool, optional): Whether to include the HUD data in the output JSON. Defaults to False.
            export_pu_data (bool, optional): Whether to include the power unit data in the
        """

        self.m_export_hud_data          = export_hud_data
        self.m_export_pu_data          = export_pu_data
        self.m_track_temp               = session_state.m_session_info.m_track_temp
        self.m_air_temp                 = session_state.m_session_info.m_air_temp
        self.m_weather_forecast_samples = session_state.m_session_info.m_weather_forecast_samples
        if self.m_weather_forecast_samples is None:
            self.m_weather_forecast_samples = []
        self.m_circuit                  = session_state.m_session_info.m_track
        self.m_circuit_len              = session_state.m_session_info.m_track_len
        self.m_total_laps               = session_state.m_session_info.m_total_laps
        self.m_game_year                = session_state.m_session_info.m_game_year
        self.m_packet_format            = session_state.m_session_info.m_packet_format
        self.m_formula_type             = session_state.m_session_info.m_formula
        self.m_session_type             = session_state.m_session_info.m_session_type
        self.m_pit_speed_limit          = session_state.m_session_info.m_pit_speed_limit

        self.m_next_pit_window          = session_state.m_ideal_pit_stop_window
        self.m_fastest_lap_ms           = \
            session_state.m_driver_data[session_state.m_fastest_index].m_lap_info.m_best_lap_ms if \
                session_state.m_fastest_index is not None else None
        self.m_fastest_s1_ms            = session_state.m_fastest_s1_ms
        self.m_fastest_s2_ms            = session_state.m_fastest_s2_ms
        self.m_fastest_s3_ms            = session_state.m_fastest_s3_ms
        self.m_ref_index = session_state.ref_index
        self.m_ref_obj = (
            session_state.m_driver_data[self.m_ref_index]
            if self.m_ref_index is not None and 0 <= self.m_ref_index < len(session_state.m_driver_data)
            else None
        )
        player_position = self.m_ref_obj.m_driver_info.position if self.m_ref_obj else None
        prev_data = session_state.getDriverInfoByPosition(player_position - 1) if player_position else None
        next_data = session_state.getDriverInfoByPosition(player_position + 1) if player_position else None

        self.__initCarTelemetry()
        self.__initLapTimes()
        self.__initTyreSets()
        self.__initPenalties()
        self.__initGForce()
        self.__initPaceComparison(prev_data, next_data)
        self.__initMotion(session_state.m_driver_data)
        self.__init2026Fields()

    def __initCarTelemetry(self) -> None:
        """Prepares the car telemetry data.
        """

        fields = {
            "throttle": ("m_throttle", 100),
            "brake": ("m_brake", 100),
            "steering": ("m_steer", 100),
            "rev-lights-percent": ("m_revLightsPercent", 1),   # no *100
        }

        telemetry = None
        if self.m_ref_obj:
            telemetry = self.m_ref_obj.m_packet_copies.m_packet_car_telemetry

        self.m_car_telemetry = {
            key: (getattr(telemetry, attr) * scale if telemetry else 0)
            for key, (attr, scale) in fields.items()
        }
        # Lets the HUD tell a fresh sample from a repeat of the last packet
        self.m_car_telemetry["frame-id"] = \
            self.m_ref_obj.m_packet_copies.m_car_telemetry_frame if self.m_ref_obj else None

    def __initLapTimes(self) -> None:
        """Prepares the player's lap history data.
        """

        self.m_curr_lap: Optional[int] = self.m_ref_obj.m_lap_info.m_current_lap if self.m_ref_obj else None
        self.m_lap_time_history: LapTimeHistory = LapTimeHistory(
            self.m_ref_obj, self.m_fastest_lap_ms, self.m_fastest_s1_ms, self.m_fastest_s2_ms, self.m_fastest_s3_ms)
        self.m_speed_trap_record: Optional[float] = self.m_ref_obj.m_packet_copies.m_packet_lap_data.m_speedTrapFastestSpeed \
            if self.m_ref_obj and self.m_ref_obj.m_packet_copies.m_packet_lap_data else None

    def __initTyreSets(self) -> None:
        """Prepares the player's tyre sets data.
        """

        if self.m_ref_obj:
            self.m_tyre_sets_pkt = self.m_ref_obj.m_packet_copies.m_packet_tyre_sets
        else:
            self.m_tyre_sets_pkt = None

    def __initPenalties(self) -> None:
        """Prepares the player's penalties data.
        """

        if self.m_ref_obj and self.m_ref_obj.m_packet_copies.m_packet_lap_data:
            self.m_penalties = self.m_ref_obj.m_packet_copies.m_packet_lap_data.m_penalties
            self.m_total_warnings = self.m_ref_obj.m_packet_copies.m_packet_lap_data.m_totalWarnings
            self.m_corner_cutting_warnings = self.m_ref_obj.m_packet_copies.m_packet_lap_data.m_cornerCuttingWarnings
            self.m_num_dt = self.m_ref_obj.m_packet_copies.m_packet_lap_data.m_numUnservedDriveThroughPens
            self.m_num_sg = self.m_ref_obj.m_packet_copies.m_packet_lap_data.m_numUnservedStopGoPens
            self.m_num_collisions = len(self.m_ref_obj.m_collision_records)
        else:
            self.m_penalties = 0
            self.m_total_warnings = 0
            self.m_corner_cutting_warnings = 0
            self.m_num_dt = 0
            self.m_num_sg = 0
            self.m_num_collisions = 0

    def __initGForce(self) -> None:
        """Prepares the player's g-force data.
        """

        if self.m_ref_obj and self.m_ref_obj.m_packet_copies.m_packet_motion:
            self.m_g_force_lat = self.m_ref_obj.m_packet_copies.m_packet_motion.m_gForceLateral
            self.m_g_force_vert = self.m_ref_obj.m_packet_copies.m_packet_motion.m_gForceVertical
            self.m_g_force_long = self.m_ref_obj.m_packet_copies.m_packet_motion.m_gForceLongitudinal
        else:
            self.m_g_force_lat = 0.0
            self.m_g_force_vert = 0.0
            self.m_g_force_long = 0.0

    def __initPaceComparison(self,
                             prev_data: Optional[DataPerDriver],
                             next_data: Optional[DataPerDriver]) -> None:
        """Prepares the player's pace comparison data.

        Args:
            prev_data (Optional[TelData.DataPerDriver]): The previous driver's DataPerDriver object (may be None)
            next_data (Optional[TelData.DataPerDriver]): The next driver's DataPerDriver object (may be None)
        """
        self.m_pace_comp_json = {
            "player" : {
                "name" : None,
                "lap-ms" : None,
                "sector-1-ms" : None,
                "sector-2-ms" : None,
                "sector-3-ms" : None,
                "ers" : {
                    "ers-percent": None,
                    "ers-mode" : None,
                    "ers-harvested-by-mguk-this-lap" : None,
                    "ers-deployed-this-lap" : None,
                },
            },
            "prev" : {
                "name" : None,
                "lap-ms" : None,
                "sector-1-ms" : None,
                "sector-2-ms" : None,
                "sector-3-ms" : None,
                "ers" : {
                    "ers-percent": None,
                    "ers-mode" : None,
                    "ers-harvested-by-mguk-this-lap" : None,
                    "ers-deployed-this-lap" : None,
                },
            },
            "next" : {
                "name" : None,
                "lap-ms" : None,
                "sector-1-ms" : None,
                "sector-2-ms" : None,
                "sector-3-ms" : None,
                "ers" : {
                    "ers-percent": None,
                    "ers-mode" : None,
                    "ers-harvested-by-mguk-this-lap" : None,
                    "ers-deployed-this-lap" : None,
                },
            }
        }
        if not self.m_ref_obj:
            return

        self.__populatePaceCompDataForDriver(self.m_pace_comp_json["player"], self.m_ref_obj)
        self.__populatePaceCompDataForDriver(self.m_pace_comp_json["prev"], prev_data)
        self.__populatePaceCompDataForDriver(self.m_pace_comp_json["next"], next_data)

    def __initMotion(self, drivers_data: List[DataPerDriver]) -> None:
        """Prepares and updates the motion/position data of all cars"""
        self.m_motion_json = [
            {
                "name": driver.m_driver_info.name,
                "team": str(driver.m_driver_info.team),
                "track-position": driver.m_driver_info.position,
                "index": driver.m_index,
                "motion": (
                    driver.m_packet_copies.m_packet_motion.toJSON()
                        if driver.m_packet_copies.m_packet_motion
                        else None
                ),
                "ers" : {
                    "ers-percent" : self._getValueOrDefaultValue(driver.m_car_info.m_ers_perc),
                    "ers-mode" : self._getValueOrDefaultValue(str(driver.m_packet_copies.m_packet_car_status.m_ersDeployMode)
                                                    if driver.m_packet_copies.m_packet_car_status else None),
                    "ers-harvested-by-mguk-this-lap" : (((driver.m_packet_copies.m_packet_car_status.m_ersHarvestedThisLapMGUK
                                                    if driver.m_packet_copies.m_packet_car_status else 0.0) /
                                                        CarStatusData.MAX_ERS_STORE_ENERGY) * 100.0),
                    "ers-deployed-this-lap" : ((driver.m_packet_copies.m_packet_car_status.m_ersDeployedThisLap
                                            if driver.m_packet_copies.m_packet_car_status else 0.0) /
                                                CarStatusData.MAX_ERS_STORE_ENERGY) * 100.0
                }
            }
            for driver in drivers_data
            if driver and driver.is_valid
        ]

    def __init2026Fields(self) -> None:
        """Prepares the 2026-specific fields (e.g., ERS harvest limit per lap)"""
        if self.m_ref_obj:
            self.m_2026_regs_json = self.m_ref_obj.get2026RegsInfoJSON()
        else:
            self.m_2026_regs_json = {
                "2026-regs-enabled": False,
                "active-aero-mode": False,
                "active-aero-avlb": False,
                "active-aero-dist": 0,
                "overtake-avlb": False,
                "overtake-active": False,
                "overtake-dist": 0,
                "harv-limit-j": 0.0,
            }

    def __populatePaceCompDataForDriver(self,
                                        json_dict: Dict[str, any],
                                        driver_obj: Optional[DataPerDriver]) -> None:
        """Populates the player's pace comparison data.

        Args:
            json_dict (Dict[str, any]): The JSON dict to populate
            driver_obj (Optional[TelData.DataPerDriver]): The driver's DataPerDriver object (may be None)
        """

        if not driver_obj:
            return
        json_dict["name"] = driver_obj.m_driver_info.name
        json_dict["lap-ms"] = driver_obj.m_lap_info.m_last_lap_ms
        last_lap_obj = driver_obj.m_packet_copies.m_packet_session_history.getLastLapData() if driver_obj.m_packet_copies.m_packet_session_history else None
        if last_lap_obj:
            json_dict["sector-1-ms"] = last_lap_obj.m_sector1TimeInMS
            json_dict["sector-2-ms"] = last_lap_obj.m_sector2TimeInMS
            json_dict["sector-3-ms"] = last_lap_obj.m_sector3TimeInMS
        json_dict["ers"] = {
            "ers-percent" : self._getValueOrDefaultValue(driver_obj.m_car_info.m_ers_perc),
            "ers-mode" : self._getValueOrDefaultValue(str(driver_obj.m_packet_copies.m_packet_car_status.m_ersDeployMode)
                                            if driver_obj.m_packet_copies.m_packet_car_status else None),
            "ers-harvested-by-mguk-this-lap" : (((driver_obj.m_packet_copies.m_packet_car_status.m_ersHarvestedThisLapMGUK
                                            if driver_obj.m_packet_copies.m_packet_car_status else 0.0) /
                                                CarStatusData.MAX_ERS_STORE_ENERGY) * 100.0),
            "ers-deployed-this-lap" : ((driver_obj.m_packet_copies.m_packet_car_status.m_ersDeployedThisLap
                                    if driver_obj.m_packet_copies.m_packet_car_status else 0.0) /
                                        CarStatusData.MAX_ERS_STORE_ENERGY) * 100.0
        }

    def _getHudData(self) -> Dict[str, Any]:
        """Get HUD data."""
        if not self.m_export_hud_data:
            return {}
        car_status = self.m_ref_obj.m_packet_copies.m_packet_car_status if self.m_ref_obj else None
        pit_limiter = car_status.m_pitLimiterStatus if car_status else False
        dflt_data = {
            "throttle" : None,
            "brake" : None,
            "rev-lights" : None,
            "rpm" : None,
            "gear" : None,
            "speed-kmph" : None,
            "drs-enabled" : None,
            "drs-available" : None,
            "drs-distance" : None,
            "ers-harv-mguk" : None,
            "ers-harv-mguh" : None,
            "ers-deployed" : None,
            "ers-remaining" : None,
            "ers-mode" : None,
            "tl-warns" : None,
            "circuit-position" : None,
            "lap-distance-raw" : None,
            "curr-lap-ms" : None,
            "sector" : None,
            "circuit-length" : self.m_circuit_len,
            "pit-limiter-enabled" : pit_limiter,
            "in-pit-lane" : False,
        }

        if not self.m_ref_obj or \
            not self.m_ref_obj.m_packet_copies.m_packet_car_status or \
            not self.m_ref_obj.m_packet_copies.m_packet_car_telemetry or \
            not self.m_ref_obj.m_packet_copies.m_packet_lap_data:
            return dflt_data

        car_status = self.m_ref_obj.m_packet_copies.m_packet_car_status
        car_telemetry = self.m_ref_obj.m_packet_copies.m_packet_car_telemetry
        lap_data = self.m_ref_obj.m_packet_copies.m_packet_lap_data

        # Wrap lap distance onto the track length so it always represents
        # a valid position on the circuit [0, track_length).
        #
        # Why:
        # - m_lapDistance can be negative before crossing the start/finish line
        #   (e.g., formation laps, safety car starts).
        # - It can also go below -track_length if multiple laps occur before
        #   the race officially starts.
        # - Using modulo treats the track as a loop and correctly maps any
        #   value (positive or negative) to a position on the circuit.
        #
        # Example:
        #   track_length = 5300
        #   -120   -> 5180
        #   -5400  -> 5200
        #
        if self.m_circuit_len: # TODO: do we need this if check? we have sector info directly
            dist = self.m_ref_obj.m_lap_info.m_lap_dist_wrapped
            sector = str(lap_data.m_sector)
        else:
            dist = None
            sector = None

        return {
            "throttle" : car_telemetry.m_throttle,
            "brake" : car_telemetry.m_brake,
            "rev-lights" : car_telemetry.m_revLightsPercent,
            "rpm" : car_telemetry.m_engineRPM,
            "gear" : car_telemetry.m_gear,
            "speed-kmph" : car_telemetry.m_speed,
            "drs-enabled" : car_telemetry.m_drs,
            "drs-available" : car_status.m_drsAllowed,
            "drs-distance" : car_status.m_drsActivationDistance,
            "ers-harv-mguk" : car_status.m_ersHarvestedThisLapMGUK,
            "ers-harv-mguh" : car_status.m_ersHarvestedThisLapMGUH,
            "ers-deployed" : car_status.m_ersDeployedThisLap,
            "ers-remaining" : car_status.m_ersStoreEnergy,
            "ers-mode" : str(car_status.m_ersDeployMode),
            "circuit-position" : dist,
            "lap-distance-raw" : self.m_ref_obj.m_lap_info.m_lap_dist_raw,
            "curr-lap-ms" : self.m_ref_obj.m_lap_info.m_curr_lap_ms,
            "sector" : sector,
            "circuit-length" : self.m_circuit_len, # TODO: can we get rid of this? segments db has this info
            "pit-limiter-enabled" : pit_limiter,
            "in-pit-lane" : lap_data.m_pitStatus.isInPits(),
        }

    def _getPUData(self) -> Dict[str, Any]:
        """Get power unit data."""
        if not self.m_export_pu_data:
            return {}

        if self.m_ref_obj:
            car_status = self.m_ref_obj.m_packet_copies.m_packet_car_status
            car_telemetry = self.m_ref_obj.m_packet_copies.m_packet_car_telemetry
            harv_power_mguk, harv_power_mguh = self.m_ref_obj.m_car_info.getPowerEstimates()
        else:
            car_status = None
            car_telemetry = None
            harv_power_mguk = 0.0
            harv_power_mguh = 0.0

        return {
            "ice-power-output-w" : car_status.m_enginePowerICE if car_status else 0.0,
            "mguk-power-output-w" : car_status.m_enginePowerMGUK if car_status else 0.0,
            "ice-temp-c" : car_telemetry.m_engineTemperature if car_telemetry else 0, # temp is int
            "mguk-harv-power-w" : harv_power_mguk,
            "mguh-harv-power-w" : harv_power_mguh,
        }

    def _getLastCornerStatsData(self) -> Dict[str, Any]:
        """Get last corner stats data."""
        if not self.m_ref_obj:
            return {}

        return self.m_ref_obj.m_last_corner_tracker.stats().to_dict()

    def toJSON(self, stream_overlay_start_sample_data: Optional[bool] = False) -> Dict[str, Any]:
        """Dump this object into JSON

        Args:
            stream_overlay_start_sample_data (Optional[bool], optional): Whether to include the start sample data

        Returns:
            Dict[str, Any]: The JSON dump
        """

        ret = {
            "f1-packet-format" : self.m_packet_format,
            "event-type" : str(self.m_session_type),
            "formula-type" : str(self.m_formula_type),
            "show-sample-data-at-start": stream_overlay_start_sample_data,
            "circuit-enum-name" : self.m_circuit.name if self.m_circuit else None,
            "circuit-enum-value" : self.m_circuit.value if self.m_circuit else None,
            "ref-index": self.m_ref_index,
            "weather-forecast-samples": [
                {
                    "time-offset": sample.m_timeOffset,
                    "weather": str(sample.m_weather),
                    "rain-probability": sample.m_rainPercentage
                } for sample in self.m_weather_forecast_samples
            ],
            "lap-time-history" : self.m_lap_time_history.toJSON(),
            "car-telemetry" : self.m_car_telemetry,
            "tyre-sets" : self.m_tyre_sets_pkt.toJSON() if self.m_tyre_sets_pkt else None,
            "penalties-and-stats" : {
                "time-penalties": self.m_penalties,
                "total-warnings": self.m_total_warnings,
                "corner-cutting-warnings": self.m_corner_cutting_warnings,
                "unserved-drive-through-pens": self.m_num_dt,
                "unserved-stop-go-pens": self.m_num_sg,
                "num-collisions" : self.m_num_collisions,
                "speed-trap-record": self.m_speed_trap_record,
                "circuit" : str(self.m_circuit),
                "track-temperature": self.m_track_temp,
                "air-temperature": self.m_air_temp,
                "pit-speed-limit": self.m_pit_speed_limit,
            },
            "g-force": {
                "lat": self.m_g_force_lat,
                "vert": self.m_g_force_vert,
                "long": self.m_g_force_long
            },
            "pace-comparison" : self.m_pace_comp_json,
            "motion" : self.m_motion_json,
            "2026-regs-info" : self.m_2026_regs_json,
            "last-corner-stats" : self._getLastCornerStatsData()
        }

        if self.m_export_hud_data:
            ret["hud"] = self._getHudData()
        if self.m_export_pu_data:
            ret["power-unit"] = self._getPUData()
        return ret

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

from dataclasses import dataclass
from typing import Any, Dict, Optional

from lib.f1_types import (CarDamageData, CarStatusData, PacketTyreSetsData,
                          SafetyCarType)

# -------------------------------------- GLOBALS -----------------------------------------------------------------------

# -------------------------------------- CLASS DEFINITIONS -------------------------------------------------------------

@dataclass(slots=True)
class LapStartSnapshot:
    """
    The car's state when a lap started at the line. After a practice garage visit that is the timed lap's start, not
    the previous lap's end. To track something else from the lap start, add a field here and to toJSON().

    Attributes:
        m_fuel_in_tank (float): Fuel in the tank in kg
    """

    m_fuel_in_tank: float

    def toJSON(self) -> Dict[str, Any]:
        """Dump this object into JSON"""
        return {
            "fuel-in-tank" : self.m_fuel_in_tank,
        }

class PerLapSnapshotEntry:
    """
    Class that captures one lap's snapshot data

    Attributes:
        m_car_damage_packet (CarDamageData): The Car damage packet
        m_car_status_packet (CarStatusData): The Car Status packet
        m_track_position (int): The lap's track position
        m_tyre_sets_packet (Optional[PacketTyreSetsData]): The Tyre Sets packet
        m_max_sc_status (PacketSessionData.SafetyCarStatus): The lap's maximum safety car status value
        m_top_speed_kmph (float): The lap's top speed in kmph
        m_in_pits (bool): Whether the lap ended in the pits
        m_lap_start (Optional[LapStartSnapshot]): The car's state when the lap started at the line, None if not seen
        m_overtake_active (Optional[bool]): Whether the lap had overtake mode, None if unknown
    """

    def __init__(self,
        car_damage : CarDamageData,
        car_status : CarStatusData,
        max_sc_status  : SafetyCarType,
        tyre_sets  : PacketTyreSetsData,
        track_position: int,
        top_speed_kmph: int,
        ers_harv_mguh_j: float,
        ers_harv_mguk_j: float,
        ers_deployed_j: float,
        ers_harv_limit_mguk_j: Optional[float],
        in_pits: bool,
        lap_start: Optional[LapStartSnapshot],
        overtake_active: Optional[bool] = None
        ):
        """Init the snapshot entry object

        Args:
            car_damage (CarDamageData): The Car damage packet
            car_status (CarStatusData): The Car Status packet
            max_sc_status (PacketSessionData.SafetyCarStatus): The lap's maximum safety car status value
            tyre_sets (PacketTyreSetsData): The Tyre Sets packet
            track_position (int): The lap's track position
            top_speed_kmph (float): The lap's top speed in kmph
            ers_harv_mguh_j (float): The lap's total ERS energy harvested by MGU-H in joules
            ers_harv_mguk_j (float): The lap's total ERS energy harvested by MGU-K in joules
            ers_deployed_j (float): The lap's total ERS energy deployed in joules
            ers_harv_limit_mguk_j (Optional[float]): The lap's MGU-K harvest limit in joules, None outside F1.
                    May change per lap in 2026 regs, fixed in older regs
            in_pits (bool): Whether the lap ended in the pits
            lap_start (Optional[LapStartSnapshot]): The car's state when the lap started at the line
            overtake_active (Optional[bool]): Whether the lap had overtake mode
        """

        self.m_car_damage_packet: CarDamageData = car_damage
        self.m_car_status_packet: CarStatusData = car_status
        self.m_max_sc_status: SafetyCarType = max_sc_status
        self.m_tyre_sets_packet: PacketTyreSetsData = tyre_sets
        self.m_track_position: int = track_position
        self.m_top_speed_kmph: float = top_speed_kmph
        self.m_ers_harv_mguh_j: float = ers_harv_mguh_j
        self.m_ers_harv_mguk_j: float = ers_harv_mguk_j
        self.m_ers_deployed_j: float = ers_deployed_j
        self.m_ers_harv_limit_mguk_j: Optional[float] = ers_harv_limit_mguk_j
        self.m_in_pits: bool = in_pits
        self.m_lap_start: Optional[LapStartSnapshot] = lap_start
        self.m_overtake_active: Optional[bool] = overtake_active

    def toJSON(self, lap_number : int) -> Dict[str, Any]:
        """Dump this object into JSON

        Args:
            lap_number (int): The lap number corresponding to this history item

        Returns:
            Dict[str, Any]: The JSON dump
        """

        return {
            "lap-number" : lap_number,
            "car-damage-data" : self.m_car_damage_packet.toJSON() if self.m_car_damage_packet else None,
            "car-status-data" : self.m_car_status_packet.toJSON() if self.m_car_status_packet else None,
            "lap-start" : self.m_lap_start.toJSON() if self.m_lap_start else None,
            "max-safety-car-status" : str(self.m_max_sc_status) if self.m_max_sc_status else None,
            "tyre-sets-data" : self.m_tyre_sets_packet.toJSON() if self.m_tyre_sets_packet else None,
            "track-position" : self.m_track_position or None,
            "top-speed-kmph" : self.m_top_speed_kmph,
            "ers-stats" : {
                "ers-harv-mguh-j" : self.m_ers_harv_mguh_j,
                "ers-harv-mguk-j" : self.m_ers_harv_mguk_j,
                "ers-deployed-j" : self.m_ers_deployed_j,
                "ers-harv-limit-mguk-j" : self.m_ers_harv_limit_mguk_j,
            },
        }

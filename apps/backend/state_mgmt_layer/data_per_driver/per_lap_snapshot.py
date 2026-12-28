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

from lib.f1_types import (ActualTyreCompound, CarDamageData, CarStatusData,
                          PacketTyreSetsData, SafetyCarType,
                          VisualTyreCompound)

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

@dataclass(slots=True)
class PerLapSnapshotEntry:
    """
    One lap's data. It starts empty when the lap does. The lap's own values are filled in while it is driven, by
    DataPerDriver.updateLapMetadata(). The rest is the car's state at the end of the lap.

    Attributes:
        m_tyre_compound (Optional[VisualTyreCompound]): The lap's own: the visual compound it was driven on
        m_tyre_actual_compound (Optional[ActualTyreCompound]): The lap's own: that set's actual compound
        m_tyre_age (Optional[int]): The lap's own: that set's age in laps
        m_tyre_set_id (Optional[int]): The lap's own: that set's index, None if no TYRE_SETS was seen by then
        m_ers_harv_limit_mguk_j (Optional[float]): The lap's own: its MGU-K harvest limit in joules, None outside F1.
                    May change per lap in 2026 regs, fixed in older regs
        m_overtake_active (Optional[bool]): The lap's own: whether it had overtake mode, None if unknown
        m_locked (bool): Whether the lap's own values are final
        m_completed (bool): Whether the lap has ended. Until then, the end-of-lap data below isn't this lap's
        m_car_damage_packet (Optional[CarDamageData]): The Car damage packet
        m_car_status_packet (Optional[CarStatusData]): The Car Status packet. It can hold the next stint's tyres
        m_max_sc_status (Optional[SafetyCarType]): The lap's maximum safety car status value
        m_tyre_sets_packet (Optional[PacketTyreSetsData]): The Tyre Sets packet
        m_track_position (Optional[int]): The lap's track position
        m_top_speed_kmph (Optional[float]): The lap's top speed in kmph
        m_ers_harv_mguh_j (Optional[float]): The lap's total ERS energy harvested by MGU-H in joules
        m_ers_harv_mguk_j (Optional[float]): The lap's total ERS energy harvested by MGU-K in joules
        m_ers_deployed_j (Optional[float]): The lap's total ERS energy deployed in joules
        m_in_pits (bool): Whether the lap ended in the pits
        m_lap_start (Optional[LapStartSnapshot]): The car's state when the lap started at the line, None if not seen
    """

    m_tyre_compound: Optional[VisualTyreCompound] = None
    m_tyre_actual_compound: Optional[ActualTyreCompound] = None
    m_tyre_age: Optional[int] = None
    m_tyre_set_id: Optional[int] = None
    m_ers_harv_limit_mguk_j: Optional[float] = None
    m_overtake_active: Optional[bool] = None
    m_locked: bool = False
    m_completed: bool = False

    m_car_damage_packet: Optional[CarDamageData] = None
    m_car_status_packet: Optional[CarStatusData] = None
    m_max_sc_status: Optional[SafetyCarType] = None
    m_tyre_sets_packet: Optional[PacketTyreSetsData] = None
    m_track_position: Optional[int] = None
    m_top_speed_kmph: Optional[float] = None
    m_ers_harv_mguh_j: Optional[float] = None
    m_ers_harv_mguk_j: Optional[float] = None
    m_ers_deployed_j: Optional[float] = None
    m_in_pits: bool = False
    m_lap_start: Optional[LapStartSnapshot] = None

    def _getCarStatusJSON(self) -> Optional[Dict[str, Any]]:
        """The car status at the end of the lap, with the lap's own tyres if they are known"""
        if not self.m_car_status_packet:
            return None
        car_status = self.m_car_status_packet.toJSON()
        if self.m_tyre_compound is not None:
            # The packet can already have the next stint's tyres, or the next lap's age
            car_status["visual-tyre-compound"] = str(self.m_tyre_compound)
            car_status["actual-tyre-compound"] = str(self.m_tyre_actual_compound)
            car_status["tyres-age-laps"] = self.m_tyre_age
        return car_status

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
            "car-status-data" : self._getCarStatusJSON(),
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

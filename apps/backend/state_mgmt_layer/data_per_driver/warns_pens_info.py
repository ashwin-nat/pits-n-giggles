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

from enum import Enum, auto
from operator import attrgetter
from typing import Any, Callable, Dict, List, Optional

from lib.f1_types import LapData

# -------------------------------------- GLOBALS -----------------------------------------------------------------------

# -------------------------------------- CLASS DEFINITIONS -------------------------------------------------------------

class WarningPenaltyEntry:
    """
    Class that captures one warning/penalty entry
    """
    class EntryType(Enum):
        """
        Enum representing the type of warning/penalty entry
        """

        CORNER_CUTTING_WARNING = auto()
        DT_PENALTY = auto()
        SG_PENALTY = auto()
        OTHER_WARNING = auto()
        TIME_PENALTY = auto()

        def __str__(self) -> str:
            """
            Get the name of the entry type

            Returns:
                str: The name of the entry type
            """
            return self.name.replace('_', ' ').title()

    def __init__(self,
                    entry_type: EntryType,
                    old_value: int,
                    new_value: int,
                    lap_num: int,
                    sector_number: int,
                    distance_from_start: float,
                    lap_progress_percent: float) -> None:

        """
        Init the warning/penalty entry

        Args:
            entry_type (EntryType): The entry type
            old_value (int): The old value of the entry
            new_value (int): The new value of the entry
            lap_number (int): The lap number
            sector_number (int): The sector number
            distance_from_start (float): The distance from start
            lap_progress_percent (float): The lap progress percent
        """

        assert old_value != new_value
        self.m_entry_type: WarningPenaltyEntry.EntryType = entry_type
        self.m_old_value: int = old_value
        self.m_new_value: int = new_value
        self.m_lap_number: int = lap_num
        self.m_sector_number: int = sector_number
        self.m_distance_from_start: float = distance_from_start
        self.m_lap_progress_percent: float = lap_progress_percent

    def toJSON(self) -> Dict[str, Any]:
        """
        Dump this object into JSON

        Returns:
            Dict[str, Any]: The JSON dump
        """
        return {
            "entry-type" : str(self.m_entry_type),
            "old-value" : self.m_old_value,
            "new-value" : self.m_new_value,
            "lap-number" : self.m_lap_number,
            "sector-number" : str(self.m_sector_number),
            "distance-from-start" : self.m_distance_from_start,
            "lap-progress-percent" : self.m_lap_progress_percent
        }

    def __repr__(self) -> str:
        """Return the string representation of this object

        Returns:
            str: string representation of this object
        """
        return  f"entry_type: {self.m_entry_type} " \
                f"new_value: {self.m_new_value} " \
                f"lap: {self.m_lap_number} " \
                f"sector: {self.m_sector_number}"

    def __str__(self) -> str:
        """Return the string representation of this object

        Returns:
            str: string representation of this object
        """
        return self.__repr__()

# How to read each entry type's running count from a lap data packet. Entries are added in this order
_COUNT_GETTERS: Dict[WarningPenaltyEntry.EntryType, Callable[[LapData], int]] = {
    WarningPenaltyEntry.EntryType.CORNER_CUTTING_WARNING: lambda packet: packet.m_cornerCuttingWarnings,
    # The game only sends a total, which includes the corner cutting warnings
    WarningPenaltyEntry.EntryType.OTHER_WARNING:
        lambda packet: packet.m_totalWarnings - packet.m_cornerCuttingWarnings,
    WarningPenaltyEntry.EntryType.DT_PENALTY: lambda packet: packet.m_numUnservedDriveThroughPens,
    WarningPenaltyEntry.EntryType.SG_PENALTY: lambda packet: packet.m_numUnservedStopGoPens,
    WarningPenaltyEntry.EntryType.TIME_PENALTY: lambda packet: packet.m_penalties,
}

# Every count _COUNT_GETTERS reads, in one call. While none of them changes, there is nothing to add
_READ_COUNTS = attrgetter("m_cornerCuttingWarnings", "m_totalWarnings", "m_numUnservedDriveThroughPens",
                          "m_numUnservedStopGoPens", "m_penalties")

class WarningPenaltyHistory:
    """Warns/Pens histroy tracker class
    """
    def __init__(self) -> None:
        """Init the history tracker
        """
        self.m_history: List[WarningPenaltyEntry] = []

    def update(self, curr_packet: LapData, full_lap_distance: int, old_packet: Optional[LapData] = None) -> None:
        """Add an entry for each warning/penalty count that differs between the two packets

        Args:
            curr_packet (LapData): Current lap data packet
            full_lap_distance (int): The distance of the entire lap in metres
            old_packet (Optional[LapData], optional): Previously stored lap data packet. Defaults to None, which counts
                as no warnings or penalties.
        """
        if old_packet and _READ_COUNTS(old_packet) == _READ_COUNTS(curr_packet):
            return
        for entry_type, get_count in _COUNT_GETTERS.items():
            old_value = get_count(old_packet) if old_packet else 0
            new_value = get_count(curr_packet)
            if old_value != new_value:
                self.m_history.append(WarningPenaltyEntry(
                    entry_type=entry_type,
                    old_value=old_value,
                    new_value=new_value,
                    lap_num=curr_packet.m_currentLapNum,
                    sector_number=curr_packet.m_sector,
                    distance_from_start=curr_packet.m_lapDistance,
                    lap_progress_percent=(curr_packet.m_lapDistance / float(full_lap_distance)) * 100.0,
                ))

    def getEntries(self) -> List[WarningPenaltyEntry]:
        """Get the warnings penalties history entries

        Returns:
            List[WarningPenaltyEntry]: History entries
        """
        return self.m_history

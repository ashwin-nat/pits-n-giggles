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


from typing import Dict, Any, Optional
from lib.f1_types import F1Utils

def _isATwat(driver_data: Dict[str, Any]) -> bool:
    """
    Check if a given driver is a Twat.

    Arguments:
        - driver_data: A dictionary containing the driver data

    Returns:
        True if the driver is indeed a Twat, False otherwise
    """

    # Let's simplify this. skip player if telemetry is off. fuck 'em
    participant_data = driver_data.get("participant-data")
    return participant_data['telemetry-setting'] == "Restricted" if participant_data else True

def _getFastestTimesDict(json_data: Dict[str, Any], best_time_lap_num_key: str,
                         best_time_key: str) -> Optional[Dict[str, Any]]:
    """
    Generates a dictionary containing the driver index, lap number, and fastest lap/sectors in the given JSON data.

    Arguments:
        - json_data: A dictionary containing the classification data
        - best_time_lap_num_key: The key to access the best lap number in the session history
        - best_time_key: The key to access the best lap time in the session history

    Returns:
        A dictionary with keys 'driver-index', 'driver-name', 'team-id', 'lap-number' and 'time' for the fastest
            lap/sector, or None if no driver with public telemetry has session history
    """

    fastest_dict = {
        'driver-index' : None,
        'lap-number'  : None,
        'time' : None
    }

    for driver_data in json_data["classification-data"]:
        if _isATwat(driver_data):
            continue
        driver_index = driver_data["index"]
        session_history = driver_data.get("session-history", None)
        if session_history:
            if (fastest_dict['driver-index'] is None) or \
                (fastest_dict['lap-number'] is None) or \
                    (fastest_dict['time'] is None):
                fastest_lap_num = session_history[best_time_lap_num_key]
                fastest_dict['driver-name'] = driver_data["driver-name"]
                fastest_dict['team-id'] = driver_data["participant-data"]["team-id"]
                fastest_dict['driver-index'] = driver_index
                fastest_dict['lap-number'] = fastest_lap_num
                fastest_lap_index = fastest_lap_num - 1
                if 0 <= fastest_lap_index < len(session_history["lap-history-data"]):
                    fastest_dict['time'] = session_history["lap-history-data"][fastest_lap_num-1][best_time_key]
            else:
                best_time_lap_num = session_history[best_time_lap_num_key]
                best_time_lap_index = best_time_lap_num - 1
                if 0 <= best_time_lap_index < len(session_history["lap-history-data"]):
                    best_lap_time = session_history["lap-history-data"][best_time_lap_index][best_time_key]
                    if best_lap_time < fastest_dict['time']:
                        fastest_dict['driver-index'] = driver_index
                        fastest_dict['lap-number'] = best_time_lap_num
                        fastest_dict['time'] = best_lap_time
                        fastest_dict['driver-name'] = driver_data["driver-name"]
                        fastest_dict['team-id'] = driver_data["participant-data"]["team-id"]
    return fastest_dict if any(value is not None for value in fastest_dict.values()) else None

def _getFastestTimeStr(value : Optional[int]) -> Optional[str]:
    """
    Converts the given value to a string in minutes:seconds.milliseconds format.

    Arguments:
        - value: The value to convert

    Returns:
        A string in minutes:seconds.milliseconds format, or None if the value is None
    """

    return None if value is None else F1Utils.getLapTimeStr(value)

def getFastestTimesJson(json_data: Dict[str, Any]) -> Dict[str, Any]:
    """
    Generate the session's fastest lap and sector times from the provided JSON data.

    Parameters:
        - json_data: Session data dictionary containing the "classification-data" key.

    Returns:
        - A dictionary with the fastest lap and sectors, and the driver who set each. Drivers with restricted
            telemetry are skipped.
    """

    fastest_dict = {
        'lap' : _getFastestTimesDict(json_data=json_data,
                                     best_time_lap_num_key="best-lap-time-lap-num",
                                     best_time_key="lap-time-in-ms"),
        's1' : _getFastestTimesDict(json_data=json_data,
                                     best_time_lap_num_key="best-sector-1-lap-num",
                                     best_time_key="sector-1-time-in-ms"),
        's2' : _getFastestTimesDict(json_data=json_data,
                                     best_time_lap_num_key="best-sector-2-lap-num",
                                     best_time_key="sector-2-time-in-ms"),
        's3' : _getFastestTimesDict(json_data=json_data,
                                     best_time_lap_num_key="best-sector-3-lap-num",
                                     best_time_key="sector-3-time-in-ms"),
    }
    if fastest_dict['lap'] is not None:
        fastest_dict['lap']['time-str'] = _getFastestTimeStr(fastest_dict['lap']['time'])
    if fastest_dict['s1'] is not None:
        fastest_dict['s1']['time-str'] = _getFastestTimeStr(fastest_dict['s1']['time'])
    if fastest_dict['s2'] is not None:
        fastest_dict['s2']['time-str'] = _getFastestTimeStr(fastest_dict['s2']['time'])
    if fastest_dict['s3'] is not None:
        fastest_dict['s3']['time-str'] = _getFastestTimeStr(fastest_dict['s3']['time'])

    return fastest_dict

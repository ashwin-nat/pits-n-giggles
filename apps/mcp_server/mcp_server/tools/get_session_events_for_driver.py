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
from typing import Any, Dict, Optional

from lib.f1_types import F1Utils

from lib.ipc import IpcDealerAsync

from .common import _DRIVER_INFO_REQ_STATUS_SCHEMA, fetch_driver_info

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

_RACE_CONTROL_MESSAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {
            "type": ["integer", "string", "null"],
            "description": "Unique race control message identifier",
        },
        "lap_num": {
            "type": ["integer", "null"],
            "description": "The driver's own lap number when the message was issued",
        },
        "timestamp": {
            "type": ["number", "null"],
            "description": "Timestamp when the message was issued (as provided by telemetry)",
        },
        "message": {
            "type": "string",
            "description": "Race control message rendered in plain English",
        },
    },
    "required": ["message"],
    "additionalProperties": False,
}


DRIVER_SESSION_EVENTS_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {

        # ---- status (always present) ----
        **_DRIVER_INFO_REQ_STATUS_SCHEMA,

        # ---- race control messages ----
        "race_ctrl_msgs": {
            "type": "array",
            "description": "List of race control messages relevant to the driver",
            "items": _RACE_CONTROL_MESSAGE_SCHEMA,
        },
    },

    # status must always exist (even on error)
    "required": ["status"],

    # allow future additions (summaries, counts, filters, etc.)
    "additionalProperties": True,
}

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

async def get_session_events_for_driver(
        dealer: IpcDealerAsync,
        logger: logging.Logger,
        driver_index: int) -> Dict[str, Any]:
    """Get race table from state data.

    Arguments:
        dealer (IpcDealerAsync): ZMQ DEALER client for backend requests.
        logger (logging.Logger): Logger instance.
        driver_index (int): Driver index.

    Returns:
        Dict[str, Any]: Session info dictionary.
    """

    rsp = await fetch_driver_info(
        dealer=dealer,
        logger=logger,
        driver_index=driver_index,
    )

    status = rsp["status"]
    if not status["ok"]:
        return rsp  # pass-through error



    return {
        "race_ctrl_msgs" : [
            _get_race_ctrl_msg(msg, driver_index)
            for msg in rsp.get("data", {}).get("race-control", [])
        ],
        "status": status,
    }

def _get_lap_num(msg: Dict[str, Any], driver_index: int) -> Optional[int]:
    """The driver's own lap if the message has it, else the message's lap-number."""

    own_lap = dict(zip(msg.get("involved-drivers", []), msg.get("car-laps", []))).get(driver_index)
    return msg.get("lap-number") if own_lap is None else own_lap

def _get_race_ctrl_msg(msg: Dict[str, Any], driver_index: int) -> Dict[str, Any]:

    return {
        "id": msg.get("id"),
        "lap_num": _get_lap_num(msg, driver_index),
        "timestamp": msg.get("timestamp"),
        "message": render_details_cell(msg), # This is a string containing the message details in simple english
    }

def render_details_cell(msg):
    """Render event details based on message type."""

    message_type = msg.get('message-type')

    if message_type == 'SESSION_START':
        return '---'

    if message_type == 'SESSION_END':
        return '---'

    if message_type == 'FASTEST_LAP':
        d = msg.get('driver-info')
        ms = msg.get('lap-time-ms')
        return f"Driver: {get_driver_details_str(d)}, Lap Time: {F1Utils.millisecondsToMinutesSecondsMilliseconds(ms)}"

    if message_type == 'RETIREMENT':
        d = msg.get('driver-info')
        return f"Driver: {get_driver_details_str(d)}"

    if message_type == 'DRS_ENABLED':
        return '---'

    if message_type == 'DRS_DISABLED':
        reason = msg.get('reason')
        return f"Reason: {reason}"

    if message_type == 'CHEQUERED_FLAG':
        return '---'

    if message_type == 'RACE_WINNER':
        d = msg.get('driver-info')
        return get_driver_details_str(d)

    if message_type == 'PENALTY':
        d = msg.get('driver-info')
        pt = msg.get('penalty-type')
        it = msg.get('infringement-type')
        od = msg.get('other-driver-info')
        base = f"{get_driver_details_str(d, short=True)}, {pt} - {it}"
        return f"{base}, other driver: {get_driver_details_str(od, short=True)}" if od else base

    if message_type == 'SPEED_TRAP_RECORD':
        d = msg.get('driver-info')
        speed = msg.get('speed')
        return f"Driver: {get_driver_details_str(d)}, Speed: {F1Utils.formatFloat(speed)} km/h"

    if message_type == 'START_LIGHTS':
        num_lights = msg.get('num-lights')
        return f"Number of lights: {num_lights}"

    if message_type == 'LIGHTS_OUT':
        return '---'

    if message_type == 'DRIVE_THROUGH_SERVED':
        d = msg.get('driver-info')
        return f"Driver: {get_driver_details_str(d)}"

    if message_type == 'STOP_GO_SERVED':
        d = msg.get('driver-info')
        stop_time = msg.get('stop-time')
        return f"Driver: {get_driver_details_str(d)} - Stop Time: {F1Utils.formatFloat(stop_time)} s"

    if message_type == 'RED_FLAG':
        return '---'

    if message_type == 'OVERTAKE':
        overtaker = msg.get('overtaker-info')
        overtaken = msg.get('overtaken-info')
        return f"{get_driver_details_str(overtaker)} overtook {get_driver_details_str(overtaken)}"

    if message_type == 'SAFETY_CAR':
        sc_type = msg.get('sc-type')
        event_type = msg.get('event-type')
        return f"{sc_type} - {event_type}"

    if message_type == 'COLLISION':
        d1 = msg.get('driver-1-info')
        d2 = msg.get('driver-2-info')
        return f"{get_driver_details_str(d1)} and {get_driver_details_str(d2)}"

    if message_type == 'PITTING':
        d = msg.get('driver-info')
        lap = msg.get('lap-number')
        return f"Driver: {get_driver_details_str(d)}, Lap: {lap}"

    if message_type == 'CAR_DAMAGE':
        part = msg.get('damaged-part')
        old_value = msg.get('old-value')
        new_value = msg.get('new-value')
        d = msg.get('driver-info')

        part_map = {
            'm_frontLeftWingDamage': 'Front Wing (Left)',
            'm_frontRightWingDamage': 'Front Wing (Right)',
            'm_rearWingDamage': 'Rear Wing',
        }
        part_str = part_map.get(part, 'Unknown')
        base = f"Part: {part_str}, Old Value: {old_value}, New Value: {new_value}"
        return f"Driver: {get_driver_details_str(d)} - {base}" if d else base

    if message_type == 'WING_CHANGE':
        d = msg.get('driver-info')
        lap = msg.get('lap-number')
        return f"Driver: {get_driver_details_str(d)}, Lap: {lap}"

    if message_type == 'TYRE_CHANGE':
        d = msg.get('driver-info')
        lap = msg.get('lap-number')
        old_compound = msg.get('old-tyre-compound')
        old_index = msg.get('old-tyre-index')
        new_compound = msg.get('new-tyre-compound')
        new_index = msg.get('new-tyre-index')
        return f"Driver: {get_driver_details_str(d)}, Lap: {lap} - {old_compound}({old_index}) → {new_compound}({new_index})"

    if message_type == 'DRIVER_AI_STATUS_CHANGE':
        d = msg.get('driver-info')
        lap = msg.get('lap-number')
        old_state = msg.get('old-state')
        new_state = msg.get('new-state')

        old_state_label = "AI" if old_state else "Player"
        new_state_label = "AI" if new_state else "Player"

        return (
            f"Driver: {get_driver_details_str(d)}, Lap: {lap} - "
            f"State changed from {old_state_label} to {new_state_label}"
        )

    if message_type == 'FLASHBACK':
        return '---'

    # DEFAULT case
    return f"Type: {message_type} - Placeholder details."

def get_driver_details_str(driver_info, short=False):
    """Format driver information as a string."""
    if driver_info:
        name = driver_info.get("name")
        team = driver_info.get("team")
        driver_number = driver_info.get("driver-number")

        if short:
            return f"{name} ({team} {driver_number})"
        return f"{name} - {team} #{driver_number}"

    return "Unknown Driver"

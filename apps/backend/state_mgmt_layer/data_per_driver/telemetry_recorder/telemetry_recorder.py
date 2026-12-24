# MIT License
#
# Copyright (c) [2026] [Ashwin Natarajan]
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

import math
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Union

from lib.config import LapAnalyzerSensorSettings
from lib.pngt import (BaseEnvironmentSnapshot, BaseTelemetrySnapshot,
                      RecordedSensor, Sensor, SensorEncoding, SensorType)
from lib.f1_types import CarStatusData, PacketSessionData

# -------------------------------------- CLASSES -----------------------------------------------------------------------

@dataclass(slots=True)
class TelemetrySnapshot(BaseTelemetrySnapshot):
    """A strongly typed snapshot of all available F1 sensor values at a single point in
    time, passed to lib.pngt.DriverTelemetryRecorder.update() on every telemetry packet.
    The caller populates whatever fields the sim reported for this packet; the recorder
    reads only the fields F1_SENSORS (below) names.

    Every field below (other than the inherited, mandatory `lap_distance`, `lap_time_ms`
    and `frame_id`) is F1-domain-specific, which is why this subclass lives here in
    apps/backend rather than in lib/pngt -- that package only owns the core fields
    every snapshot must carry (see BaseTelemetrySnapshot).

    Ordered-int sensors (e.g. ERS deploy mode) are typed plain `int`, not an IntEnum --
    the enum itself is owned by whoever builds this snapshot from real sim packets, not
    by the recorder. This layer never inspects the int's meaning, only stores it.

    `slots=True`, matching the base class -- one instance per telemetry packet per
    driver at ~60 Hz, so skipping the __dict__ every plain instance would otherwise
    carry is a real saving at that volume, not a premature one.
    """
    # Driver inputs
    throttle: Optional[float] = None
    brake: Optional[float] = None
    steering: Optional[float] = None

    # Vehicle state
    speed: Optional[float] = None
    gear: Optional[int] = None
    engine_rpm: Optional[float] = None

    # ERS
    ers_deploy_mode: Optional[int] = None
    ers_store_energy_j: Optional[float] = None
    ers_store_energy_perc: Optional[float] = None
    ers_deployed_j: Optional[float] = None
    ers_harvested_mguk_j: Optional[float] = None
    ers_harvested_mguh_j: Optional[float] = None

    # Tyre wear
    tyre_wear_fl: Optional[float] = None
    tyre_wear_fr: Optional[float] = None
    tyre_wear_rl: Optional[float] = None
    tyre_wear_rr: Optional[float] = None

    # Tyre status
    tyre_surface_temp_fl: Optional[float] = None
    tyre_surface_temp_fr: Optional[float] = None
    tyre_surface_temp_rl: Optional[float] = None
    tyre_surface_temp_rr: Optional[float] = None
    tyre_inner_temp_fl: Optional[float] = None
    tyre_inner_temp_fr: Optional[float] = None
    tyre_inner_temp_rl: Optional[float] = None
    tyre_inner_temp_rr: Optional[float] = None
    tyre_pressure_fl: Optional[float] = None
    tyre_pressure_fr: Optional[float] = None
    tyre_pressure_rl: Optional[float] = None
    tyre_pressure_rr: Optional[float] = None
    surface_type_fl: Optional[int] = None
    surface_type_fr: Optional[int] = None
    surface_type_rl: Optional[int] = None
    surface_type_rr: Optional[int] = None

    # Motion
    motion_pos_x: Optional[float] = None
    motion_pos_y: Optional[float] = None
    motion_pos_z: Optional[float] = None
    motion_yaw: Optional[float] = None

@dataclass(slots=True)
class EnvironmentSnapshot(BaseEnvironmentSnapshot):
    """The environment sensors at one session packet, passed to lib.pngt.EnvironmentTelemetryRecorder.update().
    F1_ENVIRONMENT_SENSORS (below) names the fields it records."""
    weather: Optional[int] = None
    track_temp: Optional[int] = None
    air_temp: Optional[int] = None
    safety_car_status: Optional[int] = None
    session_time_left: Optional[int] = None
    time_of_day: Optional[int] = None

    @classmethod
    def from_packet(cls, packet: PacketSessionData) -> "EnvironmentSnapshot":
        """The snapshot of a session packet, at its overall frame. Its frame, which goes back on a rewind, finds the
        samples the rewind undid."""
        return cls(frame_id=packet.m_header.m_overallFrameIdentifier,
                   timeline_frame=packet.m_header.m_frameIdentifier,
                   weather=_enum_value(packet.m_weather),
                   track_temp=packet.m_trackTemperature,
                   air_temp=packet.m_airTemperature,
                   safety_car_status=_enum_value(packet.m_safetyCarStatus),
                   session_time_left=packet.m_sessionTimeLeft,
                   time_of_day=packet.m_timeOfDay)

def _enum_value(value: Union[Enum, int]) -> int:
    """An enum field's value. safeCast() leaves a value the enum doesn't name as a plain int."""
    return value.value if isinstance(value, Enum) else value

# -------------------------------------- CONSTANTS ----------------------------------------------------------------------

def _label(field: str) -> str:
    """Manifest label for a LapAnalyzerSensorSettings field. A typo raises at import."""
    return LapAnalyzerSensorSettings.model_fields[field].description  # pylint: disable=unsubscriptable-object

# LapAnalyzerSensorSettings field name -> how to record it: manifest description plus the
# TelemetrySnapshot field it is read from.
F1_SENSORS: dict[str, RecordedSensor[TelemetrySnapshot]] = {

    # ------- INPUTS -----------
    "throttle": RecordedSensor(
        config=Sensor(
            key="throttle",
            label=_label("throttle"),
            unit="%",
            type=SensorType.CONTINUOUS,
            range=(0, 100),
            encoding=SensorEncoding(scale=0.1, order=1)),
        field="throttle"),
    "brake": RecordedSensor(
        config=Sensor(
            key="brake",
            label=_label("brake"),
            unit="%",
            type=SensorType.CONTINUOUS,
            range=(0, 100),
            encoding=SensorEncoding(scale=0.1, order=1)),
        field="brake"),
    "steering": RecordedSensor(
        config=Sensor(
            key="steering",
            label=_label("steering"),
            unit="%",
            type=SensorType.CONTINUOUS,
            range=(-100, 100),
            encoding=SensorEncoding(scale=0.01, order=1)),
        field="steering"),

    # ---- CAR STATE -----
    "gear": RecordedSensor(
        config=Sensor(
            key="gear",
            label=_label("gear"),
            unit="",
            type=SensorType.DISCRETE, # -1 for reverse
            encoding=SensorEncoding(scale=1, order=0)),
        field="gear"),
    "speed": RecordedSensor(
        config=Sensor(
            key="speed",
            label=_label("speed"),
            unit="kmph",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="speed"),
    "engine_rpm": RecordedSensor(
        config=Sensor(
            key="engine_rpm",
            label=_label("engine_rpm"),
            unit="rpm",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=2)),
        field="engine_rpm"),

    # ------ ERS --------
    "ers_deploy_mode": RecordedSensor(
        config=Sensor(
            key="ers.deploy_mode",
            label=_label("ers_deploy_mode"),
            unit="",
            type=SensorType.DISCRETE,
            range=(0, 3),
            encoding=SensorEncoding(scale=1, order=0)),
        field="ers_deploy_mode"),
    "ers_store_energy_j": RecordedSensor(
        config=Sensor(
            key="ers.store_energy_j",
            label=_label("ers_store_energy_j"),
            unit="J",
            type=SensorType.CONTINUOUS,
            range=(0, CarStatusData.MAX_ERS_STORE_ENERGY),
            encoding=SensorEncoding(scale=1, order=1)),
        field="ers_store_energy_j"),
    "ers_store_energy_perc": RecordedSensor(
        config=Sensor(
            key="ers.store_energy",
            label=_label("ers_store_energy_perc"),
            unit="%",
            type=SensorType.CONTINUOUS,
            range=(0, 100),
            encoding=SensorEncoding(scale=0.001, order=1)),
        field="ers_store_energy_perc"),
    "ers_deployed_j": RecordedSensor(
        config=Sensor(
            key="ers.deployed_j",
            label=_label("ers_deployed_j"),
            unit="J",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=10, order=1)),
        field="ers_deployed_j"),
    "ers_harvested_mguk_j": RecordedSensor(
        config=Sensor(
            key="ers.harvested_mguk_j",
            label=_label("ers_harvested_mguk_j"),
            unit="J",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=10, order=1)),
        field="ers_harvested_mguk_j"),
    "ers_harvested_mguh_j": RecordedSensor(
        config=Sensor(
            key="ers.harvested_mguh_j",
            label=_label("ers_harvested_mguh_j"),
            unit="J",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=10, order=1)),
        field="ers_harvested_mguh_j"),

    # ------ TYRE WEAR -------
    "tyre_wear_fl": RecordedSensor(
        config=Sensor(
            key="tyre_wear.fl",
            label=_label("tyre_wear_fl"),
            unit="%",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=0.01, order=1)),
        field="tyre_wear_fl"),
    "tyre_wear_fr": RecordedSensor(
        config=Sensor(
            key="tyre_wear.fr",
            label=_label("tyre_wear_fr"),
            unit="%",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=0.01, order=1)),
        field="tyre_wear_fr"),
    "tyre_wear_rl": RecordedSensor(
        config=Sensor(
            key="tyre_wear.rl",
            label=_label("tyre_wear_rl"),
            unit="%",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=0.01, order=1)),
        field="tyre_wear_rl"),
    "tyre_wear_rr": RecordedSensor(
        config=Sensor(
            key="tyre_wear.rr",
            label=_label("tyre_wear_rr"),
            unit="%",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=0.01, order=1)),
        field="tyre_wear_rr"),

    # ------ TYRE STATUS -------
    "tyre_surface_temp_fl": RecordedSensor(
        config=Sensor(
            key="tyre_temp.surface.fl",
            label=_label("tyre_surface_temp_fl"),
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="tyre_surface_temp_fl"),
    "tyre_surface_temp_fr": RecordedSensor(
        config=Sensor(
            key="tyre_temp.surface.fr",
            label=_label("tyre_surface_temp_fr"),
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="tyre_surface_temp_fr"),
    "tyre_surface_temp_rl": RecordedSensor(
        config=Sensor(
            key="tyre_temp.surface.rl",
            label=_label("tyre_surface_temp_rl"),
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="tyre_surface_temp_rl"),
    "tyre_surface_temp_rr": RecordedSensor(
        config=Sensor(
            key="tyre_temp.surface.rr",
            label=_label("tyre_surface_temp_rr"),
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="tyre_surface_temp_rr"),
    "tyre_inner_temp_fl": RecordedSensor(
        config=Sensor(
            key="tyre_temp.inner.fl",
            label=_label("tyre_inner_temp_fl"),
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="tyre_inner_temp_fl"),
    "tyre_inner_temp_fr": RecordedSensor(
        config=Sensor(
            key="tyre_temp.inner.fr",
            label=_label("tyre_inner_temp_fr"),
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="tyre_inner_temp_fr"),
    "tyre_inner_temp_rl": RecordedSensor(
        config=Sensor(
            key="tyre_temp.inner.rl",
            label=_label("tyre_inner_temp_rl"),
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="tyre_inner_temp_rl"),
    "tyre_inner_temp_rr": RecordedSensor(
        config=Sensor(
            key="tyre_temp.inner.rr",
            label=_label("tyre_inner_temp_rr"),
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="tyre_inner_temp_rr"),
    "tyre_pressure_fl": RecordedSensor(
        config=Sensor(
            key="tyre_pressure.fl",
            label=_label("tyre_pressure_fl"),
            unit="psi",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1e-05, order=1)),
        field="tyre_pressure_fl"),
    "tyre_pressure_fr": RecordedSensor(
        config=Sensor(
            key="tyre_pressure.fr",
            label=_label("tyre_pressure_fr"),
            unit="psi",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1e-05, order=1)),
        field="tyre_pressure_fr"),
    "tyre_pressure_rl": RecordedSensor(
        config=Sensor(
            key="tyre_pressure.rl",
            label=_label("tyre_pressure_rl"),
            unit="psi",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1e-05, order=1)),
        field="tyre_pressure_rl"),
    "tyre_pressure_rr": RecordedSensor(
        config=Sensor(
            key="tyre_pressure.rr",
            label=_label("tyre_pressure_rr"),
            unit="psi",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1e-05, order=1)),
        field="tyre_pressure_rr"),
    "surface_type_fl": RecordedSensor(
        config=Sensor(
            key="surface_type.fl",
            label=_label("surface_type_fl"),
            unit="",
            type=SensorType.DISCRETE,
            range=(0, 11),
            encoding=SensorEncoding(scale=1, order=0)),
        field="surface_type_fl"),
    "surface_type_fr": RecordedSensor(
        config=Sensor(
            key="surface_type.fr",
            label=_label("surface_type_fr"),
            unit="",
            type=SensorType.DISCRETE,
            range=(0, 11),
            encoding=SensorEncoding(scale=1, order=0)),
        field="surface_type_fr"),
    "surface_type_rl": RecordedSensor(
        config=Sensor(
            key="surface_type.rl",
            label=_label("surface_type_rl"),
            unit="",
            type=SensorType.DISCRETE,
            range=(0, 11),
            encoding=SensorEncoding(scale=1, order=0)),
        field="surface_type_rl"),
    "surface_type_rr": RecordedSensor(
        config=Sensor(
            key="surface_type.rr",
            label=_label("surface_type_rr"),
            unit="",
            type=SensorType.DISCRETE,
            range=(0, 11),
            encoding=SensorEncoding(scale=1, order=0)),
        field="surface_type_rr"),

    # ------ MOTION -------
    "motion_pos_x": RecordedSensor(
        config=Sensor(
            key="motion.position.x",
            label=_label("motion_pos_x"),
            unit="m",
            type=SensorType.CONTINUOUS,
            should_display=False,
            encoding=SensorEncoding(scale=0.001, order=2)),
        field="motion_pos_x"),
    "motion_pos_y": RecordedSensor(
        config=Sensor(
            key="motion.position.y",
            label=_label("motion_pos_y"),
            unit="m",
            type=SensorType.CONTINUOUS,
            should_display=False,
            encoding=SensorEncoding(scale=0.001, order=2)),
        field="motion_pos_y"),
    "motion_pos_z": RecordedSensor(
        config=Sensor(
            key="motion.position.z",
            label=_label("motion_pos_z"),
            unit="m",
            type=SensorType.CONTINUOUS,
            should_display=False,
            encoding=SensorEncoding(scale=0.001, order=2)),
        field="motion_pos_z"),
    "motion_yaw": RecordedSensor(
        config=Sensor(
            key="motion.yaw",
            label=_label("motion_yaw"),
            unit="rad",
            type=SensorType.CONTINUOUS,
            should_display=False,
            range=(-math.pi, math.pi),
            encoding=SensorEncoding(scale=0.0001, order=2)),
        field="motion_yaw"),
}

# The environment sensors, recorded whenever lap recording is on. No toggles: they cost a few KB a session
F1_ENVIRONMENT_SENSORS: tuple[RecordedSensor[EnvironmentSnapshot], ...] = (
    RecordedSensor(
        config=Sensor(
            key="weather",
            label="Weather",
            unit="",
            type=SensorType.DISCRETE,
            range=(0, 6),
            encoding=SensorEncoding(scale=1, order=0)),
        field="weather"),
    RecordedSensor(
        config=Sensor(
            key="track_temp",
            label="Track Temperature",
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="track_temp"),
    RecordedSensor(
        config=Sensor(
            key="air_temp",
            label="Air Temperature",
            unit="°C",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="air_temp"),
    RecordedSensor(
        config=Sensor(
            key="safety_car_status",
            label="Safety Car Status",
            unit="",
            type=SensorType.DISCRETE,
            range=(0, 3),
            encoding=SensorEncoding(scale=1, order=0)),
        field="safety_car_status"),
    RecordedSensor(
        config=Sensor(
            key="session_time_left",
            label="Session Time Left",
            unit="s",
            type=SensorType.CONTINUOUS,
            encoding=SensorEncoding(scale=1, order=1)),
        field="session_time_left"),
    RecordedSensor(
        config=Sensor(
            key="time_of_day",
            label="Time of Day",
            unit="min",
            type=SensorType.CONTINUOUS,
            range=(0, 1439),
            encoding=SensorEncoding(scale=1, order=1)),
        field="time_of_day"),
)

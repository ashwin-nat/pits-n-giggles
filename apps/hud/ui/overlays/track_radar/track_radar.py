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

import math
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, final

from PySide6.QtCore import QPointF

from lib.config import OverlayId, PngSettings
from lib.logger import PngLogger
from lib.track_geometry import Point, TrackEdges, TrackGeometryDatabase

from ...hf_types import DriverMotionInfo, HudOverlayData, LiveSessionMotionInfo
from ..base.base_overlay import BaseOverlay
from ..base.overlay_settings import Note, OverlaySetting, Slider, Toggle
from ._glow_provider import RadarGlowImageProvider
from ._radar_math import (_RADAR_AREA_RATIO, car_px, edge_loops, relative_position, road_quads, to_radar_coords,
                          world_to_radar_affine)

# -------------------------------------- CLASSES -----------------------------------------------------------------------

class TrackRadarOverlay(BaseOverlay):
    """
    Track radar overlay that displays all cars relative to the reference driver.

    - Centers the radar on the reference driver
    - Shows all other cars with their relative positions and headings
    - Updates in real-time with motion data
    """

    QML_FILE = Path(__file__).parent / "track_radar.qml"
    OVERLAY_ID = OverlayId.TRACK_RADAR
    ANIMATION_DRIVEN = True

    def __init__(self, settings: PngSettings, logger: PngLogger):
        self.idle_opacity = settings.HUD.track_radar_idle_opacity
        self.radar_range_m: float = float(settings.HUD.track_radar_range_m)
        self.show_track: bool = settings.HUD.track_radar_show_track
        self._track_db = TrackGeometryDatabase(Path(__file__).parents[5] / "assets/track-data")
        self._circuit_num: Optional[int] = None
        self._has_track: bool = False
        self._cpu_acceleration: bool = settings.Display.use_cpu_acceleration
        super().__init__(settings, logger)
        self.subscribe_hf(LiveSessionMotionInfo)
        self.subscribe_hf(HudOverlayData)

    @final
    def pre_setup(self):
        """Register the glow image provider before QML loads."""
        car_w_px, car_l_px = car_px("F1 26", self.radar_range_m)
        self.qml_engine.addImageProvider("radar", RadarGlowImageProvider(car_w_px, car_l_px))

    @final
    def post_setup(self):
        """Set the opacity property when the window is ready."""
        self._set_base_opacity_property(self.opacity)
        self._set_idle_opacity_property(self.idle_opacity)
        self.set_qml_property("radarAreaRatio", _RADAR_AREA_RATIO)
        self._apply_radar_range_to_qml()
        self.set_qml_property("showTrack", self._road_enabled())

    @final
    def set_opacity(self, opacity: int):
        """Set the radar's base opacity (0-100), used while cars are nearby or unlocked."""
        self.logger.debug('%s | [OVERRIDDEN HANDLER] Setting opacity to %s', self.OVERLAY_ID, opacity)
        # Content opacity stays at 1: scaledRoot picks base or idle, so applying it here too would square it
        self._set_base_opacity_property(opacity)

    @final
    def set_locked_state(self, locked: bool):
        """Set locked state."""
        self.logger.debug('%s | [OVERRIDDEN HANDLER] Setting locked state to %s', self.OVERLAY_ID, locked)
        super().set_locked_state(locked)
        self._set_locked_property(locked)

    @final
    def custom_popover_settings(self) -> List[OverlaySetting]:
        """Idle opacity (noted when ignored), range and track edges (noted when ignored)."""
        return [
            Slider.for_config_field("track_radar_idle_opacity", "Idle opacity", "%",
                                    value=lambda: self.idle_opacity, on_change=self.set_idle_opacity),
            Note(text=self._idle_ignored_note, visible=lambda: self.idle_opacity > self.opacity),
            Slider.for_config_field("track_radar_range_m", "Range", " m",
                                    value=lambda: round(self.radar_range_m), on_change=self.set_radar_range),
            Toggle.for_config_field("track_radar_show_track", "Show track edges", value=lambda: self.show_track),
            Note(text=lambda: "Track edges are not drawn while CPU acceleration is on",
                 visible=lambda: self._cpu_acceleration),
        ]

    @final
    def on_settings_changed(self, settings: PngSettings):
        self.set_idle_opacity(settings.HUD.track_radar_idle_opacity)
        self.set_radar_range(settings.HUD.track_radar_range_m)
        self.set_show_track(settings.HUD.track_radar_show_track)

    def _idle_ignored_note(self) -> str:
        against = "the radar's opacity override" if self.config.opacity_override.enabled else "the global opacity"
        return f"Idle opacity is above {against} ({self.opacity}%), so it is ignored"

    def set_idle_opacity(self, opacity: int):
        """Set the opacity (0-100) used while locked with no cars nearby."""
        self.idle_opacity = opacity
        self._set_idle_opacity_property(opacity)

    def set_radar_range(self, range_m: int):
        """Set the distance in metres the radar's edge represents."""
        self.radar_range_m = float(range_m)
        self._apply_radar_range_to_qml()

    def set_show_track(self, show: bool):
        """Show or hide the road. A no-op on the software backend, where the road is never drawn."""
        self.show_track = show
        self.set_qml_property("showTrack", self._road_enabled())

    def _road_enabled(self) -> bool:
        # Don't draw the road edges on software backend mode, this is too heavy for CPU rendering
        return self.show_track and not self._cpu_acceleration

    @final
    def render_frame(self):
        """Render a new frame."""
        data = self.get_latest_hf_data(LiveSessionMotionInfo)
        if not data:
            return

        ref_driver = self._get_reference_driver(data)
        if not ref_driver or not ref_driver.car_motion:
            return

        car_w_px, car_l_px = car_px(data.formula_type, self.radar_range_m)
        self.set_qml_property("carWidthPx", car_w_px)
        self.set_qml_property("carLengthPx", car_l_px)

        driver_list = self._calculate_relative_positions(data, ref_driver)
        cars_nearby, car_on_left, car_on_right, car_data = self._compute_radar_frame(driver_list)

        self.set_qml_property("carsNearby", cars_nearby)
        self.set_qml_property("carOnLeft",  car_on_left)
        self.set_qml_property("carOnRight", car_on_right)
        self.set_qml_property("carData",    car_data)

        if self._road_enabled():
            self._update_track(ref_driver)

    def _update_track(self, ref_driver: DriverMotionInfo):
        """Reload the road when the circuit changes, then place it for this frame."""
        hud = self.get_latest_hf_data(HudOverlayData)
        # Not `if hud`: HudOverlayData is falsy while any field is None, which would keep the last circuit's road
        if hud is not None and hud.circuit_num != self._circuit_num:
            self._circuit_num = hud.circuit_num
            self._push_track(self._track_db.get(hud.circuit_num))
        if not self._has_track:
            return
        pos = ref_driver.car_motion.world_position
        yaw = ref_driver.car_motion.orientation.yaw
        self.set_qml_property("trackXform", list(world_to_radar_affine(pos.x, pos.z, yaw, self.radar_range_m)))

    def _push_track(self, edges: Optional[TrackEdges]):
        """Send the road as polygons in world metres, or clear it when the circuit has no geometry."""
        self._has_track = edges is not None
        if edges is None:
            self.set_qml_property("hasTrack", False)
            self.set_qml_property("roadPolys", [])
            self.set_qml_property("edgePolys", [])
            return
        self.set_qml_property("roadPolys", self._to_qml_polys(road_quads(edges.left, edges.right)))
        self.set_qml_property("edgePolys", self._to_qml_polys(edge_loops(edges.left, edges.right)))
        self.set_qml_property("hasTrack", True)

    @staticmethod
    def _to_qml_polys(polys: Iterable[Sequence[Point]]) -> List[List[QPointF]]:
        """World (x, z) polygons as QPointF lists for PathMultiline."""
        return [[QPointF(p.x, p.z) for p in poly] for poly in polys]

    def _compute_radar_frame(self, driver_list: list) -> tuple[bool, bool, bool, list]:
        """Compute per-frame radar state from relative driver positions."""
        cars_nearby = False
        car_on_left = False
        car_on_right = False
        car_data: list = []

        for d in driver_list:
            if d['is_ref']:
                continue
            rel_x = d['relX']
            rel_z = d['relZ']
            dist = math.hypot(rel_x, rel_z)

            if dist <= self.radar_range_m:
                cars_nearby = True
            if self._is_car_on_left(rel_x, rel_z):
                car_on_left = True
            if self._is_car_on_right(rel_x, rel_z):
                car_on_right = True

            radar_x, radar_y = to_radar_coords(rel_x, rel_z, self.radar_range_m)
            # Preserve pre-rewrite visual heading convention from QML:
            # old delegate used `rotation: -(driver.heading || 0)`.
            car_data.extend([radar_x, radar_y, -d['heading'], dist <= self.radar_range_m])

        return cars_nearby, car_on_left, car_on_right, car_data

    @staticmethod
    def _is_car_on_left(rel_x: float, rel_z: float) -> bool:
        return -4.0 < rel_x < -1.5 and abs(rel_z) < 8.0

    @staticmethod
    def _is_car_on_right(rel_x: float, rel_z: float) -> bool:
        return 1.5 < rel_x < 4.0 and abs(rel_z) < 8.0

    def _get_reference_driver(self, session: LiveSessionMotionInfo) -> Optional[DriverMotionInfo]:
        """Get the reference driver from session data."""
        return next(
            (driver for driver in session.motion_data if driver.is_ref),
            None
        )

    def _calculate_relative_positions(self,
                                     session: LiveSessionMotionInfo,
                                     ref_driver: DriverMotionInfo) -> list[dict]:
        """
        Calculate relative positions of all drivers to the reference driver.

        Returns a list of dictionaries with:
        - is_ref: whether this is the reference driver
        - relX: relative X position (right is positive)
        - relZ: relative Z position (forward is positive)
        - heading: heading angle in degrees relative to ref driver
        """
        driver_list = []

        ref_pos = ref_driver.car_motion.world_position
        ref_yaw = ref_driver.car_motion.orientation.yaw

        for driver in session.motion_data:
            if not driver.car_motion:
                # Can be none if the motion packet has not arrived by then
                continue
            pos = driver.car_motion.world_position

            dx = pos.x - ref_pos.x
            dz = pos.z - ref_pos.z

            rel_x, rel_z = relative_position(dx, dz, ref_yaw)  # right, forward

            driver_yaw = driver.car_motion.orientation.yaw
            rel_heading = math.degrees(driver_yaw - ref_yaw)

            driver_list.append({
                'is_ref': driver.is_ref,
                'relX': rel_x,
                'relZ': rel_z,
                'heading': rel_heading,
            })

        return driver_list

    def _apply_radar_range_to_qml(self):
        car_w_px, car_l_px = car_px("F1 26", self.radar_range_m)
        self.set_qml_property("carWidthPx", car_w_px)
        self.set_qml_property("carLengthPx", car_l_px)

    def _set_base_opacity_property(self, opacity: int):
        self.set_qml_property("baseOpacity", opacity / 100.0)

    def _set_idle_opacity_property(self, opacity: int):
        self.set_qml_property("idleOpacity", opacity / 100.0)

    def _set_locked_property(self, locked: bool):
        self.set_qml_property("lockedMode", locked)

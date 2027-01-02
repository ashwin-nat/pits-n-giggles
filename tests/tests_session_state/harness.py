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

# ------------------------- IMPORTS ------------------------------------------------------------------------------------

import asyncio
import gc
import inspect
import json
import pickle
from dataclasses import dataclass, replace
from logging import Logger
from pathlib import Path
from types import (BuiltinFunctionType, CodeType, FunctionType, MethodType,
                   ModuleType)
from typing import (Any, Awaitable, Callable, Coroutine, Dict, List, Optional,
                    Sequence, Set, Tuple)

import allure
import pytest

from apps.backend.state_mgmt_layer import SessionState
from apps.backend.state_mgmt_layer.data_per_driver.data_per_driver import DataPerDriver
from apps.backend.state_mgmt_layer.intf import ManualSaveRsp
from apps.backend.state_mgmt_layer.save_request import SaveReason, SaveRequest
from apps.backend.telemetry_layer.telemetry_handler import F1TelemetryHandler
from lib.f1_types import (F1PacketBase,
                          PacketEventData,
                          PacketLapData,
                          PacketSessionData,
                          SessionType24,
                          TrackID,
                          VisualTyreCompound)
from lib.f1_types.packet_2_lap_data import LapData
from lib.subsystem import AsyncSubsystem
from lib.telemetry_manager import F1TelemetryManagerBase

from .packet_helpers import (CarSpec, Packets, car, damage, fuel_and_ers, player,
                             speed, world_position)

# ------------------------- LABELS -------------------------------------------------------------------------------------

def track_param(track: TrackID, kind: str) -> Any:
    """A fixture param for track, with id kind ("normal", "weird", "unknown"). Tagged "<kind> track" in the
    report, and selectable with --allure-label track=<kind>."""
    # Raw allure marks: allure.tag()/label() return plain functions, not marks, when --alluredir is unset
    # (e.g. VSCode discovery), which breaks pytest.param.
    return pytest.param(track, id=kind, marks=[pytest.mark.allure_label(f"{kind} track", label_type="tag"),
                                               pytest.mark.allure_label(kind, label_type="track")])


def title(text: str) -> Any:
    """allure.title for a lap scenario (one that takes session, track and packet_format): text, then the session,
    track and format the case ran on."""
    return allure.title(text + " ({session}, {track.name}, {packet_format})")


# PlayerCar.session() hands these to Packets by name, which picks SessionType23's values for 2023
FP, QUALI, RACE, TT = (SessionType24.PRACTICE_1, SessionType24.SHORT_QUALIFYING, SessionType24.RACE,
                       SessionType24.TIME_TRIAL)
ALL_SESSIONS = [FP, QUALI, RACE, TT]

# Both save formats: separate JSON and .pngt files, and one container (Capture.unified_save_format)
SAVE_FORMATS = pytest.mark.parametrize("unified_save", [False, True], indirect=True, ids=["separate files", "unified"])


def racing_status(session: SessionType24) -> LapData.DriverStatus:
    """A timed lap's driver status: ON_TRACK in a race, FLYING_LAP otherwise."""
    return LapData.DriverStatus.ON_TRACK if session.isRaceTypeSession() else LapData.DriverStatus.FLYING_LAP


def leaving_garage_status(session: SessionType24) -> LapData.DriverStatus:
    """The status after the garage: FLYING_LAP in time trial, which has no out lap status, OUT_LAP otherwise."""
    return LapData.DriverStatus.FLYING_LAP if session.isTimeTrialTypeSession() else LapData.DriverStatus.OUT_LAP

# ------------------------- MANAGER ------------------------------------------------------------------------------------

class InjectingTelemetryManager(F1TelemetryManagerBase):
    """Telemetry manager with no transport. Tests hand it parsed packets through inject()."""

    def __init__(self, logger: Logger, frame_gate_enabled: bool = False) -> None:
        """Same arguments as F1TelemetryManagerBase."""
        super().__init__(logger, frame_gate_enabled=frame_gate_enabled)
        self.injected: List[F1PacketBase] = []

    async def inject(self, packet: F1PacketBase) -> None:
        """Dispatch a parsed packet exactly as production does after parsing (frame gate, any-packet
        callback, typed callback). The raw-packet path is skipped.

        Each packet is a report step, and is kept in injected for attach_trace().

        Args:
            packet (F1PacketBase): The packet to dispatch
        """
        self.injected.append(packet)
        header = packet.m_header
        with allure.step(f"{header.m_packetId.name}, uid {header.m_sessionUID}, frame {header.m_frameIdentifier}"):
            await self._dispatch(packet)

    def attach_trace(self) -> None:
        """Attach every injected packet, in order, to the report as one JSON file."""
        trace = [packet.toJSON(include_header=True) for packet in self.injected]
        allure.attach(json.dumps(trace, indent=2), name="injected packets",
                      attachment_type=allure.attachment_type.JSON)

# ------------------------- SUBSYSTEM ----------------------------------------------------------------------------------

class FakeDealer:
    """Records dealer.fire() calls instead of sending them."""

    def __init__(self) -> None:
        self.fires: List[Tuple[str, str, Dict[str, Any]]] = []

    def fire(self, target: str, topic: str, payload: Dict[str, Any]) -> Coroutine:
        """Record the call. Returns a coroutine, as the real dealer does, for fire_and_forget to close."""
        self.fires.append((target, topic, payload))
        return _noop()


@dataclass(frozen=True)
class ProcessCall:
    """One run_in_process() call."""
    fn_name: str
    args: Tuple[Any, ...]
    kwargs: Dict[str, Any]


class FakeSubsystem:
    """Stands in for the backend's AsyncSubsystem: records fire_and_forget names and run_in_process calls, and
    runs nothing."""

    version = "test"

    def __init__(self) -> None:
        self.dealer = FakeDealer()
        self.fired_names: List[Optional[str]] = []
        self.process_calls: List[ProcessCall] = []
        self._blocked = False
        self._blocked_futures: List[asyncio.Future] = []
        self._fail_next: Optional[BaseException] = None

    def fire_and_forget(self, coro: Coroutine, name: Optional[str] = None) -> None:
        """Record the name and close the coroutine without running it."""
        self.fired_names.append(name)
        coro.close()

    def run_in_process(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Awaitable[Any]:
        """Record the call without running fn. Returns a future that resolves to None straight away, unless
        block() or fail_with() says otherwise. Same signature as AsyncSubsystem.run_in_process. Pickles fn and its
        args as the real process pool does, so an unpicklable one raises here."""
        pickle.dumps((fn, args, kwargs))
        self.process_calls.append(ProcessCall(fn_name=fn.__name__, args=args, kwargs=kwargs))
        future = asyncio.get_running_loop().create_future()
        if self._fail_next is not None:
            future.set_exception(self._fail_next)
            self._fail_next = None
        elif self._blocked:
            self._blocked_futures.append(future)
        else:
            future.set_result(None)
        return future

    def block(self) -> None:
        """Hold every run_in_process() call from now on until release()."""
        self._blocked = True

    def release(self) -> None:
        """Complete every held run_in_process() call, and stop holding new ones."""
        self._blocked = False
        for future in self._blocked_futures:
            if not future.done():
                future.set_result(None)
        self._blocked_futures.clear()

    def release_first(self) -> None:
        """Complete only the oldest held run_in_process() call."""
        self._blocked_futures.pop(0).set_result(None)

    def fail_with(self, exc: BaseException) -> None:
        """Make the next run_in_process() call raise exc."""
        self._fail_next = exc

    def add_task(self, *_args: Any, **_kwargs: Any) -> None:
        """Tests never call register_tasks, so nothing may register a task."""
        raise AssertionError("FakeSubsystem.add_task called - tests must not register tasks")


# A fake that drifts from the real call would let the save scenarios pass against a call production no longer makes
assert inspect.signature(FakeSubsystem.run_in_process) == inspect.signature(AsyncSubsystem.run_in_process), \
    "FakeSubsystem.run_in_process no longer matches AsyncSubsystem.run_in_process"


async def _noop() -> None:
    return None

# ------------------------- RECORDERS ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class SaveRequestRecord:
    """One save the handler asked for: a JSON or .pngt file, or that half of a unified container.

    Attributes:
        trigger (str): "final_classification", "just_in_case" or "manual"
        content (str): "json" or "pngt"
        session_uid (int): The session being saved
    """
    trigger: str
    content: str
    session_uid: int


# The unified save's reason, as the trigger the separate-files path records
UNIFIED_TRIGGERS = {SaveReason.AUTO: "final_classification", SaveReason.JUST_IN_CASE: "just_in_case",
                    SaveReason.MANUAL: "manual"}


class SaveRecorder:
    """Records the handler's save requests, on either save format, so one assertion reads the same with
    Capture.unified_save_format on or off. Separate-files saves write nothing: their tasks are replaced, and
    everything the handler does synchronously before the write (ManualSaveRsp, prepareLapTelemetryWrite) stays
    real. A unified save runs for real, into FakeSubsystem.run_in_process, and each half of its container is
    recorded as a JSON or .pngt request.

    requests are recorded when each save task is created (a separate-files manual JSON when it's written), and so
    is pngt_args, each .pngt save's write_session() args (dest_path, session, sensors, drivers, driver_data,
    environment_telemetry).
    json_debug (the JSON's debug block: final classification only on separate files) and pngt_names (the .pngt
    file name) are recorded when the task runs, after the test yields."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.requests: List[SaveRequestRecord] = []
        self.pngt_args: List[tuple] = []
        self.json_debug: List[Dict[str, Any]] = []
        self.pngt_names: List[str] = []
        recorder = self

        # Patched as plain functions, so the request is recorded when the task is created, not when it runs
        def auto_json(handler: F1TelemetryHandler, final_json: Dict[str, Any], _file_name: str,
                      session_uid: int) -> Coroutine:
            recorder.requests.append(SaveRequestRecord("final_classification", "json", session_uid))
            return _clear_task_slot(handler, "m_json_save_task",
                                    lambda: recorder.json_debug.append(dict(final_json["debug"])))

        def just_in_case_json(handler: F1TelemetryHandler, session_uid: int, _save_rsp: ManualSaveRsp) -> Coroutine:
            recorder.requests.append(SaveRequestRecord("just_in_case", "json", session_uid))
            return _clear_task_slot(handler, "m_json_save_task")

        def auto_lap_telemetry(handler: F1TelemetryHandler, dest_path: Path, args: tuple,
                               session_uid: int) -> Coroutine:
            # Final classification sets the flag before scheduling this; just-in-case only runs without it
            trigger = "final_classification" if handler.m_final_classification_processed else "just_in_case"
            recorder.requests.append(SaveRequestRecord(trigger, "pngt", session_uid))
            recorder.pngt_args.append(args)
            return _clear_task_slot(handler, "m_lap_telemetry_save_task",
                                    lambda: recorder.pngt_names.append(dest_path.name))

        async def manual_json(save_rsp: ManualSaveRsp) -> Dict[str, Any]:
            # Only a manual save awaits saveToDisk() here: just-in-case calls it inside its patched task
            recorder.requests.append(SaveRequestRecord("manual", "json", save_rsp.m_final_json["debug"]["session-uid"]))
            return {"status": "success", "message": save_rsp.m_file_name}

        def manual_lap_telemetry(_handler: F1TelemetryHandler, lap_telemetry_write: Optional[Tuple[Path, tuple]],
                                 session: Dict[str, Any], _progress: tuple) -> None:
            if lap_telemetry_write is not None:
                recorder.requests.append(SaveRequestRecord("manual", "pngt", session["session_uid"]))
                recorder.pngt_args.append(lap_telemetry_write[1])

        real_start_unified_save = F1TelemetryHandler.startUnifiedSave
        real_run_save = F1TelemetryHandler._runSave

        def start_unified_save(handler: F1TelemetryHandler, reason: SaveReason,
                               final_json: Optional[Dict[str, Any]] = None) -> Optional[SaveRequest]:
            request = real_start_unified_save(handler, reason, final_json)
            if request is not None:
                trigger = UNIFIED_TRIGGERS[reason]
                recorder.requests.append(SaveRequestRecord(trigger, "json", request.session_uid))
                if request.lap_telemetry_args is not None:
                    recorder.requests.append(SaveRequestRecord(trigger, "pngt", request.session_uid))
                    recorder.pngt_args.append(request.lap_telemetry_args)
            return request

        async def run_save(handler: F1TelemetryHandler, request: SaveRequest) -> bool:
            recorder.json_debug.append(dict(request.session_data["debug"]))
            if request.lap_telemetry_args is not None:
                recorder.pngt_names.append(request.dest_path.name)
            return await real_run_save(handler, request)

        monkeypatch.setattr(F1TelemetryHandler, "startUnifiedSave", start_unified_save)
        monkeypatch.setattr(F1TelemetryHandler, "_runSave", run_save)
        monkeypatch.setattr(F1TelemetryHandler, "_autoSaveJsonTask", auto_json)
        monkeypatch.setattr(F1TelemetryHandler, "_saveJustInCaseJsonTask", just_in_case_json)
        monkeypatch.setattr(F1TelemetryHandler, "_autoSaveLapTelemetryTask", auto_lap_telemetry)
        monkeypatch.setattr(ManualSaveRsp, "saveToDisk", manual_json)
        monkeypatch.setattr(F1TelemetryHandler, "fireLapTelemetryWrite", manual_lap_telemetry)


async def _clear_task_slot(handler: F1TelemetryHandler, slot: str,
                           on_run: Optional[Callable[[], None]] = None) -> None:
    # The real task clears its handle when it finishes, which is what lets the next save start
    if on_run is not None:
        on_run()
    setattr(handler, slot, None)


async def saves_finished(handler: F1TelemetryHandler) -> None:
    """Wait for every save task handler has started, in either save format."""
    await asyncio.gather(*handler.m_save_tasks)


class TokenRecorder:
    """Replaces the named report_*_from_child functions in a module's namespace (they are imported by
    name) with a recorder of (name, arg)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, module: ModuleType, names: Sequence[str]) -> None:
        self.records: List[Tuple[str, Any]] = []
        for name in names:
            monkeypatch.setattr(module, name, self._recorder(name))

    def _recorder(self, name: str) -> Callable[[Any], None]:
        def record(arg: Any = None) -> None:
            self.records.append((name, arg))
        return record

# ------------------------- LAP SCENARIOS ------------------------------------------------------------------------------

# Silverstone: finish line before the pit garage. Monaco: pit garage before the finish line
LAP_TRACKS = [track_param(TrackID.Silverstone, "normal"), track_param(TrackID.Monaco, "weird")]
LAP_TRACK_LENGTHS = {TrackID.Silverstone: 5891, TrackID.Monaco: 3337}
GARAGE, OUT_LAP, FLYING, IN_LAP, ON_TRACK = (LapData.DriverStatus.IN_GARAGE, LapData.DriverStatus.OUT_LAP,
                                             LapData.DriverStatus.FLYING_LAP, LapData.DriverStatus.IN_LAP,
                                             LapData.DriverStatus.ON_TRACK)


def _landed_after(manager: InjectingTelemetryManager, landing: CarSpec) -> PacketLapData:
    """The last LAP_DATA with the landing car on its landing lap, at or before its landing distance."""
    for packet in reversed(manager.injected):
        if isinstance(packet, PacketLapData):
            lap_data = packet.m_lapData[landing.index]
            if lap_data.m_currentLapNum == landing.lap and lap_data.m_lapDistance <= landing.lap_distance:
                return packet
    raise AssertionError(f"A flashback can't land at {landing.lap_distance} on lap {landing.lap}: not driven yet")


def _landing(manager: InjectingTelemetryManager, landing: CarSpec, after: Optional[PacketLapData] = None) -> CarSpec:
    """landing with its lap timer half a second past that of after, the LAP_DATA it lands behind. Unchanged if it has a
    lap time of its own, or if the timer stood at 0 there."""
    after = after or _landed_after(manager, landing)
    lap_time_ms = after.m_lapData[landing.index].m_currentLapTimeInMS
    return landing if landing.lap_time_ms or not lap_time_ms else replace(landing, lap_time_ms=lap_time_ms + 500)


async def flashback(manager: InjectingTelemetryManager, packets: Packets, landing: CarSpec, session_uid: int,
                    overall_frame: Optional[int] = None, after: Optional[PacketLapData] = None) -> None:
    """A FLBK event, on overall_frame if given, then a LAP_DATA with the landing car. The landing's frame goes back to
    just after the flashback's target frame (half the last injected one). Its overall frame keeps counting up. Unless
    landing has one, its lap time is just past that of after, the LAP_DATA it lands behind. By default that's the last
    one with the car at or before the landing distance on that lap, so pass it when the car was there more than once."""
    landing = _landing(manager, landing, after)
    target_frame = manager.injected[-1].m_header.m_frameIdentifier // 2
    await manager.inject(packets.event(
        PacketEventData.EventPacketType.FLASHBACK, PacketEventData.Flashback.from_values(frame_identifier=target_frame),
        session_uid=session_uid, overall_frame=overall_frame))
    await manager.inject(packets.lap(landing, session_uid=session_uid, frame=target_frame + 1))


async def unannounced_rewind(manager: InjectingTelemetryManager, packets: Packets, landing: CarSpec,
                             session_uid: int) -> None:
    """A LAP_DATA with the landing car put back to where it was before, its lap time as in flashback(). There is no FLBK
    event, and the frames keep counting up."""
    await manager.inject(packets.lap(_landing(manager, landing), session_uid=session_uid))


async def button_events(manager: InjectingTelemetryManager, packets: Packets, count: int, session_uid: int,
                        overall_frame: int) -> None:
    """count BUTTON_STATUS events (UDP action 5), all on overall_frame."""
    for _ in range(count):
        await manager.inject(packets.event(
            PacketEventData.EventPacketType.BUTTON_STATUS,
            PacketEventData.Buttons.from_status(PacketEventData.Buttons.udp_action_flag(5)),
            session_uid=session_uid, overall_frame=overall_frame))


class PlayerCar:
    """The player's car (index 0) in one session on a LAP_TRACKS track. Lap distances read back are rounded to
    0.1 m: they're float32 on the wire, so 0.6 comes back as 0.6000000238."""

    def __init__(self, manager: InjectingTelemetryManager, packets: Packets, state: SessionState, track: TrackID,
                 session_uid: int = 100) -> None:
        self.manager = manager
        self.packets = packets
        self.state = state
        self.track = track
        self.session_uid = session_uid
        self.session_type = ""
        self.formula = PacketSessionData.FormulaType.F1_MODERN

    @property
    def driver(self) -> DataPerDriver:
        """The player's DataPerDriver."""
        return self.state.m_driver_data[0]

    async def session(self, session_type: SessionType24,
                      formula: PacketSessionData.FormulaType = PacketSessionData.FormulaType.F1_MODERN) -> None:
        """SESSION and PARTICIPANTS for a session_type session of formula on this track."""
        self.session_type = session_type.name
        self.formula = formula
        with allure.step(f"{session_type} at {self.track.name}"):
            await self._session_packet()
            await self.manager.inject(self.packets.participants(player("Player"), session_uid=self.session_uid))

    async def baseline(self, status: LapData.DriverStatus, distance: float, *, fuel: float, wear: float,
                       fitted_idx: int, in_pits: bool = False) -> None:
        """Every packet copy the lap-0 snapshot needs, on lap 1 in status at distance: the snapshot is taken with
        fuel and wear, and the tyre stint on fitted_idx starts from it. Call after session()."""
        with allure.step(f"Lap-0 baseline: {status.name} at {distance}, fuel {fuel} kg, wear {wear}%, "
                         f"set {fitted_idx}"):
            await self.drive(status, 1, distance, in_pits=in_pits)
            await self.speed(0)
            await self.car_status(fuel=fuel)
            if self.packets.packet_format >= 2026:
                await self.manager.inject(self.packets.car_telemetry_2(session_uid=self.session_uid))
            await self.car_damage(wear)
            await self.tyre_sets(fitted_idx)
            await self._session_packet()     # the max safety car status, for a driver with a position and a name
            await self.drive(status, 1, distance, in_pits=in_pits)      # lap-0 snapshot
            await self.tyre_sets(fitted_idx)            # the stint starts from it
        assert 0 in self.snapshot_laps()
        assert self.stints() == [(fitted_idx, [(0, wear)])]

    async def car_status(self, *, fuel: float, mguk_mj: float = 0.0, ers_store_mj: float = 0.0,
                         mguh_mj: float = 0.0, deployed_mj: float = 0.0,
                         compound: VisualTyreCompound = VisualTyreCompound.MEDIUM, tyre_age: int = 0,
                         harvest_limit_mj: float = 0.0) -> None:
        """CAR_STATUS: fuel in kg, the ERS store, the MGU-K and MGU-H harvest and deployment this lap in MJ, the tyres'
        compound and age in laps, and the MGU-K harvest limit per lap in MJ."""
        with allure.step(f"Car status: fuel {fuel} kg, MGU-K {mguk_mj} MJ, MGU-H {mguh_mj} MJ, "
                         f"deployed {deployed_mj} MJ, ERS store {ers_store_mj} MJ, {compound} tyres {tyre_age} laps old, "
                         f"harvest limit {harvest_limit_mj} MJ"):
            await self.manager.inject(self.packets.car_status(
                fuel_and_ers(0, fuel_in_tank=fuel, ers_harvested_mguk=mguk_mj * 1e6,
                             ers_store_energy=ers_store_mj * 1e6, ers_harvested_mguh=mguh_mj * 1e6,
                             ers_deployed=deployed_mj * 1e6, compound=compound, tyres_age_laps=tyre_age,
                             ers_harvest_limit=harvest_limit_mj * 1e6),
                session_uid=self.session_uid))

    async def car_damage(self, wear: float, rear_wing: int = 0) -> None:
        """CAR_DAMAGE with all four tyres at wear percent, and the rear wing's damage at rear_wing percent."""
        with allure.step(f"Car damage: tyre wear {wear}%, rear wing {rear_wing}%"):
            await self.manager.inject(self.packets.car_damage(damage(0, tyre_wear=wear, rear_wing_damage=rear_wing),
                                                              session_uid=self.session_uid))

    async def tyre_sets(self, fitted_idx: int) -> None:
        """TYRE_SETS with fitted_idx fitted."""
        with allure.step(f"Tyre sets: set {fitted_idx} fitted"):
            await self.manager.inject(self.packets.tyre_sets(car_idx=0, fitted_idx=fitted_idx,
                                                             session_uid=self.session_uid))

    async def overtake(self, active: bool) -> None:
        """CAR_TELEMETRY_2 as the session's formula sends it: overtake mode on or off in F1_26. Every other formula
        is on the old regulations, with the flag never set."""
        regs = self.formula == PacketSessionData.FormulaType.F1_26
        with allure.step(f"Overtake mode {'on' if active and regs else 'off'}, 2026 regulations {regs}"):
            await self.manager.inject(self.packets.car_telemetry_2(
                session_uid=self.session_uid, overtake_active=active and regs, regulations_2026=regs))

    async def speed(self, kmph: int) -> None:
        """CAR_TELEMETRY at kmph."""
        await self.manager.inject(self.packets.car_telemetry(speed(0, kmph), session_uid=self.session_uid))

    async def start_lights(self, num_lights: int) -> None:
        """A START_LIGHTS event with num_lights lit."""
        await self.manager.inject(self.packets.event(PacketEventData.EventPacketType.START_LIGHTS,
                                                     PacketEventData.StartLights.from_values(num_lights),
                                                     session_uid=self.session_uid))

    async def lights_out(self) -> None:
        """A LIGHTS_OUT event."""
        await self.manager.inject(self.packets.event(PacketEventData.EventPacketType.LIGHTS_OUT, None,
                                                     session_uid=self.session_uid))

    async def position(self, x: float, y: float, z: float, yaw: float) -> None:
        """MOTION with the car at world position (x, y, z), facing yaw radians."""
        await self.manager.inject(self.packets.motion(world_position(0, x=x, y=y, z=z, yaw=yaw),
                                                      session_uid=self.session_uid))

    async def session_tick(self) -> None:
        """A SESSION packet, as the game sends twice a second. It gives the lap in progress its safety car status,
        which makes it a racing lap for the fuel and wear projections."""
        with allure.step("Session tick"):
            await self._session_packet()

    async def _session_packet(self) -> None:
        await self.manager.inject(self.packets.session(
            session_uid=self.session_uid, session_type=self.session_type, track=self.track, total_laps=5,
            track_length=LAP_TRACK_LENGTHS[self.track], formula=self.formula))

    def sector_at(self, distance: float) -> LapData.Sector:
        """The sector distance is in, with the track cut into thirds. A negative distance counts back from the line, as on
        the grid and on most out laps."""
        length = LAP_TRACK_LENGTHS[self.track]
        distance, third = distance % length, length / 3
        if distance < third:
            return LapData.Sector.SECTOR1
        return LapData.Sector.SECTOR2 if distance < 2 * third else LapData.Sector.SECTOR3

    async def drive(self, status: LapData.DriverStatus, lap: int, *distances: float, in_pits: bool = False,
                    sector: Optional[LapData.Sector] = None, lap_time_ms: Optional[int] = None) -> None:
        """One LAP_DATA per distance, in status on lap. in_pits sends the PITTING pit status. The sector is the one the
        distance is in unless given. The lap timer counts up unless lap_time_ms is given: see Packets.drive()."""
        where = " in the pits" if in_pits else ""
        pit_status = (LapData.PitStatus.PITTING if in_pits else LapData.PitStatus.NONE).value
        with allure.step(f"{status.name} lap {lap}{where}: {', '.join(str(d) for d in distances)}"):
            for distance in distances:
                for packet in self.packets.drive(0, lap=lap, distances=[distance], session_uid=self.session_uid,
                                                 status=status, pit_status=pit_status,
                                                 sector=sector or self.sector_at(distance), lap_time_ms=lap_time_ms):
                    await self.manager.inject(packet)

    async def drive_timed(self, status: LapData.DriverStatus, lap: int, *samples: Tuple[float, int]) -> None:
        """One LAP_DATA per (distance, lap time in ms), in status on lap."""
        with allure.step(f"{status.name} lap {lap}: {', '.join(f'{d} m at {ms} ms' for d, ms in samples)}"):
            for distance, lap_time_ms in samples:
                await self.manager.inject(self.packets.lap(
                    car(0, lap=lap, lap_distance=distance, status=status, lap_time_ms=lap_time_ms),
                    session_uid=self.session_uid))

    async def flashback(self, status: LapData.DriverStatus, lap: int, distance: float,
                        overall_frame: Optional[int] = None, in_pits: bool = False,
                        sector: Optional[LapData.Sector] = None,
                        after: Optional[PacketLapData] = None) -> None:
        """A FLBK event, on overall_frame if given, then the LAP_DATA the car lands in: status, on lap, at distance.
        It lands just past after, by default the last LAP_DATA at or before distance on that lap. See flashback()."""
        with allure.step(f"Flashback, landing {status.name} lap {lap} at {distance}"):
            pit_status = (LapData.PitStatus.PITTING if in_pits else LapData.PitStatus.NONE).value
            await flashback(self.manager, self.packets,
                            car(0, lap=lap, lap_distance=distance, status=status, pit_status=pit_status,
                                sector=sector or self.sector_at(distance)),
                            self.session_uid, overall_frame, after)

    def lap_data(self) -> List[PacketLapData]:
        """Every LAP_DATA sent so far, oldest first, e.g. for flashback()'s after."""
        return [packet for packet in self.manager.injected if isinstance(packet, PacketLapData)]

    def completed_laps(self) -> Dict[int, List[float]]:
        """The lap recorder's completed laps, as lap number -> lap distances."""
        return {lap.metadata.lap_number: _distances(lap.telemetry["lap_distance"])
                for lap in self.driver.m_tel_rec.export().completed_laps}

    def in_progress_lap(self) -> Optional[Tuple[int, List[float]]]:
        """The lap recorder's in-progress lap as (lap number, lap distances), or None if it holds no samples."""
        lap = self.driver.m_tel_rec.export().in_progress_lap
        return None if lap is None else (lap.metadata.lap_number, _distances(lap.telemetry["lap_distance"]))

    def pit_flags(self) -> Dict[int, Tuple[bool, bool]]:
        """(pit_in_lap, pit_out_lap) as a save would write them, per lap number, the in-progress lap included."""
        export = self.driver.exportTelemetry()
        laps = [*export.completed_laps, *([export.in_progress_lap] if export.in_progress_lap else [])]
        return {lap.metadata.lap_number: (lap.metadata.pit_in_lap, lap.metadata.pit_out_lap) for lap in laps}

    def snapshot_laps(self) -> Set[int]:
        """The laps with a per-lap snapshot, lap 0 included. Completed laps only."""
        return {lap for lap in self.driver.m_per_lap_snapshots if self.driver.getLapSnapshot(lap)}

    def standing_starts(self) -> Dict[int, bool]:
        """standing_start as a save would write it, per lap number, the in-progress lap included."""
        export = self.driver.exportTelemetry()
        laps = [*export.completed_laps, *([export.in_progress_lap] if export.in_progress_lap else [])]
        return {lap.metadata.lap_number: lap.metadata.standing_start for lap in laps}

    def fuel(self, lap: int) -> float:
        """Fuel in the per-lap snapshot of lap, in kg to 0.001."""
        return round(self.driver.m_per_lap_snapshots[lap].m_car_status_packet.m_fuelInTank, 3)

    def stints(self) -> List[Tuple[int, List[Tuple[int, float]]]]:
        """The tyre set history: (fitted index, [(lap number, front left wear)]) per stint, oldest first. Wear is
        rounded to 0.001 %."""
        return [(stint.m_fitted_index, [(sample.lap_number, round(sample.fl_tyre_wear, 3))
                                        for sample in stint.m_tyre_wear_history])
                for stint in self.driver.m_tyre_info.m_tyre_set_history_manager.m_history]

    def delta_laps(self) -> Dict[int, List[float]]:
        """The delta manager's laps, as lap number -> lap distances."""
        # Its only read of the stored laps is this debug dump
        dump = self.driver.m_delta_mgr._dump_state()
        return {lap: _distances([distance for distance, _ in points]) for lap, points in dump.items()}


def _distances(distances: List[float]) -> List[float]:
    return [round(distance, 1) for distance in distances]


_UNOWNED_TYPES = (type, ModuleType, FunctionType, BuiltinFunctionType, MethodType, CodeType)


def gc_visits(root: object) -> int:
    """How many references every full collection follows through the GC-tracked objects reachable from root: each
    item of a list counts, tracked or not. Stops at classes, modules, functions and code, which belong to the program
    rather than to root."""
    seen = set()
    stack = [root]
    visits = 0
    while stack:
        obj = stack.pop()
        if id(obj) in seen or isinstance(obj, _UNOWNED_TYPES):
            continue
        seen.add(id(obj))
        if gc.is_tracked(obj):
            referents = gc.get_referents(obj)
            visits += len(referents)
            stack.extend(referents)
    return visits

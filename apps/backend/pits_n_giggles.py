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
from typing import Any, Dict, List, override

from apps.backend.app_ctx import AppCtx
from apps.backend.intf_layer import (highFreqLocalUpdateTask,
                                     lowFreqLocalUpdateTask,
                                     referenceLapsUpdateTask)
from apps.backend.intf_layer.ipc import (handleCaptureConfigChange,
                                         handleForwardingConfigChange,
                                         handleLapAnalyzerConfigChange,
                                         handleManualSave,
                                         handleUdpActionCodesChange)
from apps.backend.intf_layer.request_handlers import handleDriverInfoRequest, handleReferenceLapRequest
from apps.backend.state_mgmt_layer import (SessionState,
                                           initStateManagementLayer)
from apps.backend.state_mgmt_layer.intf import RaceInfoData
from apps.backend.telemetry_layer import F1TelemetryHandler, initTelemetryLayer
from lib.ipc import ShutdownBlocker
from lib.subsystem import (AsyncSubsystem, PngSubsysId, PubSubRole, SubsystemArgs,
                           arg, run_subsystem)

# -------------------------------------- CLASS  DEFINITIONS ------------------------------------------------------------

@dataclass(frozen=True)
class BackendArgs(SubsystemArgs):
    """The backend's flags, on top of the base --config-file and --debug."""

    replay_server: bool = arg(False, "Enable the TCP replay debug server")

class BackendSubsystem(AsyncSubsystem[BackendArgs]):
    """The dumb core - receives telemetry from the game, analyses it, and publishes the result.

    Has no HTTP server of its own: it publishes over pub/sub and answers pull requests over the
    router/dealer channel, and apps/web owns all browser-facing serving.
    """


    SUBSYS_ID = PngSubsysId.BACKEND
    PUBSUB = PubSubRole.PUBLISHER
    DEALER = True
    PROCESS_POOL_WORKERS = 1  # .pngt export's CPU-bound compression, off the event loop's GIL

    PROFILE = False

    def __init__(self) -> None:
        """Build the three backend layers and wire them to the IPC surfaces.

        The base has already parsed args, built the logger, loaded config and stood up the IPC
        handles, so everything below can be done here rather than in a second phase.
        """

        super().__init__()
        self.logger.info(
            "Starting F1 telemetry backend. NOTE: The tables will be empty until the red lights appear "
            "on the screen before the race start - that is when the game starts sending telemetry data")

        ctx = AppCtx(
            logger=self.logger,
            settings=self.settings,
            subsystem=self)

        self.session_state: SessionState = initStateManagementLayer(ctx)

        self.telemetry_handler: F1TelemetryHandler = initTelemetryLayer(
            ctx,
            replay_server=self.args.replay_server,
            session_state=self.session_state)

        self._register_dealer_routes()
        self._register_mgmt_routes()
        self._register_publish_tasks()

    def _register_dealer_routes(self) -> None:
        """Answer the pull requests apps/web bridges from the browser."""

        @self.dealer.route("driver-info-request")
        async def _driver_info_request(data: dict, sender: str) -> dict:
            self.logger.debug("Received driver info request via router: %s from %s", data, sender)
            result = handleDriverInfoRequest(self.session_state, data.get("index"))
            if result.ok:
                return {"ok": True, "data": result.data}
            return {"ok": False, "error": result.detail, "error_code": result.error.name, "data": None}

        @self.dealer.route("reference-lap-request")
        async def _reference_lap_request(data: dict, sender: str) -> dict:
            self.logger.debug("Received reference lap request via router: %s from %s", data, sender)
            result = handleReferenceLapRequest(self.session_state, data.get("mode"))
            if result.ok:
                return {"ok": True, "data": result.data}
            return {"ok": False, "error": result.detail, "error_code": result.error.name, "data": None}

        @self.dealer.route("race-info-request")
        async def _race_info_request(_data: dict, sender: str) -> dict:
            self.logger.debug("Received race info request via router from %s", sender)
            return RaceInfoData(self.session_state).toJSON()

    def _register_mgmt_routes(self) -> None:
        """Commands the launcher sends when the user changes settings or asks for a save."""

        @self.mgmt.on("manual-save")
        async def _manual_save(_args: dict) -> dict:
            return await handleManualSave(
                logger=self.logger, session_state=self.session_state, telemetry_handler=self.telemetry_handler)

        @self.mgmt.on("udp-action-codes-change")
        async def _udp_action_codes_change(args: dict) -> dict:
            return await handleUdpActionCodesChange(args, self.logger, self.telemetry_handler)

        @self.mgmt.on("forwarding-config-change")
        async def _forwarding_config_change(args: dict) -> dict:
            return await handleForwardingConfigChange(args, self.logger, self.telemetry_handler)

        @self.mgmt.on("capture-config-change")
        async def _capture_config_change(args: dict) -> dict:
            return await handleCaptureConfigChange(
                args, self.logger, self.telemetry_handler, self.session_state)

        @self.mgmt.on("lap-analyzer-config-change")
        async def _lap_analyzer_config_change(args: dict) -> dict:
            return await handleLapAnalyzerConfigChange(args, self.logger, self.session_state)

    def _register_publish_tasks(self) -> None:
        """The periodic publishes, one task per topic. Aperiodic frontend/HUD notifications are fired directly
        by the telemetry handler via fire_and_forget - see initTelemetryLayer."""

        self.add_periodic(
            self.settings.Display.local_telemetry_interval_ms,
            lowFreqLocalUpdateTask,
            self.session_state,
            self.publisher,
            name="Low Frequency Local Update Task")

        self.add_periodic(
            self.settings.Display.local_telemetry_interval_ms,
            referenceLapsUpdateTask,
            self.session_state,
            self.publisher,
            name="Reference Laps Update Task")

        self.add_periodic(
            self.settings.Display.hud_refresh_interval,
            highFreqLocalUpdateTask,
            self.session_state,
            self.publisher,
            self.settings.StreamOverlay.show_sample_data_at_start,
            name="High Frequency Local Update Task")

    @override
    def collect_stats(self) -> Dict[str, Any]:
        """Return ingress (telemetry in) and egress (IPC out) stats.

        Returns:
            Dict[str, Any]: Stats body
        """

        return {
            "ingress": self.telemetry_handler.getStats(),
            "egress": {
                "ipc_pub": self.publisher.get_stats(),
                "dealer": self.dealer.get_stats(),
            },
        }

    @override
    def get_shutdown_blockers(self, _reason: str) -> List[ShutdownBlocker]:
        """An unsaved session, or a save still being written."""

        return self.telemetry_handler.getShutdownBlockers()

    @override
    async def on_shutdown(self, reason: str) -> None:
        """Stop the telemetry handler.

        The base closes the publisher and dealer once this returns.

        Args:
            reason (str): Why the shutdown was requested
        """

        self.logger.debug("Shutting down the backend. Reason: %s", reason)
        await self.telemetry_handler.stop()

# -------------------------------------- ENTRY POINT -------------------------------------------------------------------

def entry_point():
    """Entry point"""

    run_subsystem(BackendSubsystem)

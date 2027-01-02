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

from pydantic import ValidationError

from apps.backend.state_mgmt_layer import SessionState
from apps.backend.state_mgmt_layer.intf import ManualSaveRsp
from apps.backend.state_mgmt_layer.save_request import SaveReason
from apps.backend.telemetry_layer import F1TelemetryHandler
from lib.config import CaptureSettings, LapAnalyzerSettings
from lib.logger import PngLogger

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def _formatDiff(diff: dict, prefix: str = "") -> list[str]:
    """Flatten a (possibly nested) ConfigDiffMixin diff into 'path: old -> new' lines."""
    lines = []
    for key, value in diff.items():
        path = f"{prefix}{key}"
        if "old_value" in value and "new_value" in value:
            lines.append(f"{path}: {value['old_value']} -> {value['new_value']}")
        else:
            lines.extend(_formatDiff(value, f"{path}."))
    return lines

async def handleManualSave(
        logger: PngLogger,
        session_state: SessionState,
        telemetry_handler: F1TelemetryHandler,
        ) -> dict:
    """Handle manual save command. Writes both race-info JSON and the .pngt telemetry
    dump, same as the auto-save paths (final classification, just-in-case).

    With unified saves on, both go into one container that is written in the background, so the
    response only says where it will land.

    Returns:
        dict: "status" and "message". On success also "path", the file with the session data. It only exists once
            complete. With separate files it already does, while the .pngt is still being written.
    """

    if telemetry_handler.unified_save_enabled:
        request = telemetry_handler.startUnifiedSave(SaveReason.MANUAL)
        if request is None:
            return {"status": "error", "message": "No data available to save"}
        path = str(request.dest_path)
        return {"status": "success", "message": path, "path": path}

    # Captured now, synchronously, before ManualSaveRsp's own await -- a session change
    # landing on the ingress task mid-save must not be able to corrupt this write.
    session = telemetry_handler.getSessionDetail()
    progress = telemetry_handler.getSessionProgress()
    try:
        save_rsp = ManualSaveRsp(logger, session_state, telemetry_handler.session_dir)
        lap_telemetry_write = telemetry_handler.prepareLapTelemetryWrite()
        rsp = await save_rsp.saveToDisk()
    except ValueError as e:
        return {"status": "error", "message": str(e)}
    except Exception as e:  # pylint: disable=broad-except
        logger.exception("Unexpected error during manual save")
        return {"status": "error", "message": f"{e.__class__.__name__}: {e}"}

    # This write can hog the IPC/mgmt task. This will cause heartbeats to miss and the
    # launcher to kill the core subsystem. Hence a background task, in the process pool
    # saveToDisk() reports a failed write in rsp rather than raising
    if rsp["status"] == "success":
        telemetry_handler.fireLapTelemetryWrite(lap_telemetry_write, session, progress)
    return rsp

async def handleForwardingConfigChange(
        msg: dict,
        logger: PngLogger,
        telemetry_handler: F1TelemetryHandler) -> dict:
    """Handle forwarding-config-change command: update targets without restarting the backend."""

    targets = [(t['host'], t['port']) for t in msg.get('targets', [])]
    logger.info("Received forwarding config change. Targets: %s", targets)
    try:
        telemetry_handler.update_forwarding_targets(targets)
    except (OSError, TypeError, ValueError) as e:
        logger.exception("Failed to update forwarding targets: %s", e)
        return {'status': 'failure', 'message': str(e)}
    return {'status': 'success'}

async def handleUdpActionCodesChange(
        msg: dict,
        logger: PngLogger,
        telemetry_handler: F1TelemetryHandler) -> dict:
    """Handle udp-action-codes-change: {"changes": {field: code or None}}, applied together"""

    changes = msg.get('changes')
    logger.info("Received udp action codes change command. Changes: %s", changes)
    if not isinstance(changes, dict):
        return {'status': 'failure', 'message': f"Invalid udp action codes change: {changes}"}
    try:
        telemetry_handler.updateUdpActionCodes(changes)
    except KeyError as e:
        logger.error("Invalid udp action code field(s): %s", e)
        return {'status': 'failure', 'message': f"Invalid udp action code field(s): {e}"}
    except Exception as e: # pylint: disable=broad-exception-caught
        logger.exception("Error updating udp action code: %s", e)
        return {'status': 'failure', 'message': f"Error updating udp action code: {e}"}
    return {'status': 'success'}

async def handleCaptureConfigChange(
        msg: dict,
        logger: PngLogger,
        telemetry_handler: F1TelemetryHandler,
        session_state: SessionState) -> dict:
    """Handle capture-config-change command: update capture settings without restarting the backend.

    The launcher sends the whole Capture section; each layer below picks out the fields it owns.
    """

    try:
        capture_settings = CaptureSettings(**msg['capture'])
    except (KeyError, TypeError, ValidationError) as e:
        logger.error("Invalid capture config change payload: %s", e)
        return {'status': 'failure', 'message': f"Invalid capture config change payload: {e}"}

    logger.silent("Received capture config change command. Settings: %s", capture_settings)
    try:
        telemetry_handler.updateCaptureSettings(capture_settings)
        session_state.updateCaptureSettings(capture_settings)
    except Exception as e: # pylint: disable=broad-exception-caught
        logger.exception("Error updating capture settings: %s", e)
        return {'status': 'failure', 'message': f"Error updating capture settings: {e}"}
    return {'status': 'success'}

async def handleLapAnalyzerConfigChange(
        msg: dict,
        logger: PngLogger,
        session_state: SessionState) -> dict:
    """Handle lap-analyzer-config-change command: swap in the new lap analyzer settings without restarting
    the backend. The launcher sends the whole LapAnalyzer section.
    """

    try:
        lap_analyzer_settings = LapAnalyzerSettings(**msg['lap_analyzer'])
    except (KeyError, TypeError, ValidationError) as e:
        logger.error("Invalid lap analyzer config change payload: %s", e)
        return {'status': 'failure', 'message': f"Invalid lap analyzer config change payload: {e}"}

    diff = session_state.m_lap_analyzer_settings.diff(lap_analyzer_settings)
    logger.silent("Received lap analyzer config change command. Changes: %s", ", ".join(_formatDiff(diff)))
    session_state.updateLapAnalyzerSettings(lap_analyzer_settings)
    return {'status': 'success'}

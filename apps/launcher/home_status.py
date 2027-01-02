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

"""What the simple view says, worked out from the managers' state and the settings. No widgets here."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional, Tuple

from apps.launcher.radio_quotes import RadioQuote
from apps.launcher.subsystems.base_mgr import AppState, SubsystemHealth
from lib.config import CaptureSettings, PngSettings

# -------------------------------------- TYPES -------------------------------------------------------------------------

class Part(Enum):
    """The subsystems the banner speaks for, the worst one to lose first. MCP is opt-in and left out on purpose."""
    BROKER = "An internal part of the app crashed."
    CORE = "The telemetry reader crashed."
    WEB = "The dashboard crashed."
    OVERLAYS = "The overlays crashed."


class Tone(Enum):
    """How the banner is coloured."""
    NEUTRAL = "neutral"
    GOOD = "good"
    WARNING = "warning"
    ERROR = "error"


class BannerAction(Enum):
    """A button in the banner. The value is its text."""
    SHOW_HOW = "Show me how"
    TRY_AGAIN = "Try again"
    CHANGE_PORT = "Change port"
    RESTART = "Restart"
    GET_HELP = "Get help"
    START = "Start"


@dataclass(frozen=True)
class Banner:
    """One state of the status banner.

    Attributes:
        text: Shown under the title, as rich text. Keep it to one short line
        tips: Longer help as rich text, collapsed until the user asks for it
        part: What TRY_AGAIN, RESTART and START act on
        settings_path: The setting that CHANGE_PORT opens
    """
    tone: Tone
    title: str
    text: str = ""
    actions: Tuple[BannerAction, ...] = ()
    part: Optional[Part] = None
    settings_path: Optional[str] = None
    tips: str = ""


@dataclass(frozen=True)
class StatusDetail:
    """One of the small facts next to the banner. Clicking it opens settings_path, a section or a field."""
    label: str
    value: str
    settings_path: str
    tooltip: str = ""

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def get_banner(health: Mapping[Part, SubsystemHealth], receiving: Optional[bool], settings: PngSettings,
               quote: RadioQuote, lan_address: Optional[str]) -> Banner:
    """The one thing the banner should say now. With several problems, the worst one.

    Args:
        health (Mapping[Part, SubsystemHealth]): Every part's health
        receiving (Optional[bool]): BackendAppMgr.receiving
        settings (PngSettings): Current settings
        quote (RadioQuote): A radio quote, shown while receiving
        lan_address (Optional[str]): This PC's address for a console, if it has one
    """
    for part in Part:
        if health[part].gave_up:
            return _get_gave_up_banner(part, health[part], settings)
    for part in Part:
        if health[part].will_restart:
            return Banner(Tone.WARNING, "Something crashed. Restarting...", part.value)

    # Without these two there is no data at all. The overlays and the dashboard say so on their own cards
    for part in (Part.BROKER, Part.CORE):
        if health[part].state is AppState.STOPPED:
            return Banner(Tone.NEUTRAL, "Telemetry is off", "Nothing is shown or recorded until you start it.",
                          (BannerAction.START,), part)
        if health[part].state is AppState.STOPPING:
            return Banner(Tone.NEUTRAL, "Stopping...")
    if any(health[part].state in (AppState.STARTING, AppState.RESTARTING)
           for part in (Part.BROKER, Part.CORE, Part.WEB)):
        return Banner(Tone.NEUTRAL, "Starting up...")

    if receiving:
        return Banner(Tone.GOOD, "Receiving data from F1",
                      f'<i>"{quote.text}"</i> <span style="color: #a0a0a0">{quote.source}</span>')
    if receiving is False:
        return Banner(Tone.WARNING, "F1 stopped sending data", "Normal if you closed the game.")
    return Banner(Tone.NEUTRAL, "Waiting for F1", "Data starts once you are on track.", (BannerAction.SHOW_HOW,),
                  tips=_get_game_setup_text(settings, lan_address))


def _get_gave_up_banner(part: Part, health: SubsystemHealth, settings: PngSettings) -> Banner:
    path = health.exit_reason.settings_path if health.exit_reason else None
    if path is None:
        return Banner(Tone.ERROR, "Something went wrong", part.value,
                      (BannerAction.RESTART, BannerAction.GET_HELP), part)
    section, field = path.split(".")
    port = getattr(getattr(settings, section), field)
    return Banner(Tone.ERROR, f"Another app is using port {port}", "Close it, or pick another port.",
                  (BannerAction.TRY_AGAIN, BannerAction.CHANGE_PORT), part, path)


def _get_game_setup_text(settings: PngSettings, lan_address: Optional[str]) -> str:
    """What to set in the game so that it sends its data here."""
    bind_address = settings.Network.bind_address
    if bind_address == "0.0.0.0":
        address = "<b>127.0.0.1</b> (this PC)"
        if lan_address:
            address += f" or <b>{lan_address}</b> (console or another PC)"
    else:
        address = f"<b>{bind_address}</b>"
    return ("In the game, open <b>Settings &gt; Telemetry Settings</b> and check:<br>"
            "&nbsp;&nbsp;UDP Telemetry: <b>On</b><br>"
            f"&nbsp;&nbsp;UDP Port: <b>{settings.Network.telemetry_port}</b><br>"
            f"&nbsp;&nbsp;UDP IP Address: {address}")


def get_status_details(settings: PngSettings) -> List[StatusDetail]:
    """The facts next to the banner, in display order."""
    lap_analyzer = "Off"
    if settings.LapAnalyzer.enable:
        lap_analyzer = "On" if any(settings.LapAnalyzer.Sensors.model_dump().values()) else "On, no sensors selected"

    targets = [f"{host}:{port}" for host, port in settings.Forwarding.forwarding_targets]
    forwarding = "Off"
    if targets:
        forwarding = f"{len(targets)} target" + ("s" if len(targets) > 1 else "")

    return [
        StatusDetail("Port", str(settings.Network.telemetry_port), "Network.telemetry_port"),
        StatusDetail("Lap analyzer", lap_analyzer, "LapAnalyzer"),
        StatusDetail("Forwarding", forwarding, "Forwarding", "\n".join(targets)),
    ]


def describe_sessions(summary: Optional[Dict[str, Any]], is_saving: bool, last_save_failed: bool,
                      capture: CaptureSettings, now: datetime) -> Tuple[str, str]:
    """The Sessions row: how many are saved (empty if unknown or none), and the line below it, as rich text.

    Args:
        summary (Optional[Dict[str, Any]]): WebAppMgr.sessions_summary
        is_saving (bool): BackendAppMgr.is_saving
        last_save_failed (bool): BackendAppMgr.last_save_failed
        capture (CaptureSettings): Current settings, for when nothing is saved yet
        now (datetime): Current local time
    """
    if is_saving:
        return "", "Saving..."
    if last_save_failed:
        return "", "The last session could not be saved"
    if summary is None:
        return "", "Looking for saved sessions..."
    if not summary["count"]:
        return "", _get_no_sessions_text(capture)

    latest = summary["latest"]
    name = ", ".join(filter(None, (latest["session-type"], latest["track"])))
    age = _get_age(latest["date"], now)
    text = f"Last saved: <b>{name}</b>"
    if age:
        text += f' <span style="color: #a0a0a0">{age}</span>'
    return f"{summary['count']} saved", text


def _get_no_sessions_text(capture: CaptureSettings) -> str:
    """Only promises the saves that are turned on."""
    kinds = [kind for enabled, kind in (
        (capture.post_race_data_autosave, "a race"),
        (capture.post_quali_data_autosave, "qualifying"),
        (capture.post_fp_data_autosave, "free practice"),
        (capture.post_tt_data_autosave, "a time trial"),
    ) if enabled]
    if not kinds:
        return "No sessions yet. Automatic saving is off, so use Save now during a session"
    listed = " or ".join(filter(None, (", ".join(kinds[:-1]), kinds[-1])))
    return f"No sessions yet. They are saved here automatically after {listed}"


def _get_age(date: str, now: datetime) -> str:
    """How long ago an ISO date was, or an empty string if it is missing or in the future."""
    if not date:
        return ""
    seconds = (now - datetime.fromisoformat(date)).total_seconds()
    if seconds < 0:
        return ""
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    days = int(seconds // 86400)
    return "1 day ago" if days == 1 else f"{days} days ago"

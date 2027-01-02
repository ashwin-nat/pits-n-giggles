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
#
"""What the simple view says: the banner, the status details, the Sessions row, the address pick and the quotes."""

import re
from datetime import datetime
from typing import Dict, List, Optional

import allure
import pytest

from apps.launcher.home_status import (Banner, BannerAction, Part, Tone,
                                       describe_sessions, get_banner,
                                       get_status_details)
from apps.launcher.lan_address import get_dashboard_hosts, rank_addresses
from apps.launcher.radio_quotes import RADIO_QUOTES, RadioQuote, pick_quote
from apps.launcher.subsystems.base_mgr import (AppState, ExitReason,
                                               SubsystemHealth)
from lib.config import (CaptureSettings, ForwardingSettings,
                        LapAnalyzerSensorSettings, LapAnalyzerSettings,
                        NetworkSettings, PngSettings)

pytestmark = allure.feature("Launcher simple view")

# ------------------------- HELPERS ------------------------------------------------------------------------------------

RUNNING = SubsystemHealth(AppState.RUNNING)
CRASH = ExitReason(1, "Crashed", "Crashed", "", can_restart=True)
GAVE_UP = SubsystemHealth(AppState.CRASHED, gave_up=True, exit_reason=CRASH)
CRASHED = SubsystemHealth(AppState.CRASHED, will_restart=True, exit_reason=CRASH)
RECOVERING = SubsystemHealth(AppState.RESTARTING, will_restart=True)
HUNG = SubsystemHealth(AppState.STOPPED, gave_up=True)
STOPPED = SubsystemHealth(AppState.STOPPED)
APPLYING_SETTINGS = SubsystemHealth(AppState.RESTARTING)

NOW = datetime(2027, 1, 2, 12, 0, 0)


def _port_conflict(settings_path: str) -> SubsystemHealth:
    reason = ExitReason(2, "Port Conflict", "Port in use", "", can_restart=False, settings_path=settings_path)
    return SubsystemHealth(AppState.CRASHED, gave_up=True, exit_reason=reason)


def _banner(health: Optional[Dict[Part, SubsystemHealth]] = None, receiving: Optional[bool] = None,
            settings: Optional[PngSettings] = None, lan_address: Optional[str] = "192.168.0.127") -> Banner:
    """The banner with every part running, except for those given."""
    return get_banner({part: RUNNING for part in Part} | (health or {}), receiving, settings or PngSettings(),
                      RadioQuote("Quote", "Alonso", 2015, "Japan"), lan_address)

# ------------------------- BANNER -------------------------------------------------------------------------------------

@allure.story("Banner")
@pytest.mark.parametrize("receiving, tone, title", [
    (None, Tone.NEUTRAL, "Waiting for F1"),
    (True, Tone.GOOD, "Receiving data from F1"),
    (False, Tone.WARNING, "F1 stopped sending data"),
])
@allure.title("With everything running and receiving={receiving}, the banner says: {title}")
def test_data_states(receiving: Optional[bool], tone: Tone, title: str):
    """Every part is running, and the game never sent data, is sending it, or stopped.

    Expected: the matching title and colour. Only the receiving state has the quote and its source."""
    banner = _banner(receiving=receiving)

    assert (banner.tone, banner.title) == (tone, title)
    assert ("Quote" in banner.text) == (receiving is True)
    assert ("Alonso, Japan 2015" in banner.text) == (receiving is True)


@allure.story("Banner")
@pytest.mark.parametrize("part", list(Part), ids=lambda part: part.name)
@pytest.mark.parametrize("health, title, actions", [
    (CRASHED, "Something crashed. Restarting...", ()),
    (RECOVERING, "Something crashed. Restarting...", ()),
    (GAVE_UP, "Something went wrong", (BannerAction.RESTART, BannerAction.GET_HELP)),
    (HUNG, "Something went wrong", (BannerAction.RESTART, BannerAction.GET_HELP)),
], ids=["crashed", "recovering", "gave up", "hung"])
@allure.title("A failure of {part.name} is shown even while data arrives")
def test_failures(part: Part, health: SubsystemHealth, title: str, actions: tuple):
    """One part fails while the last thing Core reported was that data is arriving.

    Expected: the failure wins over the data state, names what failed, and its buttons act on that part."""
    banner = _banner({part: health}, receiving=True)

    assert (banner.title, banner.text, banner.actions) == (title, part.value, actions)
    assert not actions or banner.part is part


@allure.story("Banner")
@pytest.mark.parametrize("part, path", [
    (Part.CORE, "Network.telemetry_port"),
    (Part.WEB, "Network.server_port"),
    (Part.BROKER, "Network.broker_xsub_port"),
], ids=["UDP", "HTTP", "broker"])
@allure.title("A port conflict names the configured port and opens {path}")
def test_port_conflict(part: Part, path: str):
    """A part cannot use its port, which the user changed from the default.

    Expected: the text has the configured port, and Change port leads to its setting."""
    field = path.split(".")[1]
    banner = _banner({part: _port_conflict(path)}, settings=PngSettings(Network=NetworkSettings(**{field: 12345})))

    assert banner.title == "Another app is using port 12345"
    assert banner.actions == (BannerAction.TRY_AGAIN, BannerAction.CHANGE_PORT)
    assert (banner.part, banner.settings_path) == (part, path)


@allure.story("Banner")
@pytest.mark.parametrize("health, title, part", [
    ({Part.OVERLAYS: GAVE_UP, Part.CORE: CRASHED}, "Something went wrong", Part.OVERLAYS),
    ({Part.WEB: GAVE_UP, Part.CORE: _port_conflict("Network.telemetry_port")}, "Another app is using port 20777",
     Part.CORE),
    ({Part.BROKER: GAVE_UP, Part.CORE: GAVE_UP}, "Something went wrong", Part.BROKER),
    ({Part.CORE: STOPPED, Part.OVERLAYS: CRASHED}, "Something crashed. Restarting...", None),
    ({Part.CORE: STOPPED, Part.WEB: SubsystemHealth(AppState.STARTING)}, "Telemetry is off", Part.CORE),
], ids=["gave up over restarting", "core over web", "broker over core", "restarting over off", "off over starting"])
@allure.title("With two problems, the banner shows the worse one")
def test_worst_problem_wins(health: Dict[Part, SubsystemHealth], title: str, part: Optional[Part]):
    """Two parts have a problem at once.

    Expected: one that needs the user beats one that recovers by itself, and then the part that more depends on."""
    banner = _banner(health)

    assert (banner.title, banner.part) == (title, part)


@allure.story("Banner")
@pytest.mark.parametrize("health, title", [
    ({Part.CORE: STOPPED}, "Telemetry is off"),
    ({Part.CORE: SubsystemHealth(AppState.STOPPING)}, "Stopping..."),
    ({Part.CORE: SubsystemHealth(AppState.STARTING)}, "Starting up..."),
    ({Part.WEB: SubsystemHealth(AppState.STARTING)}, "Starting up..."),
    ({Part.CORE: APPLYING_SETTINGS}, "Starting up..."),
    ({Part.WEB: STOPPED}, "Waiting for F1"),
    ({Part.OVERLAYS: SubsystemHealth(AppState.DISABLED)}, "Waiting for F1"),
    ({Part.OVERLAYS: SubsystemHealth(AppState.STARTING)}, "Waiting for F1"),
], ids=["core stopped", "core stopping", "core starting", "web starting", "core applying settings", "web stopped",
        "overlays off", "overlays starting"])
@allure.title("Stops, starts and settings changes are not shown as crashes ({title})")
def test_normal_transitions(health: Dict[Part, SubsystemHealth], title: str):
    """One part is stopped, starting, switched off, or restarting to apply settings. Nothing failed.

    Expected: a plain message. What the overlays do, or a stopped dashboard, does not hide the data state."""
    assert _banner(health).title == title


@allure.story("Banner")
@pytest.mark.parametrize("bind_address, lan_address, shown, hidden", [
    ("0.0.0.0", "192.168.0.127", ["127.0.0.1", "192.168.0.127"], []),
    ("0.0.0.0", None, ["127.0.0.1"], ["console"]),
    ("127.0.0.1", "192.168.0.127", ["127.0.0.1"], ["192.168.0.127"]),
    ("192.168.0.5", "192.168.0.127", ["192.168.0.5"], ["192.168.0.127", "127.0.0.1"]),
], ids=["any", "offline", "this PC only", "one adapter"])
@allure.title("The waiting hint has the configured port and only addresses that work (bound to {bind_address})")
def test_waiting_hint(bind_address: str, lan_address: Optional[str], shown: List[str], hidden: List[str]):
    """Waiting for the game with a changed UDP port and different bind addresses.

    Expected: the configured port, and no address the app does not listen on."""
    settings = PngSettings(Network=NetworkSettings(telemetry_port=12345, bind_address=bind_address))
    text = _banner(settings=settings, lan_address=lan_address).tips

    assert all(part in text for part in ["12345", *shown])
    assert not any(part in text for part in hidden)

# ------------------------- DETAILS AND SESSIONS -----------------------------------------------------------------------

@allure.story("Status details")
@allure.title("The details follow the settings")
def test_status_details():
    """Two forwarding targets, and the lap analyzer on with every sensor off, then the analyzer off and no targets.

    Expected: an analyzer that records nothing says so, and the targets are counted with their addresses on hover."""
    no_sensors = LapAnalyzerSensorSettings(**{name: False for name in LapAnalyzerSensorSettings.model_fields})
    settings = PngSettings(LapAnalyzer=LapAnalyzerSettings(enable=True, Sensors=no_sensors),
                           Forwarding=ForwardingSettings(target_1="10.0.0.1:1000", target_2="10.0.0.2:2000"))
    assert [detail.value for detail in get_status_details(settings)] == [
        "20777", "On, no sensors selected", "2 targets"]
    assert get_status_details(settings)[2].tooltip == "10.0.0.1:1000\n10.0.0.2:2000"

    settings = PngSettings(LapAnalyzer=LapAnalyzerSettings(enable=False))
    assert [detail.value for detail in get_status_details(settings)] == ["20777", "Off", "Off"]


def _summary(date: str, track: str = "Monza") -> dict:
    return {"count": 42, "latest": {"session-type": "Race", "track": track, "date": date}}


@allure.story("Sessions row")
@pytest.mark.parametrize("date, age", [
    ("2027-01-02T11:59:30", "just now"),
    ("2027-01-02T11:58:00", "2 min ago"),
    ("2027-01-02T09:30:00", "2 h ago"),
    ("2027-01-01T11:00:00", "1 day ago"),
    ("2026-12-28T12:00:00", "5 days ago"),
    ("2027-01-03T12:00:00", ""),
    ("", ""),
])
@allure.title("A session saved at '{date}' reads '{age}'")
def test_last_saved(date: str, age: str):
    """42 sessions are saved, the last one at different times before 12:00 on 2 January 2027.

    Expected: the count, the session and its age. A missing or future date leaves the age out."""
    count, text = describe_sessions(_summary(date), False, False, CaptureSettings(), NOW)

    assert count == "42 saved"
    assert re.sub("<.*?>", "", text) == " ".join(filter(None, ("Last saved: Race, Monza", age)))


@allure.story("Sessions row")
@pytest.mark.parametrize("is_saving, failed, text", [
    (True, True, "Saving..."),
    (False, True, "The last session could not be saved"),
])
@allure.title("A save in progress or a failed one replaces the count ({text})")
def test_save_states(is_saving: bool, failed: bool, text: str):
    """A save is running, or the last one failed, while 42 sessions are saved.

    Expected: that is what the row says."""
    assert describe_sessions(_summary(""), is_saving, failed, CaptureSettings(), NOW) == ("", text)


@allure.story("Sessions row")
@pytest.mark.parametrize("enabled, ending", [
    (["race", "quali"], "automatically after a race or qualifying"),
    (["race", "quali", "tt"], "automatically after a race, qualifying or a time trial"),
    (["fp"], "automatically after free practice"),
    ([], "Automatic saving is off, so use Save now during a session"),
], ids=["default", "three", "one", "none"])
@allure.title("With nothing saved yet, only saves that are turned on are promised")
def test_no_sessions_yet(enabled: List[str], ending: str):
    """No session is saved, with autosave on for different session types.

    Expected: the text names exactly those types."""
    capture = CaptureSettings(**{f"post_{kind}_data_autosave": kind in enabled
                                 for kind in ("race", "quali", "fp", "tt")})

    count, text = describe_sessions({"count": 0, "latest": None}, False, False, capture, NOW)

    assert not count
    assert text.endswith(ending)

# ------------------------- ADDRESS ------------------------------------------------------------------------------------

@allure.story("LAN address")
@pytest.mark.parametrize("route, addresses, expected", [
    ("192.168.0.2", ["127.0.0.1", "192.168.0.2"], ["192.168.0.2"]),
    ("192.168.0.2", ["172.20.0.1", "169.254.3.4", "192.168.0.2"], ["192.168.0.2", "172.20.0.1"]),
    ("10.8.0.2", ["192.168.0.2", "10.8.0.2"], ["10.8.0.2", "192.168.0.2"]),
    ("100.101.1.2", ["100.101.1.2", "192.168.0.2"], ["192.168.0.2", "100.101.1.2"]),
    (None, ["127.0.0.1", "169.254.3.4"], []),
], ids=["one adapter", "virtual machine adapter", "VPN", "Tailscale exit node", "offline"])
@allure.title("The likeliest address comes first and unreachable ones are left out")
def test_rank_addresses(route: Optional[str], addresses: List[str], expected: List[str]):
    """Different sets of adapters, and the address that Windows routes through.

    Expected: the routed address first, except for a Tailscale one, which is always last. No loopback or link-local."""
    assert rank_addresses(route, addresses) == expected


@allure.story("LAN address")
@pytest.mark.parametrize("bind_address, expected", [
    ("0.0.0.0", ["192.168.0.2", "10.8.0.2"]),
    ("127.0.0.1", []),
    ("10.8.0.2", ["10.8.0.2"]),
])
@allure.title("A server bound to {bind_address} is offered at {expected}")
def test_dashboard_hosts(bind_address: str, expected: List[str]):
    """A PC with two addresses, and the web server bound to all, only this PC, or one of them.

    Expected: only addresses the server answers on."""
    assert get_dashboard_hosts(bind_address, ["192.168.0.2", "10.8.0.2"]) == expected

# ------------------------- QUOTES -------------------------------------------------------------------------------------

@allure.story("Radio quotes")
@pytest.mark.parametrize("year, venue, source", [
    (2015, "Japan", "Alonso, Japan 2015"),
    (2015, None, "Alonso, 2015"),
    (None, "Japan", "Alonso, Japan"),
    (None, None, "Alonso"),
])
@allure.title("A quote from year={year}, venue={venue} is credited as '{source}'")
def test_quote_source(year: Optional[int], venue: Optional[str], source: str):
    """Quotes with and without a known year and venue.

    Expected: only the known parts are shown, without stray commas or spaces."""
    assert RadioQuote("Quote", "Alonso", year, venue).source == source


@allure.story("Radio quotes")
@allure.title("A quote is never picked twice in a row")
def test_quotes_do_not_repeat():
    """Picks 100 quotes, each after the previous one.

    Expected: every pick is from the list and differs from the one before it."""
    picks = [pick_quote(None)]
    for _ in range(100):
        picks.append(pick_quote(picks[-1]))

    assert set(picks) <= set(RADIO_QUOTES)
    assert all(first != second for first, second in zip(picks, picks[1:]))

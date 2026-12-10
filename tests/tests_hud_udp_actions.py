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

"""The HUD's UDP action dispatch: a forwarded code runs the overlay action the HUD settings bind it to.

The overlays manager is a recording stub, so no QApplication is needed.
"""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

from typing import Any, Callable, Dict, List, Optional, Tuple

import allure
import pytest

from apps.hud.ipc.dealer import register_dealer_routes
from apps.hud.ipc.mgmt import register_mgmt_routes
from apps.hud.udp_action_dispatcher import UdpActionDispatcher
from lib.config import HudSettings, OverlayId
from lib.logger import get_null_logger

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

pytestmark = allure.feature("UDP actions")

CODE = 7

TOGGLE = "toggle_overlays_visibility"

# -------------------------------------- HELPERS -----------------------------------------------------------------------

class FakeDealer:
    """Records the registered routes so a test can deliver a message to one."""

    def __init__(self) -> None:
        self.routes: Dict[str, Callable[[dict, str], Any]] = {}

    def route(self, topic: str):
        def decorator(func):
            self.routes[topic] = func
            return func
        return decorator


class RecordingOverlaysMgr:
    """Records overlay actions."""

    def __init__(self) -> None:
        self.calls: List[Tuple[Any, ...]] = []

    def toggle_overlays_visibility(self, oid: Optional[OverlayId] = None) -> None:
        self.calls.append((TOGGLE, oid))

    def next_page(self) -> None:
        self.calls.append(("next_page",))

    def prev_page(self) -> None:
        self.calls.append(("prev_page",))

    def mfd_interact(self) -> None:
        self.calls.append(("mfd_interact",))

    def cycle_input_reference(self) -> None:
        self.calls.append(("cycle_input_reference",))


def hud(**bindings: int) -> Tuple[UdpActionDispatcher, RecordingOverlaysMgr]:
    """Build a dispatcher from HUD settings carrying only the given UDP action codes."""
    overlays_mgr = RecordingOverlaysMgr()
    dispatcher = UdpActionDispatcher(get_null_logger(), HudSettings(**bindings), overlays_mgr)
    return dispatcher, overlays_mgr

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("HUD dispatch")
@allure.title("{field} runs its overlay action")
@pytest.mark.parametrize("field, expected", [
    ("toggle_overlays_udp_action_code", (TOGGLE, None)),
    ("cycle_mfd_udp_action_code", ("next_page",)),
    ("prev_mfd_page_udp_action_code", ("prev_page",)),
    ("mfd_interaction_udp_action_code", ("mfd_interact",)),
    ("lap_timer_toggle_udp_action_code", (TOGGLE, "lap_timer")),
    ("timing_tower_toggle_udp_action_code", (TOGGLE, "timing_tower")),
    ("mfd_toggle_udp_action_code", (TOGGLE, "mfd")),
    ("track_radar_overlay_toggle_udp_action_code", (TOGGLE, "track_radar")),
    ("input_overlay_toggle_udp_action_code", (TOGGLE, "input_telemetry")),
    ("input_overlay_ref_cycle_udp_action_code", ("cycle_input_reference",)),
    ("hud_overlay_toggle_udp_action_code", (TOGGLE, "hud_overlay")),
    ("circuit_info_toggle_udp_action_code", (TOGGLE, "circuit_info")),
    ("pu_toggle_udp_action_code", (TOGGLE, "pu")),
])
def test_bound_code_runs_its_action(field: str, expected: tuple) -> None:
    """A code bound to one HUD setting is pressed.

    Expected: exactly that setting's overlay action runs, once, with the right overlay.
    """
    dispatcher, overlays_mgr = hud(**{field: CODE})

    dispatcher.dispatch(CODE)

    assert overlays_mgr.calls == [expected]


@allure.story("HUD dispatch")
@allure.title("An unbound code does nothing")
def test_unbound_code_does_nothing() -> None:
    """A code that no HUD setting is bound to is pressed, while another code is bound.

    Expected: no overlay action runs.
    """
    dispatcher, overlays_mgr = hud(cycle_mfd_udp_action_code=CODE)

    dispatcher.dispatch(CODE + 1)

    assert not overlays_mgr.calls


@allure.story("HUD dispatch")
@allure.title("Every HUD UDP action setting has an action")
def test_every_udp_action_field_has_an_action() -> None:
    """Each setting tagged as a UDP action code is bound on its own and pressed.

    Expected: every one of them runs exactly one action.
    """
    tagged = [
        name for name, field in HudSettings.model_fields.items()
        if (field.json_schema_extra or {}).get("udp_action_code")
    ]
    assert tagged

    unmapped = []
    for field in tagged:
        dispatcher, overlays_mgr = hud(**{field: CODE})
        dispatcher.dispatch(CODE)
        if len(overlays_mgr.calls) != 1:
            unmapped.append(field)

    assert not unmapped


@allure.story("HUD dispatch")
@allure.title("The udp-action route dispatches the press")
def test_dealer_route_dispatches_the_press() -> None:
    """A udp-action message is delivered to the registered dealer route.

    Expected: the action bound to the message's code runs.
    """
    dispatcher, overlays_mgr = hud(cycle_mfd_udp_action_code=CODE)
    dealer = FakeDealer()
    register_dealer_routes(dealer, dispatcher)

    dealer.routes["udp-action"]({"code": CODE}, "backend")

    assert overlays_mgr.calls == [("next_page",)]


class FakeMgmt:
    """Records the registered management routes so a test can send a command to one."""

    def __init__(self) -> None:
        self.routes: Dict[str, Callable[[dict], dict]] = {}

    def on(self, command: str):
        def decorator(func):
            self.routes[command] = func
            return func
        return decorator


def mgmt_for(dispatcher: UdpActionDispatcher) -> FakeMgmt:
    """Register the HUD management routes on a fake server."""
    mgmt = FakeMgmt()
    register_mgmt_routes(mgmt, get_null_logger(), RecordingOverlaysMgr(), dispatcher)
    return mgmt


@allure.story("Live config change")
@allure.title("A rebound code runs the action and the old code does nothing")
def test_rebind_moves_the_action_to_the_new_code() -> None:
    """A bound field is rebound to a new code through the mgmt route.

    Expected: the new code runs the action, and the old code does nothing.
    """
    dispatcher, overlays_mgr = hud(cycle_mfd_udp_action_code=CODE)
    mgmt = mgmt_for(dispatcher)

    reply = mgmt.routes["udp-action-codes-change"]({"changes": {"cycle_mfd_udp_action_code": CODE + 1}})
    dispatcher.dispatch(CODE)
    dispatcher.dispatch(CODE + 1)

    assert reply["status"] == "success"
    assert overlays_mgr.calls == [("next_page",)]


@allure.story("Live config change")
@allure.title("An unbound field leaves its code doing nothing")
def test_unbinding_a_field_stops_its_code() -> None:
    """A bound field is changed to None.

    Expected: its former code does nothing.
    """
    dispatcher, overlays_mgr = hud(cycle_mfd_udp_action_code=CODE)

    dispatcher.update_codes({"cycle_mfd_udp_action_code": None})
    dispatcher.dispatch(CODE)

    assert not overlays_mgr.calls


@allure.story("Live config change")
@allure.title("Swapping two codes in one change swaps the actions")
def test_swap_in_one_change() -> None:
    """Two fields exchange their codes in a single change.

    Expected: each code runs the other field's action.
    """
    dispatcher, overlays_mgr = hud(cycle_mfd_udp_action_code=CODE, prev_mfd_page_udp_action_code=CODE + 1)

    dispatcher.update_codes({"cycle_mfd_udp_action_code": CODE + 1, "prev_mfd_page_udp_action_code": CODE})
    dispatcher.dispatch(CODE)
    dispatcher.dispatch(CODE + 1)

    assert overlays_mgr.calls == [("prev_page",), ("next_page",)]


@allure.story("Live config change")
@allure.title("An unknown field is refused and nothing is applied")
def test_unknown_field_applies_nothing() -> None:
    """A change names a valid field and an unknown one, through the mgmt route.

    Expected: a failure reply, and the valid entry is not applied either.
    """
    dispatcher, overlays_mgr = hud(cycle_mfd_udp_action_code=CODE)
    mgmt = mgmt_for(dispatcher)

    reply = mgmt.routes["udp-action-codes-change"](
        {"changes": {"cycle_mfd_udp_action_code": CODE + 1, "no_such_udp_action_code": 3}})
    dispatcher.dispatch(CODE)
    dispatcher.dispatch(CODE + 1)

    assert reply["status"] == "failure"
    assert overlays_mgr.calls == [("next_page",)]

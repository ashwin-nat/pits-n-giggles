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

"""Input overlay reference mode cycle."""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import allure
import pytest

from apps.common.constants import ReferenceMode
from apps.hud.common import next_reference_mode

pytestmark = allure.feature("Input overlay reference lap")

# -------------------------------------- TESTS -------------------------------------------------------------------------

@allure.story("Mode cycle")
@allure.title("mode={mode}, time trial={is_tt} -> {expected}")
@pytest.mark.parametrize("mode, is_tt, expected", [
    ("off", False, "pb"),
    ("pb", False, "sb"),
    ("sb", False, "off"),
    ("off", True, "pb"),
    ("pb", True, "off"),
    ("sb", True, "off"),
])
def test_next_reference_mode(mode: str, is_tt: bool, expected: str):
    """Pressing the cycle button goes off, PB, SB, off. In Time Trial there is no SB, so PB goes to off."""
    assert next_reference_mode(ReferenceMode(mode), is_tt) == ReferenceMode(expected)

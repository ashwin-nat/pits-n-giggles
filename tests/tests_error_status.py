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
"""Recognising a port that another program has taken."""

import socket

import allure
import pytest

from lib.error_status import is_port_in_use_error

pytestmark = [pytest.mark.serial, allure.feature("Error status")]


@allure.story("Port in use")
@pytest.mark.parametrize("reuse_address", [True, False])
@allure.title("A taken UDP port is recognised (SO_REUSEADDR={reuse_address})")
def test_taken_udp_port(reuse_address: bool):
    """One socket holds a UDP port, and a second one binds to it, with and without SO_REUSEADDR. The telemetry
    receiver sets it, and Windows then reports a different error.

    Expected: the error counts as a port in use either way."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other, \
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as ours:
        other.bind(("127.0.0.1", 0))
        if reuse_address:
            ours.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        with pytest.raises(OSError) as exc:
            ours.bind(other.getsockname())

    assert is_port_in_use_error(exc.value.errno)


@allure.story("Port in use")
@pytest.mark.parametrize("platform, expected", [("win32", True), ("linux", False), ("darwin", False)])
@allure.title("Errno 13 on {platform} counts as a port in use: {expected}")
def test_permission_denied(monkeypatch: pytest.MonkeyPatch, platform: str, expected: bool):
    """The bind fails with EACCES. Windows also uses it for a taken port. On Linux it means the port needs root.

    Expected: a port in use on Windows only."""
    monkeypatch.setattr("sys.platform", platform)

    assert is_port_in_use_error(13) is expected

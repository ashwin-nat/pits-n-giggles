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

# TEMPORARY: finds the largest UDP SO_RCVBUF each CI OS accepts. Delete once the defaults are chosen.

import socket
import subprocess
import sys

import allure
import pytest

pytestmark = [allure.epic("Socket receiver"), allure.feature("SO_RCVBUF probe (temporary)")]

SIZES = [
    262_144, 524_288, 786_896, 1_048_576, 2_097_152, 4_194_304, 6_291_456,
    7_000_000, 7_456_540, 7_456_541, 8_388_608, 16_777_216,
]


@allure.story("Accepted sizes")
@allure.title("SO_RCVBUF of {size} bytes is accepted and read back in full")
@pytest.mark.parametrize("size", SIZES)
def test_rcvbuf_size_is_accepted(size):
    """Sets SO_RCVBUF on a fresh UDP socket and reads it back.

    Expected: setsockopt succeeds and the read-back value is at least the requested size."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        default_size = sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, size)
        except OSError as e:
            pytest.fail(f"{sys.platform}: setsockopt({size}) refused: {e!r} (default {default_size})")
        got = sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        assert got >= size, f"{sys.platform}: asked {size}, got {got} (default {default_size})"


@allure.story("OS limits")
@allure.title("macOS socket buffer limits are reported")
@pytest.mark.skipif(sys.platform != "darwin", reason="macOS sysctls")
def test_report_macos_limits():
    """Reads kern.ipc.maxsockbuf and net.inet.udp.recvspace with sysctl.

    Expected: always fails, so the values show in the CI log."""
    out = subprocess.run(["sysctl", "kern.ipc.maxsockbuf", "net.inet.udp.recvspace"],
                         capture_output=True, text=True, check=False).stdout
    pytest.fail(f"macOS limits:\n{out}")

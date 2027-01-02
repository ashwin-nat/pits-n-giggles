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

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import ipaddress
import socket
from typing import List, Optional

import psutil

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

# Used by Tailscale: only reachable from devices on the same tailnet, so never the first choice
_CGNAT = ipaddress.ip_network("100.64.0.0/10")

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def find_lan_addresses() -> List[str]:
    """This PC's IPv4 addresses that another device could reach, the likeliest first. Empty when offline."""
    stats = psutil.net_if_stats()
    addresses = [address.address
                 for name, adapter in psutil.net_if_addrs().items() if name in stats and stats[name].isup
                 for address in adapter if address.family == socket.AF_INET]
    return rank_addresses(_get_route_address(), addresses)


def rank_addresses(route_address: Optional[str], addresses: List[str]) -> List[str]:
    """Order addresses by how likely another device is to reach them, leaving out those that none can.

    Args:
        route_address (Optional[str]): The address this PC uses to reach the network, if any
        addresses (List[str]): The addresses of all adapters
    """
    usable = [address for address in dict.fromkeys(addresses) if _is_usable(address)]
    return sorted(usable, key=lambda address: (ipaddress.ip_address(address) in _CGNAT, address != route_address))


def get_dashboard_hosts(bind_address: str, addresses: List[str]) -> List[str]:
    """The addresses another device can open the dashboard at. Empty if the server only listens to this PC.

    Args:
        bind_address (str): Network.bind_address from the settings
        addresses (List[str]): From find_lan_addresses()
    """
    bind = ipaddress.ip_address(bind_address)
    if bind.is_unspecified:
        return addresses
    return [] if bind.is_loopback else [bind_address]


def _is_usable(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return not (ip.is_loopback or ip.is_link_local)


def _get_route_address() -> Optional[str]:
    """The address of the adapter that leads to the network. None when offline."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        try:
            # Sends nothing: connecting a UDP socket only picks the route. The address is reserved for documentation
            sock.connect(("192.0.2.1", 9))
            return sock.getsockname()[0]
        except OSError:
            return None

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

import argparse
import socket
import struct
from typing import List

from lib.f1_types import F1PacketType, PacketEventData, PacketHeader

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def get_button_event_obj(button_code: int, session_uid: int) -> PacketEventData:
    return PacketEventData.from_values(
        header=PacketHeader.from_values(
            packet_format=2025,
            game_year=25,
            game_major_version=1,
            game_minor_version=1,
            packet_version=1,
            packet_type=F1PacketType.EVENT,
            session_uid=session_uid,
            session_time=1.0,
            frame_identifier=0,
            overall_frame_identifier=0,
            player_car_index=19,
            secondary_player_car_index=255
        ),
        event_type=PacketEventData.EventPacketType.BUTTON_STATUS,
        event_details=PacketEventData.Buttons.from_status(
            button_status=button_code
        ))

def get_udp_action_codes_obj(udp_action_codes: List[int], session_uid: int) -> PacketEventData:
    button_status = 0
    for code in udp_action_codes:
        button_status |= PacketEventData.Buttons.udp_action_flag(code)
    return get_button_event_obj(button_code=button_status, session_uid=session_uid)

def send_bytes_udp(packets: List[bytes], udp_ip: str, udp_port: int) -> int:
    """Send the given packets, in order, to the specified destination over UDP

    Args:
        packets (List[bytes]): Raw packets to be sent
        udp_ip (str): The destination IP address
        udp_port (int): The destination UDP port

    Returns:
        int: Number of bytes sent
    """
    print(f"Sending {len(packets)} packets to UDP {udp_ip}:{udp_port}")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp_socket:
        udp_socket.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        return sum(udp_socket.sendto(data, (udp_ip, udp_port)) for data in packets)

def send_bytes_tcp(
    packets: List[bytes],
    tcp_ip: str,
    tcp_port: int,
) -> int:
    """
    Send F1 UDP-format packets, in order, over one TCP connection using
    4-byte big-endian length prefix framing.
    """

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as tcp_socket:
        tcp_socket.connect((tcp_ip, tcp_port))
        tcp_socket.sendall(b"".join(struct.pack("!I", len(data)) + data for data in packets))

    return sum(len(data) for data in packets)

# -------------------------------------- CLASS DEFINITIONS -------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Press and release UDP action codes over TCP/UDP")
    parser.add_argument("--action-code", required=True, type=int, nargs="+", choices=range(1, 13), metavar="CODE",
                        help="UDP action code numbers (1-12), all pressed in one packet and released in the next")
    parser.add_argument("--session-uid", type=int, default=0,
                        help="Header session UID. A nonzero value that differs from the backend's current one "
                             "clears its session data (default: 0, which never does)")
    parser.add_argument("--ip-addr", default="127.0.0.1", help="Server IP address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=20777, help="Server port number (default: 20777)")
    parser.add_argument('--udp-mode', action='store_true', default=False,
                        help="Send telemetry over UDP considering timestamps as well")
    args = parser.parse_args()

    pkt_obj = get_udp_action_codes_obj(args.action_code, args.session_uid)
    test_obj = PacketEventData(pkt_obj.m_header, pkt_obj.to_bytes(include_header=False))
    assert test_obj == pkt_obj

    # The backend dispatches a code only when it goes down, so release it or the next run is not a new press
    release_obj = get_udp_action_codes_obj([], args.session_uid)
    raw_pkts = [pkt_obj.to_bytes(include_header=True), release_obj.to_bytes(include_header=True)]
    if args.udp_mode:
        ret = send_bytes_udp(raw_pkts, args.ip_addr, args.port)
    else:
        ret = send_bytes_tcp(raw_pkts, args.ip_addr, args.port)
    print(f"Sent {ret} bytes")

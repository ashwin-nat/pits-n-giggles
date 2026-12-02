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

from collections import defaultdict
from typing import Any, ClassVar, Dict, Optional

import ipaddress

from pydantic import BaseModel, Field, field_validator, model_validator

from meta.meta import APP_NAME

from .diff import ConfigDiffMixin
from .utils import (PortConflictError, PortType, UdpActionCodeConflictError, port_field,
                    udp_action_field)

# -------------------------------------- CLASS  DEFINITIONS ------------------------------------------------------------

class NetworkSettings(ConfigDiffMixin, BaseModel):

    ui_meta: ClassVar[Dict[str, Any]] = {
        "visible" : True,
    }

    telemetry_port: int = port_field(
        "F1 UDP Telemetry Port",
        default=20777,
        port_type=PortType.UDP)
    server_port: int = port_field(
        f"{APP_NAME} HTTP Server Port",
        default=4768,
        port_type=PortType.TCP
    )
    broker_xpub_port: int = port_field(
        "PitWall Downstream Port",
        default=53838,
        port_type=PortType.TCP,
        ext_info=[
            "For internal communication only.",
            "Subscribers (e.g. HUD, MCP Server) connect here to receive telemetry broadcasts from the core.",
        ],
    )

    broker_xsub_port: int = port_field(
        "PitWall Upstream Port",
        default=53835,
        port_type=PortType.TCP,
        ext_info=[
            "For internal communication only.",
            "Publishers (e.g. core) connect here to send telemetry messages to internal subscribers.",
        ],
    )

    broker_router_port: int = port_field(
        "PitWall ROUTER Port",
        default=53836,
        port_type=PortType.TCP,
        ext_info=[
            "For internal communication only.",
            "Used for request/reply messaging between subsystems.",
        ],
    )

    bind_address: str = Field(
        default="0.0.0.0",
        description="Server Bind Address",
        json_schema_extra={
            "ui": {
                "type": "text_box",
                "ext_info": [
                    "IP address the HTTP and UDP servers bind to.\n"
                    "Use '0.0.0.0' to allow LAN access (default).\n"
                    "Use '127.0.0.1' to restrict to this machine only.\n"
                    "It is safe because the worst that can happen is that someone can see your F1 telemetry data.\n"
                    "The server only supports read-only access by design.\n"
                    "Only IPv4 addresses are supported."
                ]
            }
        }
    )

    udp_tyre_delta_action_code: Optional[int] = udp_action_field("Tyre Delta Marker UDP Action Code")
    udp_custom_action_code: Optional[int] = udp_action_field("Custom Marker UDP Action Code")

    wdt_interval_sec: int = Field(
        default=30,
        ge=1,
        le=120,
        description="UDP Telemetry Timeout (sec)",
        json_schema_extra={
            "ui": {
                "type" : "text_box"
            }
        }
    )

    enable_pkt_ordering: bool = Field(
        default=False,
        description="[EXPERIMENTAL] | Enable UDP Packet Ordering",
        json_schema_extra={
            "ui": {
                "type" : "check_box",
                "ext_info": [
                    'The telemetry core will attempt to detect out of order packets and drop them accordingly.'
                ]
            }
        }
    )

    udp_action_button_debounce_ms: int = Field(
        default=100,
        ge=0,
        le=500,
        description="UDP Action Button Debounce Time (ms)",
        json_schema_extra={
            "ui": {
                "type" : "text_box",
                "visible": False
            }
        }
    )

    @model_validator(mode="after")
    def check_action_codes(self) -> "NetworkSettings":
        fields_map = type(self).model_fields

        if (self.udp_custom_action_code and self.udp_tyre_delta_action_code) and \
                (self.udp_tyre_delta_action_code == self.udp_custom_action_code):
            desc1 = fields_map["udp_tyre_delta_action_code"].description # pylint: disable=unsubscriptable-object
            desc2 = fields_map["udp_custom_action_code"].description # pylint: disable=unsubscriptable-object
            raise UdpActionCodeConflictError(
                f"{desc1} and {desc2} must not be the same (both are {self.udp_tyre_delta_action_code})",
                ["udp_tyre_delta_action_code", "udp_custom_action_code"])

        return self

    @model_validator(mode="after")
    def check_port_conflicts(self) -> "NetworkSettings":
        fields_map = type(self).model_fields

        # port_type -> port -> [(field_name, description)]
        used_ports: dict[str, dict[int, list[tuple[str, str]]]] = defaultdict(
            lambda: defaultdict(list)
        )

        for field_name, field_info in fields_map.items():
            extra = field_info.json_schema_extra or {}
            port_type = extra.get("port_type")

            # Only consider fields explicitly marked as ports
            if not port_type:
                continue

            port_value = getattr(self, field_name)

            used_ports[port_type][port_value].append(
                (field_name, field_info.description or field_name)
            )

        conflicts = {
            port_type: {
                port: fields
                for port, fields in ports.items()
                if len(fields) > 1
            }
            for port_type, ports in used_ports.items()
            if any(len(fields) > 1 for fields in ports.values())
        }

        if conflicts:
            messages = []
            for port_type, ports in conflicts.items():
                for port, fields in ports.items():
                    field_list = ", ".join(desc for _, desc in fields)
                    messages.append(
                        f"{port_type.upper()} port {port} is used by: {field_list}"
                    )

            raise PortConflictError("Port conflict detected:\n" + "\n".join(messages),
                                    [name for ports in conflicts.values() for fields in ports.values()
                                     for name, _ in fields])

        return self

    @field_validator("bind_address")
    @classmethod
    def validate_bind_address(cls, v: str) -> str:
        try:
            ipaddress.IPv4Address(v)
        except ValueError as exc:
            raise ValueError(f"'{v}' is not a valid IPv4 address") from exc
        return v

    @property
    def udp_action_debounce_sec(self) -> float:
        return self.udp_action_button_debounce_ms / 1000.0

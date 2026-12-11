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
"""Send one request to a subsystem over the broker's router, as another subsystem's dealer would, and print the reply.

Usage:
    poetry run python -m apps.dev_tools.router_request <topic> [--data '<json>'] [--to backend] [--summary]

    poetry run python -m apps.dev_tools.router_request reference-lap-request --data '{"mode": "pb"}' --summary
    poetry run python -m apps.dev_tools.router_request race-info-request --summary

Needs the launcher running with the broker up. The router port is fixed in the config (default 53836),
unlike the management IPC ports.
"""

# -------------------------------------- IMPORTS -----------------------------------------------------------------------

import argparse
import asyncio
import json
import sys
from typing import Any

from lib.config.schema.network import NetworkSettings
from lib.ipc import IpcDealerAsync
from lib.subsystem.identity import PngSubsysId

# -------------------------------------- CONSTANTS ---------------------------------------------------------------------

IDENTITY = "dev-router-request"
CONNECT_SETTLE_S = 0.5
SUMMARY_EDGE_ITEMS = 3

# -------------------------------------- FUNCTIONS ---------------------------------------------------------------------

def summarise(value: Any) -> Any:
    """Return value with every list longer than 2 * SUMMARY_EDGE_ITEMS shortened to its ends and its length."""
    if isinstance(value, dict):
        return {key: summarise(item) for key, item in value.items()}
    if isinstance(value, list):
        if len(value) <= 2 * SUMMARY_EDGE_ITEMS:
            return [summarise(item) for item in value]
        return [*value[:SUMMARY_EDGE_ITEMS], f"... {len(value)} items ...", *value[-SUMMARY_EDGE_ITEMS:]]
    return value


async def request(port: int, dest: str, topic: str, data: dict) -> dict:
    """One request through a throwaway dealer. Returns the reply dict, or an error dict on timeout."""
    dealer = IpcDealerAsync(port=port, identity=IDENTITY)
    task = asyncio.create_task(dealer.start())
    try:
        await asyncio.sleep(CONNECT_SETTLE_S)
        return await dealer.request(dest, topic, data)
    finally:
        await dealer.close()
        await asyncio.gather(task, return_exceptions=True)


def main() -> int:
    """Send the request and print the reply as JSON.

    Returns:
        int: 0 if a reply came back that is not an error, else 1
    """
    default_port = NetworkSettings.model_fields["broker_router_port"].default  # pylint: disable=unsubscriptable-object
    parser = argparse.ArgumentParser(description="Send one router/dealer request to a running subsystem")
    parser.add_argument("topic", help="Route name the destination registered, e.g. reference-lap-request")
    parser.add_argument("--data", default="{}", help="Request payload, a JSON object (default: {})")
    parser.add_argument("--to", default=str(PngSubsysId.BACKEND), help="Destination identity (default: backend)")
    parser.add_argument("--port", type=int, default=default_port, help="Router port (default: the config default)")
    parser.add_argument("--summary", action="store_true", help="Shorten long lists in the reply")
    args = parser.parse_args()

    try:
        data = json.loads(args.data)
    except json.JSONDecodeError as e:
        print(f"--data is not valid JSON: {e}", file=sys.stderr)
        return 1
    if not isinstance(data, dict):
        print("--data must be a JSON object", file=sys.stderr)
        return 1

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    reply = asyncio.run(request(args.port, args.to, args.topic, data))
    print(json.dumps(summarise(reply) if args.summary else reply, ensure_ascii=True, indent=None), flush=True)

    # Handlers reply {"ok": False, ...}; a transport failure replies {"status": "error", ...}
    failed = reply.get("status") == "error" or reply.get("ok") is False
    return 1 if failed else 0

# -------------------------------------- ENTRY POINT -------------------------------------------------------------------

if __name__ == "__main__":
    sys.exit(main())

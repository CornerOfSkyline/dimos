#!/usr/bin/env python3
"""Send one user message to the isolated MCP endpoint at 127.0.0.1:9991."""
from __future__ import annotations
import json
import sys
import urllib.request

def main() -> int:
    if len(sys.argv) < 2:
        print("usage: agent_send.py <message>", file=sys.stderr)
        return 2
    body = {"jsonrpc": "2.0", "id": "x", "method": "tools/call",
            "params": {"name": "agent_send",
                       "arguments": {"message": sys.argv[1]}}}
    request = urllib.request.Request(
        "http://127.0.0.1:9991/mcp", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=30) as response:
        print(json.dumps(json.loads(response.read()), indent=1))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Stop the active navigation task through MCP, without any Agent LLM call."""
from __future__ import annotations
import json, urllib.request
URL = "http://127.0.0.1:9991/mcp"
body = {"jsonrpc": "2.0", "id": "stop", "method": "tools/call",
        "params": {"name": "stop_reference_navigation",
                   "arguments": {"reason": "USER_DIRECT_STOP"}}}
req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                             headers={"Content-Type": "application/json"},
                             method="POST")
with urllib.request.urlopen(req, timeout=10) as response:
    print(json.dumps(json.loads(response.read()), indent=1))

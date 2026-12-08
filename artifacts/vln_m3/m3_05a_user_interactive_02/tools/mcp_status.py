#!/usr/bin/env python3
from __future__ import annotations
import json, urllib.request
URL = "http://127.0.0.1:9991/mcp"
body = {"jsonrpc": "2.0", "id": "status", "method": "tools/call",
        "params": {"name": "get_reference_navigation_status", "arguments": {}}}
req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                             headers={"Content-Type": "application/json"},
                             method="POST")
with urllib.request.urlopen(req, timeout=10) as response:
    payload = json.loads(response.read())
print(payload["result"]["content"][0]["text"])

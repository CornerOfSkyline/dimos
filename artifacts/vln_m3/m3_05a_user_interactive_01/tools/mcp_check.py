#!/usr/bin/env python3
from __future__ import annotations
import json, sys, urllib.request
URL = "http://127.0.0.1:9991/mcp"
EXPECTED = {
    "observe_reference_navigation", "start_reference_navigation",
    "advance_reference_navigation", "recover_reference_navigation",
    "get_reference_navigation_status", "verify_reference_goal",
    "stop_reference_navigation", "get_local_recovery_options",
    "execute_local_recovery_option", "agent_send",
}
def call(method, params=None):
    body = {"jsonrpc": "2.0", "id": "check", "method": method}
    if params:
        body["params"] = params
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"},
                                 method="POST")
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.loads(response.read())
def main() -> int:
    tools = call("tools/list")["result"]["tools"]
    names = sorted(t["name"] for t in tools)
    missing = sorted(EXPECTED - set(names))
    print(json.dumps({"tools": names, "missing": missing}, indent=1))
    return 0 if not missing else 1
if __name__ == "__main__":
    raise SystemExit(main())

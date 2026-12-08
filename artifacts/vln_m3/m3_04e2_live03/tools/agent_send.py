#!/usr/bin/env python3
from __future__ import annotations
import json, sys, urllib.request
body={"jsonrpc":"2.0","id":"x","method":"tools/call","params":{"name":"agent_send","arguments":{"message":" ".join(sys.argv[1:])}}}
req=urllib.request.Request("http://127.0.0.1:9991/mcp",data=json.dumps(body).encode(),headers={"Content-Type":"application/json"},method="POST")
with urllib.request.urlopen(req,timeout=30) as r: print(json.dumps(json.loads(r.read()),indent=1))

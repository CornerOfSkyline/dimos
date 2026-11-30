"""Gate B feasibility smoke: isolated stack + MCP + zenoh traces + clean stop.

Not a B1-B7 scenario. Validates the harness end-to-end on the exact reviewed
SHA before the frozen matrix runs.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gateb_lib as G  # noqa: E402


def main() -> int:
    policy = "activevln"
    tokens = [
        "--activevlnskill.base-url", "http://localhost:8003/v1",
        "--activevlnskill.model", "activevln",
        "--activevlnskill.drive-hz", "50",
        "--activevlnskill.execution-mode", "supervised",
        "--activevlnskill.recovery-enabled", "true",
        "--activevlnskill.max-turns", "2",
    ]
    out = G.EVID / "runs" / "smoke" / policy
    stack = G.Stack(policy, tokens, out / "stack")
    stack.start()
    print(f"pid={stack.proc.pid} domain={stack.domain} mcp={stack.mcp_url}", flush=True)
    ready = stack.wait_alive(timeout=480)
    print(f"mcp_ready={ready}", flush=True)
    if not ready:
        print((stack.log_path.read_text(errors="replace")[-4000:]), flush=True)
        stack.stop()
        return 1
    print(f"log_dir={stack.runtime_log_dir()}", flush=True)

    G.apply_zenoh(stack.scout, stack.domain)
    ep = G.run_episode(stack, "active_vln", "walk forward", out / "ep1",
                       settle=3.0, hard_seconds=120.0)
    print(json.dumps({"metrics": ep["metrics"], "tool_output": ep["tool_output"],
                      "distance_m": ep["distance_m"], "run_id": ep["run_id"]},
                     indent=2), flush=True)
    stop = stack.stop()
    print(json.dumps(stop, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
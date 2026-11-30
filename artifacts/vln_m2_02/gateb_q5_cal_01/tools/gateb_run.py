"""Gate B matrix executor — VLN-M2-02-SIM-VALIDATION.

Runs the frozen B1-B5b scenario matrix (see GATE_B_PLAN.md) for both policies,
each profile on its own isolated sim stack at code SHA 3a384bd.

Usage (from the repo package dir, venv python):
    .venv/bin/python artifacts/vln_m2_02/sim_validation/tools/gateb_run.py
"""

from __future__ import annotations

import json
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gateb_lib as G  # noqa: E402

BASE_ACTIVE = ["--activevlnskill.base-url", "http://localhost:8003/v1",
               "--activevlnskill.model", "activevln",
               "--activevlnskill.drive-hz", "50",
               "--activevlnskill.execution-mode", "supervised",
               "--activevlnskill.recovery-enabled", "true"]
BASE_STREAM = ["--streamvlnskill.server-url", "http://localhost:5801/eval_vln",
               "--streamvlnskill.drive-hz", "50",
               "--streamvlnskill.execution-mode", "supervised",
               "--streamvlnskill.recovery-enabled", "true"]

PREFIX = {"activevln": "--activevlnskill.", "streamvln": "--streamvlnskill."}

PROFILES = {
    # name: (extra config tokens as {field: value}, max_turns)
    "normal": ({}, 4),
    "noprog": ({"recovery-min-progress-m": "10.0",
                "recovery-no-progress-turn-budget": "2"}, 5),
    "blocked": ({"step-timeout": "0.4", "recovery-blocked-budget": "2"}, 5),
    "time": ({"recovery-time-budget-s": "0.01"}, 2),
    "timepre": ({"recovery-time-budget-s": "0.0"}, 2),
    "race": ({"recovery-time-budget-s": "4.0"}, 4),
}

# profile -> scenarios (id, stop_after, hard_seconds, note)
SCENARIOS = {
    "normal": [("B1", None, 100.0), ("B5", 6.0, 100.0)],
    "noprog": [("B2", None, 100.0)],
    "blocked": [("B3", None, 80.0)],
    "time": [("B4", None, 60.0)],
    "timepre": [("B4pre", None, 60.0)],
    "race": [("B4b", None, 60.0), ("B5b-1", 3.7, 60.0),
             ("B5b-2", 3.7, 60.0), ("B5b-3", 3.7, 60.0)],
}
PROFILE_PORTS = {"normal": 9991, "noprog": 9992, "blocked": 9993,
                 "time": 9994, "race": 9995, "timepre": 9996}
POLICIES = ["activevln", "streamvln"]


def tokens_for(policy: str, profile: str) -> list[str]:
    extras, max_turns = PROFILES[profile]
    pref = PREFIX[policy]
    base = BASE_ACTIVE if policy == "activevln" else BASE_STREAM
    toks = list(base)
    for k, v in extras.items():
        toks += [pref + k, v]
    toks += [pref + "max-turns", str(max_turns)]
    return toks


def tool_names(policy: str) -> tuple[str, str]:
    return ("active_vln", "stop_active_vln") if policy == "activevln" else \
        ("stream_vln", "stop_stream_vln")


def isolation_probe(stack: G.Stack, run_id: str) -> dict:
    from dimos.agents.mcp.mcp_adapter import McpAdapter

    out: dict = {"run_id": run_id, "own_stack_url": stack.mcp_url,
                 "running_stack_url": "http://127.0.0.1:9990/mcp"}
    try:
        own = McpAdapter(stack.mcp_url, timeout=10).call_tool_text(
            "get_vln_task_status", {"run_id": run_id})
        out["own_response"] = own
        out["own_ok"] = json.loads(own).get("run_id") == run_id
    except Exception as exc:
        out["own_response"] = f"ERROR {type(exc).__name__}: {exc}"
        out["own_ok"] = False
    try:
        other = McpAdapter("http://127.0.0.1:9990/mcp", timeout=10).call_tool_text(
            "get_vln_task_status", {"run_id": run_id})
        out["running_stack_response"] = other
        try:
            parsed = json.loads(other)
        except Exception:
            parsed = {}
        out["running_stack_missed"] = ("error" in parsed and "no " in str(parsed["error"]))
    except Exception as exc:
        out["running_stack_response"] = f"ERROR {type(exc).__name__}: {exc}"
        out["running_stack_missed"] = True  # unreachable is also not a hit
    out["isolated"] = bool(out.get("own_ok") and out.get("running_stack_missed"))
    return out


def main() -> int:
    state_path = G.EVID / "gateb_run_state.json"
    results_path = G.EVID / "gateb_results.json"
    # Merge across the per-policy orchestrator invocations (one process per
    # policy, sequential): never drop the other policy's completed profiles.
    if results_path.exists():
        results = json.loads(results_path.read_text())
        results.setdefault("policies", {})
        results.setdefault("matrix", "GATE_B_PLAN.md")
        results["code_sha"] = G.repo_identity()["head_sha"]
    else:
        results = {"matrix": "GATE_B_PLAN.md", "code_sha": G.repo_identity()["head_sha"],
                   "started": G.utc(), "policies": {}}
    only = sys.argv[1] if len(sys.argv) > 1 else None  # optional policy filter
    only_profile = sys.argv[2] if len(sys.argv) > 2 else None  # optional profile filter

    for policy in POLICIES:
        if only and policy != only:
            continue
        pres: dict = {"profiles": {}}
        results["policies"][policy] = pres
        tool, stop_tool = tool_names(policy)
        for profile in PROFILES:
            if only_profile and profile != only_profile:
                continue
            pdir = G.EVID / "runs" / policy / profile
            stack = G.Stack(policy, tokens_for(policy, profile), pdir / "stack",
                            port=PROFILE_PORTS[profile])
            prof: dict = {"profile": profile, "tokens": stack.tokens,
                          "port": stack.port, "episodes": {}, "errors": []}
            pres["profiles"][profile] = prof
            state_path.write_text(json.dumps({"policy": policy, "profile": profile,
                                              "phase": "launching", "t": G.utc()}, indent=2))
            try:
                stack.start()
                if not stack.wait_alive(timeout=480):
                    prof["errors"].append("stack failed to become MCP-ready")
                    log = stack.log_path.read_text(errors="replace")[-3000:] if stack.log_path else ""
                    prof["stack_log_tail"] = log
                    state_path.write_text(json.dumps({"policy": policy, "profile": profile,
                                                      "phase": "launch-failed"}, indent=2))
                    stack.stop()
                    continue
                prof["log_dir"] = str(stack.runtime_log_dir() or "")
                prof["mcp_ready"] = True
                first_run_id = None
                for sid, stop_after, hard in SCENARIOS[profile]:
                    state_path.write_text(json.dumps({
                        "policy": policy, "profile": profile, "phase": "scenario",
                        "scenario": sid, "t": G.utc()}, indent=2))
                    G.apply_zenoh(stack.scout, stack.domain)
                    try:
                        ep = G.run_episode(
                            stack, tool, "walk forward", pdir / f"ep_{sid}",
                            stop_tool=stop_tool if stop_after else None,
                            stop_after=stop_after, hard_seconds=hard,
                            settle=3.0, tool_timeout=min(hard + 60.0, 600.0))
                        prof["episodes"][sid] = {
                            "stop_after": stop_after, "hard_seconds": hard,
                            "run_id": ep["run_id"],
                            "terminal_state": ep["metrics"]["terminal_state"],
                            "termination_reason": ep["metrics"]["termination_reason"],
                            "error_message": ep["metrics"]["error_message"],
                            "tool_output": ep["tool_output"],
                            "distance_m": ep["distance_m"],
                            "metrics": ep["metrics"],
                            "dir": str(pdir / f"ep_{sid}"),
                        }
                        first_run_id = first_run_id or ep["run_id"]
                    except Exception as exc:
                        prof["errors"].append(f"{sid}: {type(exc).__name__}: {exc}")
                        prof["episodes"][sid] = {"error": traceback.format_exc()[-2000:]}
                    results["updated"] = G.utc()
                    results_path.write_text(json.dumps(results, indent=2) + "\n")
                if first_run_id:
                    prof["isolation"] = isolation_probe(stack, first_run_id)
                results_path.write_text(json.dumps(results, indent=2) + "\n")
            except Exception as exc:
                prof["errors"].append(f"profile: {type(exc).__name__}: {exc}")
            finally:
                prof["stop"] = stack.stop()
                results["updated"] = G.utc()
                results_path.write_text(json.dumps(results, indent=2) + "\n")
            state_path.write_text(json.dumps({"policy": policy, "profile": profile,
                                              "phase": "done", "t": G.utc()}, indent=2))
    results["finished"] = G.utc()
    results_path.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({"finished": results["finished"],
                      "policies": list(results["policies"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
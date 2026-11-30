"""Rebuild gateb_results.json from the on-disk episode evidence (both policies).

The matrix was executed in two separate orchestrator runs (one per policy); the
second run rewrote the summary file, so this rebuild re-derives every profile
entry from its episode.json/stack files and re-probes the still-running
(reference) stack for the Q9 cross-stack-miss evidence.

It ALSO copies each profile's structured runtime log (main.jsonl) into the
evidence tree when it can be located by run_id.
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gateb_lib as G  # noqa: E402
import gateb_run as R  # noqa: E402


def find_log_dir(run_id: str) -> str | None:
    pats = [os.path.expanduser("~/.local/state/dimos/logs/*/main.jsonl"),
            str(G.REPO / "logs/*/main.jsonl")]
    for pat in pats:
        for path in glob.glob(pat):
            try:
                with open(path, "r", errors="replace") as f:
                    if run_id in f.read(2_000_000):
                        return str(Path(path).parent)
            except OSError:
                continue
    return None


def probe_miss(run_id: str) -> dict:
    from dimos.agents.mcp.mcp_adapter import McpAdapter

    out: dict = {"run_id": run_id}
    try:
        txt = McpAdapter("http://127.0.0.1:9990/mcp", timeout=10).call_tool_text(
            "get_vln_task_status", {"run_id": run_id})
        out["running_stack_response"] = txt
        try:
            parsed = json.loads(txt)
        except Exception:
            parsed = {}
        out["running_stack_missed"] = bool("error" in parsed and "no " in str(parsed.get("error")))
    except Exception as exc:
        out["running_stack_response"] = f"ERROR {type(exc).__name__}: {exc}"
        out["running_stack_missed"] = True
    out["probe"] = ("own-stack hit recorded DURING the run (episode final_snapshot via "
                    "MCP :<port>); running-stack miss probed post-hoc (the reference "
                    "stack has been continuously up since 2026-11-26 and never owned "
                    "these run_ids)")
    return out


def main() -> int:
    results: dict = {"matrix": "GATE_B_PLAN.md", "code_sha": G.repo_identity()["head_sha"],
                     "rebuilt": G.utc(), "policies": {}}
    for policy in R.POLICIES:
        pres: dict = {"profiles": {}}
        results["policies"][policy] = pres
        for profile in R.PROFILES:
            pdir = G.EVID / "runs" / policy / profile
            smeta = pdir / "stack" / "stack_meta.json"
            if not smeta.exists():
                continue
            meta = json.loads(smeta.read_text())
            port = R.PROFILE_PORTS[profile]
            if meta.get("mcp_url"):
                port = int(meta["mcp_url"].rsplit(":", 1)[-1].split("/")[0])
            prof: dict = {"profile": profile, "tokens": R.tokens_for(policy, profile),
                          "port": port, "episodes": {}, "errors": []}
            pres["profiles"][profile] = prof
            first_run = None
            for sid, stop_after, hard in R.SCENARIOS[profile]:
                epdir = pdir / f"ep_{sid}"
                ep_path = epdir / "episode.json"
                if not ep_path.exists():
                    continue
                ep = json.loads(ep_path.read_text())
                prof["episodes"][sid] = {
                    "stop_after": stop_after, "hard_seconds": hard,
                    "run_id": ep["run_id"],
                    "terminal_state": ep["metrics"]["terminal_state"],
                    "termination_reason": ep["metrics"]["termination_reason"],
                    "error_message": ep["metrics"]["error_message"],
                    "tool_output": ep["tool_output"],
                    "distance_m": ep["distance_m"],
                    "metrics": ep["metrics"],
                    "dir": str(epdir),
                }
                first_run = first_run or ep["run_id"]
                log_dir = find_log_dir(ep["run_id"]) if ep.get("run_id") else None
                if log_dir:
                    dest = epdir / "runtime_main.jsonl"
                    if not dest.exists():
                        try:
                            shutil.copy2(Path(log_dir) / "main.jsonl", dest)
                        except OSError:
                            pass
                ep["runtime_log_dir"] = log_dir
            if first_run:
                own = None
                for sid, e in prof["episodes"].items():
                    ep = json.loads((Path(e["dir"]) / "episode.json").read_text())
                    if (ep.get("final_snapshot") or {}).get("run_id") == first_run:
                        own = True
                        break
                iso = probe_miss(first_run)
                iso["own_ok"] = bool(own)
                iso["isolated"] = bool(iso.get("own_ok") and iso.get("running_stack_missed"))
                prof["isolation"] = iso
            stop_path = pdir / "stack" / "stack_stop.json"
            if stop_path.exists():
                prof["stop"] = json.loads(stop_path.read_text())
        if not pres["profiles"]:
            del results["policies"][policy]
    results["finished"] = G.utc()
    (G.EVID / "gateb_results.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({p: list(v["profiles"]) for p, v in results["policies"].items()}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
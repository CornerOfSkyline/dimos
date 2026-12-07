#!/usr/bin/env python3
"""Compare the task30 step500 color-probe responses with the M3-04B baselines."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", required=True)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--baseline", required=True,
                        help="M3-04B-LIVE runs/index.json")
    parser.add_argument("--reference", required=True,
                        help="task30 stored evaluation reference dir")
    parser.add_argument("--label", default="task30_step500")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    runs = json.loads(Path(args.runs).read_text())
    plan = json.loads(Path(args.plan).read_text())
    baseline = {item["id"]: item for item in
                json.loads(Path(args.baseline).read_text())["results"]}
    ref = Path(args.reference)
    best = json.loads((ref / "best.json").read_text())
    sample = json.loads(
        (ref / "fine__kujiale_0047_6_1.json").read_text())
    sample_trace = sample["rollout"]["trace"]
    rows = []
    for case in plan["cases"]:
        result = next(item for item in runs["results"]
                      if item["id"] == case["id"])
        base = baseline[case["baseline_case"]]
        ev = result.get("evaluation") or {}
        bev = base.get("evaluation") or {}
        rows.append({
            "case": case["id"],
            "frame": case["frame_id"],
            "instruction": case["instruction"],
            "target": case["target_name"],
            "baseline_response": base.get("response"),
            "task30_response": result.get("response"),
            "same_raw_as_baseline": base.get("response")
            == result.get("response"),
            "task30_action_count": ev.get("action_count"),
            "task30_first_action": ev.get("first_action"),
            "task30_net_rotation_deg": ev.get("net_rotation_deg"),
            "task30_forward_cm": ev.get("forward_distance_cm"),
            "task30_stop": ev.get("stop_emitted"),
            "task30_overshoot": ev.get("overshoot"),
            "baseline_net_rotation_deg": bev.get("net_rotation_deg"),
            "request_sha256": result.get("request_sha256"),
            "status": result.get("status"),
            "error": result.get("error"),
        })
    summary = {
        "task": "M3-04D-TASK30-WEIGHT-TEST",
        "label": args.label,
        "requests_sent": runs["requests_sent"],
        "elapsed_s": runs["elapsed_s"],
        "rows": rows,
        "aggregate": {
            "cases": len(rows),
            "forward_responses": sum(
                1 for r in rows if (r["task30_forward_cm"] or 0) > 0),
            "stop_responses": sum(1 for r in rows if r["task30_stop"]),
            "pure_turn_responses": sum(
                1 for r in rows if (r["task30_forward_cm"] or 0) == 0),
            "identical_to_baseline": sum(
                1 for r in rows if r["same_raw_as_baseline"]),
            "net_rotation_changed": sum(
                1 for r in rows
                if r["task30_net_rotation_deg"]
                != r["baseline_net_rotation_deg"]),
        },
        "stored_task30_eval": {
            "source": "runs/task30/evaluations/step_0500 (read-only)",
            "step": best.get("step"),
            "SR": best["metrics"]["SR"],
            "SPL": best["metrics"]["SPL"],
            "nDTW": best["metrics"]["nDTW"],
            "NE": best["metrics"]["NE"],
            "sample_episode": "fine__kujiale_0047_6_1",
            "sample_turns": len(sample_trace),
            "sample_first_response": sample_trace[0]["response"],
            "sample_last_response": sample_trace[-1]["response"],
            "sample_last_end_reason": sample_trace[-1]["info"].get(
                "end_reason"),
            "sample_last_success": sample_trace[-1]["info"].get(
                "task_success"),
            "note": "the stored evaluation is the training run's own "
                    "evaluation of step500; it is not re-run by this test",
        },
    }
    Path(args.out).write_text(json.dumps(summary, indent=1) + "\n")
    lines = [
        f"# {args.label} color probe",
        "",
        "| case | baseline raw | task30 raw | same | actions | fwd | STOP | net rot | overshoot |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['case']} | `{r['baseline_response']}` | "
            f"`{r['task30_response']}` | {r['same_raw_as_baseline']} | "
            f"{r['task30_action_count']} | {r['task30_forward_cm']} | "
            f"{r['task30_stop']} | {r['task30_net_rotation_deg']} | "
            f"{r['task30_overshoot']} |")
    lines += ["", json.dumps(summary["aggregate"], indent=1)]
    Path(args.out).with_suffix(".md").write_text("\n".join(lines) + "\n")
    print(json.dumps(summary["aggregate"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

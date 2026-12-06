#!/usr/bin/env python3
"""Compare the M3-04C single-action requests with the M3-04B-LIVE baselines."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def result_by_id(index: dict) -> dict:
    return {item["id"]: item for item in index["results"]}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True,
                        help="M3-04B-LIVE evidence dir")
    parser.add_argument("--m3c", required=True,
                        help="M3-04C evidence dir")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    live = Path(args.live)
    m3c = Path(args.m3c)
    baseline_index = json.loads((live / "runs" / "index.json").read_text())
    single_index = json.loads(
        (m3c / "runs_single_action" / "index.json").read_text())
    plan = json.loads((m3c / "cases_single_action.json").read_text())
    baseline = result_by_id(baseline_index)
    rows = []
    for case in plan["cases"]:
        single = next(item for item in single_index["results"]
                      if item["id"] == case["id"])
        base = baseline[case["baseline_case"]]
        se = single.get("evaluation") or {}
        be = base.get("evaluation") or {}
        rows.append({
            "case": case["id"],
            "baseline_case": case["baseline_case"],
            "target": case["target_name"],
            "baseline_response": base.get("response"),
            "single_action_response": single.get("response"),
            "baseline_action_count": be.get("action_count"),
            "single_action_count": se.get("action_count"),
            "single_action_compliant": se.get("action_count") == 1,
            "same_raw_response_as_baseline": (
                base.get("response") == single.get("response")),
            "baseline_first_action": be.get("first_action"),
            "single_first_action": se.get("first_action"),
            "baseline_net_rotation_deg": be.get("net_rotation_deg"),
            "single_net_rotation_deg": se.get("net_rotation_deg"),
            "baseline_forward_cm": be.get("forward_distance_cm"),
            "single_forward_cm": se.get("forward_distance_cm"),
            "baseline_stop": be.get("stop_emitted"),
            "single_stop": se.get("stop_emitted"),
            "baseline_overshoot": be.get("overshoot"),
            "single_overshoot": se.get("overshoot"),
            "target_bearing_before_deg": se.get("target_bearing_before_deg"),
            "target_bearing_after_ideal_deg": se.get(
                "target_bearing_after_ideal_deg"),
            "baseline_request_sha256": base.get("request_sha256"),
            "single_request_sha256": single.get("request_sha256"),
        })
    summary = {
        "task": "M3-04C-SINGLE-ACTION",
        "baseline_model_calls_reused": len(rows),
        "new_model_calls": single_index["requests_sent"],
        "budget": {
            "new_requests": single_index["requests_sent"],
            "max_requests": single_index["max_requests"],
            "deadline_hit": single_index["deadline_hit"],
            "elapsed_s": single_index["elapsed_s"],
            "seed": None,
            "no_automatic_retry": True,
        },
        "aggregate": {
            "cases": len(rows),
            "single_action_compliant": sum(
                1 for r in rows if r["single_action_compliant"]),
            "multi_action_responses": sum(
                1 for r in rows if (r["single_action_count"] or 0) > 1),
            "identical_to_baseline": sum(
                1 for r in rows if r["same_raw_response_as_baseline"]),
            "forward_responses": sum(
                1 for r in rows if (r["single_forward_cm"] or 0) > 0),
            "stop_responses": sum(1 for r in rows if r["single_stop"]),
            "overshoot_responses": sum(
                1 for r in rows if r["single_overshoot"]),
            "changed_net_rotation": sum(
                1 for r in rows
                if r["single_net_rotation_deg"]
                != r["baseline_net_rotation_deg"]),
        },
        "rows": rows,
    }
    Path(args.out).write_text(json.dumps(summary, indent=1) + "\n")
    lines = [
        "# M3-04C single-action comparison",
        "",
        "| case | target | baseline raw | single-action raw | count | compliant | fwd | STOP | net rot | overshoot |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['case']} | {r['target']} | `{r['baseline_response']}` | "
            f"`{r['single_action_response']}` | "
            f"{r['single_action_count']} | {r['single_action_compliant']} | "
            f"{r['single_forward_cm']} | {r['single_stop']} | "
            f"{r['single_net_rotation_deg']} | {r['single_overshoot']} |")
    lines += [
        "",
        f"New requests: {single_index['requests_sent']} / "
        f"{single_index['max_requests']}; elapsed "
        f"{single_index['elapsed_s']:.1f} s; deadline "
        f"{single_index['deadline_hit']}.",
    ]
    Path(args.out).with_suffix(".md").write_text("\n".join(lines) + "\n")
    print(json.dumps(summary["aggregate"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

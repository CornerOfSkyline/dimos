"""Gate B analysis — evaluates the frozen acceptance criteria (GATE_B_PLAN.md).

Reads gateb_results.json + each episode.json (full traces), applies Q1-Q10,
and writes gateb_analysis.json / gateb_report.md / gateb_defects.md.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

EVID = Path("/home/zjf/workspace/dimos_ws/artifacts/vln_m2_02/sim_validation")
RESULTS = EVID / "gateb_results.json"

EXPECT = {
    "B1": {"state": "COMPLETED", "reason": {"POLICY_STOP", "TURN_BUDGET_EXHAUSTED"}},
    "B2": {"state": "FAILED", "reason": {"EXECUTION_ERROR"}, "contains": "no effective motion"},
    "B3": {"state": "FAILED", "reason": {"EXECUTION_ERROR"}, "contains": "blocked"},
    "B4": {"state": "FAILED", "reason": {"EXECUTION_ERROR"}, "contains": "time budget"},
    "B4pre": {"state": "FAILED", "reason": {"EXECUTION_ERROR"}, "contains": "time budget"},
    "B4b": {"state": "FAILED", "reason": {"EXECUTION_ERROR"}, "contains": "time budget"},
    "B5": {"state": "CANCELLED", "reason": {"USER_CANCELLED"}},
}


def _pose_at(odom: list[dict[str, float]], t: float) -> dict[str, float] | None:
    best = None
    for rec in odom:
        if rec["t"] <= t:
            best = rec
        else:
            break
    return best


def _nonzero(tele: list[dict[str, float]]) -> list[dict[str, float]]:
    return [s for s in tele if abs(s.get("v", 0.0)) > 1e-9 or abs(s.get("w", 0.0)) > 1e-9]


def evaluate(ep: dict[str, Any], scenario: str) -> dict[str, Any]:
    m = ep["metrics"]
    final = ep.get("final_snapshot") or {}
    fb = final.get("last_feedback") or {}
    tele = ep["traces"]["tele_cmd_vel"]
    odom = ep["traces"]["odom"]
    t_term = m.get("finished_at")
    state, reason = m.get("terminal_state"), m.get("termination_reason")
    err = m.get("error_message") or ""
    nz = _nonzero(tele)
    timeline = ep.get("timeline") or []
    turns_seen = max([t.get("current_turn") or 0 for t in timeline] or [0])

    # --- Q3 no late non-zero command (finished_at + 0.20 s) ---
    late = [s for s in tele if t_term and s["t"] > t_term + 0.20
            and (abs(s["v"]) > 0.01 or abs(s["w"]) > 0.01)]
    q3 = t_term is not None and not late
    # --- Q4 zero release within 1.0 s ---
    zero_ok = any(t_term and s["t"] > t_term and s["t"] <= t_term + 1.0
                  and abs(s["v"]) <= 1e-6 and abs(s["w"]) <= 1e-6 for s in tele)
    # --- Q5 stationary after terminal (settle window, capped 3 s) ---
    p0 = _pose_at(odom, t_term) if t_term else None
    p1 = _pose_at(odom, t_term + 3.0) if t_term else None
    drift = yawdrift = None
    if p0 and p1:
        drift = round(math.hypot(p1["x"] - p0["x"], p1["y"] - p0["y"]), 4)
        yawdrift = round(abs(p1["yaw_deg"] - p0["yaw_deg"]), 2)
    q5 = drift is not None and drift <= 0.05 and yawdrift is not None and yawdrift <= 5.0
    # post-hoc sensitivity (NOT an acceptance gate): the zero-velocity command is
    # published by the entry finally right after the terminal commit; physical
    # deceleration is measured from +0.25 s to distinguish late motion from the
    # deceleration tail of a mid-action abort.
    pq0 = _pose_at(odom, t_term + 0.25) if t_term else None
    p1q = _pose_at(odom, t_term + 3.0) if t_term else None
    qdrift = qyaw = None
    if pq0 and p1q:
        qdrift = round(math.hypot(p1q["x"] - pq0["x"], p1q["y"] - pq0["y"]), 4)
        qyaw = round(abs(p1q["yaw_deg"] - pq0["yaw_deg"]), 2)
    # --- Q2 feedback identity/disposition ---
    q2_identity = (not fb) or fb.get("run_id") == final.get("run_id")
    expect = EXPECT.get(scenario, {})
    q1 = state == expect.get("state") and reason in expect.get("reason", {reason})
    if expect.get("contains"):
        q1 = q1 and expect["contains"] in err.lower()
    if scenario.startswith("B5b"):
        # Frozen Q8, applied exactly: if the stop tool returned BEFORE the
        # terminal commit, the run MUST be CANCELLED; a FAILED run is only
        # acceptable when the commit happened at/after the stop call's return
        # (i.e. the cancel plausibly arrived after the commit). A CANCELLED run
        # with a later tool return is the expected cancel-wins outcome.
        stop_ret, fin = m.get("stop_returned_at"), t_term
        if stop_ret is not None and fin is not None and stop_ret < fin:
            q1 = state == "CANCELLED" and reason == "USER_CANCELLED"
        elif state == "FAILED":
            q1 = stop_ret is not None and fin is not None and stop_ret >= fin - 0.10
        else:
            q1 = state in ("CANCELLED", "COMPLETED")
    q2 = q2_identity and (state != "FAILED" or fb.get("recommended_disposition") == "HALT_AND_REPORT")
    # --- scenario-specific gates ---
    q6 = None
    if scenario == "B1":
        q6 = ((ep.get("distance_m") or 0.0) >= 0.10
              and fb.get("execution_status") == "COMPLETED"
              and fb.get("recommended_disposition") != "HALT_AND_REPORT")
    q2b = None
    if scenario == "B4pre":
        q2b = (not nz) and fb.get("execution_status") == "NOT_RUN"
    q7 = None
    if scenario == "B5":
        last_nz = max((s["t"] for s in nz), default=None)
        q7 = (last_nz is not None and m.get("stop_returned_at") is not None
              and last_nz - m["stop_returned_at"] <= 2.0)
    q_b3_reobserve = None
    if scenario == "B3":
        q_b3_reobserve = turns_seen >= 2  # the failed first action did not end the run
    checks = {"Q1": q1, "Q2": q2, "Q3": q3, "Q4": zero_ok, "Q5": q5}
    if q6 is not None:
        checks["Q6"] = q6
    if q2b is not None:
        checks["Q2b"] = q2b
    if q7 is not None:
        checks["Q7"] = q7
    if q_b3_reobserve is not None:
        checks["B3-reobserve"] = q_b3_reobserve
    return {
        "scenario": scenario,
        "state": state, "reason": reason, "error_message": err,
        "tool_output": ep.get("tool_output"),
        "distance_m": ep.get("distance_m"),
        "stop_returned_at": m.get("stop_returned_at"),
        "finished_at": t_term,
        "last_nonzero_tele": (max((s["t"] for s in nz), default=None)),
        "nonzero_tele_samples": len(nz),
        "drift_m": drift, "yaw_drift_deg": yawdrift,
        "quiescent_drift_m": qdrift, "quiescent_yaw_deg": qyaw,
        "stop_requested_at": m.get("stop_requested_at"),
        "late_cmd_samples": len(late),
        "disposition": fb.get("recommended_disposition"),
        "execution_status": fb.get("execution_status"),
        "feedback_run_id_matches": q2_identity,
        "turns_seen": turns_seen,
        "checks": checks,
        "pass": all(bool(v) for v in checks.values()),
    }


def main() -> int:
    results = json.loads(RESULTS.read_text())
    analysis: dict[str, Any] = {"code_sha": results.get("code_sha"), "episodes": {}}
    for policy, pres in results.get("policies", {}).items():
        for profile, prof in pres.get("profiles", {}).items():
            iso = prof.get("isolation") or {}
            analysis.setdefault("isolation", {})[f"{policy}/{profile}"] = {
                "own_ok": iso.get("own_ok"),
                "running_stack_missed": iso.get("running_stack_missed"),
                "isolated": iso.get("isolated"),
            }
            for sid in prof.get("episodes", {}):
                key = f"{policy}/{sid}"
                ep_path = Path(prof["episodes"][sid].get("dir", "")) / "episode.json"
                if not ep_path.exists():
                    analysis["episodes"][key] = {"error": "episode.json missing"}
                    continue
                ep = json.loads(ep_path.read_text())
                analysis["episodes"][key] = evaluate(ep, sid)

    # --- Q10 parity: each scenario present for both policies must pass ---
    parity = {}
    sids = {k.split("/", 1)[1] for k in analysis["episodes"] if "/" in k}
    for sid in sorted(sids):
        a = analysis["episodes"].get(f"activevln/{sid}", {})
        s = analysis["episodes"].get(f"streamvln/{sid}", {})
        if a and s and "checks" in a and "checks" in s:
            parity[sid] = {"activevln": a["pass"], "streamvln": s["pass"],
                           "consistent": a["checks"].keys() == s["checks"].keys()}
    analysis["parity"] = parity

    # --- overall verdict per policy ---
    verdicts = {}
    for policy in results.get("policies", {}):
        eps = {k: v for k, v in analysis["episodes"].items() if k.startswith(policy + "/")}
        iso_ok = all(v.get("isolated") for k, v in analysis.get("isolation", {}).items()
                     if k.startswith(policy + "/"))
        failed = [k for k, v in eps.items() if not v.get("pass")]
        verdicts[policy] = {
            "all_episodes_pass": not failed,
            "failed": failed,
            "isolation_ok": iso_ok,
            "gate_b_pass": not failed and iso_ok,
        }
    analysis["verdict"] = verdicts
    (EVID / "gateb_analysis.json").write_text(json.dumps(analysis, indent=2) + "\n")

    # --- markdown report ---
    lines = ["# Gate B 结果报告 — VLN-M2-02-SIM-VALIDATION", ""]
    lines += [f"- **被测代码**：`{analysis['code_sha']}`",
              f"- **冻结方案**：`GATE_B_PLAN.md`",
              f"- **执行时间**：{results.get('started')} → {results.get('finished')}",
              "- **仿真**：隔离 MuJoCo 栈（私有 zenoh 总线/命名空间、独立 MCP 端口）",
              "- **真机**：NOT_RUN（未连接、未运动）",
              "- **V2 默认配置**：未修改（仅测试栈 CLI 覆盖；V2 默认仍关闭）", ""]
    lines += ["## 逐场景结果", "",
              "| Episode | 终态 | 终止原因 | 工具输出 | 位移(m) | Q1 | Q2 | Q3 | Q4 | Q5 | 附加 | 判定 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for key, v in sorted(analysis["episodes"].items()):
        if "checks" not in v:
            lines.append(f"| {key} | — | — | {v.get('error')} | — | — | — | — | — | — | — | **ERROR** |")
            continue
        ch = v["checks"]
        extra = {k: c for k, c in ch.items() if k not in ("Q1", "Q2", "Q3", "Q4", "Q5")}
        extra_s = " ".join(f"{k}:{'PASS' if c else 'FAIL'}" for k, c in extra.items()) or "—"
        lines.append(
            f"| {key} | {v['state']} | {v['reason']} | `{(v['tool_output'] or '')[:48]}` | "
            f"{v['distance_m']} | {'✅' if ch['Q1'] else '❌'} | {'✅' if ch['Q2'] else '❌'} | "
            f"{'✅' if ch['Q3'] else '❌'} | {'✅' if ch['Q4'] else '❌'} | "
            f"{'✅' if ch['Q5'] else '❌'} | {extra_s} | "
            f"{'**PASS**' if v['pass'] else '**FAIL**'} |")
    lines += ["", "## 隔离核验（Q9）", "", "| Profile | 本栈命中 | 既有栈未命中 | 隔离 |", "|---|---|---|---|"]
    for k, v in sorted(analysis.get("isolation", {}).items()):
        lines.append(f"| {k} | {v['own_ok']} | {v['running_stack_missed']} | {'✅' if v['isolated'] else '❌'} |")
    lines += ["", "## 双 Skill 一致性（Q10）", "", "| 场景 | ActiveVLN | StreamVLN | 一致 |", "|---|---|---|---|"]
    for sid, v in sorted(parity.items()):
        lines.append(f"| {sid} | {'PASS' if v['activevln'] else 'FAIL'} | "
                     f"{'PASS' if v['streamvln'] else 'FAIL'} | {'✅' if v['consistent'] else '❌'} |")
    lines += ["", "## 结论", ""]
    for policy, v in verdicts.items():
        lines.append(f"- **{policy}**：{'Gate B PASS' if v['gate_b_pass'] else 'Gate B FAIL'}"
                     f"（失败项：{', '.join(v['failed']) if v['failed'] else '无'}；隔离：{'PASS' if v['isolation_ok'] else 'FAIL'}）")
    (EVID / "gateb_report.md").write_text("\n".join(lines) + "\n")

    defects = [k for k, v in analysis["episodes"].items() if "checks" in v and not v["pass"]]
    if defects:
        dl = ["# Gate B 缺陷清单", ""]
        for k in defects:
            v = analysis["episodes"][k]
            bad = [c for c, ok in v["checks"].items() if not ok]
            dl.append(f"- **{k}**：失败判定 {bad}；state={v['state']}, reason={v['reason']}, "
                      f"error={v['error_message']!r}, tool={v['tool_output']!r}")
        (EVID / "gateb_defects.md").write_text("\n".join(dl) + "\n")
    print(json.dumps({"verdict": verdicts, "defects": defects}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
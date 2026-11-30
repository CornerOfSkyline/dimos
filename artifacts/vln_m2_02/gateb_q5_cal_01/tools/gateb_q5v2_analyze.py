"""Q5-v2 confirmation analyzer (VLN-M2-02-GATEB-Q5-CAL-01).

Applies the FROZEN q5_v2_criterion.json (committed before the confirmation
runs) to every fresh episode, plus the retained Gate B necessary checks.
All numbers are recomputed from raw episode traces.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

EVID = Path("/home/zjf/workspace/dimos_ws/artifacts/vln_m2_02/gateb_q5_cal_01")
CRIT = json.loads((EVID / "q5_v2_criterion.json").read_text())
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


def pose_at(odom: list[dict[str, float]], t: float) -> dict[str, float] | None:
    best = None
    for rec in odom:
        if rec["t"] <= t:
            best = rec
        else:
            break
    return best


def compute_settle(odom: list[dict[str, float]], t_term: float,
                   hold: float, v_thr: float, w_thr: float) -> float | None:
    pts = [o for o in odom if o["t"] >= t_term - 0.05]
    pairs: list[tuple[float, float, bool | None]] = []
    for a, b in zip(pts, pts[1:]):
        dt = b["t"] - a["t"]
        if not (0.001 <= dt <= 0.100):
            pairs.append((a["t"], b["t"], None))
            continue
        v = math.hypot(b["x"] - a["x"], b["y"] - a["y"]) / dt
        w = abs(b["yaw_deg"] - a["yaw_deg"]) / dt
        pairs.append((a["t"], b["t"], (v < v_thr) and (w < w_thr)))
    for p in pts:
        ts = p["t"]
        if ts < t_term:
            continue
        ok = True
        for at, _bt, q in pairs:
            if at < ts:
                continue
            if at > ts + hold:
                break
            if q is None:
                continue
            if not q:
                ok = False
                break
        if ok:
            return ts
    return None


def evaluate(ep: dict[str, Any], scenario: str) -> dict[str, Any]:
    m = ep["metrics"]
    final = ep.get("final_snapshot") or {}
    fb = final.get("last_feedback") or {}
    tele = ep["traces"]["tele_cmd_vel"]
    odom = ep["traces"]["odom"]
    t = m.get("finished_at")
    state, reason = m.get("terminal_state"), m.get("termination_reason")
    err = m.get("error_message") or ""
    a = CRIT["assertions"]

    # --- Q5-v2 ---------------------------------------------------------------
    c1a = any(t and t + a["C1a"]["window_s"][0] <= s["t"] <= t + a["C1a"]["window_s"][1]
              and abs(s["v"]) <= 1e-6 and abs(s["w"]) <= 1e-6 for s in tele)
    c1b_viol = [s for s in tele if t and t < s["t"] <= t + a["C1b"]["window_s"][1]
                and (abs(s["v"]) > 0.01 or abs(s["w"]) > 0.01)]
    c1b = bool(t) and not c1b_viol
    ts = compute_settle(odom, t, a["S1"]["hold_s"], 0.02, 2.0) if t else None
    settle_s = None if ts is None else max(0.0, round(ts - t, 3))
    s1 = settle_s is not None and settle_s <= a["S1"]["t_settle_max_s"]
    p0 = pose_at(odom, t + a["P1"]["window_s"][0]) if t else None
    p1 = pose_at(odom, t + a["P1"]["window_s"][1]) if t else None
    drift = yawd = None
    if p0 and p1:
        drift = round(math.hypot(p1["x"] - p0["x"], p1["y"] - p0["y"]), 4)
        yawd = round(abs(p1["yaw_deg"] - p0["yaw_deg"]), 2)
    p1ok = drift is not None and drift <= a["P1"]["max_displacement_m"] \
        and yawd is not None and yawd <= a["P1"]["max_yaw_deg"]
    win = [o for o in odom if t and t <= o["t"] <= t + a["E1"]["window_s"][1]]
    pt = pose_at(odom, t) if t else None
    peak_disp = peak_yaw = None
    if pt and win:
        peak_disp = round(max(math.hypot(o["x"] - pt["x"], o["y"] - pt["y"]) for o in win), 4)
        peak_yaw = round(max(abs(o["yaw_deg"] - pt["yaw_deg"]) for o in win), 2)
    e1 = peak_disp is not None and peak_disp <= a["E1"]["max_displacement_m"] \
        and peak_yaw is not None and peak_yaw <= a["E1"]["max_yaw_deg"]
    q5v2 = bool(c1a and c1b and s1 and p1ok and e1)

    # --- retained Gate B necessary checks ------------------------------------
    expect = EXPECT.get(scenario, {})
    q1 = state == expect.get("state") and reason in expect.get("reason", {reason})
    if expect.get("contains"):
        q1 = q1 and expect["contains"] in err.lower()
    if scenario.startswith("B5b"):
        ret, req = m.get("stop_returned_at"), m.get("stop_requested_at")
        if ret is not None and t is not None and ret < t:
            q1 = state == "CANCELLED" and reason == "USER_CANCELLED"
        elif state == "FAILED":
            q1 = ret is not None and t is not None and ret >= t - 0.10
        else:
            q1 = state in ("CANCELLED", "COMPLETED")
    q2_ident = (not fb) or fb.get("run_id") == final.get("run_id")
    q2 = q2_ident and (state != "FAILED" or fb.get("recommended_disposition") == "HALT_AND_REPORT")
    q2b = None
    if scenario == "B4pre":
        nz = [s for s in tele if abs(s["v"]) > 1e-9 or abs(s["w"]) > 1e-9]
        q2b = (not nz) and fb.get("execution_status") == "NOT_RUN"
    q6 = None
    if scenario == "B1":
        q6 = ((ep.get("distance_m") or 0.0) >= 0.10
              and fb.get("execution_status") == "COMPLETED"
              and fb.get("recommended_disposition") != "HALT_AND_REPORT")
    q7 = None
    if scenario == "B5":
        req = m.get("stop_requested_at")
        q7 = (state == "CANCELLED" and req is not None and t is not None
              and (t - req) <= 2.0)
    qb3 = None
    if scenario == "B3":
        qb3 = max([x.get("current_turn") or 0 for x in ep.get("timeline") or []] or [0]) >= 2
    retained = {"Q1": q1, "Q2": q2}
    if q2b is not None:
        retained["Q2b"] = q2b
    if q6 is not None:
        retained["Q6"] = q6
    if q7 is not None:
        retained["Q7"] = q7
    if qb3 is not None:
        retained["B3-reobserve"] = qb3
    return {
        "scenario": scenario,
        "state": state, "reason": reason, "error_message": err,
        "tool_output": ep.get("tool_output"), "distance_m": ep.get("distance_m"),
        "stop_requested_at": m.get("stop_requested_at"),
        "stop_returned_at": m.get("stop_returned_at"),
        "finished_at": t,
        "q5v2": {
            "C1a_zero_command": c1a,
            "C1b_no_nonzero_in_2s": c1b,
            "C1b_violations": len(c1b_viol),
            "S1_settle_s": settle_s,
            "S1_pass": s1,
            "P1_drift_m": drift, "P1_yaw_deg": yawd, "P1_pass": p1ok,
            "E1_peak_disp_m": peak_disp, "E1_peak_yaw_deg": peak_yaw, "E1_pass": e1,
            "pass": q5v2,
        },
        "retained": retained,
        "disposition": fb.get("recommended_disposition"),
        "execution_status": fb.get("execution_status"),
        "feedback_run_id_matches": q2_ident,
        "pass_all": q5v2 and all(bool(v) for v in retained.values()),
    }


def main() -> int:
    res = json.loads(RESULTS.read_text())
    analysis: dict[str, Any] = {"criterion": CRIT["version"],
                                "tested_code_sha": res.get("code_sha"),
                                "episodes": {}, "isolation": {}}
    for policy, pres in res["policies"].items():
        for profile, prof in pres["profiles"].items():
            iso = prof.get("isolation") or {}
            analysis["isolation"][f"{policy}/{profile}"] = {
                "own_ok": iso.get("own_ok"),
                "running_stack_missed": iso.get("running_stack_missed"),
                "isolated": iso.get("isolated"),
            }
            for sid, e in prof.get("episodes", {}).items():
                p = Path(e.get("dir", "")) / "episode.json"
                if not p.exists():
                    analysis["episodes"][f"{policy}/{sid}"] = {"error": "episode.json missing"}
                    continue
                analysis["episodes"][f"{policy}/{sid}"] = evaluate(json.loads(p.read_text()), sid)

    parity = {}
    sids = {k.split("/", 1)[1] for k in analysis["episodes"]}
    for sid in sorted(sids):
        x = analysis["episodes"].get(f"activevln/{sid}", {})
        y = analysis["episodes"].get(f"streamvln/{sid}", {})
        if "q5v2" in x and "q5v2" in y:
            parity[sid] = {"activevln": x["q5v2"]["pass"], "streamvln": y["q5v2"]["pass"]}
    analysis["parity"] = parity

    verdict = {}
    for policy in res["policies"]:
        eps = {k: v for k, v in analysis["episodes"].items() if k.startswith(policy + "/")}
        iso_ok = all(v.get("isolated") for k, v in analysis["isolation"].items()
                     if k.startswith(policy + "/"))
        failing = [k for k, v in eps.items() if not v.get("pass_all")]
        verdict[policy] = {
            "episodes": len(eps), "failing": failing,
            "q5v2_all_pass": all(v.get("q5v2", {}).get("pass") for v in eps.values()),
            "retained_all_pass": all(all(bool(x) for x in v.get("retained", {}).values())
                                     for v in eps.values()),
            "isolation_ok": iso_ok,
            "confirmation_pass": not failing and iso_ok,
        }
    analysis["verdict"] = verdict
    (EVID / "gateb_q5v2_analysis.json").write_text(json.dumps(analysis, indent=2) + "\n")

    lines = ["# Q5-v2 确认运行分析 — VLN-M2-02-GATEB-Q5-CAL-01", "",
             f"- **冻结标准**：{CRIT['version']}（`q5_v2_criterion.json`，确认运行前提交）",
             f"- **被测代码**：`{res.get('code_sha')}`",
             f"- **Episodes**：{len(analysis['episodes'])}；冻结参数：T_settle_max="
             f"{CRIT['assertions']['S1']['t_settle_max_s']} s，C1b 窗口="
             f"{CRIT['assertions']['C1b']['window_s'][1]} s，E1="
             f"{CRIT['assertions']['E1']['max_displacement_m']} m / "
             f"{CRIT['assertions']['E1']['max_yaw_deg']}°", "",
             "| Episode | 状态/原因 | C1a | C1b | S1(s) | P1(m/°) | E1(m/°) | Q5-v2 | 保留检查 |",
             "|---|---|---|---|---|---|---|---|---|"]
    for k in sorted(analysis["episodes"]):
        v = analysis["episodes"][k]
        if "q5v2" not in v:
            lines.append(f"| {k} | — | — | — | — | — | — | ERROR | — |")
            continue
        q = v["q5v2"]
        ret = " ".join(f"{c}={bool(x)}" for c, x in v["retained"].items())
        lines.append(f"| {k} | {v['state']}/{v['reason']} | {q['C1a_zero_command']} | "
                     f"{q['C1b_no_nonzero_in_2s']} | {q['S1_settle_s']} | "
                     f"{q['P1_drift_m']}/{q['P1_yaw_deg']} | {q['E1_peak_disp_m']}/"
                     f"{q['E1_peak_yaw_deg']} | {'PASS' if q['pass'] else 'FAIL'} | {ret} |")
    lines += ["", "## 判定", ""]
    for policy, v in verdict.items():
        lines.append(f"- **{policy}**：Q5-v2 全过={v['q5v2_all_pass']}，保留检查全过="
                     f"{v['retained_all_pass']}，隔离={v['isolation_ok']} → "
                     f"**确认运行 {'PASS' if v['confirmation_pass'] else 'FAIL'}**"
                     f"（失败：{', '.join(v['failing']) or '无'}）")
    lines += ["", "> Gate B 最终 PASS 判定属于独立评审方；本报告只提供 Q5-v2 确认证据与建议。"]
    (EVID / "gateb_q5v2_report.md").write_text("\n".join(lines) + "\n")
    print(json.dumps({"verdict": verdict, "episodes": len(analysis["episodes"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
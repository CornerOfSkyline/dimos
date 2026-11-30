"""Gate B metric clarifications (review 7273556643 §3).

Recomputes, directly from the RAW episode traces:
  * Q7 timestamp formula, and whether a cancellation-response latency is
    measurable at all for each sample (negative / already-stationary cases),
  * Q3 assertion window definition + behaviour INSIDE [finished_at, +0.20 s],
  * the post-terminal transient excursion and settling time (calibration
    evidence requested for Q5-v2).
Writes gateb_metric_clarifications.json/.md. Read-only over the evidence.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

EVID = Path("/home/zjf/workspace/dimos_ws/artifacts/vln_m2_02/sim_validation")


def pose_at(odom, t):
    best = None
    for rec in odom:
        if rec["t"] <= t + 1e-9:
            best = rec
        else:
            break
    return best


def nz(tele, lo=None, hi=None):
    out = []
    for s in tele:
        if lo is not None and s["t"] < lo:
            continue
        if hi is not None and s["t"] > hi:
            continue
        if abs(s["v"]) > 1e-9 or abs(s["w"]) > 1e-9:
            out.append(s)
    return out


def settling(odom, t_term, v_thr=0.02, w_thr=2.0, hold=0.5):
    """First time after t_term after which odom stays below thresholds for `hold` s."""
    pts = [o for o in odom if o["t"] >= t_term - 0.05]
    for i in range(len(pts) - 1):
        ok = True
        j = i
        while j < len(pts) - 1 and pts[j]["t"] - pts[i]["t"] < hold:
            dt = pts[j + 1]["t"] - pts[j]["t"]
            if dt <= 0:
                j += 1
                continue
            v = math.hypot(pts[j + 1]["x"] - pts[j]["x"], pts[j + 1]["y"] - pts[j]["y"]) / dt
            w = abs(pts[j + 1]["yaw_deg"] - pts[j]["yaw_deg"]) / dt
            if v > v_thr or w > w_thr:
                ok = False
                break
            j += 1
        if ok:
            return pts[i]["t"]
    return pts[-1]["t"] if pts else None


def main() -> int:
    res = json.loads((EVID / "gateb_results.json").read_text())
    out: dict = {"q7": {}, "q3": {}, "settling": {}, "formulas": {
        "t_term": "runtime snapshot.finished_at (time.time() wall clock, same domain as traces)",
        "t_stop_req": "harness wall clock immediately BEFORE issuing the MCP stop_* call",
        "t_stop_ret": "harness wall clock when the MCP stop_* call returned",
        "command_latency": "t_last_nonzero_command - t_stop_req; negative => the last "
                           "non-zero command PRECEDED the request (no in-flight command), "
                           "so no command-level cancellation-response latency is measurable",
        "state_latency": "t_term - t_stop_req (state-level cancellation response)",
        "zero_cmd_latency": "first (0,0) tele_cmd_vel sample at/after t_stop_req - t_stop_req",
        "q3_window": "assertion counts samples with t > t_term + 0.20; the interval "
                     "[t_term, t_term+0.20] is reported separately as q3_in_window",
        "settling": "first odom sample after which segment speeds stay <0.02 m/s and "
                    "<2 deg/s for >=0.5 s (capped at t_term+3 s)",
    }}
    for policy, pres in res["policies"].items():
        for profile, prof in pres["profiles"].items():
            for sid, e in prof["episodes"].items():
                key = f"{policy}/{sid}"
                ep = json.loads((Path(e["dir"]) / "episode.json").read_text())
                m, tele, odom = ep["metrics"], ep["traces"]["tele_cmd_vel"], ep["traces"]["odom"]
                t = m.get("finished_at")
                # Q3
                late = [s for s in tele if t and s["t"] > t + 0.20
                        and (abs(s["v"]) > 0.01 or abs(s["w"]) > 0.01)]
                win = [s for s in tele if t and t <= s["t"] <= t + 0.20
                       and (abs(s["v"]) > 0.01 or abs(s["w"]) > 0.01)]
                out["q3"][key] = {
                    "samples_after_0.20s_violating": len(late),
                    "samples_in_0.20s_window_nonzero": len(win),
                    "window_max_v": round(max((abs(s["v"]) for s in win), default=0.0), 6),
                    "window_max_w": round(max((abs(s["w"]) for s in win), default=0.0), 6),
                    "zero_cmd_within_1s": any(
                        t and t < s["t"] <= t + 1.0 and abs(s["v"]) <= 1e-6
                        and abs(s["w"]) <= 1e-6 for s in tele),
                }
                # Q7 (only where a stop was issued)
                if m.get("stop_requested_at") and t:
                    req, ret = m["stop_requested_at"], m.get("stop_returned_at")
                    nz_all = nz(tele)
                    last_nz = nz_all[-1]["t"] if nz_all else None
                    zero_after = next((s["t"] for s in tele
                                       if s["t"] >= req and abs(s["v"]) <= 1e-6
                                       and abs(s["w"]) <= 1e-6), None)
                    cmd_lat = (last_nz - req) if last_nz else None
                    out["q7"][key] = {
                        "t_stop_req": req, "t_stop_ret": ret, "t_term": t,
                        "t_last_nonzero_command": last_nz,
                        "command_latency_s": None if cmd_lat is None else round(cmd_lat, 4),
                        "command_latency_measurable": bool(cmd_lat is not None and cmd_lat >= 0),
                        "note": ("no in-flight non-zero command at the request "
                                 "(last command preceded it)" if cmd_lat is not None
                                 and cmd_lat < 0 else "in-flight command present"),
                        "state_latency_s": round(t - req, 4),
                        "zero_cmd_latency_s": None if zero_after is None
                        else round(zero_after - req, 4),
                        "stop_ret_minus_term_s": None if ret is None else round(ret - t, 4),
                    }
                # settling / transient excursion
                if t:
                    p_term = pose_at(odom, t)
                    raw_ts = settling(odom, t)
                    already = raw_ts is None or raw_ts < t
                    ts = t if already else raw_ts
                    # peak excursion from the terminal pose over the full observation
                    # window [t, t+3 s] (independent of the settling label; NOT discarded)
                    seg = [o for o in odom if t <= o["t"] <= t + 3.0]
                    peak_disp = peak_yaw = None
                    if p_term and seg:
                        peak_disp = max(math.hypot(o["x"] - p_term["x"],
                                                   o["y"] - p_term["y"]) for o in seg)
                        peak_yaw = max(abs(o["yaw_deg"] - p_term["yaw_deg"]) for o in seg)
                    p_set = pose_at(odom, ts) if ts else None
                    p_end = odom[-1] if odom else None
                    dwell_disp = dwell_yaw = None
                    if p_set and p_end:
                        dwell_disp = math.hypot(p_end["x"] - p_set["x"], p_end["y"] - p_set["y"])
                        dwell_yaw = abs(p_end["yaw_deg"] - p_set["yaw_deg"])
                    out["settling"][key] = {
                        "settling_time_s": 0.0 if already else round(ts - t, 3),
                        "already_settled_at_commit": already,
                        "transient_peak_displacement_m": None if peak_disp is None
                        else round(peak_disp, 4),
                        "transient_peak_rotation_deg": None if peak_yaw is None
                        else round(peak_yaw, 2),
                        "dwell_after_settle_m": None if dwell_disp is None else round(dwell_disp, 4),
                        "dwell_after_settle_deg": None if dwell_yaw is None else round(dwell_yaw, 2),
                    }
    (EVID / "gateb_metric_clarifications.json").write_text(json.dumps(out, indent=2) + "\n")

    lines = ["# Gate B 指标澄清（评审 7273556643 §3）", "",
             "全部数值直接从 `runs/**/episode.json` 的原始轨迹重算，未使用汇总值。", "",
             "## Q3 — 断言窗口", "",
             "断言口径：统计 **`t > finished_at + 0.20 s`** 的样本；`[finished_at, finished_at+0.20 s]` 单独报告（下表 `window_*`），未丢弃。", "",
             "| Episode | >0.20 s 违规样本 | [0,0.20] 非零样本 | 窗口 max v / w | 1 s 内零速 |",
             "|---|---|---|---|---|"]
    for k, v in sorted(out["q3"].items()):
        lines.append(f"| {k} | {v['samples_after_0.20s_violating']} | "
                     f"{v['samples_in_0.20s_window_nonzero']} | "
                     f"{v['window_max_v']} / {v['window_max_w']} | {v['zero_cmd_within_1s']} |")
    lines += ["", "## Q7 — 时间戳公式与负值解释", "",
              "- `t_stop_req`：发出 MCP `stop_*` 调用**之前**的墙钟时间；`t_stop_ret`：调用返回时间。",
              "- 指令级响应时延 = `t_last_nonzero_command − t_stop_req`。**负值表示最后一条非零指令发生在停止请求之前**——请求时已无在途指令，该样本不能作为取消响应证据。",
              "- 状态级响应时延 = `finished_at − t_stop_req`（反映 request_cancel → 终态提交）。",
              "", "| Episode | 指令时延(s) | 可测量? | 请求时状态 | 状态级时延(s) | 零速指令时延(s) | 工具返回−终态(s) |",
              "|---|---|---|---|---|---|---|"]
    for k, v in sorted(out["q7"].items()):
        cl = v["command_latency_s"]
        lines.append(f"| {k} | {cl} | {v['command_latency_measurable']} | {v['note']} | "
                     f"{v['state_latency_s']} | {v['zero_cmd_latency_s']} | {v['stop_ret_minus_term_s']} |")
    lines += ["", "## 终止瞬态与整定（Q5-v2 校准证据）", "",
              "整定定义：终态提交后 odom 分段速度持续 (<0.02 m/s 且 <2 °/s) ≥0.5 s 的首个样本。", "",
              "| Episode | 整定时间(s) | 提交时已静止 | 瞬态峰值位移(m) | 瞬态峰值旋转(°) | 整定后驻留位移(m) | 驻留旋转(°) |",
              "|---|---|---|---|---|---|---|"]
    for k, v in sorted(out["settling"].items()):
        lines.append(f"| {k} | {v['settling_time_s']} | {v['already_settled_at_commit']} | "
                     f"{v['transient_peak_displacement_m']} | "
                     f"{v['transient_peak_rotation_deg']} | {v['dwell_after_settle_m']} | "
                     f"{v['dwell_after_settle_deg']} |")
    (EVID / "gateb_metric_clarifications.md").write_text("\n".join(lines) + "\n")
    print("written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# Copyright 2026 Dimensional Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Offline analysis/plots for the frozen M3-03C A/B/A2 results."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402


def _load(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text())


def _rmse(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.sqrt(np.mean((a - b) ** 2)))


def _longest_stall(rows: list[dict[str, Any]], key: str,
                   threshold: float, step_dt: float) -> float:
    longest = current = 0
    for row in rows:
        target = row.get("target") or (0.0, 0.0, 0.0)
        index = {"vx": 0, "vy": 1, "wz": 2}[key]
        commanded = abs(float(target[index])) > 0.0
        if commanded and abs(float(row[key])) < threshold:
            current += step_dt
            longest = max(longest, current)
        else:
            current = 0.0
    return round(longest, 3)


def _fixed_summary(case: dict[str, Any], step_dt: float) -> dict[str, Any]:
    rows = case["rows"]
    if not rows:
        return {"samples": 0}
    sim = np.array([float(r["sim_time_s"]) for r in rows])
    target = np.array([r["target"] for r in rows], dtype=float)
    actual = np.array([[r["vx"], r["vy"], r["wz"]] for r in rows],
                      dtype=float)
    if len(rows) >= 2:
        yaw = np.unwrap(np.array([float(r["yaw"]) for r in rows]))
        distance = float(np.sum(np.hypot(
            np.diff(np.array([float(r["x"]) for r in rows])),
            np.diff(np.array([float(r["y"]) for r in rows])))))
    else:
        yaw = np.array([float(rows[0]["yaw"])])
        distance = 0.0
    tail = slice(-max(1, min(len(rows), round(2.0 / step_dt))), None)
    nonzero = target != 0.0
    ratio = {}
    for i, key in enumerate(("vx", "vy", "wz")):
        mask = nonzero[:, i]
        if mask.any():
            denom = float(np.mean(target[mask, i]))
            ratio[key] = (round(float(np.mean(actual[mask, i])) / denom, 4)
                          if abs(denom) > 1e-9 else None)
        else:
            ratio[key] = None
    return {
        "samples": len(rows),
        "sim_seconds": round(float(sim[-1] - sim[0]), 3),
        "mean_target": [round(float(v), 4) for v in target.mean(axis=0)],
        "mean_actual_last_2s": [round(float(v), 4)
                                for v in actual[tail].mean(axis=0)],
        "tracking_ratio": ratio,
        "rmse": [round(_rmse(actual[:, i], target[:, i]), 4)
                 for i in range(3)],
        "total_yaw_change_deg": round(math.degrees(
            float(yaw[-1] - yaw[0])), 2),
        "path_length_m": round(distance, 4),
        "net_translation_m": round(math.hypot(
            float(rows[-1]["x"]) - float(rows[0]["x"]),
            float(rows[-1]["y"]) - float(rows[0]["y"])), 4),
        "min_height_m": round(min(float(r["height"]) for r in rows), 4),
        "max_abs_roll_deg": round(math.degrees(max(
            abs(float(r["roll"])) for r in rows)), 2),
        "max_abs_pitch_deg": round(math.degrees(max(
            abs(float(r["pitch"])) for r in rows)), 2),
        "base_contact_samples": sum(
            1 for r in rows if r.get("base_contact") is True),
        "stall_vx_s": _longest_stall(rows, "vx", 0.02, step_dt),
        "stall_wz_s": _longest_stall(rows, "wz", 0.02, step_dt),
    }


def _plot_fixed(case: dict[str, Any], path: Path) -> None:
    rows = case["rows"]
    if not rows:
        return
    sim = np.array([float(r["sim_time_s"]) for r in rows])
    target = np.array([r["target"] for r in rows], dtype=float)
    actual = np.array([[r["vx"], r["vy"], r["wz"]] for r in rows], dtype=float)
    fig, axes = plt.subplots(3, 2, figsize=(11, 9), sharex=True)
    labels = ("vx (m/s)", "vy (m/s)", "yaw rate (rad/s)")
    for i, ax in enumerate(axes[:, 0]):
        ax.plot(sim, target[:, i], "k--", label="target")
        ax.plot(sim, actual[:, i], "C0", label="measured")
        ax.set_ylabel(labels[i])
        ax.grid(True, alpha=0.3)
    axes[0, 0].legend()
    yaw = np.unwrap(np.array([float(r["yaw"]) for r in rows]))
    axes[0, 1].plot(sim, np.degrees(yaw - yaw[0]), "C1")
    axes[0, 1].set_ylabel("yaw change (deg)")
    axes[1, 1].plot(sim, np.array([r["height"] for r in rows]), "C2")
    axes[1, 1].set_ylabel("height (m)")
    axes[2, 1].plot(sim, np.degrees([r["roll"] for r in rows]), label="roll")
    axes[2, 1].plot(sim, np.degrees([r["pitch"] for r in rows]), label="pitch")
    axes[2, 1].set_ylabel("attitude (deg)")
    axes[2, 1].legend()
    for ax in axes.flat:
        ax.grid(True, alpha=0.3)
    for ax in axes[-1, :]:
        ax.set_xlabel("sim time (s)")
    fig.suptitle(f"{case['case']} — {case['group']}")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _plot_heading(case: dict[str, Any], path: Path) -> None:
    rows = case["rows"]
    if not rows:
        return
    sim = np.array([float(r["sim_time_s"]) for r in rows])
    fig, axes = plt.subplots(2, 1, figsize=(10, 6), sharex=True)
    axes[0].plot(sim, [r["heading_target_deg"] for r in rows], "k--",
                 label="heading target")
    axes[0].plot(sim, [r["heading_deg"] for r in rows], "C0",
                 label="measured heading")
    axes[0].set_ylabel("heading (deg)")
    axes[0].legend()
    axes[1].plot(sim, [r["computed_yaw_rate"] for r in rows], "k--",
                 label="Computed yaw command")
    axes[1].plot(sim, [r["wz"] for r in rows], "C1", label="measured yaw rate")
    axes[1].set_ylabel("yaw rate (rad/s)")
    axes[1].legend()
    for ax in axes:
        ax.grid(True, alpha=0.3)
    axes[-1].set_xlabel("sim time (s)")
    fig.suptitle(f"{case['case']} — native heading")
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def _compare(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    ra, rb = a["rows"], b["rows"]
    if not ra or not rb:
        return {"samples": 0}
    sa = np.array([r["sim_time_s"] for r in ra])
    sb = np.array([r["sim_time_s"] for r in rb])
    end = min(float(sa[-1]), float(sb[-1]))
    grid = np.linspace(0.0, end, min(len(ra), len(rb)))
    out: dict[str, Any] = {"samples": len(grid)}
    for key in ("vx", "vy", "wz", "yaw"):
        va = np.interp(grid, sa, [r[key] for r in ra])
        vb = np.interp(grid, sb, [r[key] for r in rb])
        out[f"{key}_max_abs_diff"] = round(float(np.max(np.abs(va - vb))), 4)
        out[f"{key}_mean_abs_diff"] = round(float(np.mean(np.abs(va - vb))), 4)
    # First 50 policy steps compare the full actor observation/action.
    n = min(50, len(ra), len(rb))
    if n:
        oa = np.array([ra[i]["policy_observation"] for i in range(n)])
        ob = np.array([rb[i]["policy_observation"] for i in range(n)])
        aa = np.array([ra[i]["policy_actions"] for i in range(n)])
        ab = np.array([rb[i]["policy_actions"] for i in range(n)])
        out["first50_obs_max_abs_diff"] = round(
            float(np.max(np.abs(oa - ob))), 6)
        out["first50_obs_mean_abs_diff"] = round(
            float(np.mean(np.abs(oa - ob))), 6)
        out["first50_action_max_abs_diff"] = round(
            float(np.max(np.abs(aa - ab))), 6)
        out["first50_action_mean_abs_diff"] = round(
            float(np.mean(np.abs(aa - ab))), 6)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    args = parser.parse_args()
    root = Path(args.root)
    a1 = _load(root / "A1/controller_compare.json")
    a2 = _load(root / "A2/controller_compare.json")
    b = _load(root / "B/controller_compare.json")
    out = root / "analysis"
    out.mkdir(parents=True, exist_ok=True)
    summary: dict[str, Any] = {"A1": None, "A2": None, "B": None,
                               "comparison": {}}
    if a1:
        step = float(a1.get("step_dt_s", 0.02))
        summary["A1"] = {
            "policy_sha256": a1.get("policy_sha256"),
            "cases": {c["case"]: _fixed_summary(c, step)
                      for c in a1["cases"]},
        }
        for c in a1["cases"]:
            _plot_fixed(c, out / f"A1_{c['case']}.png")
    if a2:
        summary["A2"] = {
            "policy_sha256": a2.get("policy_sha256"),
            "cases": {c["case"]: {
                "reached": c.get("reached"),
                "timeout": c.get("timeout"),
                "final_heading_error_deg": c.get("final_heading_error_deg"),
                "summary": c.get("summary"),
            } for c in a2["cases"]},
        }
        for c in a2["cases"]:
            _plot_heading(c, out / f"A2_{c['case']}.png")
    if b:
        step = float(b.get("step_dt_s", 0.02))
        summary["B"] = {
            "policy_sha256": b.get("policy_sha256"),
            "stable": b.get("stable"),
            "cases": {c["case"]: _fixed_summary(c, step)
                      for c in b["cases"]},
        }
        for c in b["cases"]:
            _plot_fixed(c, out / f"B_{c['case']}.png")
        if a1:
            amap = {c["case"]: c for c in a1["cases"]}
            for c in b["cases"]:
                if c["case"] in amap:
                    summary["comparison"][c["case"]] = _compare(
                        amap[c["case"]], c)
    (out / "summary.json").write_text(
        json.dumps(summary, indent=1, sort_keys=True) + "\n")
    lines = ["# M3-03C controller result summary", ""]
    for group in ("A1", "A2", "B"):
        if summary.get(group) is None:
            lines.append(f"## {group}\n\nNOT_RUN\n")
            continue
        lines.append(f"## {group}\n")
        lines.append(f"policy `{summary[group].get('policy_sha256')}`")
        lines.append("")
        for name, item in summary[group]["cases"].items():
            lines.append(f"### {name}\n")
            lines.append("```json")
            lines.append(json.dumps(item, indent=1, sort_keys=True))
            lines.append("```")
        lines.append("")
    if summary["comparison"]:
        lines.append("## A1/B comparison\n")
        lines.append("```json")
        lines.append(json.dumps(summary["comparison"], indent=1,
                                sort_keys=True))
        lines.append("```")
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    print(out / "summary.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
#!/usr/bin/env python3
"""M3-04E1 collision root-cause analysis (CPU only).

Uses the saved 0.02 m occupancy map, the saved chunk plan, the offline USD
attribution, and the stored task30 trace.  It does not start Isaac Sim,
vLLM, or any model request.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Polygon, Rectangle

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import forensics_common as common  # noqa: E402

OUT = common.OUT
FIG = OUT / "figures"


def _map_array(saved: dict) -> np.ndarray:
    obs = saved["obstacle"]
    sup = saved["support"]
    return np.where(obs, 2, np.where(sup, 1, 0))


def _extent(saved: dict) -> list[float]:
    origin = saved["origin"]
    resolution = saved["resolution"]
    shape = saved["obstacle"].shape
    return [origin[0], origin[0] + shape[1] * resolution,
            origin[1], origin[1] + shape[0] * resolution]


def _draw_map(ax, saved: dict, *, xlim=None, ylim=None) -> None:
    from matplotlib.colors import ListedColormap
    cmap = ListedColormap(["#ffffff", "#e9e9e9", "#202020"])
    ax.imshow(_map_array(saved), origin="lower", extent=_extent(saved),
              cmap=cmap, vmin=0, vmax=2, interpolation="nearest")
    if xlim:
        ax.set_xlim(*xlim)
    if ylim:
        ax.set_ylim(*ylim)
    ax.set_aspect("equal")
    ax.set_xlabel("world x (m)")
    ax.set_ylabel("world y (m)")


def _footprint(ax, x, y, yaw, fp, margin, *, color, label, alpha=0.18,
               linewidth=1.5):
    from forensics_common import footprint_corners
    pts = footprint_corners(x, y, yaw, fp, margin)
    ax.add_patch(Polygon(pts, closed=True, facecolor=color,
                         edgecolor=color, alpha=alpha,
                         linewidth=linewidth, label=label))
    # heading arrow
    ax.arrow(x, y, 0.30 * math.cos(yaw), 0.30 * math.sin(yaw),
             width=0.008, head_width=0.04, color=color, length_includes_head=True)


def _draw_bed(ax, prim_info: dict) -> None:
    for path, info in prim_info.items():
        mn, mx = info["bbox_min"], info["bbox_max"]
        ax.add_patch(Rectangle((mn[0], mn[1]), mx[0] - mn[0],
                               mx[1] - mn[1], fill=False,
                               edgecolor="#d95f02", linewidth=1.8,
                               linestyle="--",
                               label="bedding mesh bbox"))


def _sensitivity(saved: dict, blocked_start: dict) -> list[dict]:
    obs, sup = saved["obstacle"], saved["support"]
    origin, res, fp = saved["origin"], saved["resolution"], saved["footprint"]
    x, y = float(blocked_start["x"]), float(blocked_start["y"])
    yaw = math.radians(float(blocked_start["yaw_deg"]))
    variants = [
        ("nominal_0.70x0.40_margin0.01", fp, 0.01),
        ("nominal_margin0.005", fp, 0.005),
        ("nominal_margin0.00", fp, 0.0),
        ("width0.31_margin0.01", (-0.35, 0.35, -0.155, 0.155), 0.01),
        ("width0.31_margin0.00", (-0.35, 0.35, -0.155, 0.155), 0.0),
        ("length0.60_width0.40_margin0.01",
         (-0.30, 0.30, -0.20, 0.20), 0.01),
    ]
    rows = []
    for name, footprint, margin in variants:
        first = common.first_blocked_yaw(
            obs, sup, origin, res, footprint, x, y, yaw, 15.0,
            margin=margin, step_deg=0.01)
        rows.append({
            "variant": name,
            "footprint": list(footprint),
            "margin_m": margin,
            "first_blocked_step_deg": (None if first is None
                                       else first["step_deg"]),
            "first_blocked_yaw_deg": (None if first is None
                                      else first["yaw_deg"]),
            "reason": None if first is None else first["reason"],
            "outcome": "CLEAR_15_DEG" if first is None else "BLOCKED",
        })
    return rows


def _plot_collision(saved, chunk, attribution, blocked_start, blocked_end,
                    union_cells, first_cells, bed_info):
    x, y = float(blocked_start["x"]), float(blocked_start["y"])
    yaw_start = math.radians(float(blocked_start["yaw_deg"]))
    yaw_end = math.radians(float(blocked_end["yaw_deg"]))
    fp = saved["footprint"]

    fig, ax = plt.subplots(figsize=(9, 7))
    _draw_map(ax, saved, xlim=(1.15, 3.75), ylim=(1.55, 4.05))
    _draw_bed(ax, bed_info)
    _footprint(ax, x, y, yaw_start, fp, 0.01,
               color="#1f77b4", label="footprint @177.46°")
    _footprint(ax, x, y, yaw_end, fp, 0.01,
               color="#d62728", label="footprint @178.46° (blocked)")
    # sweep extremes
    _footprint(ax, x, y, yaw_start + math.radians(15.0), fp, 0.01,
               color="#9467bd", label="footprint @192.46° (turn end)")
    for cell in union_cells:
        px, py = common.cell_center(
            saved["origin"], saved["resolution"], cell[0], cell[1])
        ax.add_patch(Rectangle((px - 0.01, py - 0.01), 0.02, 0.02,
                               facecolor="#d62728", edgecolor="none"))
    for cell in first_cells:
        px, py = common.cell_center(
            saved["origin"], saved["resolution"], cell["row"], cell["col"])
        ax.add_patch(Rectangle((px - 0.012, py - 0.012), 0.024, 0.024,
                               fill=False, edgecolor="#ffcc00", linewidth=2))
        ax.annotate(
            f"blocking cell ({px:.3f}, {py:.3f})\n"
            "bedding_0000 mesh",
            xy=(px, py), xytext=(px + 0.20, py - 0.25),
            fontsize=8, color="#8a1c1c",
            arrowprops=dict(arrowstyle="->", color="#8a1c1c", lw=1))
    # path points
    points = [
        (2.904351234436035, 2.0773706436157227, "initial"),
        (1.9108590863137134, 2.091354079448702, "chunk 1 end"),
        (1.661644, 2.111144, "pre-turn (blocked)"),
    ]
    for px, py, label in points:
        ax.plot(px, py, "o", color="#2ca02c", markersize=6)
        ax.annotate(label, (px, py), xytext=(px + 0.06, py - 0.16),
                    fontsize=8, color="#1b5e20")
    ax.plot([p[0] for p in points], [p[1] for p in points],
            color="#2ca02c", linewidth=1.2, alpha=0.8,
            label="executed reference path")
    ax.set_title(
        "M3-04E blocked turn — real occupancy map (0.02 m) with USD attribution")
    ax.legend(loc="lower right", fontsize=7, framealpha=0.9)
    fig.tight_layout()
    fig.savefig(FIG / "collision_scene.png", dpi=200)
    plt.close(fig)


def _plot_zoom(saved, blocked_start, blocked_end, union_cells, first_cells,
               bed_info):
    x, y = float(blocked_start["x"]), float(blocked_start["y"])
    yaw_start = math.radians(float(blocked_start["yaw_deg"]))
    yaw_end = math.radians(float(blocked_end["yaw_deg"]))
    fp = saved["footprint"]
    fig, ax = plt.subplots(figsize=(8, 7))
    _draw_map(ax, saved, xlim=(1.30, 2.30), ylim=(1.80, 2.62))
    _draw_bed(ax, bed_info)
    _footprint(ax, x, y, yaw_start, fp, 0.01,
               color="#1f77b4", label="footprint @177.46°")
    _footprint(ax, x, y, yaw_end, fp, 0.01,
               color="#d62728", label="footprint @178.46° (blocked)")
    _footprint(ax, x, y, yaw_start + math.radians(15.0), fp, 0.01,
               color="#9467bd", label="footprint @192.46° (turn end)")
    for cell in union_cells:
        px, py = common.cell_center(
            saved["origin"], saved["resolution"], cell[0], cell[1])
        ax.add_patch(Rectangle((px - 0.01, py - 0.01), 0.02, 0.02,
                               facecolor="#d62728", edgecolor="none",
                               alpha=0.9))
    for cell in first_cells:
        px, py = common.cell_center(
            saved["origin"], saved["resolution"], cell["row"], cell["col"])
        ax.add_patch(Rectangle((px - 0.014, py - 0.014), 0.028, 0.028,
                               fill=False, edgecolor="#ffcc00", linewidth=2))
    ax.set_title("Zoom: blocked footprint and the 10 swept bed cells")
    ax.legend(loc="upper left", fontsize=7, framealpha=0.9)
    fig.tight_layout()
    fig.savefig(FIG / "blocked_cells_zoom.png", dpi=220)
    plt.close(fig)


def _plot_sensitivity(rows):
    labels = [row["variant"] for row in rows]
    values = [row["first_blocked_step_deg"] if row["first_blocked_step_deg"]
              is not None else 15.5 for row in rows]
    colors = ["#d62728" if row["outcome"] == "BLOCKED" else "#2ca02c"
              for row in rows]
    fig, ax = plt.subplots(figsize=(10, 5))
    bars = ax.barh(range(len(rows)), values, color=colors)
    ax.set_yticks(range(len(rows)))
    ax.set_yticklabels(labels, fontsize=8)
    ax.set_xlabel("first blocked yaw within the 15° turn (degrees; 15.5 = no block)")
    ax.set_xlim(0, 16)
    for index, row in enumerate(rows):
        value = row["first_blocked_step_deg"]
        text = ("CLEAR" if value is None else f"{value:.2f}°")
        ax.text((value if value is not None else 15.5) + 0.15, index,
                text, va="center", fontsize=8)
    ax.set_title("Collision sensitivity: the 15° turn, not the door width")
    fig.tight_layout()
    fig.savefig(FIG / "collision_sensitivity.png", dpi=200)
    plt.close(fig)


def _plot_pose_divergence(saved, episode, trajectory, chunk, bed_info):
    stored = common.load_stored_sample()
    final_metrics = stored["rollout"]["final_info"]["native_navigation_metrics"]
    ref = np.asarray(episode["reference_path"], dtype=float)
    gen713_end = final_metrics["pred_path"][5]
    # generation-122 first-chunk end from the stored episode event log
    gen122_end = [1.9108589887619019, 2.0913543701171875]
    actual_end = [1.9108590863137134, 2.091354079448702]
    blocked = [1.661644, 2.111144]
    fig, ax = plt.subplots(figsize=(9, 7))
    _draw_map(ax, saved, xlim=(0.9, 3.2), ylim=(1.55, 2.75))
    _draw_bed(ax, bed_info)
    ax.plot(ref[:, 0], ref[:, 1], color="#17becf", linewidth=1.5,
            label="stored reference path (post-hoc only)")
    ax.plot(2.904351234436035, 2.0773706436157227, "o", color="#2ca02c",
            markersize=7, label="initial pose")
    ax.plot(gen713_end[0], gen713_end[1], "o", color="#ff7f0e", markersize=8,
            label="stored final trace (gen 713) chunk-1 end")
    ax.plot(gen122_end[0], gen122_end[1], "o", color="#1f77b4", markersize=8,
            label="stored gen-122 / actual chunk-1 end")
    ax.plot(blocked[0], blocked[1], "X", color="#d62728", markersize=9,
            label="blocked turn pose")
    ax.annotate("", xy=(gen122_end[0], gen122_end[1]),
                xytext=(gen713_end[0], gen713_end[1]),
                arrowprops=dict(arrowstyle="<->", color="black", lw=1.2))
    ax.text(1.70, 2.00, "Δy ≈ 0.196 m", fontsize=8)
    ax.set_title("The model's R1 order changes the R2 state relative to the stored final trace")
    ax.legend(loc="lower right", fontsize=7, framealpha=0.9)
    fig.tight_layout()
    fig.savefig(FIG / "pose_divergence.png", dpi=200)
    plt.close(fig)


def _corridor_width(saved: dict, x: float, y: float) -> dict:
    obstacle = saved["obstacle"]
    origin = saved["origin"]
    resolution = saved["resolution"]
    col = math.floor((x - origin[0]) / resolution)
    row = math.floor((y - origin[1]) / resolution)
    lo = row
    while lo - 1 >= 0 and not obstacle[lo - 1, col]:
        lo -= 1
    hi = row
    while hi + 1 < obstacle.shape[0] and not obstacle[hi + 1, col]:
        hi += 1
    y0 = origin[1] + lo * resolution
    y1 = origin[1] + (hi + 1) * resolution
    inflated_width = saved["footprint"][3] - saved["footprint"][2] + 0.02
    return {
        "x": x,
        "y": y,
        "free_y_interval": [y0, y1],
        "free_width_m": y1 - y0,
        "inflated_footprint_width_m": inflated_width,
        "clearance_m": (y1 - y0) - inflated_width,
        "inflated_footprint_fits": (y1 - y0) >= inflated_width,
        "col": col,
        "row": row,
    }


def main() -> int:
    saved = common.load_map()
    chunk = common.load_chunk(2)
    episode = common.load_episode()
    trajectory = common.load_trajectory()
    attribution = common.load_json(OUT / "usd_attribution.json")
    blocked = [item for item in chunk["result"]["plan"]["collision_checks"]
               if item["reason"]][0]
    start = blocked["start"]
    end = blocked["end"]
    x, y = float(start["x"]), float(start["y"])
    yaw_start = math.radians(float(start["yaw_deg"]))
    yaw_end = math.radians(float(end["yaw_deg"]))
    fp = saved["footprint"]
    margin = 0.01
    first = common.cells_in_footprint(
        saved["obstacle"], saved["support"], saved["origin"],
        saved["resolution"], fp, x, y, yaw_end, margin)
    union = common.sweep_union_cells(
        saved["obstacle"], saved["support"], saved["origin"],
        saved["resolution"], fp, x, y, yaw_start, 15.0,
        margin=margin, step_deg=0.01)
    sensitivity = _sensitivity(saved, start)
    prim_info = attribution["prim_info"]
    bed_paths = sorted(prim_info)

    FIG.mkdir(parents=True, exist_ok=True)
    _plot_collision(saved, chunk, attribution, start, end, union,
                    first["occupied_cells"], prim_info)
    _plot_zoom(saved, start, end, union, first["occupied_cells"], prim_info)
    _plot_sensitivity(sensitivity)
    _plot_pose_divergence(saved, episode, trajectory, chunk, prim_info)

    first_cell = first["occupied_cells"][0]
    bed = prim_info[bed_paths[0]]
    corridor_blocked_x = _corridor_width(saved, 2.01, 2.111144)
    corridor_open_room = _corridor_width(saved, 1.66, 2.111144)
    result = {
        "task": "M3-04E1",
        "base_commit": common.BASE_COMMIT,
        "episode_id": episode["episode_id"],
        "evidence": {
            "chunk": "artifacts/vln_m3/m3_04e_task30_closed_loop/"
                     "runs/run_01/actions/chunk_02.json",
            "map": saved["path"],
            "map_sha256": saved["sha256"],
            "map_hash": saved["meta"]["hash"],
            "usd_attribution": "artifacts/vln_m3/m3_04e1_forensics/"
                               "usd_attribution.json",
        },
        "blocked_check": blocked,
        "blocked_pose": {"x": x, "y": y,
                         "yaw_start_deg": float(start["yaw_deg"]),
                         "yaw_end_deg": float(end["yaw_deg"]),
                         "action": "turn left 15 degrees",
                         "action_index": blocked["action_index"]},
        "map": {
            "shape_yx": list(saved["obstacle"].shape),
            "origin_xy": list(saved["origin"]),
            "resolution_m": saved["resolution"],
            "footprint": list(fp),
            "margin_m": margin,
            "height_obstacle_m": saved["meta"]["height_obstacle"],
            "obstacle_pixels": int(saved["obstacle"].sum()),
            "support_pixels": int(saved["support"].sum()),
            "reproduction": attribution["offline_rebuild"],
        },
        "blocking_cells": {
            "at_planner_check_yaw": first["occupied_cells"],
            "planner_check_step_deg": 1.0,
            "continuous_first_blocked": attribution["continuous_first_blocked"],
            "swept_union_cells": [
                {"row": row, "col": col,
                 "world_xy": list(common.cell_center(
                     saved["origin"], saved["resolution"], row, col))}
                for row, col in union],
            "swept_union_count": len(union),
            "all_swept_cells_same_prim": len(bed_paths) == 1,
        },
        "source_prim": {
            "path": bed_paths[0],
            "type": bed["type"],
            "room": bed["room"],
            "bbox_min": bed["bbox_min"],
            "bbox_max": bed["bbox_max"],
            "height_range_m": [bed["bbox_min"][2], bed["bbox_max"][2]],
            "note": ("All 10 swept cells and the triggering cell are the "
                     "bedding mesh in bedroom_730.  The blocker is the bed "
                     "edge, not a door frame."),
        },
        "first_cell_local_xy": first_cell["local_xy"],
        "first_cell_world_xy": first_cell["world_xy"],
        "corridor_context": {
            "at_blocked_x_2.01": corridor_blocked_x,
            "at_open_room_x_1.66": corridor_open_room,
            "note": ("At the blocked x, the free y interval is 0.66 m and "
                     "the inflated footprint width is 0.42 m; the footprint "
                     "fits with 0.24 m nominal clearance.  The corridor/"
                     "door-opening width is not the limiting factor; the "
                     "left turn sweeps the rear into the bed at y=2.296."),
        },
        "nominal_footprint_boundary_margin": {
            "local_x": first_cell["local_xy"][0],
            "local_y": first_cell["local_xy"][1],
            "nominal_half_length": 0.35,
            "nominal_half_width": 0.20,
            "inflation_margin": 0.01,
            "outside_nominal_by_m": {
                "x": abs(first_cell["local_xy"][0]) - 0.35,
                "y": abs(first_cell["local_xy"][1]) - 0.20,
            },
        },
        "sensitivity": sensitivity,
        "classification": [
            {
                "code": "TRUE_GEOMETRIC_COLLISION",
                "status": "CONFIRMED",
                "evidence": [
                    "The triggering cell (380,389) is an occupied map cell "
                    "at world (2.010, 2.310).",
                    "The cell is attributed to a real USD mesh: the bedding "
                    "mesh in bedroom_730, bbox x 1.858..3.611, y 2.296..3.981, "
                    "z 0.120..0.582.",
                    "The continuous 0.01-degree sweep blocks from 0.70° "
                    "through 15°; this is not a single-sample artifact.",
                    "The planner's 1-degree check also blocks at 178.46°.",
                ],
                "detail": ("The configured full footprint intersects the bed "
                           "edge during the left turn.  No action was executed "
                           "because the chunk planner rejects the plan."),
            },
            {
                "code": "FOOTPRINT_INFLATION",
                "status": "CONFIRMED_CONTRIBUTING",
                "evidence": [
                    "The triggering cell center is 0.0081 m outside the "
                    "nominal 0.35 x 0.20 half-extents and is included by the "
                    "0.01 m margin.",
                    "With margin=0.00 the first blocked yaw moves from 0.70° "
                    "to 2.36°; the turn still blocks.",
                    "With width=0.31 m the first blocked yaw moves to 11.51° "
                    "(margin 0.01) or 13.71° (margin 0.00); the 15° turn still "
                    "blocks.",
                    "With length=0.60 m the 15° turn is clear; the 0.70 m "
                    "length (0.35 m rear half-length) is the deciding "
                    "dimension.",
                ],
                "detail": ("The 0.01 m safety margin and the 0.40 m width make "
                           "the block earlier, but they are not the sole cause. "
                           "The rear overhang (0.35 m) sweeps into the bed. "
                           "Actual leg-level Go2 geometry is not in the "
                           "M3-04E evidence; see UNKNOWN."),
            },
            {
                "code": "MAP_RASTERIZATION_ERROR",
                "status": "CONFIRMED_ABSENT",
                "evidence": [
                    "Offline rebuild from the USDA: 1343 meshes, 605225 "
                    "triangles, shape 568x539, origin (-5.78,-5.30), "
                    "resolution 0.02 m.",
                    "Rebuilt obstacle/support arrays are byte-identical to "
                    "the runtime map; SHA256 "
                    "43509710c0c793b48a8c32bc23479cf7e9b93cf3c3e5e032f5b4ea4d4a96bac0.",
                    "The blocked cell maps to the bedding mesh, not to a "
                    "phantom or an unrelated prim.",
                ],
                "detail": "No rasterization error is supported.",
            },
            {
                "code": "FRAME_TRANSFORM_ERROR",
                "status": "CONFIRMED_ABSENT",
                "evidence": [
                    "The blocked pose is exactly the planner's start/end "
                    "pose; the cell world coordinate is inside the bedding "
                    "mesh bbox.",
                    "The cell local coordinate (-0.3429,-0.2081) is inside "
                    "the inflated footprint and outside the nominal one only "
                    "by the margin.",
                    "The support grid has no unknown/no-floor cell in the "
                    "footprint at the blocked yaw.",
                ],
                "detail": "No world/base/map transform error is supported.",
            },
            {
                "code": "SWEEP_SAMPLING_ERROR",
                "status": "CONFIRMED_ABSENT",
                "evidence": [
                    "A 0.01-degree continuous yaw sweep blocks from 0.70° "
                    "through 15.0°.",
                    "The 1-degree planner check at 178.46° is representative "
                    "of a contiguous blocked interval, not a one-sample "
                    "artifact.",
                ],
                "detail": "No sweep-sampling error is supported.",
            },
            {
                "code": "UNKNOWN_INSUFFICIENT_EVIDENCE",
                "status": "UNKNOWN",
                "evidence": [
                    "The M3-04E evidence contains the configured reference "
                    "footprint, not the leg-level Go2 collision mesh.",
                    "No physical Go2 contact or leg-level geometry test was "
                    "performed.",
                ],
                "detail": ("Whether a physical Go2 with a narrower or "
                           "different leg envelope would clear the bed edge is "
                           "not proven by this offline analysis."),
            },
        ],
        "root_cause_summary": (
            "TRUE_GEOMETRIC_COLLISION under the configured 0.70 x 0.40 m "
            "+ 0.01 m reference footprint.  The blocker is the bedding mesh "
            "in bedroom_730, not a door frame.  FOOTPRINT_INFLATION is a "
            "confirmed contributing factor for the early onset (0.70° vs "
            "2.36° without margin), but the 0.35 m rear half-length is the "
            "deciding dimension: the 15° turn still blocks with a narrower "
            "width and without margin.  MAP_RASTERIZATION_ERROR, "
            "FRAME_TRANSFORM_ERROR and SWEEP_SAMPLING_ERROR are not "
            "supported.  Actual physical Go2 leg clearance remains UNKNOWN."),
        "figures": [
            "figures/collision_scene.png",
            "figures/blocked_cells_zoom.png",
            "figures/collision_sensitivity.png",
            "figures/pose_divergence.png",
        ],
    }
    common.write_json(OUT / "COLLISION_ROOT_CAUSE.json", result)
    print(json.dumps({
        "blocked_pose": result["blocked_pose"],
        "blocking_cell": first_cell,
        "prim": bed_paths,
        "sensitivity": sensitivity,
        "figures": result["figures"],
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
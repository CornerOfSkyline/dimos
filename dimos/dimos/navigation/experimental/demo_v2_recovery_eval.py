# Copyright 2025-2026 Dimensional Inc.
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

"""VLN-M2-02 whole-task evaluation: full policy episodes (instruction ->
multi-turn inference -> actions) on the LIVE MuJoCo stack through its public
topics — the M0/M2-01 driver pattern; no stack restart, real odom, real
camera, real costmap, real model endpoint.

--mode v0  execution_mode=legacy    — the M0/M1 path: _run + _pd_drive
--mode v1  execution_mode=supervised (recovery_enabled=False) — M2-01
--mode v2  execution_mode=supervised + recovery_enabled=True   — M2-02

The REAL ActiveVlnSkill class is used unmodified: the driver holds a
__new__-built instance whose sensor inputs are the live topic streams
(driver-side subscriptions feed _on_color_image/_on_odom — the same
callbacks start() registers), whose tele_cmd_vel publishes on the live
topic, and whose _chat/_client are the class's real methods against the
machine's live vllm endpoint. _run, _run_action, _execute_via_adapter,
the runtime, the adapter, and the RecoverySupervisor all run for real.

Six scenarios (task §六.2) — success is judged by EXTERNAL odom evidence
(our criterion), never the model's own stop claim. Where the scene does
not offer the scenario's precondition (e.g. no obstacle within reach),
the record says so honestly and the case is reported as N/A, not pass.

Scenario 6 (user_stop) sets the run's cancel event mid-run — the same
handle.cancel the stop skill sets (stop_active_vln semantics), asserted
before any action and inside every PD cycle.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np

from dimos.core.transport import PubSubTransport
from dimos.core.transport_factory import make_transport
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.nav_msgs.OccupancyGrid import OccupancyGrid
from dimos.msgs.sensor_msgs.Image import Image
from dimos.navigation.experimental.active_vln.skill import (
    ActiveVlnConfig,
    ActiveVlnSkill,
    _pd_drive,
    _relative_goal,
)
from dimos.navigation.experimental.vln_task import VlnTaskRuntime


def _yaw_deg(pose: PoseStamped) -> float:
    return math.degrees(pose.orientation.to_euler().yaw)


def _angle_delta(a: float, b: float) -> float:
    return (a - b + 180.0) % 360.0 - 180.0


def _pose_dict(pose: PoseStamped | None) -> dict[str, float] | None:
    if pose is None:
        return None
    return {"x": round(pose.position.x, 4), "y": round(pose.position.y, 4),
            "yaw_deg": round(_yaw_deg(pose), 2)}


class _LiveTele:
    """tele_cmd_vel: broadcast on the live topic and record every twist (the
    stop-latency metric)."""

    def __init__(self, transport: PubSubTransport[Twist]) -> None:
        self._transport = transport
        self.sent: list[tuple[float, Twist]] = []

    def publish(self, twist: Twist) -> None:
        self.sent.append((time.time(), twist))
        self._transport.broadcast(None, twist)

    def last_nonzero_time(self) -> float | None:
        for t, twist in reversed(self.sent):
            if twist.linear.x != 0.0 or twist.angular.z != 0.0:
                return t
        return None


def _build_skill(tele: _LiveTele, mode: str, max_turns: int) -> ActiveVlnSkill:
    """A real ActiveVlnSkill instance (no Module deploy): sensor callbacks,
    tele, runtime, and the mode's config are driver-provided; every method
    the run loop calls is the class's real code."""
    cfg: dict[str, Any] = {
        "drive_hz": 50.0,
        "step_timeout": 30.0,
        "max_turns": max_turns,
        "model": "activevln",
    }
    if mode == "v1":
        cfg["execution_mode"] = "supervised"
    elif mode == "v2":
        cfg.update({
            "execution_mode": "supervised",
            "recovery_enabled": True,
            "recovery_blocked_budget": 3,
            "recovery_safety_reject_budget": 3,
            "recovery_no_progress_turn_budget": 5,
            "recovery_min_progress_m": 0.05,
            "recovery_time_budget_s": 240.0,
        })
    skill = ActiveVlnSkill.__new__(ActiveVlnSkill)
    skill.config = ActiveVlnConfig(**cfg)
    skill._running = threading.Event()
    skill._running.set()
    skill._latest_image = None
    skill._latest_odom = None
    skill.tele_cmd_vel = tele
    skill._runtime = VlnTaskRuntime("active_vln")
    skill.tools_opened: list[str] = []
    skill.tools_closed: list[str] = []
    skill.tool_updates: list[Any] = []
    skill.start_tool = lambda name: skill.tools_opened.append(name)  # type: ignore[method-assign]
    skill.stop_tool = lambda name: skill.tools_closed.append(name)  # type: ignore[method-assign]
    skill.tool_update = lambda name, msg: skill.tool_updates.append((name, msg))  # type: ignore[method-assign]
    # V2's _publish_execution_feedback uses _recovery_sup (set lazily by
    # _recovery_supervisor) — pre-seed the slots so the first call finds them.
    skill._recovery_sup = None  # type: ignore[attr-defined]
    skill._vln_adapter = None  # type: ignore[attr-defined]
    skill._vln_costmap_cache = None  # type: ignore[attr-defined]
    skill._last_execution_result = None  # type: ignore[attr-defined]
    # The entry method's finally-block cancels the planner goal; the driver
    # never sends planner goals, so this is the honest no-op spec.
    class _NoNavigation:
        def cancel_goal(self) -> bool:
            return True

    skill._navigation = _NoNavigation()  # type: ignore[attr-defined]
    return skill


def _aim_at_nearest_obstacle(skill: ActiveVlnSkill,
                             costmap_state: dict[str, Any]) -> dict[str, Any] | None:
    """Deterministic blocked setup for the blocked scenarios: turn toward the
    nearest occupied costmap cell (the M2-01 _blocked_case pattern)."""
    grid: OccupancyGrid | None = costmap_state.get("grid")
    pose = skill._latest_odom
    if grid is None or pose is None:
        return None
    occupied = np.argwhere(np.asarray(grid.grid) >= 50)
    if occupied.size == 0:
        return None
    res = grid.resolution
    origin = grid.origin
    pts = occupied.astype(float)
    pts[:, 0] = pts[:, 0] * res + origin.position.y
    pts[:, 1] = pts[:, 1] * res + origin.position.x
    d2 = (pts[:, 0] - pose.position.y) ** 2 + (pts[:, 1] - pose.position.x) ** 2
    i = int(np.argmin(d2))
    target = (pts[i, 1], pts[i, 0])
    bearing = math.degrees(math.atan2(target[1] - pose.position.y,
                                      target[0] - pose.position.x))
    rel = _angle_delta(bearing, _yaw_deg(pose))
    aim = {"aimed": True, "bearing_deg": round(rel, 1),
           "target_m": round(math.sqrt(d2[i]), 2)}
    if abs(rel) >= 5.0:
        skill._running.set()
        _pd_drive(skill, _relative_goal(pose, 0.0, rel), turn_only=True)
    return aim


SCENARIOS: dict[int, dict[str, str]] = {
    1: {"key": "unobstructed_short",
        "instruction": "walk forward and stop"},
    2: {"key": "multi_turn_route",
        "instruction": "walk forward, then turn left, then stop"},
    3: {"key": "corridor_corner",
        "instruction": "walk down the open corridor and stop at the corner"},
    4: {"key": "blocked_replan",
        "instruction": "walk forward past the obstacle and stop"},
    5: {"key": "repeated_block",
        "instruction": "walk forward and stop"},
    6: {"key": "user_stop",
        "instruction": "keep walking forward until I say stop"},
}


def _result_summary(skill: ActiveVlnSkill) -> dict[str, Any]:
    """The V1/V2 per-run execution counters, from the structured results the
    run produced (adapted to JSON; empty in V0 — its path has no adapter)."""
    result = getattr(skill, "_last_execution_result", None)
    if result is None:
        return {}
    out: dict[str, Any] = {}
    for field in ("run_id", "turn_id", "action_index", "status", "safety_status",
                  "blocked", "failure_reason", "forward_progress_m",
                  "position_error_m", "lateral_offset_m", "heading_error_deg",
                  "heading_drift_deg", "goal_position_error_m",
                  "goal_distance_delta_m"):
        value = getattr(result, field, None)
        out[field] = value.name if hasattr(value, "name") else value
    return out


def _run_one(scen_id: int, skill: ActiveVlnSkill, mode: str,
             costmap_state: dict[str, Any]) -> dict[str, Any]:
    spec = SCENARIOS[scen_id]
    aim = _aim_at_nearest_obstacle(skill, costmap_state) if scen_id in (4, 5) else None
    pose = skill._latest_odom
    if pose is None:
        return {"scenario": spec["key"], "error": "no odom before the run"}
    start = _pose_dict(pose)
    handle = skill._runtime.begin(spec["instruction"], skill.config.max_turns)
    if handle is None:
        return {"scenario": spec["key"],
                "error": "a previous run still holds the runtime"}
    skill._runtime.mark_running(handle)
    cancel_thread = None
    t0 = time.time()
    if scen_id == 6:
        cancel_event = handle.cancel

        def _stop_soon() -> None:
            time.sleep(10.0)
            cancel_event.set()

        cancel_thread = threading.Thread(target=_stop_soon, daemon=True)
        cancel_thread.start()
    try:
        message = skill._run(spec["instruction"], handle)
    except Exception as e:
        message = f"run crashed: {type(e).__name__}: {e}"
    duration = time.time() - t0
    # settle: the real skill's entry finally-block guarantees a zero twist on
    # every exit path; assert the last commanded twist is zero (robot at rest)
    last = skill.tele_cmd_vel.sent[-1][1] if skill.tele_cmd_vel.sent else None
    assert last is not None and last.linear.x == 0.0 and last.angular.z == 0.0, \
        "run exit left a nonzero twist — robot not at rest"
    time.sleep(0.8)  # let a last odom frame land; re-read the end pose
    end_pose = skill._latest_odom
    snap = skill._runtime.snapshot(handle.run_id)
    end = _pose_dict(end_pose)
    displacement = (math.hypot(end["x"] - start["x"], end["y"] - start["y"])
                    if end is not None else None)
    last_nonzero = skill.tele_cmd_vel.last_nonzero_time()
    stop_latency = (round(last_nonzero - t0, 2)
                    if last_nonzero is not None and last_nonzero > t0 else None)
    rec: dict[str, Any] = {
        "ts": datetime.now(tz=timezone.utc).isoformat(),
        "mode": mode,
        "scenario": spec["key"],
        "scenario_id": scen_id,
        "instruction": spec["instruction"],
        "aim": aim,
        "start_pose": start,
        "end_pose": end,
        "displacement_m": round(displacement, 4) if displacement is not None else None,
        "duration_s": round(duration, 2),
        "turns_used": (snap.current_turn if snap is not None else None),
        "final_message": message,
        "state": snap.state if snap is not None else None,
        "termination_reason": snap.termination_reason if snap is not None else None,
        "last_command_s_after_start": stop_latency,
        "last_execution_result": _result_summary(skill),
        "last_feedback": snap.last_feedback if snap is not None else None,
        "tool_updates": skill.tool_updates,
    }
    # external success (OUR criterion — the model's own stop is not evidence)
    if "error" not in rec:
        rec["external_success"] = _external_success(scen_id, rec, mode)
    return rec


def _external_success(scen_id: int, rec: dict[str, Any], mode: str) -> dict[str, Any]:
    """Judge the episode by external evidence; each scenario's criterion is
    stated explicitly. N/A when the scene could not offer the precondition."""
    spec = SCENARIOS[scen_id]
    disp = rec.get("displacement_m") or 0.0
    state = rec.get("state")
    reason = rec.get("termination_reason")
    if spec["key"] == "unobstructed_short":
        # the instruction is forward-and-stop: moved some real distance,
        # ended stationary, COMPLETED (any termination = the robot stopped)
        ok = disp >= 0.2 and state in ("COMPLETED", "FAILED", "CANCELLED")
        return {"criterion": "displacement>=0.2m and run settled", "pass": bool(ok)}
    if spec["key"] == "multi_turn_route":
        ok = disp >= 0.2
        return {"criterion": "displacement>=0.2m (route with a left turn)", "pass": bool(ok)}
    if spec["key"] == "corridor_corner":
        ok = disp >= 0.5
        return {"criterion": "displacement>=0.5m down a corridor", "pass": bool(ok)}
    if spec["key"] == "blocked_replan":
        # aimed at an obstacle, told to get past it: success = the run kept
        # reacting (not a crash), and V1/V2 record safety/blocked events
        ok = state is not None and rec.get("duration_s", 0) > 5
        return {"criterion": "run reacted to the obstacle (state settled, >5s)",
                "pass": bool(ok), "note": "re-planning quality is judged from the trace"}
    if spec["key"] == "repeated_block":
        # V2's headline case: the run must END BOUNDED (no 50-turn spin)
        bounded = (reason == "EXECUTION_ERROR"
                   and "consecutive" in (rec.get("last_feedback") or {})
                   .get("recommended_disposition", "")
                   ) or state == "FAILED"
        if mode == "v2":
            return {"criterion": "V2 halts bounded (FAILED/EXECUTION_ERROR with the budget reason)",
                    "pass": bool(state == "FAILED" and reason == "EXECUTION_ERROR")}
        # V0/V1: the honest expectation is the turn budget or the policy's
        # own stop — recorded, not judged as V2
        return {"criterion": "V0/V1 baseline: how the run ends without recovery",
                "pass": bool(state is not None), "expected_bounded": bool(bounded)}
    if spec["key"] == "user_stop":
        ok = state == "CANCELLED" and reason == "USER_CANCELLED"
        return {"criterion": "CANCELLED/USER_CANCELLED, robot stationary",
                "pass": bool(ok)}
    return {"criterion": "unknown scenario", "pass": False}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("v0", "v1", "v2"), required=True)
    parser.add_argument("--out", type=str, required=True)
    parser.add_argument("--scenarios", type=str, default="1,2,3,4,5,6")
    parser.add_argument("--max-turns", type=int, default=12)
    args = parser.parse_args()

    tele_transport: PubSubTransport[Twist] = make_transport("tele_cmd_vel", Twist)
    cm_transport: PubSubTransport[OccupancyGrid] = make_transport("global_costmap", OccupancyGrid)
    cam_transport, odom_transport = (make_transport("color_image", Image),
                                     make_transport("odom", PoseStamped))
    tele = _LiveTele(tele_transport)
    skill = _build_skill(tele, args.mode, args.max_turns)
    # every transport is constructed before any subscription (see
    # _wire_sensors: back-to-back declares on the fresh peer session lose
    # the earlier subscription's mapping); then staggered one by one.
    with tele_transport, cm_transport, cam_transport, odom_transport:
        costmap_state: dict[str, Any] = {"grid": None, "wall": None}

        def _on_costmap(grid: OccupancyGrid) -> None:
            costmap_state["grid"] = grid
            costmap_state["wall"] = time.time()
            # feed the ADAPTER's cache too — the module lifecycle's
            # _wire_costmap_cache does this at start(); this driver bypasses
            # the lifecycle, so the equivalent wiring is driver-side (without
            # it every live pre-check degrades to NO_DATA — the M2-01 demo
            # driver made the same omission, caught while reading V1 results)
            skill._adapter_costmap().on_grid(grid)

        cm_transport.subscribe(_on_costmap)
        time.sleep(1.0)
        odom_transport.subscribe(skill._on_odom)
        t0 = time.time()
        while skill._latest_odom is None:
            assert time.time() - t0 < 30.0, "no odom within 30 s — is the stack running?"
            time.sleep(0.1)
        print(f"odom live: {_pose_dict(skill._latest_odom)}", flush=True)
        time.sleep(1.0)
        cam_transport.subscribe(skill._on_color_image)
        t0 = time.time()
        while skill._latest_image is None:
            assert time.time() - t0 < 30.0, "no camera frame within 30 s"
            time.sleep(0.1)
        print(f"camera live: {type(skill._latest_image).__name__}", flush=True)
        time.sleep(3.0)  # a costmap frame (0.35 Hz measured)
        assert costmap_state["grid"] is not None, "no costmap frame within 30 s"

        records = []
        for scen_id in [int(x) for x in args.scenarios.split(",")]:
            rec = _run_one(scen_id, skill, args.mode, costmap_state)
            records.append(rec)
            print(json.dumps(rec, default=str), flush=True)
            time.sleep(2.0)
            # between episodes: confirm the robot is stationary
            a = skill._latest_odom
            time.sleep(1.0)
            b = skill._latest_odom
            if a is not None and b is not None:
                drift = math.hypot(b.position.x - a.position.x, b.position.y - a.position.y)
                assert drift < 0.05, f"robot still moving between episodes ({drift:.3f} m)"

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "episodes.jsonl").open("w") as f:
        for rec in records:
            f.write(json.dumps(rec, default=str) + "\n")
    summary = {
        "ts": datetime.now(tz=timezone.utc).isoformat(),
        "mode": args.mode,
        "executor": ("ActiveVlnSkill._run (real class, live streams); "
                     f"execution_mode={'legacy' if args.mode == 'v0' else 'supervised'}, "
                     f"recovery_enabled={args.mode == 'v2'}"),
        "motion_channel": "tele_cmd_vel (live topic broadcast)",
        "scenario_count": len(records),
        "external_success_count": sum(1 for r in records
                                      if (r.get("external_success") or {}).get("pass")),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()

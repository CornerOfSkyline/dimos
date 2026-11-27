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

"""VLN-M2-01 execution baseline driver: six repeatable cases against the
LIVE MuJoCo sim through the stack's public topic interface (tele_cmd_vel /
odom / global_costmap) — the M0 basic-actions pattern; no stack restart.

--mode v0  the skills' legacy path: _pd_drive called exactly as _run_action
            calls it today (the outcome kwarg is a pure observation hook
            added by M2-01; control is byte-identical — verified by unit
            tests in test_execution_adapter.py).
--mode v1   the same six cases through VlnExecutionAdapter (supervised).

The blocked case aims at the nearest occupied costmap cell first (so it is
obstacle-deterministic regardless of where the robot currently stands),
then drives 2 m straight at it.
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

from dimos.core.transport import PubSubTransport
from dimos.core.transport_factory import make_transport
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.nav_msgs.OccupancyGrid import OccupancyGrid
from dimos.navigation.experimental.active_vln.skill import (
    ActiveVlnConfig,
    _pd_drive,
    _relative_goal,
)

_FORWARD, _LEFT = 1, 2


def _yaw_deg(pose: PoseStamped) -> float:
    return math.degrees(pose.orientation.to_euler().yaw)


def _angle_delta(a: float, b: float) -> float:
    return (a - b + 180.0) % 360.0 - 180.0


def _pose_dict(pose: PoseStamped) -> dict[str, float]:
    return {"x": pose.position.x, "y": pose.position.y, "yaw_deg": _yaw_deg(pose)}


class _LiveTele:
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


class _LiveSkill:
    """The _pd_drive/adapter surface against the live stack (real topic I/O)."""

    def __init__(self, tele: _LiveTele, latest: dict[str, PoseStamped | None], **overrides: float) -> None:
        self.config = ActiveVlnConfig(drive_hz=50.0, step_timeout=30.0, **overrides)
        self.tele_cmd_vel = tele
        self._running = threading.Event()
        self._latest = latest

    @property
    def _latest_odom(self) -> PoseStamped | None:
        return self._latest["pose"]


def _record(case: str, requested: dict[str, Any], before: PoseStamped, after: PoseStamped,
            duration_s: float, drive_done: bool | None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    b, a = _pose_dict(before), _pose_dict(after)
    distance = math.hypot(a["x"] - b["x"], a["y"] - b["y"])
    rec: dict[str, Any] = {
        "ts": datetime.now(tz=timezone.utc).isoformat(),
        "case": case,
        "requested": requested,
        "odom_before": b,
        "odom_after": a,
        "achieved": {"distance_m": round(distance, 4),
                     "turn_deg": round(_angle_delta(a["yaw_deg"], b["yaw_deg"]), 2)},
        "duration_s": round(duration_s, 3),
        "drive_done": drive_done,
    }
    if extra:
        rec.update(extra)
    return rec


def _aim_at_nearest_obstacle(skill: _LiveSkill, costmap_state: dict[str, Any]) -> dict[str, Any] | None:
    """Turn the robot toward the nearest occupied costmap cell (<=3 m) so the
    blocked case has a deterministic obstacle ahead. Returns the aim record
    (or None with no map — the case then drives blind and says so)."""
    grid: OccupancyGrid | None = costmap_state.get("grid")
    pose = skill._latest_odom
    if grid is None or pose is None:
        return None
    import numpy as np

    occupied = np.argwhere(grid.grid >= 50)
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
    bearing = math.degrees(math.atan2(target[1] - pose.position.y, target[0] - pose.position.x))
    rel = _angle_delta(bearing, _yaw_deg(pose))
    if abs(rel) < 5.0:
        return {"aimed": True, "bearing_deg": round(rel, 1), "target_m": round(math.sqrt(d2[i]), 2)}
    skill._running.set()
    _pd_drive(skill, _relative_goal(pose, 0.0, rel), turn_only=True)
    return {"aimed": True, "bearing_deg": round(rel, 1), "target_m": round(math.sqrt(d2[i]), 2)}


def _ensure_mobile(skill: _LiveSkill, costmap_state: dict[str, Any]) -> dict[str, Any]:
    """Deterministic-initial-conditions guard: the robot must be somewhere it
    can actually move before the six cases run. Drives toward costmap-free
    space (up to 3 tries of turn+0.75 m) until a real displacement >0.5 m
    happens; otherwise records BLOCKED and the run aborts honestly (the
    cases must not be measured on a wedged robot)."""
    import numpy as np

    grid: OccupancyGrid | None = costmap_state.get("grid")
    pose = skill._latest_odom
    if pose is None:
        return {"mobile": False, "reason": "no odom"}
    tries = []
    for attempt in range(3):
        pose = skill._latest_odom
        assert pose is not None
        if grid is None:
            bearing = _yaw_deg(pose) + 180.0  # no map: just back away
        else:
            occupied = np.argwhere(grid.grid >= 50)
            if occupied.size == 0:
                bearing = _yaw_deg(pose)
            else:
                best = None
                for i in range(16):
                    b = i * 22.5
                    x = pose.position.x + 1.5 * math.cos(math.radians(b))
                    y = pose.position.y + 1.5 * math.sin(math.radians(b))
                    if grid.cell_value(Vector3(x, y, 0.0)) == 0:
                        # prefer a free bearing; any will do
                        best = b
                        break
                bearing = _yaw_deg(pose) if best is None else best
        before = _pose_dict(pose)
        rel = _angle_delta(bearing, _yaw_deg(pose))
        skill._running.set()
        if abs(rel) > 5.0:
            _pd_drive(skill, _relative_goal(pose, 0.0, rel), turn_only=True)
            pose = skill._latest_odom
            assert pose is not None
        _pd_drive(skill, _relative_goal(pose, 0.75, 0.0))
        pose = skill._latest_odom
        assert pose is not None
        moved = math.hypot(pose.position.x - before["x"], pose.position.y - before["y"])
        tries.append({"attempt": attempt + 1, "bearing_deg": round(rel, 1), "moved_m": round(moved, 3)})
        if moved > 0.5:
            return {"mobile": True, "tries": tries}
        time.sleep(1.0)
    return {"mobile": False, "reason": "still wedged after 3 relocation tries", "tries": tries}


def _blocked_case(skill: _LiveSkill, costmap_state: dict[str, Any], adapter: Any = None) -> dict[str, Any]:
    pose = skill._latest_odom
    assert pose is not None, "no odom"
    aim = _aim_at_nearest_obstacle(skill, costmap_state)
    pose = skill._latest_odom
    assert pose is not None
    before = pose
    skill._running.set()
    skill.tele_cmd_vel.sent.clear()
    outcome: dict[str, Any] = {}
    t0 = time.time()
    if adapter is None:
        done = _pd_drive(skill, _relative_goal(pose, 2.0, 0.0), outcome=outcome)
        duration = time.time() - t0
        status = outcome.get("reason")
    else:
        res = adapter.execute(_req(adapter, turn_id=4, aid=_FORWARD, mag=200.0, unit="cm", skill=skill))
        duration = time.time() - t0
        done = None
        status = res.status.name if hasattr(res.status, "name") else str(res.status)
    after = skill._latest_odom
    assert after is not None
    distance = math.hypot(after.position.x - before.position.x, after.position.y - before.position.y)
    rec = _record("blocked_2m_at_wall", {"forward_m": 2.0, "aim": aim}, before, after, duration, done,
                  {"outcome": status, "blocked": status in ("stuck", "BLOCKED")})
    # pass: it did NOT complete 2 m, and stopped by its own valve (not by
    # driving on forever); no map -> blind run counts only if it stopped.
    rec["pass"] = bool(distance < 1.8 and status in ("stuck", "timeout", "BLOCKED", "TIMEOUT"))
    if aim is None:
        rec["note"] = "no costmap — blind 2 m drive"
    return rec


def _stop_case(skill: _LiveSkill, stop_after_s: float, adapter: Any = None) -> dict[str, Any]:
    pose = skill._latest_odom
    assert pose is not None
    before = pose
    skill._running.set()
    skill.tele_cmd_vel.sent.clear()
    cancel = threading.Event()

    def _cancel_soon() -> None:
        time.sleep(stop_after_s)
        cancel.set()

    threading.Thread(target=_cancel_soon, daemon=True).start()
    t0 = time.time()
    if adapter is None:
        outcome: dict[str, Any] = {}
        done = _pd_drive(skill, _relative_goal(pose, 1.0, 0.0), cancel=cancel, outcome=outcome)
        duration = time.time() - t0
        status = outcome.get("reason")
    else:
        res = adapter.execute(_req(adapter, turn_id=5, aid=_FORWARD, mag=100.0, unit="cm", skill=skill,
                                   cancel=cancel))
        duration = time.time() - t0
        done = None
        status = res.status.name if hasattr(res.status, "name") else str(res.status)
    after = skill._latest_odom
    assert after is not None
    last_cmd = skill.tele_cmd_vel.last_nonzero_time()
    distance = math.hypot(after.position.x - before.position.x, after.position.y - before.position.y)
    rec = _record("user_stop_mid_drive", {"forward_m": 1.0, "stop_after_s": stop_after_s},
                  before, after, duration, done,
                  {"outcome": status,
                   "stop_latency_s": round(last_cmd - (t0 + stop_after_s), 3) if last_cmd else None})
    rec["pass"] = bool(distance < 0.9 and status in ("cancelled", "CANCELLED"))
    return rec


def _req(adapter: Any, *, turn_id: int, aid: int, mag: float, unit: str, skill: _LiveSkill,
         cancel: Any = None) -> Any:
    from dimos.navigation.experimental.vln_execution_adapter import VlnActionRequest

    return VlnActionRequest(run_id="m2_baseline", turn_id=turn_id, action_id=aid, action_index=0,
                            action_magnitude=mag, action_unit=unit, skill=skill, cancel=cancel)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["v0", "v1"], required=True)
    parser.add_argument("--out", type=str, required=True)
    parser.add_argument("--settle", type=float, default=1.0)
    args = parser.parse_args()

    odom_transport: PubSubTransport[PoseStamped] = make_transport("odom", PoseStamped)
    tele_transport: PubSubTransport[Twist] = make_transport("tele_cmd_vel", Twist)
    cm_transport: PubSubTransport[OccupancyGrid] = make_transport("global_costmap", OccupancyGrid)
    with odom_transport, tele_transport, cm_transport:
        latest: dict[str, PoseStamped | None] = {"pose": None}
        costmap_state: dict[str, Any] = {"grid": None, "wall": None}
        odom_transport.subscribe(lambda pose: latest.__setitem__("pose", pose))
        cm_transport.subscribe(
            lambda grid: (costmap_state.__setitem__("grid", grid),
                          costmap_state.__setitem__("wall", time.time()))
        )
        t0 = time.time()
        while latest["pose"] is None:
            assert time.time() - t0 < 30.0, "no odom within 30 s — is the sim stack running?"
            time.sleep(0.1)
        print(f"odom live: {_pose_dict(latest['pose'])}", flush=True)
        time.sleep(2.5)  # let a costmap frame arrive (0.35 Hz measured)

        skill = _LiveSkill(_LiveTele(tele_transport), latest)
        reposition = _ensure_mobile(skill, costmap_state)
        print(json.dumps({"reposition": reposition}), flush=True)
        if not reposition.get("mobile"):
            out = Path(args.out)
            out.mkdir(parents=True, exist_ok=True)
            (out / "summary.json").write_text(json.dumps({
                "ts": datetime.now(tz=timezone.utc).isoformat(),
                "mode": args.mode, "cases": 0, "passed": 0, "failed": 0,
                "pass": False, "blocked": True,
                "detail": "robot wedged; baseline honestly BLOCKED (no mock substitution)",
                "reposition": reposition,
            }, indent=2) + "\n")
            print("BASELINE BLOCKED: robot wedged; refusing to fake results", flush=True)
            return
        records: list[dict[str, Any]] = []

        def run(rec: dict[str, Any]) -> None:
            records.append(rec)
            print(json.dumps(rec), flush=True)
            time.sleep(args.settle)

        def do_drive(case: str, turn_id: int, aid: int, mag: float, unit: str,
                     adapter: Any = None) -> dict[str, Any]:
            pose = skill._latest_odom
            assert pose is not None
            before = pose
            skill._running.set()
            skill.tele_cmd_vel.sent.clear()
            outcome: dict[str, Any] = {}
            t0 = time.time()
            if adapter is None:
                forward_m = mag / 100.0 if unit == "cm" else 0.0
                degrees = mag if unit == "deg" else 0.0
                done = _pd_drive(skill, _relative_goal(pose, forward_m, degrees),
                                 turn_only=unit == "deg", outcome=outcome)
                duration = time.time() - t0
                status = outcome.get("reason")
            else:
                res = adapter.execute(_req(adapter, turn_id=turn_id, aid=aid, mag=mag, unit=unit, skill=skill))
                duration = time.time() - t0
                status = res.status.name if hasattr(res.status, "name") else str(res.status)
                done = status == "COMPLETED"
            after = skill._latest_odom
            assert after is not None
            ok = {"forward_0.25m": "COMPLETED", "left_15deg": "COMPLETED"}.get(case, "COMPLETED")
            rec = _record(case, {"action": f"{aid}:{mag}{unit}"}, before, after, duration, done,
                          {"outcome": status} if adapter is None else
                          {"v1_status": status})
            if adapter is not None:
                rec["pass"] = status == ok
            else:
                rec["pass"] = bool(done)
            return rec

        adapter = None
        if args.mode == "v1":
            from dimos.navigation.experimental.vln_execution_adapter import (
                VlnExecutionAdapter,
            )

            class _Cfg:
                costmap_max_age_s = 3.0
                stale_policy = "proceed_unverified"
                safety_margin_m = 0.15
                blocked_streak_limit = 3

            grid, wall = costmap_state["grid"], costmap_state["wall"]

            class _Cache:
                def latest(self, now: float) -> Any:
                    if grid is None or wall is None:
                        return None
                    return (grid, now - float(grid.ts), now - wall)

            adapter = VlnExecutionAdapter(_Cache(), config=_Cfg())

        run(do_drive("forward_0.25m", 1, _FORWARD, 25.0, "cm", adapter))
        run(do_drive("left_15deg", 1, _LEFT, 15.0, "deg", adapter))

        for case, seq in (
            ("fwd_plus_turn", [(1, 25.0, "cm"), (2, 15.0, "deg")]),
            ("sequence_fwd25_left15_fwd25", [(1, 25.0, "cm"), (2, 15.0, "deg"), (1, 25.0, "cm")]),
        ):
            pose = skill._latest_odom
            assert pose is not None
            b = _pose_dict(pose)
            t0 = time.time()
            statuses = []
            for _i, (aid, mag, unit) in enumerate(seq):
                if adapter is None:
                    forward_m = mag / 100.0 if unit == "cm" else 0.0
                    degrees = mag if unit == "deg" else 0.0
                    skill._running.set()
                    done = _pd_drive(skill, _relative_goal(skill._latest_odom, forward_m, degrees),
                                     turn_only=unit == "deg")
                    statuses.append("COMPLETED" if done else "FAILED")
                else:
                    res = adapter.execute(_req(adapter, turn_id=2, aid=aid, mag=mag, unit=unit, skill=skill))
                    statuses.append(res.status.name if hasattr(res.status, "name") else str(res.status))
            dur = time.time() - t0
            after = skill._latest_odom
            assert after is not None
            run({
                "case": case,
                "requested": {"actions": [f"{a}:{m}{u}" for a, m, u in seq]},
                "odom_before": b,
                "odom_after": _pose_dict(after),
                "achieved": {"distance_m": round(math.hypot(after.position.x - b["x"], after.position.y - b["y"]), 4),
                             "turn_deg": round(_angle_delta(_yaw_deg(after), b["yaw_deg"]), 2)},
                "duration_s": round(dur, 3),
                "v1_status": "+".join(statuses) if adapter else None,
                "drive_done": all(s == "COMPLETED" for s in statuses),
                "pass": all(s == "COMPLETED" for s in statuses),
            })

        run(_blocked_case(skill, costmap_state, adapter))
        run(_stop_case(skill, 0.15, adapter))

        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        with (out / "steps.jsonl").open("w") as f:
            for rec in records:
                f.write(json.dumps(rec) + "\n")
        passed = sum(1 for r in records if r["pass"])
        summary = {
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "mode": args.mode,
            "cases": len(records),
            "passed": passed,
            "failed": len(records) - passed,
            "controller": ("active_vln.skill._pd_drive (legacy V0; outcome kwarg = pure observation)"
                           if args.mode == "v0" else "VlnExecutionAdapter (supervised) over _pd_drive"),
            "pass": passed == len(records),
        }
        (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()

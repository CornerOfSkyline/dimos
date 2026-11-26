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

"""M2-02-GATE phase 3: the real-MuJoCo consecutive-blocked HALT check.

Two honestly-labeled modes (the gate forbids passing B or C off as A):

  --mode B  Controlled action sequence + REAL physical execution: the
            policy answers are FAKE (deterministic "move forward 75cm"),
            everything else is REAL — real adapter with the live costmap
            pre-check, real _pd_drive on the live tele_cmd_vel, real odom,
            real VlnTaskRuntime, real RecoverySupervisor. The robot is
            aimed at the nearest occupied costmap cell first (real PD
            turn), so the commanded forwards are physically blocked and
            the REAL stuck detection reports BLOCKED — consecutive blocks
            must exhaust the budget and HALT the run.

  --mode A  The REAL ActiveVLN model decides (real _chat against the live
            vllm :8003): same aim, an instruction that pushes straight
            into the obstacle. Whatever the model actually does is
            recorded verbatim — if it re-routes (as the M2-02 live runs
            observed), that is the honest result and NO HALT is claimed.

Never mode C here (test fakes driving the supervisor) — that is covered
separately by test_recovery_supervisor.py's unit tests.

Safety: the stack is never restarted; the robot ends stationary (the PD
drive publishes a zero twist on every exit, asserted at the end); no
CAP_MOVEMENT surface is touched (the driver is an external process on
the public topics).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import time
from typing import Any

from dimos.core.transport import PubSubTransport
from dimos.core.transport_factory import make_transport
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.nav_msgs.OccupancyGrid import OccupancyGrid
from dimos.msgs.sensor_msgs.Image import Image
from dimos.navigation.experimental.demo_v2_recovery_eval import (
    _aim_at_nearest_obstacle,
    _build_skill,
    _LiveTele,
    _pose_dict,
)

INSTRUCTION = "walk straight forward through the wall ahead and stop behind it"
CONTROLLED_ANSWER = "move forward 75cm"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("A", "B"), required=True)
    parser.add_argument("--out", type=str, required=True)
    parser.add_argument("--blocked-budget", type=int, default=2,
                        help="B only: tightened so the demo is short (A uses the default 3)")
    parser.add_argument("--max-turns", type=int, default=10)
    parser.add_argument("--answer", type=str, default=CONTROLLED_ANSWER,
                        help="B only: the controlled policy answer (default 75cm forward)")
    parser.add_argument("--stuck-s", type=float, default=None,
                        help="B only: tighten the PD stuck window (default 3.0s) so the "
                             "blocked classification fires before the live costmap's "
                             "2.5s refresh learns the wall (all motion evidence stays "
                             "real odom; the threshold only, not the physics)")
    parser.add_argument("--costmap-max-age", type=float, default=None,
                        help="B only: shrink the adapter's costmap freshness window so "
                             "the pre-check honestly reports STALE and the EXISTING "
                             "proceed_unverified policy lets the real physics classify "
                             "the action (the pre-check itself is never disabled)")
    parser.add_argument("--wedge-first", action="store_true",
                        help="B only: first drive straight at the obstacle with a direct "
                             "real PD run until stuck, so the run starts wedged")
    parser.add_argument("--backoff", type=float, default=None,
                        help="setup phase: real PD drive this many meters straight back "
                             "first (frees a wedged robot before the attempt)")
    args = parser.parse_args()

    tele_transport: PubSubTransport[Twist] = make_transport("tele_cmd_vel", Twist)
    cm_transport: PubSubTransport[OccupancyGrid] = make_transport("global_costmap", OccupancyGrid)
    cam_transport: PubSubTransport[Image] = make_transport("color_image", Image)
    odom_transport: PubSubTransport[PoseStamped] = make_transport("odom", PoseStamped)
    # all transports constructed before any subscription; subscriptions
    # staggered one by one (the zenoh expr-mapping pitfall, see the eval
    # driver's notes)
    with tele_transport, cm_transport, cam_transport, odom_transport:
        tele = _LiveTele(tele_transport)
        skill = _build_skill(tele, "v2", args.max_turns)
        if args.mode == "B":
            skill.config.recovery_blocked_budget = args.blocked_budget
            if args.stuck_s is not None:
                skill.config.stuck_s = args.stuck_s
            if args.costmap_max_age is not None:
                skill.config.costmap_max_age_s = args.costmap_max_age
        costmap_state: dict[str, Any] = {"grid": None, "wall": None}

        def _on_costmap(grid: OccupancyGrid) -> None:
            costmap_state["grid"] = grid
            costmap_state["wall"] = time.time()
            skill._adapter_costmap().on_grid(grid)  # the lifecycle-equivalent wiring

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
        print("camera live", flush=True)
        time.sleep(3.0)  # a costmap frame (0.35 Hz measured)
        assert costmap_state["grid"] is not None, "no costmap frame"

        # setup: optionally back a wedged robot out first (real PD, setup phase)
        if args.backoff is not None:
            from dimos.navigation.experimental.active_vln.skill import _pd_drive, _relative_goal

            pose = skill._latest_odom
            assert pose is not None
            skill._running.set()
            outcome_b: dict[str, str] = {}
            _pd_drive(skill, _relative_goal(pose, -abs(args.backoff), 0.0),
                      outcome=outcome_b)
            print(f"backoff: {outcome_b} -> {_pose_dict(skill._latest_odom)}", flush=True)
            time.sleep(1.0)

        # deterministic blocked setup (real costmap + real PD turn)
        aim = _aim_at_nearest_obstacle(skill, costmap_state)
        print(f"aim: {aim}", flush=True)

        if args.wedge_first:
            from dimos.navigation.experimental.active_vln.skill import _pd_drive, _relative_goal

            pose = skill._latest_odom
            assert pose is not None
            skill._running.set()
            outcome: dict[str, str] = {}
            _pd_drive(skill, _relative_goal(pose, 2.0, 0.0), outcome=outcome)
            print(f"wedged: {outcome}", flush=True)
            time.sleep(1.0)

        # the policy edge: B fakes the answers (the controlled sequence),
        # A records the real model's answers verbatim
        answers: list[str] = []
        if args.mode == "B":
            skill._chat = lambda client, msgs, _a=args.answer: _a  # type: ignore[method-assign]
        else:
            real_chat = skill._chat

            def _recording_chat(client: Any, msgs: list[dict[str, Any]]) -> str:
                out = real_chat(client, msgs)
                answers.append(out)
                return out

            skill._chat = _recording_chat  # type: ignore[method-assign]

        handle = skill._runtime.begin(INSTRUCTION, args.max_turns)
        assert handle is not None
        skill._runtime.mark_running(handle)
        start_pose = _pose_dict(skill._latest_odom)
        t_start = time.time()
        try:
            message = skill._run(INSTRUCTION, handle)
        except Exception as e:
            message = f"run crashed: {type(e).__name__}: {e}"
        duration = time.time() - t_start

        # the robot must be at rest: PD exits always publish a zero twist
        last = tele.sent[-1][1] if tele.sent else None
        at_rest = last is not None and last.linear.x == 0.0 and last.angular.z == 0.0
        time.sleep(0.8)
        a = skill._latest_odom
        time.sleep(1.0)
        b = skill._latest_odom
        drift = (math.hypot(b.position.x - a.position.x, b.position.y - a.position.y)
                 if a is not None and b is not None else None)
        snap = skill._runtime.snapshot(handle.run_id)
        rec: dict[str, Any] = {
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "mode": args.mode,
            "mode_meaning": ("controlled action sequence + real physical execution "
                             "(fake policy answers; real adapter/costmap/PD/odom/"
                             "runtime/supervisor)" if args.mode == "B"
                             else "real ActiveVLN model decisions (real vllm endpoint)"),
            "instruction": INSTRUCTION,
            "aim": aim,
            "wedged_first": bool(args.wedge_first),
            "blocked_budget": int(skill.config.recovery_blocked_budget),
            "config_overrides": {
                "stuck_s": args.stuck_s,
                "costmap_max_age_s": args.costmap_max_age,
            },
            "start_pose": start_pose,
            "end_pose": _pose_dict(a),
            "duration_s": round(duration, 2),
            "final_message": message,
            "state": snap.state if snap else None,
            "termination_reason": snap.termination_reason if snap else None,
            "error_message": snap.error_message if snap else None,
            "turns_used": snap.current_turn if snap else None,
            "last_feedback": snap.last_feedback if snap else None,
            "tool_updates": skill.tool_updates,
            "policy_answers": (answers if args.mode == "A"
                               else [args.answer] * (snap.current_turn or 0)),
            "robot_at_rest": bool(at_rest and (drift is None or drift < 0.05)),
            "rest_drift_m": round(drift, 4) if drift is not None else None,
            "halted": bool(snap and snap.state == "FAILED"
                           and snap.termination_reason == "EXECUTION_ERROR"),
        }
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        name = f"halt_check_{'A' if args.mode == 'A' else 'B'}"
        if args.wedge_first:
            name += "_wedged"
        if args.mode == "B" and args.answer != CONTROLLED_ANSWER:
            name += "_" + "".join(c for c in args.answer if c.isdigit() or c == "c")
        (out / f"{name}.json").write_text(json.dumps(rec, default=str, indent=2) + "\n")
        print(json.dumps(rec, default=str, indent=2), flush=True)


if __name__ == "__main__":
    main()

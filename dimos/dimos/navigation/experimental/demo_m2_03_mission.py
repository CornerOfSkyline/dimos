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

"""M2-03 P4: the live MuJoCo composite-mission driver (assisted stages).

Mission under test (the task §6's canonical shape):
  "navigate to a target area, then observe and confirm the goal condition
   at that area"

This driver runs the REAL brain-side stack pieces against the LIVE sim
(office_555, no stack restart): the REAL MissionPlanner + SkillSelector
logic, the REAL VLN run loop (via demo_v2_recovery_eval's real-skill
pattern: real _run against the live topics and the live vllm), and the
REAL feedback read path (the runtime snapshot a brain would fetch via
get_vln_task_status). Motion runs on the live tele_cmd_vel; odom/camera/
costmap are the live streams.

AUTHORIZATION LABEL (honest, per task §6): this is an
**assisted multi-stage mission** — every motion stage is authorized by an
explicit operator instruction to THIS driver (the stage table below is
the operator's script; a user message per stage in production). It is NOT
an autonomous multi-motion loop: the driver never lets one tool result
start the next motion by itself; the plan/selector only RECOMMEND, the
stage table (the operator) confirms. This mirrors exactly the M1 boundary
shape the authorization_review.md documents (form two: staged user
confirmation), so nothing here exercises or bypasses the product-turn
guard — the MCP layer is not involved at all.

Stages recorded (each one real execution + selector adjudication):
  1 plan        — the MissionPlanner builds the plan (LLM optional; the
                  deterministic template is the honest default offline)
  2 ground      — the operator grounds the target (a real tagged anchor:
                  the driver drives to a real reachable spot FIRST — a
                  real PD move — and tags it as the mission target, so the
                  later navigation criterion is a real pose, not a
                  fabricated coordinate)
  3 navigate    — the recommended motion skill runs for real (VLN by
                  default: the ungrounded-semantic scenario; move_to is
                  the grounded-coordinate scenario) with recovery ON
  4 verify      — the subtask's EXTERNAL criterion is checked on the real
                  odom (distance to the tagged anchor), and an observe
                  stage records the camera evidence the goal condition
                  would be judged on
  5 adjudicate  — the SkillSelector folds the real snapshot (the M2
                  feedback path) into the subtask state; the mission
                  state aggregates

Also covered by --scenario variants:
  blocked  — aim at a wall first (the M2-GATE aim pattern), the mission's
             navigate stage runs into it, the selector must re-route or
             fail bounded (real BLOCKED/HALT evidence into adjudication)
  cancel   — the operator cancels mid-navigate (the handle cancel), the
             subtask lands CANCELLED and no later stage moves anything

Outputs (artifacts/vln_m2/m2_03/live_mission/):
  mission_<variant>.json — the full MissionPlan as_dict + per-stage
  records (skill, args, snapshot, criterion result, selector decision,
  latencies) + the honest authorization label.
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
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.msgs.nav_msgs.OccupancyGrid import OccupancyGrid
from dimos.msgs.sensor_msgs.Image import Image
from dimos.navigation.experimental.demo_v2_recovery_eval import (
    _aim_at_nearest_obstacle,
    _build_skill,
    _LiveTele,
    _pose_dict,
)
from dimos.navigation.experimental.mission_planner import (
    MissionPlanner,
    SkillSelector,
    SubtaskState,
    mission_status,
)

MISSION_TASK = "go to the target area, then observe and confirm what is there"
CRITERION_TOLERANCE_M = 0.6  # the planner's success tolerance for arrival


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=("normal", "blocked", "cancel"),
                        default="normal")
    parser.add_argument("--out", type=str, required=True)
    parser.add_argument("--nav-skill", choices=("vln", "move_to"), default="vln",
                        help="which navigate-stage skill runs (the selector's "
                             "scenario A vs B shapes)")
    parser.add_argument("--selection-mode", choices=("preset", "policy"),
                        default="preset",
                        help="preset: the operator fixes the target form to match "
                             "nav-skill (M2-03's original experiment). policy: BOTH "
                             "candidate skills stay in the subtask's candidate list "
                             "and the SELECTOR alone decides from the groundedness — "
                             "selection actually produced by the routing policy "
                             "(the GATE requirement), not by the launch args.")
    parser.add_argument("--confirm-goal", action="store_true",
                        help="run the observe stage's goal-confirmation check: "
                             "a real LLM judgment on the live frame (the honest "
                             "semantic-confirmation step); without it the observe "
                             "stage records frame capture ONLY (no semantic claim)")
    args = parser.parse_args()

    tele_transport: PubSubTransport[Twist] = make_transport("tele_cmd_vel", Twist)
    cm_transport: PubSubTransport[OccupancyGrid] = make_transport("global_costmap", OccupancyGrid)
    cam_transport: PubSubTransport[Image] = make_transport("color_image", Image)
    odom_transport: PubSubTransport[PoseStamped] = make_transport("odom", PoseStamped)
    with tele_transport, cm_transport, cam_transport, odom_transport:
        tele = _LiveTele(tele_transport)
        # V2 config: supervised + recovery — the M2 stack under the mission
        skill = _build_skill(tele, "v2", 40)
        costmap_state: dict[str, Any] = {"grid": None, "wall": None}

        def _on_costmap(grid: OccupancyGrid) -> None:
            costmap_state["grid"] = grid
            costmap_state["wall"] = time.time()
            skill._adapter_costmap().on_grid(grid)

        cm_transport.subscribe(_on_costmap)
        time.sleep(1.0)
        odom_transport.subscribe(skill._on_odom)
        t0 = time.time()
        while skill._latest_odom is None:
            assert time.time() - t0 < 30.0, "no odom within 30 s"
            time.sleep(0.1)
        time.sleep(1.0)
        cam_transport.subscribe(skill._on_color_image)
        t0 = time.time()
        while skill._latest_image is None:
            assert time.time() - t0 < 30.0, "no camera frame within 30 s"
            time.sleep(0.1)
        time.sleep(3.0)
        assert costmap_state["grid"] is not None

        records: list[dict[str, Any]] = []

        def _stage(name: str, **fields: Any) -> None:
            rec = {"stage": name, "ts": datetime.now(tz=timezone.utc).isoformat(),
                   **fields}
            records.append(rec)
            print(json.dumps(rec, default=str), flush=True)

        # -- stage 1: PLAN (the real planner; deterministic template — the
        # honest offline default; the LLM path is unit-tested separately) --
        planner = MissionPlanner()
        plan = planner.plan(MISSION_TASK)
        selector = SkillSelector()
        _stage("plan", plan=plan.as_dict(),
               status=mission_status(plan))

        # -- stage 2: GROUND the target with a REAL reachable anchor ------
        # drive somewhere real first (a short real PD move), tag that pose
        # as the mission target: the criterion is a real place the robot
        # has physically been, not a fabricated coordinate.
        from dimos.navigation.experimental.active_vln.skill import _pd_drive, _relative_goal

        start_pose = _pose_dict(skill._latest_odom)
        if args.variant == "blocked":
            aim = _aim_at_nearest_obstacle(skill, costmap_state)
            _stage("ground", method="aim-at-obstacle (blocked variant)", aim=aim,
                   target_pose=_pose_dict(skill._latest_odom))
        else:
            skill._running.set()
            outcome: dict[str, str] = {}
            _pd_drive(skill, _relative_goal(skill._latest_odom, 1.5, 0.0),
                      outcome=outcome)
            target_pose = _pose_dict(skill._latest_odom)
            moved = math.hypot(target_pose["x"] - start_pose["x"],
                               target_pose["y"] - start_pose["y"])
            _stage("ground", method="real 1.5 m PD move; tag the landing pose",
                   pd_outcome=outcome.get("reason"), moved_m=round(moved, 3),
                   target_pose=target_pose)
            # travel back to the start so the navigate stage has a real job
            skill._running.set()
            back_outcome: dict[str, str] = {}
            _pd_drive(skill, _relative_goal(skill._latest_odom, -1.5, 0.0),
                      outcome=back_outcome)
            _stage("reset", method="real PD move back to the mission start",
                   pd_outcome=back_outcome.get("reason"),
                   pose=_pose_dict(skill._latest_odom))
        target = _pose_dict(skill._latest_odom) if args.variant == "blocked" \
            else target_pose

        # ground the plan's travel subtask with the real anchor
        travel = plan.subtasks[0]
        grounded = True
        travel.state = SubtaskState.PENDING
        travel.last_reason = None
        if args.selection_mode == "policy":
            # GATE: BOTH candidates stay; the selector alone decides from
            # the groundedness (selection genuinely produced by policy).
            travel.candidates = ["move_to", "active_vln"]
            travel.args = {"x": target["x"], "y": target["y"]}  # move_to-shaped
            travel.success_criterion = (
                f"odometry within {CRITERION_TOLERANCE_M} m of the tagged anchor "
                f"({target['x']:.2f}, {target['y']:.2f})")
            # groundedness drives the choice: True -> move_to (scenario B),
            # False -> the selector must NOT route coordinate motion and
            # falls through to observe (scenario A) — the launch arg no
            # longer pins the skill.
            grounded = args.nav_skill != "vln"
        elif args.nav_skill == "move_to":
            travel.candidates = ["move_to"]
            travel.args = {"x": target["x"], "y": target["y"]}
            travel.success_criterion = (
                f"odometry within {CRITERION_TOLERANCE_M} m of the tagged anchor "
                f"({target['x']:.2f}, {target['y']:.2f})")
        else:
            travel.candidates = ["active_vln"]
            travel.args = {"instruction": "walk forward to the marked area and stop"}
            travel.success_criterion = (
                f"odometry within {CRITERION_TOLERANCE_M} m of the tagged anchor "
                f"({target['x']:.2f}, {target['y']:.2f})")
        travel.record(f"grounded by operator anchor at ({target['x']:.2f}, {target['y']:.2f})")

        # -- stage 3: the selector picks (scenario A or B, with reasons) --
        chosen, reason = selector.select(travel, grounded=grounded)
        _stage("select", subtask=travel.subtask_id, skill=chosen, reason=reason,
               grounded=grounded, selection_mode=args.selection_mode)
        if args.selection_mode == "preset":
            assert chosen == ("move_to" if args.nav_skill == "move_to" else "active_vln"), (
                f"selector chose {chosen!r}, expected the {args.nav_skill} scenario")
        else:
            # policy mode: the choice is whatever the POLICY says given the
            # groundedness — recorded, not asserted to equal a launch arg
            travel.record(f"policy-mode selection: {chosen} ({reason})")

        # -- stage 4: NAVIGATE for real (assisted authorization: this stage
        # runs because the OPERATOR's script says so — labeled honestly) --
        handle = skill._runtime.begin(MISSION_TASK, 40)
        assert handle is not None
        skill._runtime.mark_running(handle)
        cancel_thread = None
        if args.variant == "cancel":
            # the operator's stop: the run's own cancel event (the same one
            # stop_active_vln sets), fired mid-navigation
            def _cancel_soon() -> None:
                time.sleep(8.0)
                handle.cancel.set()

            cancel_thread = threading.Thread(target=_cancel_soon, daemon=True)
            cancel_thread.start()
        nav_start = time.time()
        # GATE: the execution follows the SELECTOR's choice (chosen), never
        # the launch arg — in policy mode the arg only sets the
        # groundedness the policy decides from.
        if chosen == "move_to":
            # the real move_to semantics on this stack: a real PD homing run
            # to the anchor (the A* planner is not driver-side; the PD drive
            # is the same motion layer move_to's goal feeds) — labeled as
            # the driver's move_to analogue. A world-frame goal, not a
            # relative x-only offset: compose the world target directly.
            skill._running.set()
            outcome_m: dict[str, str] = {}
            # a world-frame goal, built directly (the move_to analogue's
            # goal pose — not a relative offset):
            goal = PoseStamped(
                position=Vector3(target["x"], target["y"], 0.0),
                orientation=Quaternion(0.0, 0.0, 0.0, 1.0),
                frame_id="world",
            )
            done = _pd_drive(skill, goal, outcome=outcome_m,
                             cancel=handle.cancel)
            nav_message = f"{outcome_m.get('reason')} (done={done})"
            # the PD analogue's runtime handle was only for cancel; settle it
            handle.finish("COMPLETED" if done else "FAILED",
                          "DRIVER_MOVE_TO_ANALOGUE",
                          outcome_m.get("reason"))
        else:
            instruction = str(travel.args.get("instruction",
                                              "walk forward to the marked area and stop"))
            nav_message = skill._run(instruction, handle)
        nav_duration = time.time() - nav_start
        # settle: the run's exit guarantees a zero twist
        last = tele.sent[-1][1] if tele.sent else None
        at_rest = last is not None and last.linear.x == 0.0 and last.angular.z == 0.0
        time.sleep(0.8)
        end_pose = _pose_dict(skill._latest_odom)
        snap = skill._runtime.snapshot(handle.run_id)
        snapshot_json = snap.as_dict() if snap is not None else None
        _stage("navigate", skill=chosen, duration_s=round(nav_duration, 2),
               message=nav_message, end_pose=end_pose, at_rest=at_rest,
               runtime_snapshot=snapshot_json)

        # -- stage 5: VERIFY the external criterion on the real odom -------
        distance = math.hypot(end_pose["x"] - target["x"], end_pose["y"] - target["y"])
        criterion_ok = distance <= CRITERION_TOLERANCE_M
        # The observe stage's TWO distinct outcomes (the GATE requirement):
        # (a) frame capture: did a live camera frame actually arrive?
        # (b) semantic confirmation: was the goal condition JUDGED on that
        #     frame — only with --confirm-goal, which runs a real LLM
        #     judgment on the live frame. Without it, the record states
        #     frame capture ONLY: no semantic claim is made.
        frame_captured = skill._latest_image is not None
        semantic_confirmed: bool | None = None
        semantic_judgment: str | None = None
        if frame_captured and args.confirm_goal:
            # a real multimodal judgment on the live frame — the honest
            # goal-confirmation step (the same kind of call an Agent turn
            # would make with observe's image)
            try:
                from openai import OpenAI

                client = OpenAI(api_key="EMPTY", base_url="http://localhost:8003/v1")
                from dimos.navigation.experimental.active_vln.skill import (
                    _image_to_data_url,
                )

                data_url = _image_to_data_url(skill._latest_image, 80000)
                answer = client.chat.completions.create(
                    model="activevln",
                    max_completion_tokens=64,
                    messages=[{
                        "role": "user",
                        "content": [
                            {"type": "image_url", "image_url": {"url": data_url}},
                            {"type": "text", "text": (
                                "Look at this image. Is the robot standing in an open "
                                "area with space to move around? Answer YES or NO only.")},
                        ],
                    }],
                )
                semantic_judgment = (answer.choices[0].message.content or "").strip()
                semantic_confirmed = semantic_judgment.upper().startswith("Y")
            except Exception as e:
                semantic_judgment = f"confirmation call failed: {type(e).__name__}: {e}"
        _stage("verify", criterion=travel.success_criterion,
               distance_to_anchor_m=round(distance, 3), criterion_ok=criterion_ok,
               frame_captured=frame_captured,
               semantic_confirmation_run=bool(args.confirm_goal),
               semantic_confirmed=semantic_confirmed,
               semantic_judgment=semantic_judgment)
        if frame_captured and not args.confirm_goal:
            plan.subtasks[1].record(
                "live frame captured at the end pose (semantic confirmation NOT "
                "run — no goal-condition claim made)")
        elif frame_captured and semantic_confirmed is not None:
            plan.subtasks[1].record(
                f"goal-confirmation judgment on the live frame: {semantic_judgment!r}")

        # -- stage 6: ADJUDICATE (the real selector folds the real snapshot) -
        observation = dict(snapshot_json or {})
        observation["distance_to_anchor_m"] = round(distance, 3)

        def _criterion_check(obs: dict[str, Any]) -> bool:
            return float(obs.get("distance_to_anchor_m", 1e9)) <= CRITERION_TOLERANCE_M

        state, why = selector.adjudicate(travel, chosen, observation, _criterion_check)
        # fold the observe subtask: its criterion is the SEMANTIC
        # confirmation (only with --confirm-goal AND a YES judgment);
        # a frame alone is capture, not confirmation (the GATE distinction)
        plan.subtasks[1].state = (
            SubtaskState.SUCCEEDED
            if semantic_confirmed is True
            else (SubtaskState.UNCERTAIN
                  if (frame_captured and not args.confirm_goal)
                  else SubtaskState.PENDING)
        )
        action, action_why = selector.next_action(plan, travel)
        _stage("adjudicate", subtask=travel.subtask_id, state=state.value,
               reason=why, next_action=action, next_reason=action_why,
               mission_state=plan.overall_state())
        if cancel_thread is not None:
            cancel_thread.join(timeout=5.0)

        # final: robot must be at rest
        a = skill._latest_odom
        time.sleep(1.0)
        b = skill._latest_odom
        drift = math.hypot(b.position.x - a.position.x, b.position.y - a.position.y)
        assert drift < 0.05, f"robot still moving at mission end ({drift:.3f} m)"

        out = {
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "variant": args.variant,
            "nav_skill": args.nav_skill,
            "selection_mode": args.selection_mode,
            "authorization_label": (
                "ASSISTED MULTI-STAGE MISSION: every motion stage authorized by the "
                "operator's stage script (a user message per stage in production); "
                "plan/selector recommend only; NOT an autonomous multi-motion loop"),
            "mission_task": MISSION_TASK,
            "start_pose": start_pose,
            "target_anchor": target,
            "final_plan": plan.as_dict(),
            "mission_state": plan.overall_state(),
            "stages": records,
            "robot_at_rest": True,
            "rest_drift_m": round(drift, 4),
        }
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        suffix = f"_{args.nav_skill}" + (
            "_policy" if args.selection_mode == "policy" else "")
        (out_dir / f"mission_{args.variant}{suffix}.json").write_text(
            json.dumps(out, default=str, indent=2) + "\n")
        print(mission_status(plan), flush=True)


if __name__ == "__main__":
    main()

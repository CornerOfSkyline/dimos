#!/usr/bin/env python3
"""CPU-only offline Agent-VLN closed-loop evidence with fake policy/executor.

No model request, no Isaac Sim, no GPU.  It demonstrates the supervisor's
BLOCKED -> new observation -> VLN replan -> goal verification sequence and
keeps the four success notions separate.
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
OUT = ROOT / "artifacts/vln_m3/m3_04e2_agent_supervised_vln/evidence"
sys.path.insert(0, str(ROOT / "dimos"))

from dimos.navigation.experimental.active_vln.execution_feedback import (  # noqa: E402
    ExecutionFeedback,
)
from dimos.navigation.experimental.active_vln.navigation_task_supervisor import (  # noqa: E402
    SupervisorConfig,
)
from dimos.navigation.experimental.active_vln.supervised_vln_session import (  # noqa: E402
    SupervisedVlnSession,
)

FWD25 = {"action_id": 1, "action_type": "forward",
         "magnitude": 25.0, "unit": "cm"}
LEFT15 = {"action_id": 2, "action_type": "left",
          "magnitude": 15.0, "unit": "deg"}


class Policy:
    def __init__(self) -> None:
        self.calls = 0
        self.feedback_seen: list[dict | None] = []
        self.observations: list[dict] = []

    def begin(self, instruction: str, run_id: str) -> None:
        self.instruction = instruction

    def decide(self, observation: dict, feedback: dict | None) -> dict:
        self.calls += 1
        self.observations.append(observation)
        self.feedback_seen.append(feedback)
        if self.calls == 1:
            return {"actions": [FWD25, LEFT15, FWD25], "terminal": False,
                    "action_chunk_id": "fixture-chunk-1"}
        return {"actions": [FWD25], "terminal": True,
                "action_chunk_id": "fixture-chunk-2"}

    def cancel(self) -> None:
        pass


class Observer:
    def __init__(self) -> None:
        self.index = 0

    def observe(self) -> dict:
        self.index += 1
        return {"observation_id": f"obs-{self.index}",
                "map_revision": "map-1"}


class Executor:
    def __init__(self) -> None:
        self.calls = 0

    def execute(self, actions: list[dict], *, run_id: str,
                action_chunk_id: str, observation_id: str,
                map_revision: str) -> ExecutionFeedback:
        self.calls += 1
        if self.calls == 1:
            return ExecutionFeedback(
                task_id="fixture-task", run_id=run_id,
                action_chunk_id=action_chunk_id,
                observation_id=observation_id, map_revision=map_revision,
                initial_pose={"x": 1.91, "y": 2.09, "yaw_deg": 175.46},
                final_pose={"x": 1.66, "y": 2.11, "yaw_deg": 175.46},
                requested_actions=[FWD25, LEFT15, FWD25],
                executed_actions=[FWD25],
                blocked_action={"action_index": 1, "action": LEFT15,
                                "reason": "occupied_footprint",
                                "pose": {"x": 1.66, "y": 2.11}},
                skipped_actions=[FWD25],
                execution_status="BLOCKED",
                collision_reason="occupied_footprint",
                stop_request=True, next_capture_id="obs-2",
                physical_success=False)
        return ExecutionFeedback(
            task_id="fixture-task", run_id=run_id,
            action_chunk_id=action_chunk_id,
            observation_id=observation_id, map_revision=map_revision,
            initial_pose={"x": 1.66, "y": 2.11, "yaw_deg": 175.46},
            final_pose={"x": 1.41, "y": 2.13, "yaw_deg": 175.46},
            requested_actions=[FWD25], executed_actions=[FWD25],
            blocked_action=None, skipped_actions=[],
            execution_status="COMPLETED",
            stop_request=True, stop_ack={"status": "accepted"},
            measured_rest=True, next_capture_id="obs-3",
            physical_success=False)


class Verifier:
    def verify(self, snapshot: dict, observation: dict | None) -> dict:
        return {"verified": True, "verifier_id": "fixture-independent-vision",
                "evidence": {"goal_visible": True},
                "pose": (snapshot.get("last_feedback") or {}).get(
                    "final_pose")}


def main() -> int:
    policy = Policy()
    observer = Observer()
    executor = Executor()
    session = SupervisedVlnSession(
        policy, observer, executor, Verifier(),
        config=SupervisorConfig(blocked_budget=3, same_block_budget=2),
        max_steps=12)
    result = session.run("Walk to the L-shaped couch and stop.",
                         run_id="fixture-run")
    payload = {
        "task": "M3-04E2",
        "kind": "CPU_ONLY_OFFLINE_AGENT_SUPERVISOR_FIXTURE",
        "note": ("Fake policy/executor/observer/verifier; no model request, "
                 "no Isaac Sim and no GPU.  Demonstrates the supervisor loop "
                 "and separate success flags."),
        "session": result.as_dict(),
        "policy": {
            "calls": policy.calls,
            "feedback_seen": [f.get("execution_status") if f else None
                              for f in policy.feedback_seen],
            "observation_ids": [o.get("observation_id")
                                for o in policy.observations],
        },
        "expected": {
            "first_chunk": "forward 25 COMPLETED, turn left BLOCKED, "
                           "following forward NOT_EXECUTED",
            "recovery": "new observation + VLN replan",
            "agent_task_success": True,
            "vln_navigation_success": True,
            "motion_execution_success": False,
            "collision_free": False,
            "settled": True,
        },
    }
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / "supervised_session_fixture.json"
    out.write_text(json.dumps(payload, indent=1) + "\n")
    print(json.dumps({
        "out": str(out),
        "status": result.status,
        "success_report": result.success_report,
        "policy_calls": policy.calls,
        "feedback_seen": payload["policy"]["feedback_seen"],
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
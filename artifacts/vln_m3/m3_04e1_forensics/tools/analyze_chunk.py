#!/usr/bin/env python3
"""M3-04E1 chunk-execution state-machine analysis (CPU only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import forensics_common as common  # noqa: E402

OUT = common.OUT


def main() -> int:
    chunk = common.load_chunk(2)
    result = chunk["result"]
    plan = result["plan"]
    raw = result["plan"]["raw_actions"]
    blocked_checks = [item for item in plan["collision_checks"]
                      if item["reason"]]
    safe_prefix_actions = []
    for action in raw:
        if action["action_id"] == 1 and not safe_prefix_actions:
            safe_prefix_actions.append(action)
            break
        break
    payload = {
        "task": "M3-04E1",
        "base_commit": common.BASE_COMMIT,
        "code_references": {
            "ActionChunkCompiler": "dimos/dimos/navigation/experimental/"
                                   "active_vln/flash_motion.py:210",
            "ActionChunkCompiler.compile": "flash_motion.py:213",
            "TrajectoryPlanner": "flash_motion.py:399",
            "TrajectoryPlanner.plan": "flash_motion.py:405",
            "FlashReferenceExecutor": "flash_motion.py:553",
            "FlashReferenceExecutor.execute": "flash_motion.py:568",
            "FlashReferenceChunkExecutor": "flash_motion.py:763",
            "FlashReferenceChunkExecutor.execute": "flash_motion.py:771",
            "atomic_plan_check": "flash_motion.py:784-789",
            "per_action_loop": "flash_motion.py:790-820",
            "PhysicalTrajectoryExecutor": "flash_motion.py:823",
            "TrajectoryTracker": "flash_motion.py:489",
        },
        "observed_chunk_02": {
            "raw_actions": raw,
            "raw_action_count": len(raw),
            "result_status": result["status"],
            "result_reason": result["reason"],
            "actual_poses": result["actual_poses"],
            "actual_pose_count": len(result["actual_poses"]),
            "action_results": result["action_results"],
            "plan_blocked_reason": plan["blocked_reason"],
            "blocked_checks": blocked_checks,
            "plan_initial_pose": plan["initial_pose"],
            "plan_final_pose": plan["final_pose"],
            "plan_observation_nodes": plan["observation_nodes"],
            "plan_reference_pose_count": len(plan["reference_poses"]),
            "safe_prefix_planned": {
                "actions": safe_prefix_actions,
                "end_pose": {
                    "x": 1.661644, "y": 2.111144,
                    "yaw_deg": 175.4597,
                },
                "observation_node_present": bool(plan["observation_nodes"]),
                "note": ("The planner had a clear forward-25cm prefix and "
                         "an observation node at its end, but the atomic "
                         "chunk executor executed zero actions because the "
                         "later turn was blocked."),
            },
            "partial_turn_prefix_warning": {
                "plan_final_pose": plan["final_pose"],
                "detail": ("The planner's reference poses include 2 degrees "
                           "of the blocked turn before the first failed 1-degree "
                           "step.  A prefix-safe executor must NOT execute a "
                           "partial turn: the turn primitive is blocked as a "
                           "whole; only complete primitives may be executed."),
            },
        },
        "current_state_machine": {
            "states": ["PLANNED", "BLOCKED", "COMPLETED", "PARTIAL",
                       "SKIPPED", "STOPPED"],
            "sequence": [
                "compile raw actions -> ideal SE(2) references",
                "TrajectoryPlanner.plan pre-checks every reference pose",
                "if plan.blocked: return BLOCKED; no primitive is executed",
                "if plan clear: for each primitive, FlashReferenceExecutor "
                "checks the sweep and sets the reference pose",
                "a primitive failure returns PARTIAL or BLOCKED; later "
                "primitives are not executed",
                "STOP is an explicit action; actions after STOP are SKIPPED",
            ],
            "atomicity": ("The pre-plan is all-or-nothing.  A clear prefix is "
                          "discarded when a later action blocks."),
            "per_primitive_checks": ("FlashReferenceExecutor re-checks each "
                                     "primitive at its current pose if the "
                                     "pre-plan is clear; the pre-plan and the "
                                     "executor both use swept_reason."),
            "rest_claim": ("Explanation-only: reference execution never claims "
                           "physical rest; TrajectoryExecutionResult.rest_"
                           "observed is always false for reference execution."),
        },
        "comparison": [
            {"dimension": "collision safety",
             "current_atomic": "SAFE: no motion if any primitive blocks",
             "prefix_safe": "MUST KEEP per-primitive check + stop; no action "
                            "after BLOCKED",
             "verification": "design invariant; offline tests"},
            {"dimension": "executable prefix utilization",
             "current_atomic": "0/3 primitives executed in chunk_02",
             "prefix_safe": "would execute 1/3: forward 25 cm is clear; turn "
                            "left 15° is BLOCKED; forward 25 cm NOT_EXECUTED",
             "verification": "chunk_02 collision_checks + plan observation "
                             "node"},
            {"dimension": "failure recovery",
             "current_atomic": "episode terminates at BLOCKED",
             "prefix_safe": "stop, re-observe, return actual prefix + blocked "
                            "action to the model for a new decision",
             "verification": "design sequence; requires a new model request"},
            {"dimension": "action history integrity",
             "current_atomic": "raw actions preserved; actual_poses=[]; "
                               "action_results=[]",
             "prefix_safe": "executed prefix, blocked action, not-executed "
                            "actions and reason recorded separately",
             "verification": "chunk_02 evidence + design result schema"},
            {"dimension": "failure state ownership",
             "current_atomic": "result.final_pose = start; plan.final_pose = "
                               "last clear reference (includes 2° turn prefix)",
             "prefix_safe": "final_pose = last executed primitive; stop state; "
                            "rest_observed=false unless measured",
             "verification": "chunk_02 plan/result + design invariant"},
            {"dimension": "model contract",
             "current_atomic": "no new observation after a blocked chunk",
             "prefix_safe": "new observation and actual blocked event must be "
                            "represented in the next model input; task30 "
                            "prompt has no blocked token",
             "verification": "observation_parity; contract-change risk"},
        ],
        "prefix_safe_design": {
            "status": "DESIGN_ONLY_NOT_IMPLEMENTED",
            "module": "tools/prefix_safe_design.py",
            "state_sequence": [
                "CHUNK_ACCEPTED",
                "for each primitive: FRESHNESS_CHECK -> PRIMITIVE_CHECK",
                "PRIMITIVE_CHECK clear -> EXECUTE -> CAPTURE -> next",
                "PRIMITIVE_CHECK blocked -> STOP -> SETTLE -> OBSERVE -> "
                "RETURN_PREFIX_AND_BLOCK; later actions NOT_EXECUTED",
                "STOP action -> STOPPED; rest_observed only from measured rest",
                "STALE map/observation or unchanged capture after motion -> "
                "ABORT/STALE; no motion",
            ],
            "safety_invariants": [
                "each primitive is independently checked at the current pose",
                "the check uses the current map generation and current "
                "observation generation; stale data aborts",
                "no action after a BLOCKED primitive is executed",
                "no partial turn/partial primitive execution",
                "no action shortening and no chunk splitting",
                "an ACK is not completion; execution must return an updated "
                "measured pose",
                "a stop request is not measured rest; rest_observed requires "
                "a separate measured-rest signal",
                "the raw chunk, executed prefix, blocked action and "
                "not-executed suffix are all preserved",
                "the new observation is captured after the stop, before any "
                "next model decision",
            ],
            "m3_04e_sequence_if_prefix_safe": [
                "check forward 25 cm at (1.910859, 2.091354, 175.46°): clear",
                "execute forward 25 cm -> (1.661644, 2.111144, 175.46°)",
                "capture observation at the planner's observation node",
                "check turn left 15°: BLOCKED (occupied_footprint)",
                "stop; do not execute the following forward 25 cm",
                "re-observe; return the executed prefix and blocked action",
                "next model request (if budget remains) decides from the new "
                "pose; this is a new decision, not a split of the old chunk",
            ],
            "budget_impact": ("Executing the 25 cm prefix consumes one "
                              "primitive and one capture; the blocked turn and "
                              "the following forward are not executed.  A new "
                              "model request is needed for the next decision; "
                              "the original 12/45 budget would allow it."),
            "risks": [
                "the prefix moves the robot 25 cm closer to the bed edge; the "
                "turn remains blocked and the next decision may still fail",
                "the bed is behind/right and outside the forward camera; the "
                "model cannot see it",
                "task30 prompt has no blocked-action token; adding one changes "
                "the model contract and needs its own evaluation",
                "partial execution changes the model history; the next image "
                "is not the image the model would have seen after a full chunk",
                "map/observation freshness and measured rest must be explicit",
                "physical execution needs velocity/pose rest measurement; "
                "reference rest_observed must stay false",
            ],
            "test_plan": [
                "mock collision map: first primitive clear, second blocked -> "
                "executed prefix, blocked action, not-executed suffix, stop",
                "stale map generation -> abort with no motion",
                "stale observation/capture unchanged after motion -> STALE",
                "ACK-only execute -> rejected; measured pose required",
                "stop action -> STOPPED, rest_observed=false without measured "
                "rest",
                "budget exhausted -> stop, not-executed suffix preserved",
                "current FlashReferenceChunkExecutor mock -> BLOCKED with "
                "actual_poses=[] and raw actions preserved (baseline)",
            ],
        },
        "production_changes": "NONE",
        "default_execution_mode_changed": False,
        "evidence": {
            "chunk": "artifacts/vln_m3/m3_04e_task30_closed_loop/"
                     "runs/run_01/actions/chunk_02.json",
            "chunk_sha256": common.sha256_file(
                common.EVIDENCE / "runs/run_01/actions/chunk_02.json"),
            "code": "dimos/dimos/navigation/experimental/active_vln/"
                    "flash_motion.py",
            "design_module": "artifacts/vln_m3/m3_04e1_forensics/tools/"
                             "prefix_safe_design.py",
        },
    }
    common.write_json(OUT / "CHUNK_EXECUTION_ANALYSIS.json", payload)
    print(json.dumps({
        "status": result["status"],
        "blocked_reason": result["reason"],
        "actual_poses": len(result["actual_poses"]),
        "plan_observation_nodes": plan["observation_nodes"],
        "safe_prefix": payload["observed_chunk_02"]["safe_prefix_planned"],
        "prefix_safe_status": payload["prefix_safe_design"]["status"],
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
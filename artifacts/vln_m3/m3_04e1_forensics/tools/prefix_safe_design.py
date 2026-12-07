#!/usr/bin/env python3
"""Design-only prefix-safe chunk execution state machine for M3-04E1.

This module is intentionally NOT imported by any production executor and is
not wired into the default path.  It exists to make the proposed semantics
executable and testable offline:

  check one primitive at the current pose -> execute it -> re-capture
  -> if a primitive is blocked: stop, do not execute later primitives,
     re-observe, and return the actual prefix + blocked action for the next
     model decision.

Safety invariants encoded here:
- every primitive gets an independent check at the current pose;
- no action after BLOCKED is executed;
- stale map/observation generation aborts;
- an ACK is not completion: execution returns a measured/updated pose;
- a stop request is not measured rest: rest_observed is false unless a
  separate measured-rest callback returns true;
- the raw action list and the executed/blocked/not-executed partition are
  preserved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class PrefixSafeResult:
    status: str
    executed: list[dict[str, Any]] = field(default_factory=list)
    blocked: dict[str, Any] | None = None
    not_executed: list[dict[str, Any]] = field(default_factory=list)
    captures: list[dict[str, Any]] = field(default_factory=list)
    final_pose: Any = None
    rest_observed: bool = False
    completion_source: str = "measured_pose"
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "executed": self.executed,
            "blocked": self.blocked,
            "not_executed": self.not_executed,
            "captures": self.captures,
            "final_pose": self.final_pose,
            "rest_observed": self.rest_observed,
            "completion_source": self.completion_source,
            "reason": self.reason,
        }


def _kind(action: dict[str, Any]) -> str:
    if action.get("action_type"):
        return str(action["action_type"])
    return {0: "stop", 1: "forward", 2: "left", 3: "right"}.get(
        int(action.get("action_id", -1)), "unknown")


def run_prefix_safe(
        actions: list[dict[str, Any]], start_pose: Any, *,
        check: Callable[[dict[str, Any], Any], str | None],
        execute: Callable[[dict[str, Any], Any], Any],
        observe: Callable[[Any], dict[str, Any]],
        stop: Callable[[], None],
        check_freshness: Callable[[], str | None] | None = None,
        measure_rest: Callable[[], bool] | None = None,
        initial_capture: dict[str, Any] | None = None,
        max_primitives: int = 45) -> PrefixSafeResult:
    """Reference implementation of the proposed prefix-safe semantics."""
    result = PrefixSafeResult(status="ABORTED", final_pose=start_pose)
    pose = start_pose
    last_capture_id = (initial_capture or {}).get("capture_id")
    last_sha = (initial_capture or {}).get("sha256")
    for index, action in enumerate(actions):
        if len(result.executed) >= max_primitives:
            result.status = "BUDGET"
            result.reason = "max_primitives_reached"
            result.not_executed = actions[index:]
            stop()
            result.rest_observed = bool(measure_rest()) if measure_rest else False
            result.captures.append(observe(pose))
            result.final_pose = pose
            return result
        if check_freshness is not None:
            stale = check_freshness()
            if stale is not None:
                result.status = "STALE"
                result.reason = stale
                result.not_executed = actions[index:]
                stop()
                result.rest_observed = (bool(measure_rest())
                                        if measure_rest else False)
                result.captures.append(observe(pose))
                result.final_pose = pose
                return result
        reason = check(action, pose)
        if reason is not None:
            result.status = "BLOCKED"
            result.reason = reason
            result.blocked = {
                "action_index": index,
                "action": action,
                "pose": pose,
                "reason": reason,
            }
            result.not_executed = actions[index:]
            stop()
            result.rest_observed = bool(measure_rest()) if measure_rest else False
            capture = observe(pose)
            result.captures.append(capture)
            result.final_pose = pose
            return result
        pose = execute(action, pose)
        capture = observe(pose)
        capture_id = capture.get("capture_id")
        sha = capture.get("sha256")
        moved = _kind(action) != "stop"
        if moved and (capture_id == last_capture_id or sha == last_sha):
            result.status = "STALE"
            result.reason = "capture_unchanged_after_motion"
            result.not_executed = actions[index + 1:]
            stop()
            result.rest_observed = bool(measure_rest()) if measure_rest else False
            result.captures.append(capture)
            result.final_pose = pose
            return result
        last_capture_id, last_sha = capture_id, sha
        result.executed.append({
            "action_index": index,
            "action": action,
            "end_pose": pose,
            "capture_id": capture_id,
            "sha256": sha,
        })
        result.captures.append(capture)
        result.final_pose = pose
        if _kind(action) == "stop":
            result.status = "STOPPED"
            result.rest_observed = bool(measure_rest()) if measure_rest else False
            result.not_executed = actions[index + 1:]
            return result
    result.status = "COMPLETED"
    result.reason = "chunk_exhausted_without_stop"
    return result
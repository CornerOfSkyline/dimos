#!/usr/bin/env python3
"""CPU-only regression evidence: run the real M3-04E chunk_02 through the
opt-in prefix-safe reference executor with the real occupancy map.

No model request, no Isaac Sim, no GPU.  The surface is an in-memory
reference surface that only records set_pose/capture calls.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = ROOT / "artifacts/vln_m3/m3_04e_task30_closed_loop"
OUT = ROOT / "artifacts/vln_m3/m3_04e2_agent_supervised_vln/evidence"
sys.path.insert(0, str(ROOT / "dimos"))

from dimos.navigation.experimental.active_vln.execution_feedback import (  # noqa: E402
    ExecutionFeedback,
)
from dimos.navigation.experimental.active_vln.flash_motion import (  # noqa: E402
    GridCollisionMap,
    Pose2D,
)
from dimos.navigation.experimental.active_vln.prefix_safe_execution import (  # noqa: E402
    PrefixSafeConfig,
    PrefixSafeReferenceExecutor,
)


class _Surface:
    def __init__(self, pose: Pose2D, grid: GridCollisionMap) -> None:
        self.pose = pose
        self.grid = grid
        self.seq = 0
        self.calls: list[str] = []

    def get_pose(self) -> Pose2D:
        return self.pose

    def set_pose(self, pose: Pose2D) -> None:
        self.calls.append("set_pose")
        self.pose = pose

    def render_capture(self) -> dict:
        self.calls.append("capture")
        self.seq += 1
        return {"capture_id": f"fixture-{self.seq}",
                "sha256": f"sha-{self.seq}", "path": ""}

    @property
    def collision_map(self) -> GridCollisionMap:
        return self.grid


def main() -> int:
    chunk_path = EVIDENCE / "runs/run_01/actions/chunk_02.json"
    map_path = (EVIDENCE / "runs/run_01/isaac/map/"
                "collision_map_1.npz")
    chunk = json.loads(chunk_path.read_text())
    with np.load(map_path) as data:
        grid = GridCollisionMap(
            data["obstacle"], data["support"],
            tuple(float(v) for v in data["origin"]),
            float(data["resolution"]),
            tuple(float(v) for v in data["footprint"]), margin_m=0.01)
    start = chunk["pose_before"]
    surface = _Surface(
        Pose2D(start["x"], start["y"], math.radians(start["yaw_deg"])), grid)
    executor = PrefixSafeReferenceExecutor(
        surface, config=PrefixSafeConfig(max_primitives=45))
    result = executor.execute(
        chunk["execution_actions"], run_id="m3-04e2-fixture",
        action_chunk_id="m3-04e-chunk-02", map_revision="m3-04e-map-01",
        observation_id="m3-04e-obs-001", turn_id=2)
    feedback = ExecutionFeedback.from_prefix_safe(
        result, task_id="m3-04e2-fixture-task")
    payload = {
        "task": "M3-04E2",
        "kind": "CPU_ONLY_REFERENCE_FIXTURE",
        "source_chunk": str(chunk_path),
        "source_chunk_sha256": hashlib.sha256(
            chunk_path.read_bytes()).hexdigest(),
        "source_map": str(map_path),
        "source_map_sha256": hashlib.sha256(
            map_path.read_bytes()).hexdigest(),
        "surface_calls": list(surface.calls),
        "physical_success": False,
        "result": result.as_dict(),
        "feedback": feedback.as_dict(),
        "expected": {
            "forward_25cm": "COMPLETED",
            "turn_left_15deg": "BLOCKED",
            "forward_25cm_after": "NOT_EXECUTED",
        },
    }
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / "prefix_safe_fixture_result.json"
    out.write_text(json.dumps(payload, indent=1) + "\n")
    print(json.dumps({
        "out": str(out),
        "status": result.status,
        "executed": len(result.executed_actions),
        "blocked": result.blocked_action,
        "skipped": len(result.skipped_actions),
        "physical_success": False,
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
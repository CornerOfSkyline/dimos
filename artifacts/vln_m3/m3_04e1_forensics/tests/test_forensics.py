#!/usr/bin/env python3
"""CPU-only tests for the M3-04E1 offline forensics.

Run from the repository root with the DimOS venv:
  PYTHONPATH=dimos:artifacts/vln_m3/m3_04e1_forensics/tools \
    dimos/.venv/bin/python -m pytest \
    artifacts/vln_m3/m3_04e1_forensics/tests/test_forensics.py -q
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / "artifacts/vln_m3/m3_04e1_forensics/tools"
sys.path.insert(0, str(TOOLS))
import forensics_common as common  # noqa: E402
import prefix_safe_design as psd  # noqa: E402

from dimos.navigation.experimental.active_vln.flash_motion import (  # noqa: E402
    FlashReferenceChunkExecutor,
    FlashReferenceExecutor,
    GridCollisionMap,
    Pose2D,
    SimpleRequest,
)


def _grid():
    saved = common.load_map()
    return GridCollisionMap(
        saved["obstacle"], saved["support"], saved["origin"],
        saved["resolution"], saved["footprint"], margin_m=0.01), saved


def _chunk():
    return common.load_chunk(2)


class FakeSurface:
    def __init__(self, pose: Pose2D, grid: GridCollisionMap,
                 allow_motion: bool = True) -> None:
        self.pose = pose
        self._grid = grid
        self.allow_motion = allow_motion
        self.calls: list[str] = []
        self.seq = 0

    def get_pose(self) -> Pose2D:
        return self.pose

    def set_pose(self, pose: Pose2D) -> None:
        self.calls.append("set_pose")
        if not self.allow_motion:
            raise AssertionError("set_pose must not be called on a blocked plan")
        self.pose = pose

    def render_capture(self) -> dict:
        self.calls.append("capture")
        if not self.allow_motion:
            raise AssertionError("capture must not be called on a blocked plan")
        self.seq += 1
        return {"capture_id": f"fake-{self.seq}",
                "sha256": f"sha-{self.seq}", "path": ""}

    @property
    def collision_map(self) -> GridCollisionMap:
        return self._grid


def test_original_evidence_manifest_unchanged() -> None:
    manifest = json.loads(
        (ROOT / "artifacts/vln_m3/m3_04e1_forensics/"
                "ORIGINAL_EVIDENCE_SHA256.json").read_text())
    files = {}
    for path in sorted(common.EVIDENCE.rglob("*")):
        if path.is_file():
            rel = str(path.relative_to(ROOT))
            files[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    canonical = "\n".join(f"{k}:{v}" for k, v in sorted(files.items()))
    assert len(files) == manifest["file_count"]
    assert hashlib.sha256(canonical.encode()).hexdigest() == \
        manifest["combined_sha256"]


def test_map_rebuild_and_prim_attribution() -> None:
    attribution = json.loads(
        (ROOT / "artifacts/vln_m3/m3_04e1_forensics/"
                "usd_attribution.json").read_text())
    assert attribution["offline_rebuild"]["match"] is True
    assert attribution["offline_rebuild"]["mesh_count"] == 1343
    assert attribution["offline_rebuild"]["triangles"] == 605225
    assert attribution["offline_rebuild"]["hash"] == \
        attribution["saved_map"]["hash"]
    assert attribution["union_cell_count"] == 10
    assert attribution["attribution_prim_paths"] == [
        "/Root/Meshes/bedroom_730/bedding_0000/Meshes/bedding_0000/"
        "mesh_0001/SM_Clutter_0006_Part_0000_282"]
    cell = attribution["first_check_cells"][0]
    assert (cell["row"], cell["col"]) == (380, 389)
    assert cell["prim_paths"] == attribution["attribution_prim_paths"]


def test_blocked_pose_and_cell_exact() -> None:
    grid, saved = _grid()
    chunk = _chunk()
    blocked = [item for item in chunk["result"]["plan"]["collision_checks"]
               if item["reason"]][0]
    start, end = blocked["start"], blocked["end"]
    assert grid.pose_reason(start["x"], start["y"],
                            math.radians(start["yaw_deg"])) is None
    assert grid.pose_reason(end["x"], end["y"],
                            math.radians(end["yaw_deg"])) == \
        "occupied_footprint"
    result = common.cells_in_footprint(
        saved["obstacle"], saved["support"], saved["origin"],
        saved["resolution"], saved["footprint"], end["x"], end["y"],
        math.radians(end["yaw_deg"]), 0.01)
    assert result["reason"] == "occupied_footprint"
    assert len(result["occupied_cells"]) == 1
    cell = result["occupied_cells"][0]
    assert (cell["row"], cell["col"]) == (380, 389)
    assert abs(cell["world_xy"][0] - 2.01) < 1e-9
    assert abs(cell["world_xy"][1] - 2.31) < 1e-9
    assert abs(cell["local_xy"][0]) < 0.35
    assert 0.20 < abs(cell["local_xy"][1]) <= 0.21
    assert not result["unsupported_cells"]


def test_continuous_sweep_and_sensitivity() -> None:
    _, saved = _grid()
    chunk = _chunk()
    blocked = [item for item in chunk["result"]["plan"]["collision_checks"]
               if item["reason"]][0]
    start = blocked["start"]
    x, y = float(start["x"]), float(start["y"])
    yaw = math.radians(float(start["yaw_deg"]))
    first = common.first_blocked_yaw(
        saved["obstacle"], saved["support"], saved["origin"],
        saved["resolution"], saved["footprint"], x, y, yaw, 15.0,
        margin=0.01, step_deg=0.01)
    assert first is not None
    assert abs(first["step_deg"] - 0.70) < 0.02
    assert first["reason"] == "occupied_footprint"
    variants = {
        "margin0": (saved["footprint"], 0.0, 2.36),
        "width0.31_margin0.01": ((-0.35, 0.35, -0.155, 0.155), 0.01, 11.51),
        "width0.31_margin0": ((-0.35, 0.35, -0.155, 0.155), 0.0, 13.71),
    }
    for name, (footprint, margin, expected) in variants.items():
        got = common.first_blocked_yaw(
            saved["obstacle"], saved["support"], saved["origin"],
            saved["resolution"], footprint, x, y, yaw, 15.0,
            margin=margin, step_deg=0.01)
        assert got is not None, name
        assert abs(got["step_deg"] - expected) < 0.02, name
    clear = common.first_blocked_yaw(
        saved["obstacle"], saved["support"], saved["origin"],
        saved["resolution"], (-0.30, 0.30, -0.20, 0.20), x, y, yaw, 15.0,
        margin=0.01, step_deg=0.01)
    assert clear is None


def test_bed_bbox_contains_blocking_cell() -> None:
    attribution = json.loads(
        (ROOT / "artifacts/vln_m3/m3_04e1_forensics/"
                "usd_attribution.json").read_text())
    info = attribution["prim_info"][attribution["attribution_prim_paths"][0]]
    cell = attribution["first_check_cells"][0]["world_xy"]
    assert info["bbox_min"][0] <= cell[0] <= info["bbox_max"][0]
    assert info["bbox_min"][1] <= cell[1] <= info["bbox_max"][1]
    assert info["bbox_min"][2] <= 0.5 <= info["bbox_max"][2]
    assert attribution["sweep_union_cells"]
    for union in attribution["sweep_union_cells"]:
        assert union["prim_paths"] == attribution["attribution_prim_paths"]


def test_current_chunk_executor_is_atomic_and_preserves_raw_actions() -> None:
    grid, _ = _grid()
    chunk = _chunk()
    start = chunk["pose_before"]
    pose = Pose2D(start["x"], start["y"],
                  math.radians(start["yaw_deg"]))
    surface = FakeSurface(pose, grid, allow_motion=False)
    executor = FlashReferenceChunkExecutor(FlashReferenceExecutor(surface))
    actions = chunk["execution_actions"]
    result = executor.execute(actions, run_id="test", terminal_intent=False)
    assert result.status == "BLOCKED"
    assert result.reason == "occupied_footprint"
    assert result.actual_poses == []
    assert result.action_results == []
    assert len(result.plan.compiled.raw_actions) == 3
    assert result.plan.blocked_reason == "occupied_footprint"
    assert result.plan.observation_nodes
    assert surface.calls == []


def test_single_primitive_prefix_is_safe_but_turn_is_blocked() -> None:
    grid, _ = _grid()
    chunk = _chunk()
    start = chunk["pose_before"]
    pose = Pose2D(start["x"], start["y"],
                  math.radians(start["yaw_deg"]))
    surface = FakeSurface(pose, grid, allow_motion=True)
    executor = FlashReferenceExecutor(surface)
    forward = SimpleRequest(
        run_id="test", turn_id=1, action_index=0,
        action_id=1, action_magnitude=25.0, action_unit="cm")
    result = executor.execute(forward)
    assert result.status.value == "COMPLETED"
    assert abs(surface.pose.x - 1.661644) < 1e-5
    assert abs(surface.pose.y - 2.111144) < 1e-5
    assert abs(math.degrees(surface.pose.yaw) -
               math.degrees(math.radians(175.4597))) < 1e-3
    turn = SimpleRequest(
        run_id="test", turn_id=1, action_index=1,
        action_id=2, action_magnitude=15.0, action_unit="deg")
    blocked = executor.execute(turn)
    assert blocked.status.value == "BLOCKED"
    assert blocked.failure_reason == "occupied_footprint"


def _prefix_runner():
    grid, _ = _grid()
    chunk = _chunk()
    start = chunk["pose_before"]
    pose = Pose2D(start["x"], start["y"],
                  math.radians(start["yaw_deg"]))
    state = {"pose": pose, "stopped": 0, "seq": 0}

    def check(action, current):
        from dimos.navigation.experimental.active_vln.flash_motion import (
            ActionChunkCompiler)
        compiled = ActionChunkCompiler().compile([action], current)
        item = compiled.actions[0]
        if item.stop:
            return None
        return current and grid.swept_reason(
            (current.x, current.y), (item.end_pose.x, item.end_pose.y),
            current.yaw, item.end_pose.yaw)

    def execute(action, current):
        from dimos.navigation.experimental.active_vln.flash_motion import (
            ActionChunkCompiler)
        compiled = ActionChunkCompiler().compile([action], current)
        state["pose"] = compiled.final_pose
        return state["pose"]

    def observe(current):
        state["seq"] += 1
        return {"capture_id": f"cap-{state['seq']}",
                "sha256": f"sha-{state['seq']}",
                "pose": current.as_dict()}

    def stop():
        state["stopped"] += 1

    return state, check, execute, observe, stop


def test_prefix_safe_executes_clear_prefix_then_blocks() -> None:
    state, check, execute, observe, stop = _prefix_runner()
    chunk = _chunk()
    result = psd.run_prefix_safe(
        chunk["execution_actions"], state["pose"], check=check,
        execute=execute, observe=observe, stop=stop)
    assert result.status == "BLOCKED"
    assert result.reason == "occupied_footprint"
    assert len(result.executed) == 1
    assert result.executed[0]["action"]["magnitude"] == 25.0
    assert result.blocked["action_index"] == 1
    assert result.blocked["action"]["magnitude"] == 15.0
    assert len(result.not_executed) == 2
    assert state["stopped"] == 1
    assert result.rest_observed is False
    assert result.completion_source == "measured_pose"
    assert len(result.captures) == 2
    assert abs(result.final_pose.x - 1.661644) < 1e-5
    assert abs(result.final_pose.y - 2.111144) < 1e-5


def test_prefix_safe_stale_map_or_observation_aborts() -> None:
    state, check, execute, observe, stop = _prefix_runner()
    chunk = _chunk()
    result = psd.run_prefix_safe(
        chunk["execution_actions"], state["pose"], check=check,
        execute=execute, observe=observe, stop=stop,
        check_freshness=lambda: "map_generation_stale")
    assert result.status == "STALE"
    assert result.executed == []
    assert len(result.not_executed) == 3
    assert state["stopped"] == 1
    assert result.rest_observed is False


def test_prefix_safe_rejects_unchanged_capture_after_motion() -> None:
    state, check, execute, observe, stop = _prefix_runner()

    def stale_observe(current):
        return {"capture_id": "same", "sha256": "same"}

    chunk = _chunk()
    result = psd.run_prefix_safe(
        chunk["execution_actions"][:1], state["pose"], check=check,
        execute=execute, observe=stale_observe, stop=stop,
        initial_capture={"capture_id": "same", "sha256": "same"})
    assert result.status == "STALE"
    assert result.executed == []
    assert state["stopped"] == 1


def test_prefix_safe_stop_and_rest_measurement() -> None:
    state, check, execute, observe, stop = _prefix_runner()
    actions = [{"action_id": 1, "action_type": "forward",
                "magnitude": 25.0, "unit": "cm"},
               {"action_id": 0, "action_type": "stop",
                "magnitude": 0.0, "unit": "none"}]
    result = psd.run_prefix_safe(
        actions, state["pose"], check=check, execute=execute,
        observe=observe, stop=stop, measure_rest=lambda: True)
    assert result.status == "STOPPED"
    assert len(result.executed) == 2
    assert result.rest_observed is True
    result_no_measure = psd.run_prefix_safe(
        actions, state["pose"], check=check, execute=execute,
        observe=observe, stop=stop)
    assert result_no_measure.status == "STOPPED"
    assert result_no_measure.rest_observed is False


def test_prefix_safe_budget_preserves_not_executed() -> None:
    state, check, execute, observe, stop = _prefix_runner()
    chunk = _chunk()
    result = psd.run_prefix_safe(
        chunk["execution_actions"], state["pose"], check=check,
        execute=execute, observe=observe, stop=stop, max_primitives=1)
    assert result.status == "BUDGET"
    assert len(result.executed) == 1
    assert len(result.not_executed) == 2
    assert state["stopped"] == 1


def test_observation_alignment_and_parity() -> None:
    parity = json.loads(
        (ROOT / "artifacts/vln_m3/m3_04e1_forensics/"
                "OBSERVATION_PARITY.json").read_text())
    alignment = parity["actual"]["request_image_alignment"]
    assert all(alignment.values())
    assert parity["actual"]["prompt_tokens"] == [325, 526]
    assert parity["prompt_token_validation"]["engine_tokens_stored"] == \
        [245, 366]
    assert parity["prompt_token_validation"]["expanded_tokens_stored"] == \
        [325, 526]
    assert parity["prompt_token_validation"]["match"] is True
    assert parity["actual"]["images"]["round1"]["sha256"] != \
        parity["stored"]["trace_turn1"]["image_sha256"][0]
    assert parity["actual"]["images"]["round2"]["sha256"] != \
        parity["stored"]["trace_turn2"]["image_sha256"][1]
    assert parity["actual"]["images"]["round1"]["size_wh"] == [256, 256]
    assert parity["stored"]["trace_turn1"]["image_size"] == [256, 256]
    assert parity["stored"]["trace_turn1"]["image_grid_thw"] == [[1, 18, 18]]
    assert parity["stored"]["trace_turn2"]["image_grid_thw"] == \
        [[1, 18, 18], [1, 18, 18]]
    assert parity["model"]["identity"]["actual_converted_sha256"] == \
        parity["model"]["identity"]["expected_converted_sha256"]
    assert "version 0.33.0" in (parity["model"]["vllm_version_line"] or "")
    assert parity["camera"]["actual"]["height_m"] == 1.25
    assert parity["camera"]["actual"]["hfov_deg"] == 90.0
    assert parity["camera"]["stored"]["intrinsics"] == "UNAVAILABLE"
    assert parity["scene_context"]["blocker_prim"].endswith(
        "SM_Clutter_0006_Part_0000_282")
    assert parity["scene_context"]["bed_visible_in_forward_observations"] \
        is False
    status = {row["dimension"]: row["status"]
              for row in parity["parity_matrix"]}
    assert status["system_prompt"] == "CONSISTENT"
    assert status["task30_user_prompt"] == "CONSISTENT"
    assert status["image_count_and_order"] == "CONSISTENT"
    assert status["image_pixels"] == "DIFFERENT / PARITY_UNAVAILABLE"
    hypotheses = {row["id"]: row["judgment"]
                  for row in parity["hypotheses"]}
    assert "PRIMARY_EXPLANATION_LIKELY" in hypotheses["H3"]
    assert "NOT_SUPPORTED" in hypotheses["H6"]


def test_chunk_analysis_and_decision_deliverables() -> None:
    analysis = json.loads(
        (ROOT / "artifacts/vln_m3/m3_04e1_forensics/"
                "CHUNK_EXECUTION_ANALYSIS.json").read_text())
    assert analysis["production_changes"] == "NONE"
    assert analysis["default_execution_mode_changed"] is False
    assert analysis["prefix_safe_design"]["status"] == \
        "DESIGN_ONLY_NOT_IMPLEMENTED"
    assert analysis["observed_chunk_02"]["actual_pose_count"] == 0
    assert len(analysis["observed_chunk_02"]["raw_actions"]) == 3
    decision = json.loads(
        (ROOT / "artifacts/vln_m3/m3_04e1_forensics/"
                "ROOT_CAUSE_DECISION.json").read_text())
    assert decision["resource_usage"]["model_requests"] == 0
    assert decision["resource_usage"]["vllm_launches"] == 0
    assert decision["resource_usage"]["isaac_sim_gpu_renders"] == 0
    assert decision["answers"]["D1_is_the_blocked_chunk_a_reasonable_safety_"
                              "interception"]["answer"].startswith("YES")
    assert decision["answers"]["D5_should_prompt_inference_contract_or_"
                              "action_space_change_now"]["answer"].startswith(
        "NO")
"""Offline tests for the REWORK-02 summarizer rules (no Isaac import)."""

from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import summarize_run  # noqa: E402

STOP_CFG = {
    "linear_mps": 0.05,
    "angular_radps": 0.10,
    "settle_window_sim_s": 1.0,
    "settle_window_wall_s": 20.0,
    "confirm_steps": 5,
    "pre_cancel_linear_mps": 0.10,
    "pre_cancel_angular_radps": 0.10,
}


def _step(sim: float, applied, vxy: float, wz: float, *,
          new_commit: bool, commit_mono: float | None = None,
          commit_status: str = "applied") -> dict:
    return {
        "sim_time_s": sim,
        "wall_time_s": 1000.0 + sim,
        "measured_velocity_planar": [vxy, 0.0, wz],
        "applied_command": list(applied),
        "new_commit": new_commit,
        "commit_monotonic_s": commit_mono,
        "commit_wall_time_s": (1000.0 + sim) if commit_mono is not None else None,
        "commit_command_id": "c" if new_commit else None,
        "commit_reason": commit_status if new_commit else None,
        "commit_status": commit_status,
    }


def _steps(in_flight: bool = True, new_nonzero: bool = False) -> list[dict]:
    steps = [
        _step(0.98, [0.3, 0.0, 0.0], 0.25, 0.0, new_commit=False),
        _step(1.00, [0.3, 0.0, 0.0], 0.25, 0.0, new_commit=True,
              commit_mono=99.99),
    ]
    if in_flight:
        steps.append(_step(1.02, [0.3, 0.0, 0.0], 0.24, 0.0,
                           new_commit=False))
    if new_nonzero:
        steps.append(_step(1.10, [0.2, 0.0, 0.0], 0.18, 0.0,
                           new_commit=True, commit_mono=100.06))
    steps.append(_step(1.04, [0.0, 0.0, 0.0], 0.16, 0.0,
                       new_commit=True, commit_mono=100.05,
                       commit_status="zero_committed"))
    for index in range(6):
        sim = 1.06 + 0.02 * index
        steps.append(_step(sim, [0.0, 0.0, 0.0],
                           0.03 if index < 4 else 0.0, 0.0,
                           new_commit=False))
    return steps


def test_settle_reports_in_flight_without_misclassifying_it() -> None:
    event = {"sim_time_s": 1.00, "wall_time_s": 1001.0,
             "monotonic_s": 100.0}
    result = summarize_run._settle(
        _steps(), event, STOP_CFG,
        min_pre_linear=STOP_CFG["pre_cancel_linear_mps"])
    assert result["passed"] is True
    assert result["in_flight_physics_step_count"] == 1
    assert result["post_invalidation_nonzero_targets"] == 0
    assert result["commit_telemetry_complete"] is True
    assert result["zero_commit_latency_sim_s"] == pytest.approx(0.04)
    # The in-flight step is visible in the raw report.
    assert result["in_flight_physics_steps"][0]["sim_time_s"] == 1.02
    assert result["held_target_step_count"] == 1
    assert result["pre_invalidation_commit_step_count"] == 0


def test_settle_reports_pre_invalidation_commit_after_invalidation() -> None:
    """A target committed before invalidation can complete a step later."""
    event = {"sim_time_s": 1.00, "wall_time_s": 1001.0,
             "monotonic_s": 100.0}
    steps = _steps()
    precommitted = steps[2]
    assert precommitted["sim_time_s"] == 1.02
    precommitted["new_commit"] = True
    precommitted["commit_monotonic_s"] = 99.995
    precommitted["commit_command_id"] = "c-pre"
    precommitted["commit_reason"] = "applied"
    result = summarize_run._settle(
        steps, event, STOP_CFG,
        min_pre_linear=STOP_CFG["pre_cancel_linear_mps"])
    assert result["passed"] is True
    assert result["pre_invalidation_commit_step_count"] == 1
    assert result["held_target_step_count"] == 0
    assert result["in_flight_physics_step_count"] == 1
    row = result["pre_invalidation_commit_steps"][0]
    assert row["category"] == (
        "pre_invalidation_commit_completed_after_invalidation")
    assert row["sim_time_s"] == 1.02
    assert row["applied_command"] == [0.3, 0.0, 0.0]
    assert result["post_invalidation_nonzero_targets"] == 0


def test_settle_rejects_new_nonzero_commit_after_invalidation() -> None:
    event = {"sim_time_s": 1.00, "wall_time_s": 1001.0,
             "monotonic_s": 100.0}
    result = summarize_run._settle(
        _steps(new_nonzero=True), event, STOP_CFG,
        min_pre_linear=STOP_CFG["pre_cancel_linear_mps"])
    assert result["passed"] is False
    assert result["post_invalidation_nonzero_targets"] == 1
    assert result["new_nonzero_commits"][0]["sim_time_s"] == 1.10


def test_settle_ignores_later_scenarios_outside_the_window() -> None:
    event = {"sim_time_s": 1.00, "wall_time_s": 1001.0,
             "monotonic_s": 100.0}
    steps = _steps()
    steps.append(_step(2.50, [0.2, 0.0, 0.0], 0.20, 0.0,
                       new_commit=True, commit_mono=100.60))
    result = summarize_run._settle(
        steps, event, STOP_CFG,
        min_pre_linear=STOP_CFG["pre_cancel_linear_mps"])
    assert result["passed"] is True
    assert result["post_invalidation_nonzero_targets"] == 0
    assert result["in_flight_physics_step_count"] == 1


def test_settle_requires_a_zero_commit() -> None:
    event = {"sim_time_s": 1.00, "wall_time_s": 1001.0,
             "monotonic_s": 100.0}
    steps = [step for step in _steps()
             if step["commit_reason"] != "zero_committed"]
    result = summarize_run._settle(
        steps, event, STOP_CFG,
        min_pre_linear=STOP_CFG["pre_cancel_linear_mps"])
    assert result["passed"] is False
    assert result["reason"] == "no_zero_commit_after_invalidation"


FIDUCIAL_CFG = {
    "validation_phases": ["stand", "forward"],
    "safe_margin_px": 5.0,
    "min_samples_per_fiducial": 20,
    "min_detection_coverage": 0.85,
    "max_median_error_px": 10.0,
    "max_p95_error_px": 20.0,
}
CAMERA_INFO = {"width": 320, "height": 240,
               "fiducials": [{"name": "red"}, {"name": "blue"}]}


def _image(phase: str, error: float | None, u: float = 100.0,
           v: float = 100.0) -> dict:
    detected = {"u": u + (error or 0.0), "v": v, "area": 100} if error is not None else None
    return {
        "phase": phase,
        "fiducials": [
            {"name": "red", "projected": {"visible": True, "u": u, "v": v},
             "detected": detected, "error_px": error},
            {"name": "blue", "projected": {"visible": True, "u": u + 20,
                                           "v": v + 10},
             "detected": {"u": u + 20, "v": v + 10, "area": 100},
             "error_px": 0.5},
        ],
    }


def test_fiducial_rule_rejects_single_good_frame() -> None:
    images = [_image("stand", 1.0)] + [_image("stand", None)
                                       for _ in range(99)]
    result = summarize_run._fiducial_acceptance(
        images, FIDUCIAL_CFG, CAMERA_INFO)
    assert result["passed"] is False
    assert result["per_fiducial"]["red"]["coverage"] < 0.85


def test_fiducial_rule_accepts_statistically_consistent_projection() -> None:
    images = [_image("stand", 2.0 + (index % 3))
              for index in range(30)]
    images += [_image("forward", 2.0) for _ in range(20)]
    result = summarize_run._fiducial_acceptance(
        images, FIDUCIAL_CFG, CAMERA_INFO)
    assert result["passed"] is True
    red = result["per_fiducial"]["red"]
    assert red["eligible"] == 50
    assert red["coverage"] == 1.0
    assert red["median_error_px"] <= 10.0
    assert red["p95_error_px"] <= 20.0


def test_fiducial_rule_reports_excluded_frames() -> None:
    images = [_image("stand", 2.0) for _ in range(25)]
    images.append(_image("turn", 2.0))
    images.append(_image("stand", None, u=100.0))  # inside, missed
    images.append(_image("stand", 2.0, u=2.0))     # outside red's safe margin
    result = summarize_run._fiducial_acceptance(
        images, FIDUCIAL_CFG, CAMERA_INFO)
    assert result["excluded"]["phase_not_used"] == 1
    assert result["excluded"]["outside_safe_margin"] >= 1
    # The eligible/missed frame still counts against red coverage.
    assert result["per_fiducial"]["red"]["eligible"] == 26
    assert result["per_fiducial"]["red"]["detected"] == 25

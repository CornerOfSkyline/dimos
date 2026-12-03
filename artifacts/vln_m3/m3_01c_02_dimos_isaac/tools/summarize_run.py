"""Summarize REWORK-02 evidence and evaluate predeclared acceptance criteria.

Physical stop acceptance uses the Isaac server's per-control-step measured
linear/angular velocity and simulation time.  Wall-clock latency is reported
separately.  Any failed required criterion makes this script exit nonzero;
the report generator must not turn that into a pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import pathlib
from typing import Any


def _sha256(path: pathlib.Path) -> str | None:
    if not path.exists():
        return None
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_jsonl(path: pathlib.Path) -> list[dict[str, Any]]:
    rows = []
    if not path.exists():
        return rows
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _settle(steps: list[dict[str, Any]], event: dict[str, Any],
            cfg: dict[str, Any], *, min_pre_linear: float = 0.0,
            min_pre_angular: float = 0.0) -> dict[str, Any]:
    """Judge invalidation -> zero commit -> settle from actual commits.

    The scan starts at the invalidation event, not at the zero commit.  A
    step that still carries the previously committed nonzero target is an
    already-in-flight physics step (``new_commit == false``); it is reported
    separately and is not counted as a new command commit.  Only a
    ``new_commit`` whose monotonic commit time is at/after the invalidation
    time is a post-invalidation commit, and a nonzero one fails acceptance.
    """
    linear = cfg["linear_mps"]
    angular = cfg["angular_radps"]
    window = cfg["settle_window_sim_s"]
    wall_window = cfg["settle_window_wall_s"]
    confirm = int(cfg["confirm_steps"])
    req_sim = float(event.get("sim_time_s") or 0.0)
    req_wall = float(event.get("wall_time_s") or 0.0)
    req_mono = event.get("monotonic_s")
    if req_mono is None:
        req_mono = event.get("clock")
    req_mono = float(req_mono) if req_mono is not None else None

    # Pre-invalidation measured speed: the last completed step at/before the
    # event, not the step before the later zero commit.
    previous = None
    for step in steps:
        if float(step["sim_time_s"]) <= req_sim + 1e-9:
            previous = step
        else:
            break
    previous_twist = ((previous or {}).get("measured_velocity_planar")
                      or [0.0, 0.0, 0.0])
    pre_linear = math.hypot(float(previous_twist[0]),
                            float(previous_twist[1]))
    pre_angular = abs(float(previous_twist[2]))
    precondition_passed = (
        pre_linear >= min_pre_linear - 1e-9
        and pre_angular >= min_pre_angular - 1e-9)

    telemetry_complete = True
    in_flight: list[dict[str, Any]] = []
    held_target_steps: list[dict[str, Any]] = []
    pre_invalidation_commit_steps: list[dict[str, Any]] = []
    new_nonzero_commits: list[dict[str, Any]] = []
    zero_step = None
    zero_index = None
    window_end = req_sim + window
    for step_index, step in enumerate(steps):
        sim = float(step["sim_time_s"])
        if sim < req_sim - 1e-9:
            continue
        if sim > window_end + 1e-9:
            break  # later fresh scenarios are outside this invalidation
        if "new_commit" not in step:
            telemetry_complete = False
            continue
        applied = step.get("applied_command") or [0.0, 0.0, 0.0]
        nonzero = any(abs(float(value)) > 1e-9 for value in applied)
        if not step.get("new_commit"):
            if nonzero and sim > req_sim + 1e-9:
                last = step.get("last_commit_event") or {}
                row = {
                    "category": "held_target",
                    "sim_time_s": sim,
                    "applied_command": list(applied),
                    "held_from_command_id": last.get("command_id"),
                    "held_from_commit_monotonic_s": last.get(
                        "commit_monotonic_s"),
                }
                held_target_steps.append(row)
                in_flight.append(row)
            continue
        commit_mono = step.get("commit_monotonic_s")
        if commit_mono is None:
            telemetry_complete = False
            continue
        commit_mono = float(commit_mono)
        if req_mono is not None and commit_mono < req_mono - 1e-9:
            # The target was committed before invalidation; if its physics
            # step is recorded after the invalidation it is still an
            # already-in-flight physical effect and must be disclosed.
            if nonzero and sim > req_sim + 1e-9:
                row = {
                    "category": ("pre_invalidation_commit_completed_after_"
                                 "invalidation"),
                    "sim_time_s": sim,
                    "applied_command": list(applied),
                    "command_id": step.get("commit_command_id"),
                    "commit_monotonic_s": commit_mono,
                }
                pre_invalidation_commit_steps.append(row)
                in_flight.append(row)
            continue
        if nonzero:
            new_nonzero_commits.append({
                "category": "new_nonzero_commit_after_invalidation",
                "sim_time_s": sim,
                "applied_command": list(applied),
                "command_id": step.get("commit_command_id"),
                "commit_monotonic_s": commit_mono,
            })
        elif zero_step is None:
            zero_step = step
            zero_index = step_index
    if zero_step is None:
        return {
            "passed": False,
            "reason": ("missing_commit_telemetry" if not telemetry_complete
                       else "no_zero_commit_after_invalidation"),
            "request_sim_time_s": req_sim,
            "in_flight_physics_steps": in_flight,
            "in_flight_physics_step_count": len(in_flight),
            "held_target_steps": held_target_steps,
            "held_target_step_count": len(held_target_steps),
            "pre_invalidation_commit_steps": pre_invalidation_commit_steps,
            "pre_invalidation_commit_step_count": len(
                pre_invalidation_commit_steps),
            "new_nonzero_commits": new_nonzero_commits,
            "pre_invalidation_linear_mps": pre_linear,
            "pre_invalidation_angular_radps": pre_angular,
        }
    zero_sim = float(zero_step["sim_time_s"])
    zero_wall = float(zero_step.get("commit_wall_time_s")
                      or zero_step.get("wall_time_s") or 0.0)
    zero_mono = float(zero_step.get("commit_monotonic_s"))
    assert zero_index is not None
    settle_index = None
    for index in range(zero_index, len(steps)):
        window_rows = steps[index:index + confirm]
        if len(window_rows) < confirm:
            break
        if float(window_rows[-1]["sim_time_s"]) - req_sim > window + 1e-9:
            break
        if all(
            math.hypot(
                float(row["measured_velocity_planar"][0]),
                float(row["measured_velocity_planar"][1]),
            ) <= linear
            and abs(float(row["measured_velocity_planar"][2])) <= angular
            for row in window_rows
        ):
            settle_index = index
            break
    if settle_index is None:
        return {
            "passed": False,
            "reason": ("missing_commit_telemetry" if not telemetry_complete
                       else "no_stable_settle_window"),
            "request_sim_time_s": req_sim,
            "zero_commit_sim_s": zero_sim,
            "in_flight_physics_steps": in_flight,
            "in_flight_physics_step_count": len(in_flight),
            "held_target_steps": held_target_steps,
            "held_target_step_count": len(held_target_steps),
            "pre_invalidation_commit_steps": pre_invalidation_commit_steps,
            "pre_invalidation_commit_step_count": len(
                pre_invalidation_commit_steps),
            "new_nonzero_commits": new_nonzero_commits,
            "pre_invalidation_linear_mps": pre_linear,
            "pre_invalidation_angular_radps": pre_angular,
        }
    settle_sim = float(steps[settle_index]["sim_time_s"])
    settle_wall = float(steps[settle_index]["wall_time_s"])
    window_end_sim = min(settle_sim + window, req_sim + window)
    after = [row for row in steps
             if settle_sim - 1e-9 <= float(row["sim_time_s"])
             <= window_end_sim + 1e-9]
    max_linear = max((math.hypot(
        float(row["measured_velocity_planar"][0]),
        float(row["measured_velocity_planar"][1])) for row in after),
        default=0.0)
    max_angular = max((abs(float(row["measured_velocity_planar"][2]))
                       for row in after), default=0.0)
    settle_latency_sim = settle_sim - req_sim
    settle_latency_wall = settle_wall - req_wall
    zero_commit_latency_sim = zero_sim - req_sim
    zero_commit_latency_wall = zero_wall - req_wall if zero_wall else None
    passed = (telemetry_complete
              and precondition_passed
              and not new_nonzero_commits
              and settle_latency_sim <= window + 1e-9
              and settle_latency_wall <= wall_window + 1e-9)
    return {
        "passed": bool(passed),
        "request_sim_time_s": req_sim,
        "request_monotonic_s": req_mono,
        "zero_commit_sim_s": zero_sim,
        "zero_commit_monotonic_s": zero_mono,
        "zero_commit_latency_sim_s": zero_commit_latency_sim,
        "zero_commit_latency_wall_s": zero_commit_latency_wall,
        "settle_sim_time_s": settle_sim,
        "settle_latency_sim_s": settle_latency_sim,
        "settle_latency_wall_s": settle_latency_wall,
        "max_linear_after_settle_mps": max_linear,
        "max_angular_after_settle_radps": max_angular,
        "in_flight_physics_steps": in_flight,
        "in_flight_physics_step_count": len(in_flight),
        "held_target_steps": held_target_steps,
        "held_target_step_count": len(held_target_steps),
        "pre_invalidation_commit_steps": pre_invalidation_commit_steps,
        "pre_invalidation_commit_step_count": len(
            pre_invalidation_commit_steps),
        "new_nonzero_commits": new_nonzero_commits,
        "post_invalidation_nonzero_targets": len(new_nonzero_commits),
        "commit_telemetry_complete": telemetry_complete,
        "pre_invalidation_linear_mps": pre_linear,
        "pre_invalidation_angular_radps": pre_angular,
        "precondition": {
            "min_linear_mps": min_pre_linear,
            "min_angular_radps": min_pre_angular,
            "passed": bool(precondition_passed),
        },
        "rule": {
            "linear_mps": linear, "angular_radps": angular,
            "settle_window_sim_s": window,
            "settle_window_wall_s": wall_window,
            "confirm_steps": confirm,
        },
    }


def _percentile(sorted_values: list[float], fraction: float) -> float | None:
    if not sorted_values:
        return None
    index = min(len(sorted_values) - 1,
                max(0, math.ceil(fraction * len(sorted_values)) - 1))
    return sorted_values[index]


def _fiducial_acceptance(images: list[dict[str, Any]],
                         cfg: dict[str, Any],
                         camera_info: dict[str, Any]) -> dict[str, Any]:
    """Predeclared robust camera-geometry rule over known fiducials.

    Eligibility is explicit: only the declared validation phases are used;
    within them a marker must project in front of the camera and inside a
    safety margin.  Frames outside those conditions are reported by reason,
    not silently dropped.  A marker passes only with sufficient eligible
    samples, detection coverage, and median/p95 projection error.
    """
    phases = set(cfg["validation_phases"])
    margin = float(cfg["safe_margin_px"])
    width = int(camera_info.get("width") or 0)
    height = int(camera_info.get("height") or 0)
    names = [item["name"] for item in (camera_info.get("fiducials") or [])]
    per = {name: {"eligible": 0, "detected": 0, "errors": []}
           for name in names}
    excluded = {"phase_not_used": 0, "no_projection": 0,
                "behind_camera": 0, "outside_safe_margin": 0,
                "no_calibration": 0}
    for image in images:
        if image.get("phase") not in phases:
            excluded["phase_not_used"] += 1
            continue
        if not width or not height:
            excluded["no_calibration"] += 1
            continue
        for entry in image.get("fiducials") or []:
            name = entry.get("name")
            if name not in per:
                continue
            projected = entry.get("projected") or {}
            if not projected:
                excluded["no_projection"] += 1
                continue
            if not projected.get("visible"):
                excluded["behind_camera"] += 1
                continue
            u = projected.get("u")
            v = projected.get("v")
            if (u is None or v is None
                    or not (margin <= float(u) <= width - 1 - margin)
                    or not (margin <= float(v) <= height - 1 - margin)):
                excluded["outside_safe_margin"] += 1
                continue
            stats = per[name]
            stats["eligible"] += 1
            if entry.get("detected"):
                stats["detected"] += 1
                if entry.get("error_px") is not None:
                    stats["errors"].append(float(entry["error_px"]))
    result: dict[str, Any] = {
        "phases": sorted(phases),
        "safe_margin_px": margin,
        "excluded": excluded,
        "per_fiducial": {},
        "passed": True,
    }
    if not per:
        result["passed"] = False
        result["reason"] = "no_fiducial_definitions"
        return result
    for name, stats in per.items():
        errors = sorted(stats["errors"])
        coverage = (stats["detected"] / stats["eligible"]
                    if stats["eligible"] else 0.0)
        median = _percentile(errors, 0.5)
        p95 = _percentile(errors, 0.95)
        maximum = errors[-1] if errors else None
        ok = (stats["eligible"] >= int(cfg["min_samples_per_fiducial"])
              and coverage >= float(cfg["min_detection_coverage"])
              and median is not None
              and median <= float(cfg["max_median_error_px"])
              and p95 is not None
              and p95 <= float(cfg["max_p95_error_px"]))
        result["per_fiducial"][name] = {
            "eligible": stats["eligible"],
            "detected": stats["detected"],
            "coverage": coverage,
            "median_error_px": median,
            "p95_error_px": p95,
            "max_error_px": maximum,
            "passed": bool(ok),
        }
        result["passed"] = bool(result["passed"] and ok)
    return result


def _scenario_events(events: list[dict[str, Any]],
                     reasons: list[str]) -> list[dict[str, Any]]:
    """First invalidation per required reason is the scenario event.

    A later administrative zero with the same reason (for example the final
    disconnect during shutdown) is not part of the measured scenario.
    """
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for event in events:
        reason = event.get("reason")
        if reason in reasons and reason not in seen:
            out.append(event)
            seen.add(reason)
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--acceptance", default=str(
        pathlib.Path(__file__).resolve().parents[1] / "acceptance_config.json"))
    parser.add_argument("--summary", default=None)
    args = parser.parse_args()
    out = pathlib.Path(args.out).resolve()
    acceptance = json.loads(pathlib.Path(args.acceptance).read_text())
    campaign = json.loads((out / "campaign.json").read_text())
    stop_cfg = acceptance["stop"]
    report: dict[str, Any] = {
        "task": "M3-01C-02-REWORK-02",
        "acceptance_config_sha256": _sha256(pathlib.Path(args.acceptance)),
        "acceptance_config": acceptance,
        "sessions": {},
        "criteria": {},
    }
    all_passed = True

    required_reasons = {
        "campaign_a": ["command_ttl_expired", "lease_expired"],
        "cancel_motion": ["stop"],
        "cancel_turn": ["stop"],
        "disconnect": ["disconnect"],
    }
    for mode in campaign.get("modes", []):
        session = campaign["sessions"].get(mode, {})
        server_dir = out / mode / "server"
        client_dir = out / mode / "client"
        steps = _load_jsonl(server_dir / "server_steps.jsonl")
        server = {}
        if (server_dir / "server_record.json").exists():
            server = json.loads((server_dir / "server_record.json").read_text())
        zero_events = []
        if (server_dir / "server_zero_events.json").exists():
            zero_events = json.loads(
                (server_dir / "server_zero_events.json").read_text())
        client = {}
        if (client_dir / "client_record.json").exists():
            client = json.loads((client_dir / "client_record.json").read_text())
        server_obs = _load_jsonl(server_dir / "server_observations.jsonl")
        client_images = _load_jsonl(client_dir / "images.jsonl")
        obs_sha = {int(item["seq"]): item["rgb_sha256"]
                   for item in server_obs}
        matched_pairs = [
            (int(image["obs_seq"]), image["sha256"],
             obs_sha.get(int(image["obs_seq"])))
            for image in client_images
            if image.get("obs_seq") is not None
            and int(image["obs_seq"]) in obs_sha
        ]
        identity_mismatches = sum(1 for _seq, client_sha, server_sha
                                  in matched_pairs if client_sha != server_sha)
        events = _scenario_events(zero_events,
                                  required_reasons.get(mode, []))
        stop_results = []
        for event in events:
            if mode == "cancel_turn" and event.get("reason") == "stop":
                stop_results.append(_settle(
                    steps, event, stop_cfg,
                    min_pre_angular=stop_cfg["pre_cancel_angular_radps"]))
            else:
                stop_results.append(_settle(
                    steps, event, stop_cfg,
                    min_pre_linear=stop_cfg["pre_cancel_linear_mps"]))
        session_result = {
            "orchestration": session,
            "client_exit": session.get("client_exit"),
            "server_exit": session.get("server_exit"),
            "socket_removed": session.get("socket_removed"),
            "step_records": len(steps),
            "zero_events": zero_events,
            "stop_results": stop_results,
            "client_failures": client.get("failures"),
            "landmark_summary": client.get("landmark_summary"),
            "camera_checks": client.get("camera_checks"),
            "camera_info": client.get("camera_info"),
            "front_video": client.get("video"),
            "front_video_frames": client.get("video_frames"),
            "demo_video": server.get("demo_video"),
            "server_backend": server.get("backend"),
            "server_fatal_error": server.get("fatal_error"),
            "server_shutdown_errors": server.get("shutdown_errors"),
            "server_exit_ok": server.get("exit_ok"),
            "asset_verification": server.get("asset_verification"),
            "capture_failures": (server.get("backend") or {}).get(
                "capture_failures"),
            "camera_identity_pairs": len(matched_pairs),
            "camera_identity_mismatches": identity_mismatches,
        }
        required = required_reasons.get(mode, [])
        observed_reasons = {event.get("reason") for event in events}
        checks = {
            "orchestration_clean": bool(
                session.get("client_exit") == 0
                and session.get("server_exit") == 0
                and session.get("socket_removed")),
            "client_no_failures": not client.get("failures"),
            "required_events_present": all(
                reason in observed_reasons for reason in required),
            "stop_settled": bool(stop_results)
            and all(result.get("passed") for result in stop_results),
            "server_exit_ok": bool(server.get("exit_ok")),
            "no_capture_failures": (server.get("backend") or {}).get(
                "capture_failures", 1) == 0,
            "front_video_present": bool(client.get("video"))
            and (client.get("video_frames") or 0) > 0,
            "camera_capture_identity": (
                len(matched_pairs) >= 10 and identity_mismatches == 0),
        }
        if mode == "campaign_a":
            camera_info = dict(client.get("camera_info") or {})
            camera_info["fiducials"] = client.get("fiducials") or []
            geometry = _fiducial_acceptance(
                client_images, acceptance["camera"], camera_info)
            session_result["camera_geometry"] = geometry
            checks["camera_geometry"] = bool(geometry.get("passed"))
            checks["front_motion_change"] = bool(
                (client.get("camera_checks") or {}).get("motion_passed"))
            checks["front_turn_change"] = bool(
                (client.get("camera_checks") or {}).get("turn_passed"))
        if mode == "cancel_turn":
            checks["front_turn_change"] = bool(
                (client.get("camera_checks") or {}).get("turn_passed"))
        if mode in ("cancel_motion", "disconnect"):
            checks["front_motion_change"] = bool(
                (client.get("camera_checks") or {}).get("motion_passed"))
        session_result["checks"] = checks
        session_result["passed"] = all(checks.values())
        all_passed = all_passed and session_result["passed"]
        report["sessions"][mode] = session_result

    campaign_a = report["sessions"].get("campaign_a", {})
    server_a = campaign_a.get("asset_verification") or {}
    camera_mount = ((campaign_a.get("server_backend") or {}).get(
        "camera_mount") or {})
    axis = camera_mount.get("optical_axis_base")
    global_checks = {
        "all_sessions_present": set(campaign.get("modes", [])) == {
            "campaign_a", "cancel_motion", "cancel_turn", "disconnect"},
        "asset_verified": bool(server_a.get("ok")),
        "calibration_from_isaac": (
            (campaign_a.get("server_backend") or {}).get(
                "calibration_source") == "isaac_camera_data"),
        "camera_axis_forward": bool(axis) and float(axis[0]) > 0.98,
        "all_required_stop_scenarios": all(
            report["sessions"].get(mode, {}).get("checks", {}).get(
                "stop_settled", False)
            for mode in ("campaign_a", "cancel_motion", "cancel_turn",
                         "disconnect")),
    }
    report["global_checks"] = global_checks
    all_passed = all_passed and all(global_checks.values())
    report["acceptance_passed"] = bool(all_passed)
    report["campaign_clean"] = bool(
        campaign.get("all_sessions_clean") and all_passed)
    summary_path = pathlib.Path(args.summary) if args.summary else (
        out / "summary.json")
    summary_path.write_text(json.dumps(report, indent=2) + "\n",
                            encoding="utf-8")
    print(json.dumps({
        "acceptance_passed": report["acceptance_passed"],
        "sessions": {mode: {
            "passed": data["passed"],
            "checks": data["checks"],
            "stop_results": [
                {key: value for key, value in result.items() if key != "rule"}
                for result in data["stop_results"]],
        } for mode, data in report["sessions"].items()},
        "global_checks": global_checks,
    }, indent=2))
    return 0 if report["acceptance_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

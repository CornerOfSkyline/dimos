"""Summarize REWORK-01 evidence and evaluate predeclared acceptance criteria.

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
    """Find the first stable below-threshold window after a zero request."""
    linear = cfg["linear_mps"]
    angular = cfg["angular_radps"]
    window = cfg["settle_window_sim_s"]
    wall_window = cfg["settle_window_wall_s"]
    confirm = int(cfg["confirm_steps"])
    req_sim = float(event.get("sim_time_s") or 0.0)
    req_wall = float(event.get("wall_time_s") or 0.0)
    zero_index = None
    for index, step in enumerate(steps):
        if float(step["sim_time_s"]) < req_sim - 1e-9:
            continue
        applied = step.get("applied_command") or [1.0, 0.0, 0.0]
        if all(abs(float(v)) < 1e-9 for v in applied):
            zero_index = index
            break
    if zero_index is None:
        return {"passed": False, "reason": "no_zero_commit_after_request",
                "request_sim_time_s": req_sim}
    zero_sim = float(steps[zero_index]["sim_time_s"])
    previous = steps[zero_index - 1] if zero_index > 0 else None
    previous_twist = ((previous or {}).get("measured_velocity_planar")
                      or [0.0, 0.0, 0.0])
    pre_linear = math.hypot(float(previous_twist[0]),
                            float(previous_twist[1]))
    pre_angular = abs(float(previous_twist[2]))
    precondition_passed = (
        pre_linear >= min_pre_linear - 1e-9
        and pre_angular >= min_pre_angular - 1e-9)
    settle_index = None
    for index in range(zero_index, len(steps)):
        window_rows = steps[index:index + confirm]
        if len(window_rows) < confirm:
            break
        if float(window_rows[-1]["sim_time_s"]) - zero_sim > window + 1e-9:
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
        return {"passed": False, "reason": "no_stable_settle_window",
                "request_sim_time_s": req_sim, "zero_commit_sim_s": zero_sim}
    settle_sim = float(steps[settle_index]["sim_time_s"])
    settle_wall = float(steps[settle_index]["wall_time_s"])
    window_end_sim = min(settle_sim + window, zero_sim + window)
    after = [row for row in steps
             if settle_sim - 1e-9 <= float(row["sim_time_s"])
             <= window_end_sim + 1e-9]
    # Only the declared settle window after this invalidation is in scope;
    # a later fresh authorized scenario legitimately sends new commands.
    nonzero_after = [
        row for row in steps
        if zero_sim - 1e-9 <= float(row["sim_time_s"])
        <= zero_sim + window + 1e-9
        and any(abs(float(v)) > 1e-9
                for v in (row.get("applied_command") or [0.0, 0.0, 0.0]))
    ]
    max_linear = max((math.hypot(
        float(row["measured_velocity_planar"][0]),
        float(row["measured_velocity_planar"][1])) for row in after),
        default=0.0)
    max_angular = max((abs(float(row["measured_velocity_planar"][2]))
                       for row in after), default=0.0)
    linear_latency = settle_sim - req_sim
    wall_latency = settle_wall - req_wall
    passed = (precondition_passed
              and linear_latency <= window + 1e-9
              and wall_latency <= wall_window + 1e-9
              and not nonzero_after)
    return {
        "passed": bool(passed),
        "request_sim_time_s": req_sim,
        "zero_commit_sim_s": zero_sim,
        "settle_sim_time_s": settle_sim,
        "settle_latency_sim_s": linear_latency,
        "settle_latency_wall_s": wall_latency,
        "max_linear_after_settle_mps": max_linear,
        "max_angular_after_settle_radps": max_angular,
        "post_invalidation_nonzero_targets": len(nonzero_after),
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
        "task": "M3-01C-02-REWORK-01",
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
            checks["landmark_projection"] = bool(
                (client.get("landmark_summary") or {}).get("passed"))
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

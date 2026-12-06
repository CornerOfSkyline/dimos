#!/usr/bin/env python3
"""Summarize the M3-04B-LIVE 12 cases and the live camera metadata check."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path


def yaw_of(quat: list[float]) -> float:
    x, y, z, w = (float(v) for v in quat)
    return math.atan2(2.0 * (w * z + x * y),
                      1.0 - 2.0 * (y * y + z * z))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True)
    args = parser.parse_args()
    live = Path(args.live)
    index = json.loads((live / "runs" / "index.json").read_text())
    plan = json.loads((live / "cases.json").read_text())
    cases = {case["id"]: case for case in plan["cases"]}
    frame_ids = ("v1_low_narrow", "v2_low_wide", "v3_high_narrow",
                 "v4_high_wide", "d5_left", "d5_right")
    frames = {name: json.loads((live / "frames" / f"{name}.json").read_text())
              for name in frame_ids}
    results = []
    for result in index["results"]:
        case = cases[result["id"]]
        frame = frames[case["frame_id"]]
        evaluation = result.get("evaluation") or {}
        projection = frame["diagnostics"]["projections"].get(
            case["target_name"], {})
        results.append({
            "id": result["id"],
            "group": case["group"],
            "frame": case["frame_id"],
            "height_m": frame["diagnostics"]["requested"]["height_m"],
            "hfov_deg": frame["diagnostics"]["requested"]["hfov_deg"],
            "yaw_deg": frame["diagnostics"]["requested"]["yaw_deg"],
            "preprocessing": case["preprocessing"],
            "prompt": case["prompt"],
            "instruction": case["instruction"],
            "target": case["target_name"],
            "target_visible": bool(projection.get("visible")),
            "target_bearing_image_deg": projection.get("bearing_deg"),
            "target_projection_px": [projection.get("u"),
                                     projection.get("v")],
            "request_sha256": result.get("request_sha256"),
            "raw_response": result.get("response"),
            "finish_reason": result.get("finish_reason"),
            "used_parser": result.get("used_parser"),
            "strict_parse_error": result.get("strict_parse_error"),
            "actions": evaluation.get("actions"),
            "first_action": evaluation.get("first_action"),
            "action_count": evaluation.get("action_count"),
            "stop_emitted": evaluation.get("stop_emitted"),
            "forward_distance_cm": evaluation.get("forward_distance_cm"),
            "net_rotation_deg": evaluation.get("net_rotation_deg"),
            "cumulative_abs_rotation_deg": evaluation.get(
                "cumulative_abs_rotation_deg"),
            "target_bearing_before_deg": evaluation.get(
                "target_bearing_before_deg"),
            "target_bearing_after_ideal_deg": evaluation.get(
                "target_bearing_after_ideal_deg"),
            "target_distance_before_m": evaluation.get(
                "target_distance_before_m"),
            "target_distance_after_ideal_m": evaluation.get(
                "target_distance_after_ideal_m"),
            "distance_delta_m": evaluation.get("distance_delta_m"),
            "overshoot": evaluation.get("overshoot"),
            "compile_error": evaluation.get("compile_error"),
            "latency_s": result.get("latency_s"),
            "status": result.get("status"),
            "error": result.get("error"),
        })

    camera = []
    for name in frame_ids:
        frame = frames[name]
        diag = frame["diagnostics"]
        capture = frame["capture"]
        sensor_t = diag["sensor_tf"]["translation"]
        rigid_t = diag["rigid_tf"]["translation"]
        dt = math.sqrt(sum((a - b) ** 2 for a, b in zip(sensor_t, rigid_t, strict=False)))
        sq = sum((a - b) ** 2 for a, b in
                 zip(diag["sensor_tf"]["rotation"], diag["rigid_tf"]["rotation"], strict=False))
        dq = math.degrees(2.0 * math.acos(max(-1.0, min(
            1.0, 1.0 - sq / 2.0))))
        pose = capture["pose"]
        base = pose["position"]
        yaw = yaw_of(pose["orientation"])
        mount_t = rigid_t
        c, s = math.cos(yaw), math.sin(yaw)
        expected = [base[0] + c * mount_t[0] - s * mount_t[1],
                    base[1] + s * mount_t[0] + c * mount_t[1],
                    base[2] + mount_t[2]]
        usd = diag["usd_camera_world"]["translation"]
        usd_delta = math.sqrt(sum((a - b) ** 2 for a, b in
                                  zip(usd, expected, strict=False)))
        camera.append({
            "frame": name,
            "requested": diag["requested"],
            "base_z_m": diag["base_z_m"],
            "camera_world_height_m": base[2] + mount_t[2],
            "focal_length_mm": diag["focal_length_mm"],
            "hfov_deg": 2.0 * math.degrees(math.atan(
                diag["intrinsics"]["width"]
                / (2.0 * diag["intrinsics"]["fx"]))),
            "sensor_tf": diag["sensor_tf"],
            "rigid_tf": diag["rigid_tf"],
            "sensor_vs_rigid_translation_delta_m": round(dt, 9),
            "sensor_vs_rigid_rotation_delta_deg": round(dq, 6),
            "usd_camera_world": diag["usd_camera_world"],
            "usd_expected_world": [round(v, 5) for v in expected],
            "usd_vs_expected_delta_m": round(usd_delta, 5),
            "blue_projection_error_px": frame["validation"][
                "error_requested_px"],
            "blue_alternate_fov_error_px": frame["validation"][
                "error_alternate_px"],
            "fov_pass": frame["validation"]["fov_pass"],
            "blue_visible": frame["validation"]["blue_visible"],
            "render_seq": capture["render_seq"],
            "render_wall_time_s": capture["render_wall_time_s"],
            "sim_time_s": capture["sim_time_s"],
            "sim_time_frozen": capture.get("sim_time_frozen"),
        })

    d1 = {r["id"]: r for r in results
          if r["group"] == "D1_camera_height_fov"}
    repeats = {
        "d6_v1_vs_d1_v1": {
            "request_sha_equal": (
                next(r for r in results if r["id"] == "d6_v1_repeat")[
                    "request_sha256"]
                == next(r for r in results if r["id"] == "d1_v1_low_narrow")[
                    "request_sha256"]),
            "d1_net_rotation_deg": next(
                r for r in results if r["id"] == "d1_v1_low_narrow")[
                    "net_rotation_deg"],
            "d6_net_rotation_deg": next(
                r for r in results if r["id"] == "d6_v1_repeat")[
                    "net_rotation_deg"],
        },
        "d6_v4_vs_d1_v4": {
            "request_sha_equal": (
                next(r for r in results if r["id"] == "d6_v4_repeat")[
                    "request_sha256"]
                == next(r for r in results if r["id"] == "d1_v4_high_wide")[
                    "request_sha256"]),
            "d1_net_rotation_deg": next(
                r for r in results if r["id"] == "d1_v4_high_wide")[
                    "net_rotation_deg"],
            "d6_net_rotation_deg": next(
                r for r in results if r["id"] == "d6_v4_repeat")[
                    "net_rotation_deg"],
        },
    }
    summary = {
        "task": "M3-04B-LIVE",
        "model_identity": index["model_identity"],
        "budget": {
            "requests_sent": index["requests_sent"],
            "max_requests": index["max_requests"],
            "deadline_hit": index["deadline_hit"],
            "elapsed_s": index["elapsed_s"],
            "diagnostic_frames": len(frame_ids),
            "request_timeout_s": 120,
            "undeclared_retries": 0,
        },
        "results": results,
        "camera_live_check": camera,
        "groups": {
            "d1_height_fov": [
                {"id": r["id"], "height_m": r["height_m"],
                 "hfov_deg": r["hfov_deg"],
                 "net_rotation_deg": r["net_rotation_deg"],
                 "forward_distance_cm": r["forward_distance_cm"],
                 "stop": r["stop_emitted"]} for r in d1.values()],
            "d2_preprocessing": [
                r for r in results if r["group"] == "D2_preprocessing"],
            "d3_prompt": [
                r for r in results if r["group"] == "D3_prompt"],
            "d4_instruction": [
                r for r in results if r["group"] == "D4_instruction"],
            "d5_bearing": [
                r for r in results if r["group"] == "D5_bearing"],
            "d6_repeat": repeats,
        },
        "aggregate": {
            "responses": len(results),
            "exactly_three_actions": sum(
                1 for r in results if r["action_count"] == 3),
            "forward_responses": sum(
                1 for r in results if (r["forward_distance_cm"] or 0) > 0),
            "stop_responses": sum(1 for r in results if r["stop_emitted"]),
            "left_responses": sum(
                1 for r in results if (r["net_rotation_deg"] or 0) > 0),
            "right_responses": sum(
                1 for r in results if (r["net_rotation_deg"] or 0) < 0),
            "overshoot_responses": sum(
                1 for r in results if r["overshoot"]),
            "direction_follows_target_side": sum(
                1 for r in results
                if r["target_bearing_before_deg"] is not None
                and abs(r["target_bearing_before_deg"]) > 1.0
                and ((r["target_bearing_before_deg"] > 0
                      and (r["net_rotation_deg"] or 0) > 0)
                     or (r["target_bearing_before_deg"] < 0
                         and (r["net_rotation_deg"] or 0) < 0))),
            "off_center_cases": sum(
                1 for r in results
                if r["target_bearing_before_deg"] is not None
                and abs(r["target_bearing_before_deg"]) > 1.0),
        },
    }
    (live / "results.json").write_text(json.dumps(summary, indent=1) + "\n")
    lines = [
        "# M3-04B-LIVE results",
        "",
        "| case | frame h/FOV/yaw | target visible | raw response | net rot | fwd cm | STOP | ideal distance delta | overshoot |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r['id']} | {r['height_m']:.5f}/{r['hfov_deg']:.3f}/"
            f"{r['yaw_deg']:.0f} | {r['target_visible']} | "
            f"`{r['raw_response']}` | {r['net_rotation_deg']:+.0f} | "
            f"{r['forward_distance_cm']:.0f} | {r['stop_emitted']} | "
            f"{r['distance_delta_m']} | {r['overshoot']} |")
    lines += [
        "",
        "All requests used fresh history, temperature 0.2, top_p 0.8, "
        "max_completion_tokens 512, no seed, no retries.",
        "",
        f"Requests: {index['requests_sent']}/{index['max_requests']}; "
        f"elapsed {index['elapsed_s']:.1f} s; deadline hit "
        f"{index['deadline_hit']}.",
    ]
    (live / "results_table.md").write_text("\n".join(lines) + "\n")
    print(json.dumps(summary["aggregate"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

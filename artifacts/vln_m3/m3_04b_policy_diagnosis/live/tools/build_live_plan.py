#!/usr/bin/env python3
"""Build the frozen 12-case M3-04B-LIVE plan from the collected frames."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

BLUE = (3.80, 0.0)
ORANGE = (1.50, 0.45)
RED = (3.80, -0.90)
BLUE_INSTRUCTION = "Walk to the blue marker and stop."
ORANGE_INSTRUCTION = "Walk to the orange box and stop."
RED_INSTRUCTION = "Walk to the red marker and stop."


def case(case_id: str, group: str, frame_id: str, preprocessing: str,
         prompt: str, instruction: str, target: tuple[float, float],
         target_name: str, frames: Path, note: str = "") -> dict:
    frame_json = frames / "frames" / f"{frame_id}.json"
    frame_rgb = frames / "frames" / f"{frame_id}.rgb"
    if not frame_json.exists() or not frame_rgb.exists():
        raise SystemExit(f"missing frame {frame_id}")
    return {
        "id": case_id,
        "group": group,
        "frame_id": frame_id,
        "frame_json": str(frame_json.resolve()),
        "frame_rgb": str(frame_rgb.resolve()),
        "preprocessing": preprocessing,
        "prompt": prompt,
        "instruction": instruction,
        "target": list(target),
        "target_name": target_name,
        "note": note,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    frames = Path(args.frames)
    index = json.loads((frames / "frames" / "index.json").read_text())
    status = {item["id"]: item for item in index["frames"]}
    required = {"v1_low_narrow", "v2_low_wide", "v3_high_narrow",
                "v4_high_wide", "d5_left", "d5_right"}
    missing = required - set(status)
    if missing:
        raise SystemExit(f"missing frames: {sorted(missing)}")
    not_ok = [name for name in required
              if not status[name].get("ok") or not status[name].get("fov_pass")
              or not status[name].get("visible")]
    if not_ok:
        raise SystemExit(f"frames failed validation: {not_ok}")
    cases = [
        case("d1_v1_low_narrow", "D1_camera_height_fov", "v1_low_narrow",
             "official", "dimos", BLUE_INSTRUCTION, BLUE, "blue", frames,
             "height 0.49105, HFOV 60.406"),
        case("d1_v2_low_wide", "D1_camera_height_fov", "v2_low_wide",
             "official", "dimos", BLUE_INSTRUCTION, BLUE, "blue", frames,
             "height 0.49105, HFOV 90"),
        case("d1_v3_high_narrow", "D1_camera_height_fov", "v3_high_narrow",
             "official", "dimos", BLUE_INSTRUCTION, BLUE, "blue", frames,
             "height 1.25, HFOV 60.406"),
        case("d1_v4_high_wide", "D1_camera_height_fov", "v4_high_wide",
             "official", "dimos", BLUE_INSTRUCTION, BLUE, "blue", frames,
             "height 1.25, HFOV 90"),
        case("d2_v1_dimos_preproc", "D2_preprocessing", "v1_low_narrow",
             "dimos", "dimos", BLUE_INSTRUCTION, BLUE, "blue", frames,
             "same V1 RGB, DimOS JPEG90"),
        case("d3_v1_official_prompt", "D3_prompt", "v1_low_narrow",
             "official", "official", BLUE_INSTRUCTION, BLUE, "blue", frames,
             "same V1 RGB, exact upstream prompts"),
        case("d4_v1_orange", "D4_instruction", "v1_low_narrow",
             "official", "dimos", ORANGE_INSTRUCTION, ORANGE, "orange",
             frames),
        case("d4_v1_red", "D4_instruction", "v1_low_narrow",
             "official", "dimos", RED_INSTRUCTION, RED, "red", frames),
        case("d5_left", "D5_bearing", "d5_left", "official", "dimos",
             BLUE_INSTRUCTION, BLUE, "blue", frames,
             "robot yaw -20 deg; blue on image left"),
        case("d5_right", "D5_bearing", "d5_right", "official", "dimos",
             BLUE_INSTRUCTION, BLUE, "blue", frames,
             "robot yaw +20 deg; blue on image right"),
        case("d6_v1_repeat", "D6_repeat", "v1_low_narrow", "official",
             "dimos", BLUE_INSTRUCTION, BLUE, "blue", frames,
             "exact repeat of d1_v1"),
        case("d6_v4_repeat", "D6_repeat", "v4_high_wide", "official",
             "dimos", BLUE_INSTRUCTION, BLUE, "blue", frames,
             "exact repeat of d1_v4"),
    ]
    if len(cases) != 12:
        raise SystemExit(f"expected 12 cases, got {len(cases)}")
    plan = {
        "task": "M3-04B-LIVE",
        "frozen": {
            "max_model_requests": 12,
            "max_diagnostic_frames": 6,
            "deadline_s": 900,
            "request_timeout_s": 120,
            "temperature": 0.2,
            "top_p": 0.8,
            "max_completion_tokens": 512,
            "seed": None,
            "fresh_history_per_case": True,
            "no_automatic_retry": True,
        },
        "cases": cases,
    }
    Path(args.out).write_text(json.dumps(plan, indent=1) + "\n")
    print(f"wrote {len(cases)} cases to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Build the 4-case M3-04C single-action comparison plan.

The images are the saved M3-04B-LIVE RGB frames (no re-render).  Each case
is paired with its original multi-action baseline case id for the offline
comparison.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

BLUE = (3.80, 0.0)
ORANGE = (1.50, 0.45)
BLUE_INSTRUCTION = "Walk to the blue marker and stop."
ORANGE_INSTRUCTION = "Walk to the orange box and stop."


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", required=True,
                        help="M3-04B-LIVE evidence dir")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    live = Path(args.live).resolve()
    cases = [
        {
            "id": "c_center_blue",
            "group": "C_color_target",
            "frame_id": "v1_low_narrow",
            "baseline_case": "d1_v1_low_narrow",
            "preprocessing": "official",
            "prompt": "single_action",
            "instruction": BLUE_INSTRUCTION,
            "target": list(BLUE),
            "target_name": "blue",
            "note": "centred blue marker; multi-action baseline 75 deg",
        },
        {
            "id": "c_left_blue",
            "group": "C_color_target",
            "frame_id": "d5_left",
            "baseline_case": "d5_left",
            "preprocessing": "official",
            "prompt": "single_action",
            "instruction": BLUE_INSTRUCTION,
            "target": list(BLUE),
            "target_name": "blue",
            "note": "blue marker on image left (+20 deg); baseline 75 deg left",
        },
        {
            "id": "c_right_blue",
            "group": "C_color_target",
            "frame_id": "d5_right",
            "baseline_case": "d5_right",
            "preprocessing": "official",
            "prompt": "single_action",
            "instruction": BLUE_INSTRUCTION,
            "target": list(BLUE),
            "target_name": "blue",
            "note": "blue marker on image right (-20 deg); baseline 75 deg right",
        },
        {
            "id": "c_left_orange",
            "group": "C_color_target",
            "frame_id": "v1_low_narrow",
            "baseline_case": "d4_v1_orange",
            "preprocessing": "official",
            "prompt": "single_action",
            "instruction": ORANGE_INSTRUCTION,
            "target": list(ORANGE),
            "target_name": "orange",
            "note": "orange box on image left (+16.7 deg); baseline 105 deg left",
        },
    ]
    for case in cases:
        frame_base = live / "frames" / case["frame_id"]
        case["frame_json"] = str(frame_base.with_suffix(".json"))
        case["frame_rgb"] = str(frame_base.with_suffix(".rgb"))
        for key in ("frame_json", "frame_rgb"):
            if not Path(case[key]).exists():
                raise SystemExit(f"missing {case[key]}")
    plan = {
        "task": "M3-04C-SINGLE-ACTION",
        "frozen": {
            "max_requests": 4,
            "request_timeout_s": 120,
            "deadline_s": 600,
            "temperature": 0.2,
            "top_p": 0.8,
            "max_completion_tokens": 512,
            "seed": None,
            "fresh_history_per_case": True,
            "no_automatic_retry": True,
            "system_prompt": "current DimOS system prompt",
            "user_prompt": "Instruction: {instruction}\\nDecide your next "
                           "action. Output exactly one action from the "
                           "available action space.",
            "images": "saved M3-04B-LIVE official-preprocessed inputs; no "
                      "re-render",
        },
        "cases": cases,
    }
    Path(args.out).write_text(json.dumps(plan, indent=1) + "\n")
    print(f"wrote {len(cases)} cases to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

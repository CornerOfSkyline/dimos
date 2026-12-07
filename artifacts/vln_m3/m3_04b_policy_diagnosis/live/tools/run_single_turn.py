#!/usr/bin/env python3
"""M3-04B-LIVE single-turn runner (12 real requests, fresh history).

Each case builds its own system+user message pair from the saved raw RGB,
uses the exact official-client or DimOS preprocessing/prompt, sends exactly
one chat.completion request (max_retries=0), and saves the full request,
response, and offline action evaluation.  No motion is executed.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
from pathlib import Path
import time
from typing import Any

import numpy as np
from openai import OpenAI
from PIL import Image

from dimos.navigation.experimental.active_vln.flash_motion import (
    ActionChunkCompiler,
    Pose2D,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    parse_actions_strict,
)
from dimos.navigation.experimental.active_vln.skill import (
    PROMPT_TEMPLATE as DIMOS_PROMPT,
    SYSTEM_PROMPT as DIMOS_SYSTEM,
)

WIDTH, HEIGHT = 320, 240
OFFICIAL_SYSTEM = (
    "You are a helpful assistant. "
    "Your goal is to follow the given instruction to reach a specified destination. \n"
    "At each step, you receive a first-person image (starting view if first step (step 1), or post-action view otherwise). "
    "Your task is to select choose one action from: move forward 25cm, move forward 50cm, move forward 75cm, turn left 15 degrees, turn left 30 degrees, turn left 45 degrees, turn right 15 degrees, turn right 30 degrees, turn right 45 degrees, or stop. \n"
    "The instruction will be provided with each observation. You can take multiple actions at each turn. "
)
OFFICIAL_PROMPT = (
    "Instruction: {}Decide your next action. "
    "You can take up to 3 actions at a time, separated by ','. "
)
SINGLE_ACTION_PROMPT = (
    "Instruction: {instruction}\n"
    "Decide your next action. "
    "Output exactly one action from the available action space."
)
FACTOR = 28
OFFICIAL_MAX_PIXELS = 76800
OFFICIAL_MIN_PIXELS = 4 * 28 * 28


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def round_by(number: float, factor: int) -> int:
    return int(round(number / factor) * factor)


def floor_by(number: float, factor: int) -> int:
    return math.floor(number / factor) * factor


def ceil_by(number: float, factor: int) -> int:
    return math.ceil(number / factor) * factor


def smart_resize(height: int, width: int, *, factor: int = FACTOR,
                 min_pixels: int = OFFICIAL_MIN_PIXELS,
                 max_pixels: int = OFFICIAL_MAX_PIXELS) -> tuple[int, int]:
    h_bar = max(factor, round_by(height, factor))
    w_bar = max(factor, round_by(width, factor))
    if h_bar * w_bar > max_pixels:
        beta = math.sqrt((height * width) / max_pixels)
        h_bar = floor_by(height / beta, factor)
        w_bar = floor_by(width / beta, factor)
    elif h_bar * w_bar < min_pixels:
        beta = math.sqrt(min_pixels / (height * width))
        h_bar = ceil_by(height * beta, factor)
        w_bar = ceil_by(width * beta, factor)
    return h_bar, w_bar


def official_image(rgb: np.ndarray) -> tuple[str, bytes, Image.Image, tuple]:
    image = Image.fromarray(rgb).convert("RGB")
    h, w = smart_resize(HEIGHT, WIDTH)
    image = image.resize((w, h))
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    raw = buf.getvalue()
    url = "data:image/jpeg;base64," + base64.b64encode(raw).decode()
    return url, raw, image, (w, h)


def dimos_image(rgb: np.ndarray) -> tuple[str, bytes, Image.Image, tuple]:
    image = Image.fromarray(rgb).convert("RGB")
    scale = math.sqrt(80000 / (WIDTH * HEIGHT))
    if scale < 1.0:
        w = max(28, int(WIDTH * scale) // 28 * 28)
        h = max(28, round(HEIGHT * w / WIDTH) // 28 * 28)
        image = image.resize((w, h))
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=90)
    raw = buf.getvalue()
    url = "data:image/jpeg;base64," + base64.b64encode(raw).decode()
    return url, raw, image, image.size


def parse_official(text: str) -> list[dict[str, Any]]:
    result = []
    for part in text.strip().lower().split(", "):
        part = part.strip()
        action = None
        if "stop" in part:
            action = (0, "stop", 0.0, "none")
        elif "forward" in part:
            import re
            match = re.search(r"-?\d+", part)
            action = (1, "forward", float(match.group()) if match else 25.0,
                      "cm")
        elif "left" in part:
            import re
            match = re.search(r"-?\d+", part)
            action = (2, "left", float(match.group()) if match else 15.0,
                      "deg")
        elif "right" in part:
            import re
            match = re.search(r"-?\d+", part)
            action = (3, "right", float(match.group()) if match else 15.0,
                      "deg")
        if action is not None:
            result.append({"action_id": action[0], "action_type": action[1],
                           "magnitude": action[2], "unit": action[3]})
    return result


def yaw_of(quat: list[float]) -> float:
    x, y, z, w = (float(v) for v in quat)
    return math.atan2(2.0 * (w * z + x * y),
                      1.0 - 2.0 * (y * y + z * z))


def pose_of(frame: dict[str, Any]) -> Pose2D:
    pose = frame["capture"]["pose"]
    return Pose2D(float(pose["position"][0]), float(pose["position"][1]),
                  yaw_of(pose["orientation"]))


def target_bearing(target: tuple[float, float], pose: Pose2D) -> float:
    return math.degrees(math.atan2(target[1] - pose.y,
                                   target[0] - pose.x) - pose.yaw)


def evaluate(case: dict[str, Any], frame: dict[str, Any], text: str,
             strict_ok: bool, actions: list[dict[str, Any]]) -> dict[str, Any]:
    initial = pose_of(frame)
    target = tuple(case["target"])
    before_distance = math.hypot(target[0] - initial.x,
                                 target[1] - initial.y)
    before_bearing = target_bearing(target, initial)
    forward_cm = 0.0
    net_rotation = 0.0
    abs_rotation = 0.0
    stop = False
    for action in actions:
        if action["action_type"] == "forward":
            forward_cm += float(action["magnitude"])
        elif action["action_type"] in ("left", "right"):
            signed = float(action["magnitude"]) * (
                1.0 if action["action_type"] == "left" else -1.0)
            net_rotation += signed
            abs_rotation += abs(signed)
        elif action["action_type"] == "stop":
            stop = True
    final_pose = None
    after_distance = None
    after_bearing = None
    compile_error = None
    try:
        chunk = ActionChunkCompiler().compile(actions, initial)
        final_pose = chunk.final_pose.as_dict()
        after_distance = math.hypot(target[0] - chunk.final_pose.x,
                                    target[1] - chunk.final_pose.y)
        after_bearing = target_bearing(target, chunk.final_pose)
    except Exception as exc:
        compile_error = f"{type(exc).__name__}: {exc}"
    overshoot = None
    if after_bearing is not None:
        # Heuristic: the model turns past the target bearing and the target
        # ends on the opposite side (or the turn exceeds a zero bearing by
        # more than 15 degrees).
        if abs(before_bearing) < 1e-6:
            overshoot = abs(net_rotation) > 15.0
        else:
            overshoot = (math.copysign(1.0, net_rotation)
                         == math.copysign(1.0, before_bearing)
                         and abs(net_rotation)
                         > abs(before_bearing) + 15.0)
    return {
        "strict_parse_ok": strict_ok,
        "actions": actions,
        "first_action": actions[0] if actions else None,
        "action_count": len(actions),
        "stop_emitted": stop,
        "forward_distance_cm": forward_cm,
        "net_rotation_deg": net_rotation,
        "cumulative_abs_rotation_deg": abs_rotation,
        "target_bearing_before_deg": before_bearing,
        "target_distance_before_m": before_distance,
        "ideal_final_pose": final_pose,
        "target_bearing_after_ideal_deg": after_bearing,
        "target_distance_after_ideal_m": after_distance,
        "distance_delta_m": (before_distance - after_distance
                             if after_distance is not None else None),
        "overshoot": overshoot,
        "compile_error": compile_error,
        "raw_response": text,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plan", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--base-url", default="http://localhost:8003/v1")
    parser.add_argument("--model", default="activevln")
    parser.add_argument("--max-requests", type=int, default=12)
    parser.add_argument("--deadline-s", type=float, default=900.0)
    parser.add_argument("--request-timeout-s", type=float, default=120.0)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--top-p", type=float, default=0.8)
    parser.add_argument("--max-completion-tokens", type=int, default=512)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    plan = json.loads(Path(args.plan).read_text())
    cases = plan["cases"] if isinstance(plan, dict) else plan
    started = time.time()
    results = []
    sent = 0
    deadline_hit = False
    identity = None
    try:
        client = OpenAI(api_key="EMPTY", base_url=args.base_url,
                        max_retries=0, timeout=10.0)
        identity = [m.model_dump() for m in client.models.list().data]
        try:
            client.close()
        except Exception:
            pass
    except Exception as exc:
        identity = {"error": f"{type(exc).__name__}: {exc}"}
    for case in cases:
        elapsed = time.time() - started
        if sent >= args.max_requests:
            results.append({"id": case["id"], "status": "BUDGET_EXHAUSTED"})
            continue
        if elapsed >= args.deadline_s:
            deadline_hit = True
            results.append({"id": case["id"], "status": "DEADLINE"})
            continue
        case_dir = out / "cases" / case["id"]
        case_dir.mkdir(parents=True, exist_ok=True)
        frame = json.loads(Path(case["frame_json"]).read_text())
        rgb = np.fromfile(case["frame_rgb"], dtype=np.uint8).reshape(
            HEIGHT, WIDTH, 3)
        if case["preprocessing"] == "official":
            url, raw_image, image, size = official_image(rgb)
        elif case["preprocessing"] == "dimos":
            url, raw_image, image, size = dimos_image(rgb)
        else:
            raise SystemExit(f"unknown preprocessing {case['preprocessing']}")
        if case["prompt"] == "dimos":
            system, prompt = DIMOS_SYSTEM, DIMOS_PROMPT.format(
                instruction=case["instruction"])
        elif case["prompt"] == "official":
            system, prompt = OFFICIAL_SYSTEM, OFFICIAL_PROMPT.format(
                case["instruction"])
        elif case["prompt"] == "single_action":
            system, prompt = DIMOS_SYSTEM, SINGLE_ACTION_PROMPT.format(
                instruction=case["instruction"])
        else:
            raise SystemExit(f"unknown prompt {case['prompt']}")
        messages = [
            {"role": "system",
             "content": [{"type": "text", "text": system}]},
            {"role": "user", "content": [
                {"type": "text", "text": "[Initial Observation]:"},
                {"type": "image_url", "image_url": {"url": url}},
                {"type": "text", "text": prompt},
            ]},
        ]
        request_body = {
            "model": args.model,
            "messages": messages,
            "max_completion_tokens": args.max_completion_tokens,
            "temperature": args.temperature,
            "top_p": args.top_p,
        }
        (case_dir / "request.json").write_text(
            json.dumps(request_body, indent=1) + "\n")
        (case_dir / "image.bin").write_bytes(raw_image)
        image_file = "official_input.png" if case["preprocessing"] == \
            "official" else "dimos_input.jpg"
        image.save(case_dir / image_file)
        request_sha = sha256(json.dumps(request_body, sort_keys=True).encode())
        meta = {
            "id": case["id"],
            "group": case["group"],
            "frame": case["frame_id"],
            "instruction": case["instruction"],
            "preprocessing": case["preprocessing"],
            "prompt": case["prompt"],
            "image_size_wh": list(size),
            "image_bytes": len(raw_image),
            "image_sha256": sha256(raw_image),
            "image_magic": raw_image[:8].hex(),
            "request_sha256": request_sha,
            "seed": None,
            "seed_note": "not set; vLLM default sampling",
            "temperature": args.temperature,
            "top_p": args.top_p,
            "max_completion_tokens": args.max_completion_tokens,
            "sent_wall_s": time.time(),
        }
        (case_dir / "request_meta.json").write_text(
            json.dumps(meta, indent=1) + "\n")
        sent += 1
        attempt_started = time.time()
        error = None
        response = None
        try:
            client = OpenAI(api_key="EMPTY", base_url=args.base_url,
                            max_retries=0,
                            timeout=args.request_timeout_s)
            response = client.chat.completions.create(**request_body)
            try:
                client.close()
            except Exception:
                pass
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        latency = time.time() - attempt_started
        raw_text = ""
        finish_reason = None
        usage = None
        response_model = None
        if response is not None:
            raw_text = (response.choices[0].message.content or "").strip()
            finish_reason = response.choices[0].finish_reason
            usage = response.usage.model_dump() if response.usage else None
            response_model = getattr(response, "model", None)
        (case_dir / "response.json").write_text(json.dumps({
            "content": raw_text,
            "finish_reason": finish_reason,
            "usage": usage,
            "model": response_model,
            "latency_s": latency,
            "error": error,
        }, indent=1) + "\n")
        strict_actions, strict_terminal, strict_error = [], False, None
        if raw_text and error is None:
            try:
                strict, terminal, strict_error = parse_actions_strict(raw_text)
                strict_terminal = bool(terminal)
                strict_actions = [
                    {"action_id": a.action_id,
                     "action_type": a.action_type,
                     "magnitude": a.magnitude, "unit": a.unit}
                    for a in strict
                ]
            except Exception as exc:
                strict_error = f"{type(exc).__name__}: {exc}"
        official_actions = parse_official(raw_text) if raw_text else []
        use_strict = (strict_error is None
                      and (bool(strict_actions) or strict_terminal))
        if use_strict:
            actions = list(strict_actions)
            if strict_terminal:
                actions.append({"action_id": 0, "action_type": "stop",
                                "magnitude": 0.0, "unit": "none"})
        else:
            actions = official_actions
        eval_result = None
        if actions:
            eval_result = evaluate(case, frame, raw_text or "", use_strict,
                                   actions)
        result = {
            "id": case["id"],
            "status": "ERROR" if error else "OK",
            "error": error,
            "sent": True,
            "group": case["group"],
            "frame": case["frame_id"],
            "request_sha256": request_sha,
            "response": raw_text,
            "finish_reason": finish_reason,
            "strict_parse_error": strict_error,
            "strict_terminal": strict_terminal,
            "official_actions": official_actions,
            "used_parser": "strict" if use_strict else "official",
            "evaluation": eval_result,
            "latency_s": latency,
            "sent_index": sent,
        }
        (case_dir / "result.json").write_text(
            json.dumps(result, indent=1) + "\n")
        results.append(result)
        print(f"[{sent}/{args.max_requests}] {case['id']} status={result['status']} "
              f"raw={raw_text!r} error={error}", flush=True)
    index = {
        "task": "M3-04B-LIVE",
        "model_identity": identity,
        "base_url": args.base_url,
        "model": args.model,
        "started_wall_s": started,
        "finished_wall_s": time.time(),
        "elapsed_s": time.time() - started,
        "deadline_s": args.deadline_s,
        "deadline_hit": deadline_hit,
        "max_requests": args.max_requests,
        "requests_sent": sent,
        "results": results,
    }
    (out / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    print(json.dumps({"requests_sent": sent,
                      "results": len(results),
                      "deadline_hit": deadline_hit}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

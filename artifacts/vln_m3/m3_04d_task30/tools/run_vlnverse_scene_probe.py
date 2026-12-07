#!/usr/bin/env python3
"""Single-turn probe on a real VLNVerse kujiale preflight image.

The image is the simulator's 256x256 preflight view for kujiale_0047,
captured 2026-12-06 08:51:43 inside the stored evaluation window of route
fine__kujiale_0047_24_0.  The instruction is that route's instruction.
This is a scene-level probe, not a re-run of the closed-loop episode; the
stored task30 evaluation remains the authoritative full-scene result.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import re
import time

from openai import OpenAI
from PIL import Image

SYSTEM = (
    "You are a helpful assistant. "
    "Your goal is to follow the given instruction to reach a specified destination. \n"
    "At each step, you receive a first-person image (starting view if first step (step 1), or post-action view otherwise). "
    "Your task is to select choose one action from: move forward 25cm, move forward 50cm, move forward 75cm, turn left 15 degrees, turn left 30 degrees, turn left 45 degrees, turn right 15 degrees, turn right 30 degrees, turn right 45 degrees, or stop. \n"
    "The instruction will be provided with each observation. You can take multiple actions at each turn. "
)
USER_TEMPLATE = (
    "Instruction: {instruction}\n"
    "Decide your next action. "
    "You can take up to 3 actions at a time, separated by ','. "
)


def parse_actions(text: str) -> list[dict]:
    result = []
    for part in text.strip().lower().split(", "):
        part = part.strip()
        if part.startswith("move forward"):
            match = re.search(r"(\d+)\s*cm", part)
            result.append({"type": "forward",
                           "magnitude": int(match.group(1)) if match else 25,
                           "unit": "cm"})
        elif part.startswith("turn left"):
            match = re.search(r"(\d+)", part)
            result.append({"type": "left",
                           "magnitude": int(match.group(1)) if match else 15,
                           "unit": "deg"})
        elif part.startswith("turn right"):
            match = re.search(r"(\d+)", part)
            result.append({"type": "right",
                           "magnitude": int(match.group(1)) if match else 15,
                           "unit": "deg"})
        elif part == "stop":
            result.append({"type": "stop", "magnitude": 0, "unit": "none"})
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", required=True)
    parser.add_argument("--instruction", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8004/v1")
    parser.add_argument("--model", default="task30_step500")
    parser.add_argument("--temperature", type=float, default=0.0)
    parser.add_argument("--top-p", type=float, default=1.0)
    parser.add_argument("--max-tokens", type=int, default=64)
    parser.add_argument("--tag", default="greedy")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    image_path = Path(args.image)
    with Image.open(image_path) as opened:
        image = opened.convert("RGB")
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        raw = buf.getvalue()
    url = "data:image/png;base64," + base64.b64encode(raw).decode()
    messages = [
        {"role": "system", "content": [{"type": "text", "text": SYSTEM}]},
        {"role": "user", "content": [
            {"type": "text", "text": "[Initial Observation]:"},
            {"type": "image_url", "image_url": {"url": url}},
            {"type": "text",
             "text": USER_TEMPLATE.format(instruction=args.instruction)},
        ]},
    ]
    body = {
        "model": args.model,
        "messages": messages,
        "max_completion_tokens": args.max_tokens,
        "temperature": args.temperature,
        "top_p": args.top_p,
    }
    (out / "request.json").write_text(json.dumps(body, indent=1) + "\n")
    (out / "image.png").write_bytes(raw)
    meta = {
        "image": str(image_path.resolve()),
        "image_size_wh": list(image.size),
        "image_sha256": hashlib.sha256(raw).hexdigest(),
        "instruction": args.instruction,
        "tag": args.tag,
        "sampling": {"temperature": args.temperature,
                     "top_p": args.top_p,
                     "max_tokens": args.max_tokens,
                     "seed": None},
        "request_sha256": hashlib.sha256(
            json.dumps(body, sort_keys=True).encode()).hexdigest(),
    }
    (out / "request_meta.json").write_text(json.dumps(meta, indent=1) + "\n")
    started = time.time()
    error = None
    response = None
    try:
        client = OpenAI(api_key="EMPTY", base_url=args.base_url,
                        max_retries=0, timeout=120.0)
        response = client.chat.completions.create(**body)
        try:
            client.close()
        except Exception:
            pass
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    latency = time.time() - started
    text = ""
    finish_reason = None
    usage = None
    if response is not None:
        text = (response.choices[0].message.content or "").strip()
        finish_reason = response.choices[0].finish_reason
        usage = response.usage.model_dump() if response.usage else None
    actions = parse_actions(text) if text else []
    result = {
        "status": "ERROR" if error else "OK",
        "error": error,
        "response": text,
        "finish_reason": finish_reason,
        "usage": usage,
        "actions": actions,
        "action_count": len(actions),
        "first_action": actions[0] if actions else None,
        "latency_s": latency,
        "meta": meta,
    }
    (out / "response.json").write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: result[k] for k in
                      ("status", "response", "action_count",
                       "first_action", "error")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

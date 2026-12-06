#!/usr/bin/env python3
"""M3-04B offline official-vs-DimOS preprocessing/request comparison.

No model request is made.  The input is the raw RGB saved by the reference
server (not the JPEG92 evidence frame, which is not the request bytes).
The official client path is reconstructed from arvillion/ActiveVLN
3a0c63b (eval/vlnce/eval_vlnce.py) and qwen_vl_utils vision_process.py:
smart_resize(..., factor=28, max_pixels=76800) then PNG bytes in a data URL
labelled image/jpeg.

The deployed vLLM server uses --mm-processor-kwargs {"max_pixels": 80000};
the processor step below reproduces that server-side setting.

Usage (activevln-serve venv, CPU only):
  python compare_preprocess.py --raw <capture_0001.rgb> \
      --model-dir /home/zjf/workspace/dimos_ws/activevln-model \
      --out <evidence dir>
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from transformers import AutoProcessor

WIDTH, HEIGHT = 320, 240
OFFICIAL_MAX_PIXELS = 76800
OFFICIAL_MIN_PIXELS = 4 * 28 * 28
SERVER_MAX_PIXELS = 80000
SERVER_MIN_PIXELS = 1024
FACTOR = 28

OFFICIAL_SYSTEM = (
    "You are a helpful assistant. "
    "Your goal is to follow the given instruction to reach a specified destination. \n"
    "At each step, you receive a first-person image (starting view if first step (step 1), or post-action view otherwise). "
    "Your task is to select choose one action from: move forward 25cm, move forward 50cm, move forward 75cm, turn left 15 degrees, turn left 30 degrees, turn left 45 degrees, turn right 15 degrees, turn right 30 degrees, turn right 45 degrees, or stop. \n"
    "The instruction will be provided with each observation. You can take multiple actions at each turn. "
)
DIMOS_SYSTEM = OFFICIAL_SYSTEM + "\n"
OFFICIAL_PROMPT = (
    "Instruction: {}Decide your next action. "
    "You can take up to 3 actions at a time, separated by ','. "
)
DIMOS_PROMPT = (
    "Instruction: {}\nDecide your next action. "
    "You can take up to 3 actions at a time, separated by ', '. "
)


def round_by(number: float, factor: int) -> int:
    return int(round(number / factor) * factor)


def floor_by(number: float, factor: int) -> int:
    return math.floor(number / factor) * factor


def ceil_by(number: float, factor: int) -> int:
    return math.ceil(number / factor) * factor


def smart_resize(height: int, width: int, *, factor: int = 28,
                 min_pixels: int = OFFICIAL_MIN_PIXELS,
                 max_pixels: int = OFFICIAL_MAX_PIXELS) -> tuple[int, int]:
    """Exact qwen_vl_utils.vision_process.smart_resize (max branch)."""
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


def sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def png_b64(image: Image.Image) -> tuple[str, bytes]:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    raw = buf.getvalue()
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode(), raw


def jpeg_b64(image: Image.Image, quality: int = 90) -> tuple[str, bytes]:
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=quality)
    raw = buf.getvalue()
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode(), raw


def mae_psnr(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    a = a.astype(np.float64)
    b = b.astype(np.float64)
    diff = a - b
    mae = float(np.mean(np.abs(diff)))
    mse = float(np.mean(diff * diff))
    psnr = float("inf") if mse == 0 else 10.0 * math.log10(255.0 ** 2 / mse)
    return mae, psnr


def processor_grid(processor: Any, image: Image.Image,
                   max_pixels: int) -> dict[str, Any]:
    out = processor.image_processor(
        images=[image],
        size={"longest_edge": max_pixels, "shortest_edge": SERVER_MIN_PIXELS},
        return_tensors="pt")
    grid = out["image_grid_thw"].tolist()
    tokens = int(grid[0][1]) * int(grid[0][2])
    return {
        "image_grid_thw": grid,
        "patch_tokens": tokens,
        "llm_visual_tokens_merge2": tokens // 4,
        "pixel_values_shape": list(out["pixel_values"].shape),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", required=True)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--instruction", default="Walk to the orange box "
                                               "and stop.")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    raw = np.fromfile(args.raw, dtype=np.uint8)
    if raw.size != WIDTH * HEIGHT * 3:
        raise SystemExit(f"expected {WIDTH * HEIGHT * 3} bytes, got {raw.size}")
    source = Image.fromarray(raw.reshape(HEIGHT, WIDTH, 3)).convert("RGB")

    # -- official client path (ActiveVLN eval_vlnce.py) -------------------
    off_h, off_w = smart_resize(HEIGHT, WIDTH, factor=FACTOR,
                                min_pixels=OFFICIAL_MIN_PIXELS,
                                max_pixels=OFFICIAL_MAX_PIXELS)
    official_image = source.resize((off_w, off_h))
    official_url, official_bytes = png_b64(official_image)
    official_request = {
        "model": "activevln",
        "messages": [
            {"role": "system",
             "content": [{"type": "text", "text": OFFICIAL_SYSTEM}]},
            {"role": "user", "content": [
                {"type": "text", "text": "[Initial Observation]:"},
                {"type": "image_url", "image_url": {"url": official_url}},
                {"type": "text",
                 "text": OFFICIAL_PROMPT.format(args.instruction)},
            ]},
        ],
    }

    # -- DimOS adapter path (skill._image_to_data_url) --------------------
    scale = math.sqrt(80000 / (WIDTH * HEIGHT))
    if scale < 1.0:
        dim_w = max(28, int(WIDTH * scale) // 28 * 28)
        dim_h = max(28, round(HEIGHT * dim_w / WIDTH) // 28 * 28)
        dimos_image = source.resize((dim_w, dim_h))
    else:
        dimos_image = source
    dimos_url, dimos_bytes = jpeg_b64(dimos_image, quality=90)
    dimos_request = {
        "model": "activevln",
        "messages": [
            {"role": "system",
             "content": [{"type": "text", "text": DIMOS_SYSTEM}]},
            {"role": "user", "content": [
                {"type": "text", "text": "[Initial Observation]:"},
                {"type": "image_url", "image_url": {"url": dimos_url}},
                {"type": "text",
                 "text": DIMOS_PROMPT.format(args.instruction)},
            ]},
        ],
    }

    # -- actual server-side processor ------------------------------------
    processor = AutoProcessor.from_pretrained(args.model_dir,
                                              trust_remote_code=True)
    official_grid = processor_grid(processor, official_image,
                                   SERVER_MAX_PIXELS)
    dimos_grid = processor_grid(processor, dimos_image, SERVER_MAX_PIXELS)
    # Same DimOS image if the official 76800 limit had been used server-side.
    dimos_grid_76800 = processor_grid(processor, dimos_image, 76800)

    source_np = np.asarray(source)
    off_np = np.asarray(official_image)
    with Image.open(io.BytesIO(dimos_bytes)) as decoded:
        dim_decoded = decoded.convert("RGB")
        dim_np = np.asarray(dim_decoded)
    jpeg_mae, jpeg_psnr = mae_psnr(source_np, dim_np)
    # Common-size content difference: official PNG vs DimOS JPEG, both at
    # the official client geometry.
    dim_at_off = np.asarray(dim_decoded.resize((off_w, off_h)))
    common_mae, common_psnr = mae_psnr(off_np, dim_at_off)

    (out / "request_official.json").write_text(
        json.dumps(official_request, indent=1) + "\n")
    (out / "request_dimos.json").write_text(
        json.dumps(dimos_request, indent=1) + "\n")
    official_image.save(out / "official_input.png")
    dimos_image.save(out / "dimos_input.jpg", quality=90)

    result = {
        "task": "M3-04B-PREPROCESS-COMPARE",
        "input": {
            "raw": args.raw,
            "source_width": WIDTH,
            "source_height": HEIGHT,
            "source_sha256": sha256(raw.tobytes()),
            "note": "raw RGB, not the saved JPEG92 evidence frame; the "
                    "saved JPEG92 was not the bytes sent to the model",
        },
        "instruction": args.instruction,
        "official_client": {
            "smart_resize_factor": FACTOR,
            "max_pixels": OFFICIAL_MAX_PIXELS,
            "min_pixels": OFFICIAL_MIN_PIXELS,
            "resized_wh": [off_w, off_h],
            "resize_filter": "PIL default (BICUBIC)",
            "encoded_format": "PNG",
            "data_url_mime": "image/jpeg",
            "encoded_bytes": len(official_bytes),
            "encoded_sha256": sha256(official_bytes),
            "actual_png_magic": official_bytes[:8].hex(),
        },
        "dimos_client": {
            "conditional_resize_scale": round(scale, 6),
            "resized_wh": [dimos_image.width, dimos_image.height],
            "encoded_format": "JPEG",
            "jpeg_quality": 90,
            "data_url_mime": "image/jpeg",
            "encoded_bytes": len(dimos_bytes),
            "encoded_sha256": sha256(dimos_bytes),
            "jpeg_magic": dimos_bytes[:2].hex(),
            "jpeg_vs_source_mae": round(jpeg_mae, 3),
            "jpeg_vs_source_psnr_db": round(jpeg_psnr, 3),
        },
        "server_processor": {
            "max_pixels_override": SERVER_MAX_PIXELS,
            "min_pixels": SERVER_MIN_PIXELS,
            "official_input": official_grid,
            "dimos_input": dimos_grid,
            "dimos_input_if_server_76800": dimos_grid_76800,
            "note": "vLLM is launched with --mm-processor-kwargs "
                    "{\"max_pixels\": 80000}; the official client already "
                    "emitted 224x308 (16x22 grid), so it is unaffected, while "
                    "the 320x240 DimOS image becomes 252x308 (18x22).",
        },
        "common_size_content_diff": {
            "geometry_wh": [off_w, off_h],
            "official_png_vs_dimos_jpeg_resized_mae": round(common_mae, 3),
            "official_png_vs_dimos_jpeg_resized_psnr_db": round(
                common_psnr, 3),
        },
        "prompt_differences": {
            "system": {
                "official_trailing": repr(OFFICIAL_SYSTEM[-10:]),
                "dimos_trailing": repr(DIMOS_SYSTEM[-10:]),
            },
            "user": {
                "official": repr(OFFICIAL_PROMPT),
                "dimos": repr(DIMOS_PROMPT),
                "instruction_separator": "official: none; dimos: newline",
                "action_separator_text": "official: \"','\"; dimos: \"', '\"",
            },
        },
        "visual_token_delta": {
            "official_patch_tokens": official_grid["patch_tokens"],
            "dimos_patch_tokens": dimos_grid["patch_tokens"],
            "official_llm_visual_tokens": official_grid[
                "llm_visual_tokens_merge2"],
            "dimos_llm_visual_tokens": dimos_grid[
                "llm_visual_tokens_merge2"],
            "delta_llm_visual_tokens": dimos_grid[
                "llm_visual_tokens_merge2"] - official_grid[
                    "llm_visual_tokens_merge2"],
        },
    }
    (out / "preprocess_compare.json").write_text(
        json.dumps(result, indent=1) + "\n")
    print(json.dumps(result["visual_token_delta"], indent=1))
    print(json.dumps(result["server_processor"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

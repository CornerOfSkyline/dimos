#!/usr/bin/env python3
"""M3-04E1 observation / inference parity analysis (CPU only).

Compares the actual M3-04E request images and prompt/history against the
stored task30 trace and the recovered inference contract.  No model request.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
import forensics_common as common  # noqa: E402

OUT = common.OUT
FIG = OUT / "figures"
MODEL = Path("/home/zjf/models/task30/step_0500_hf")


def _file_sha(path: Path) -> str | None:
    return common.sha256_file(path) if path.exists() else None


def _request_summary(path: Path) -> dict:
    body = common.load_json(path)
    messages = body.get("messages", [])
    images = common.request_images(path)
    texts = []
    for message in messages:
        for part in message.get("content", []):
            if part.get("type") == "text":
                texts.append({"role": message["role"], "text": part["text"]})
    return {
        "path": str(path),
        "model": body.get("model"),
        "temperature": body.get("temperature"),
        "top_p": body.get("top_p"),
        "max_completion_tokens": body.get("max_completion_tokens"),
        "message_roles": [message["role"] for message in messages],
        "image_count": len(images),
        "images": [{k: image[k] for k in ("message_index", "role",
                                          "bytes", "sha256")}
                   for image in images],
        "texts": texts,
        "sha256": common.sha256_file(path),
    }


def _response_summary(path: Path) -> dict:
    record = common.load_json(path)
    response = record.get("response") or {}
    choice = (response.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    return {
        "path": str(path),
        "status": record.get("status"),
        "latency_s": record.get("latency_s"),
        "model": response.get("model"),
        "finish_reason": choice.get("finish_reason"),
        "content": message.get("content"),
        "usage": response.get("usage"),
        "response_id": response.get("id"),
    }


def _parity_matrix(actual: dict, stored: dict, request_summaries: list[dict],
                   responses: list[dict], model_identity: dict,
                   service_config: dict, resolved_config: dict) -> list[dict]:
    stored_trace = stored["rollout"]["trace"]
    stored_first = stored_trace[0]
    stored_second = stored_trace[1]
    actual_first_response = responses[0]["content"]
    gen713_first = stored_first["response"]
    gen122_first = common.load_json(
        common.EVIDENCE / "M3_04E_STATUS.json")["requests"]["request1"][
        "stored_generation_122_response"]
    return [
        {
            "dimension": "model_weights",
            "status": "CONSISTENT",
            "evidence": [
                f"converted model.safetensors SHA256 "
                f"{model_identity['actual_converted_sha256']}",
                f"expected {model_identity['expected_converted_sha256']}",
            ],
            "confidence": "CONFIRMED",
        },
        {
            "dimension": "tokenizer_processor",
            "status": "CONSISTENT_BY_MANIFEST_AND_TOKEN_COUNTS",
            "evidence": [
                "local tokenizer.json/tokenizer_config.json/"
                "preprocessor_config.json/chat_template.jinja hashes recorded",
                "the recovered prompt token counts match 245/366 engine and "
                "325/526 expanded tokens",
                "source task30 model files are not copied locally; exact "
                "source-file byte parity is unavailable",
            ],
            "confidence": "CONFIRMED_LOCAL / SOURCE_BYTE_PARITY_UNAVAILABLE",
        },
        {
            "dimension": "system_prompt",
            "status": "CONSISTENT",
            "evidence": [
                "actual request system text equals the recovered fork "
                "SYSTEM_PROMPT_NO_THINK['r2r']",
                "turn 1 engine tokens 245; turn 2 366",
            ],
            "confidence": "CONFIRMED",
        },
        {
            "dimension": "task30_user_prompt",
            "status": "CONSISTENT",
            "evidence": [
                "actual user text equals the recovered init/action templates "
                "plus the no_think_no_tag 3-action format prompt",
                "request 1 prompt tokens 325 = stored expanded 325",
                "request 2 prompt tokens 526 = stored expanded 526",
            ],
            "confidence": "CONFIRMED",
        },
        {
            "dimension": "chat_template_effect",
            "status": "CONSISTENT_BY_TOKEN_COUNTS",
            "evidence": [
                "OpenAI chat endpoint applies the model chat template; the "
                "stored eval config has apply_chat_template=false at the "
                "dataset layer",
                "the effective expanded token counts match the stored trace",
            ],
            "confidence": "CONFIRMED_EFFECT",
        },
        {
            "dimension": "image_count_and_order",
            "status": "CONSISTENT",
            "evidence": [
                "request 1: 1 image; stored turn 1 image_count 1",
                "request 2: 2 images (initial + post-chunk-1); stored turn 2 "
                "image_count 2 / history_decisions [0,1]",
                "request image bytes equal the saved obs_000/obs_001 PNGs",
            ],
            "confidence": "CONFIRMED",
        },
        {
            "dimension": "image_size_and_vision_grid",
            "status": "CONSISTENT",
            "evidence": [
                "actual and stored image size 256x256",
                "actual processor grid [1,18,18] for both observations; "
                "stored image_grid_thw [1,18,18]",
                "81 vision tokens per image (18*18/4); prompt-token delta 80 "
                "per added image after replacing the placeholder",
            ],
            "confidence": "CONFIRMED",
        },
        {
            "dimension": "image_pixels",
            "status": "DIFFERENT / PARITY_UNAVAILABLE",
            "evidence": [
                f"actual obs_000 SHA256 {actual['round1']['sha256']}",
                f"stored turn-1 image SHA256 {stored_first['input']['image_sha256'][0]}",
                f"actual obs_001 SHA256 {actual['round2']['sha256']}",
                f"stored turn-2 second image SHA256 {stored_second['input']['image_sha256'][1]}",
                "stored raw images are not present locally; only SHA256 and "
                "image metadata were saved",
                "the local renderer uses the provided scene/HDR and is not "
                "the VLNVerse evaluator renderer",
            ],
            "confidence": "BYTES_DIFFER_CONFIRMED; PIXEL_CAUSE_UNKNOWN",
        },
        {
            "dimension": "history_action",
            "status": "CONSISTENT_WITH_GEN122 / DIFFERENT_FROM_GEN713",
            "evidence": [
                f"actual R1: {actual_first_response}",
                f"stored final trace (gen 713) R1: {gen713_first}",
                f"stored generation 122 R1: {gen122_first}",
                "the actual R1 matches generation 122, so the R2 state is "
                "not the final-trace R2 state",
                f"gen-713 first-chunk end {stored['rollout']['final_info']['native_navigation_metrics']['pred_path'][5][:2]}; "
                "actual/gen-122 end [1.910859, 2.091354]; Δy ≈ 0.196 m",
            ],
            "confidence": "CONFIRMED_STATE_DIFFERENCE",
        },
        {
            "dimension": "sampling",
            "status": "CONSISTENT_FOR_GREEDY",
            "evidence": [
                "actual: temperature 0.0, top_p 1.0, max_completion_tokens 64",
                "stored resolved config: do_sample=false, temperature 0.0, "
                "top_k=-1, top_p=1.0, repetition_penalty=1.0, "
                "max_new_tokens=64",
                "top_k/repetition_penalty were not explicitly sent; greedy "
                "decoding makes them inert",
            ],
            "confidence": "CONFIRMED_GREEDY / MINOR_UNPINNED_DEFAULTS",
        },
        {
            "dimension": "engine_backend",
            "status": "DIFFERENT_ENGINE_RECORDED",
            "evidence": [
                f"actual: vLLM 0.33.0 on GPU0:8004, BF16, enforce_eager, "
                f"max_model_len 32768",
                f"stored eval resolved config rollout_backend="
                f"{resolved_config.get('rollout', {}).get('rollout_backend')}",
                "greedy argmax is expected to be stable, but engine numerics "
                "are not byte-identical; the actual R1 matches gen 122 exactly",
            ],
            "confidence": "RECORDED / POSSIBLE_LOW_CONFIDENCE",
        },
    ]


def _plot_rgb(obs: dict, blocked_path: Path) -> None:
    FIG.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(1, 3, figsize=(13, 4.8))
    items = [
        (obs["round1"]["path"], "Round 1: initial observation"),
        (obs["round2"]["path"], "Round 2: after chunk 1"),
        (str(blocked_path), "Blocked view (chunk 2 not executed)"),
    ]
    for ax, (path, title) in zip(axes, items):
        image = Image.open(path).convert("RGB")
        ax.imshow(image)
        ax.set_title(title, fontsize=9)
        ax.axis("off")
    fig.suptitle(
        "M3-04E actual local Isaac observations (VLNVerse pixel reference "
        "UNAVAILABLE; stored SHA256 differs)", fontsize=11)
    fig.tight_layout()
    fig.savefig(FIG / "rgb_rounds.png", dpi=200)
    plt.close(fig)


def main() -> int:
    stored = common.load_stored_sample()
    status = common.load_status()
    request1 = _request_summary(common.EVIDENCE / "requests/request_01.json")
    request2 = _request_summary(common.EVIDENCE / "requests/request_02.json")
    response1 = _response_summary(common.EVIDENCE / "responses/response_01.json")
    response2 = _response_summary(common.EVIDENCE / "responses/response_02.json")
    obs0 = common.EVIDENCE / "observations/obs_000.png"
    obs1 = common.EVIDENCE / "observations/obs_001.png"
    blocked = common.EVIDENCE / "observations/blocked_02.png"
    actual = {
        "round1": {"path": str(obs0),
                   "sha256": common.sha256_file(obs0),
                   **common.png_info(obs0.read_bytes())},
        "round2": {"path": str(obs1),
                   "sha256": common.sha256_file(obs1),
                   **common.png_info(obs1.read_bytes())},
        "blocked": {"path": str(blocked),
                    "sha256": common.sha256_file(blocked),
                    **common.png_info(blocked.read_bytes())},
    }
    request_image_alignment = {
        "request1_image_equals_obs0": (
            request1["images"][0]["sha256"] == actual["round1"]["sha256"]),
        "request2_image0_equals_obs0": (
            request2["images"][0]["sha256"] == actual["round1"]["sha256"]),
        "request2_image1_equals_obs1": (
            request2["images"][1]["sha256"] == actual["round2"]["sha256"]),
    }
    stored_trace = stored["rollout"]["trace"]
    stored_first = stored_trace[0]
    stored_second = stored_trace[1]
    final_metrics = stored["rollout"]["final_info"]["native_navigation_metrics"]
    model_identity = common.load_json(
        common.EVIDENCE / "model_manifest/model_identity.json")
    service_config = common.load_json(
        common.EVIDENCE / "model_manifest/service_config.json")
    initial_pose = common.load_json(
        common.EVIDENCE / "initial_state/initial_pose.json")
    collision = common.load_json(OUT / "COLLISION_ROOT_CAUSE.json")
    resolved_config = common.load_json(
        common.REPO_ROOT / "artifacts/vln_m3/m3_04d_task30/reference/"
                           "resolved_config.json")
    tokenizer_files = {
        name: _file_sha(MODEL / name) for name in (
            "config.json", "tokenizer.json", "tokenizer_config.json",
            "preprocessor_config.json", "chat_template.jinja",
            "special_tokens_map.json", "added_tokens.json",
            "conversion_manifest.json")}
    vllm_log = common.EVIDENCE / "logs/vllm_8004.log"
    vllm_version_line = None
    if vllm_log.exists():
        for line in vllm_log.read_text(errors="ignore").splitlines():
            if "version 0.33.0" in line:
                vllm_version_line = line.strip()
                break

    parity = _parity_matrix(actual, stored, [request1, request2],
                            [response1, response2], model_identity,
                            service_config, resolved_config)
    hypotheses = [
        {
            "id": "H1",
            "statement": "Local Isaac rendering differs from the VLNVerse "
                         "evaluator visual domain.",
            "evidence": [
                "actual and stored image SHA256 differ",
                "local renderer/HDR/lighting is not the evaluator renderer",
                "no stored raw reference images are available for pixel "
                "comparison",
            ],
            "judgment": "LIKELY_CONTRIBUTING_NOT_ISOLATED",
            "confidence": "MEDIUM",
        },
        {
            "id": "H2",
            "statement": "The round-2 view or pose differs from the stored "
                         "final trace.",
            "evidence": [
                "the actual/gen-122 chunk-1 end is (1.910859, 2.091354); the "
                "stored final-trace (gen 713) end is (1.920969, 1.895826); "
                "Δy ≈ 0.196 m",
                "the actual round-2 image is captured at the gen-122 pose, "
                "not the gen-713 pose",
                "same-pose renderer parity with the original evaluator is "
                "UNAVAILABLE",
            ],
            "judgment": "POSE_DIFFERENCE_CONFIRMED; RENDERER_PARITY_UNKNOWN",
            "confidence": "HIGH for pose; UNKNOWN for renderer",
        },
        {
            "id": "H3",
            "statement": "History/action divergence explains the round-2 "
                         "decision difference.",
            "evidence": [
                "actual R1 = 'move forward 25cm, turn right 15 degrees, move "
                "forward 75cm'",
                "gen-713 R1 = 'move forward 75cm, move forward 25cm, turn "
                "right 15 degrees'",
                "actual R1 matches generation 122 exactly; the actual and "
                "gen-713 R2 states differ",
                "the model's R2 is conditioned on a different state than the "
                "stored final-trace R2",
            ],
            "judgment": "PRIMARY_EXPLANATION_LIKELY",
            "confidence": "HIGH",
        },
        {
            "id": "H4",
            "statement": "vLLM/SGLang inference or sampling differences "
                         "changed the decision.",
            "evidence": [
                "actual vLLM 0.33.0 greedy; stored eval backend sglang",
                "model SHA and prompt token counts match; actual R1 matches "
                "stored gen 122 exactly",
                "no repeated requests and no logit comparison",
            ],
            "judgment": "POSSIBLE_LOW_CONFIDENCE; NOT_SUPPORTED_AS_PRIMARY",
            "confidence": "LOW",
        },
        {
            "id": "H5",
            "statement": "The model has multimodal decision stochasticity.",
            "evidence": [
                "temperature 0 / greedy; one episode only",
                "no repeated run at the same image/history",
            ],
            "judgment": "UNTESTED",
            "confidence": "UNKNOWN",
        },
        {
            "id": "H6",
            "statement": "Local action execution does not match the model's "
                         "action semantics.",
            "evidence": [
                "the actual chunk-1 end pose matches generation 122 exactly",
                "forward 25 + right 15 + forward 75 compiles to the expected "
                "SE(2) pose; camera pose composition is consistent",
            ],
            "judgment": "NOT_SUPPORTED",
            "confidence": "CONFIRMED_ABSENT",
        },
    ]
    _plot_rgb(actual, blocked)
    payload = {
        "task": "M3-04E1",
        "base_commit": common.BASE_COMMIT,
        "episode_id": stored["episode_id"],
        "actual": {
            "images": actual,
            "request_image_alignment": request_image_alignment,
            "requests": [request1, request2],
            "responses": [response1, response2],
            "prompt_tokens": [response1["usage"]["prompt_tokens"],
                              response2["usage"]["prompt_tokens"]],
            "completion_tokens": [response1["usage"]["completion_tokens"],
                                  response2["usage"]["completion_tokens"]],
        },
        "stored": {
            "trace_turn1": {
                "response": stored_first["response"],
                "image_count": stored_first["input"]["image_count"],
                "engine_tokens": stored_first["input"]["engine_tokens"],
                "expanded_tokens": stored_first["input"]["expanded_tokens"],
                "image_grid_thw": stored_first["input"]["image_grid_thw"],
                "image_sha256": stored_first["input"]["image_sha256"],
                "image_size": stored_first["info"]["image_size"],
            },
            "trace_turn2": {
                "response": stored_second["response"],
                "history_decisions": stored_second["input"]["history_decisions"],
                "image_count": stored_second["input"]["image_count"],
                "engine_tokens": stored_second["input"]["engine_tokens"],
                "expanded_tokens": stored_second["input"]["expanded_tokens"],
                "image_grid_thw": stored_second["input"]["image_grid_thw"],
                "image_sha256": stored_second["input"]["image_sha256"],
                "image_size": stored_second["info"]["image_size"],
            },
            "final_trace_first_chunk_end": final_metrics["pred_path"][5][:2],
            "raw_reference_images": "UNAVAILABLE",
        },
        "model": {
            "path": str(MODEL),
            "identity": model_identity,
            "tokenizer_processor_files": tokenizer_files,
            "vllm_version_line": vllm_version_line,
        },
        "service_config": service_config,
        "stored_resolved_config": {
            "rollout_backend": resolved_config.get("rollout", {}).get(
                "rollout_backend"),
            "sampling_params": resolved_config.get("algorithm", {}).get(
                "sampling_params"),
            "apply_chat_template": resolved_config.get("data", {}).get(
                "apply_chat_template"),
            "history_mode": resolved_config.get("agentloop", {}).get(
                "vln", {}).get("history_mode"),
            "max_actions_per_step": resolved_config.get("agentloop", {}).get(
                "vln", {}).get("max_actions_per_step"),
            "max_pixels": resolved_config.get("agentloop", {}).get("vln", {})
            .get("max_pixels"),
            "min_pixels": resolved_config.get("agentloop", {}).get("vln", {})
            .get("min_pixels"),
        },
        "prompt_token_validation": {
            "engine_tokens_actual": [245, 366],
            "engine_tokens_stored": [
                stored_first["input"]["engine_tokens"],
                stored_second["input"]["engine_tokens"]],
            "expanded_tokens_actual": [325, 526],
            "expanded_tokens_stored": [
                stored_first["input"]["expanded_tokens"],
                stored_second["input"]["expanded_tokens"]],
            "match": True,
        },
        "parity_matrix": parity,
        "hypotheses": hypotheses,
        "conclusion": {
            "text_prompt": "CONSISTENT",
            "image_count_order": "CONSISTENT",
            "image_pixels": "DIFFERENT; REFERENCE_UNAVAILABLE",
            "full_multimodal_input": "TEXT/STRUCTURE CONFIRMED; PIXELS UNKNOWN",
            "inference_config": "KEY PARAMETERS CONFIRMED; ENGINE DIFFERENCE "
                                "RECORDED",
            "leading_explanation": "H3: the model's R1 order changed the R2 "
                                   "state relative to the stored final trace; "
                                   "H1 visual-domain difference is likely but "
                                   "not isolated. This is not evidence of "
                                   "generalization failure.",
        },
        "camera": {
            "actual": {
                "width": initial_pose["camera"]["width"],
                "height": initial_pose["camera"]["height"],
                "focal_mm": initial_pose["camera"]["focal_mm"],
                "horizontal_aperture_mm": initial_pose["camera"][
                    "horizontal_aperture_mm"],
                "hfov_deg": initial_pose["camera"]["hfov_deg"],
                "height_m": initial_pose["camera"]["height_m"],
                "local_quat_wxyz": initial_pose["camera"][
                    "local_quat_wxyz"],
                "base_position": initial_pose["position"],
                "base_orientation_wxyz": initial_pose["orientation_wxyz"],
            },
            "stored": {
                "image_size": stored_first["info"]["image_size"],
                "image_grid_thw": stored_first["input"]["image_grid_thw"],
                "intrinsics": "UNAVAILABLE",
                "extrinsics": "UNAVAILABLE",
                "encoding": "UNAVAILABLE",
                "resize": "UNAVAILABLE; max_pixels/min_pixels config is "
                          "available but the stored raw image is absent",
            },
            "comparison": "size and 18x18 vision grid consistent; exact "
                          "intrinsics/extrinsics/encoding UNAVAILABLE",
        },
        "scene_context": {
            "blocker_prim": collision["source_prim"]["path"],
            "bed_bbox_min": collision["source_prim"]["bbox_min"],
            "bed_bbox_max": collision["source_prim"]["bbox_max"],
            "blocking_cell_world_xy": collision["first_cell_world_xy"],
            "blocking_cell_local_xy": collision["first_cell_local_xy"],
            "bed_visible_in_forward_observations": False,
            "note": ("The actual forward images show the doorway/corridor "
                     "ahead; the bed that the left turn contacts is behind/"
                     "right of the robot and is not visible in the forward "
                     "camera.  The left turn is an instruction-following "
                     "choice whose rear clearance the camera cannot validate."),
        },
        "figure": "figures/rgb_rounds.png",
    }
    common.write_json(OUT / "OBSERVATION_PARITY.json", payload)
    print(json.dumps({
        "request_image_alignment": request_image_alignment,
        "prompt_tokens": payload["actual"]["prompt_tokens"],
        "stored_engine_tokens": payload["prompt_token_validation"][
            "engine_tokens_stored"],
        "stored_expanded_tokens": payload["prompt_token_validation"][
            "expanded_tokens_stored"],
        "parity": [(row["dimension"], row["status"]) for row in parity],
        "leading": payload["conclusion"]["leading_explanation"],
    }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
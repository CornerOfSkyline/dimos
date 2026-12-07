#!/usr/bin/env python3
"""M3-04E: one task30 step500 closed-loop episode in DimOS + Isaac.

The DimOS-side runner owns the model conversation, the task30 history, the
ActionChunkCompiler, the M3-04A reference planner/executor, budget, STOP and
metrics.  Isaac Sim runs in a separate local service process (because the
Isaac Python environment cannot import the full DimOS package) and exposes
only a reference motion surface: set_pose / get_pose / capture.

Run from the repository with the DimOS venv:
  PYTHONPATH=<worktree>/dimos <dimos-venv>/bin/python \
    artifacts/.../tools/run_closed_loop.py ...
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

from dimos.navigation.experimental.active_vln.flash_motion import (
    ActionChunkCompiler,
    FlashReferenceChunkExecutor,
    FlashReferenceExecutor,
    GridCollisionMap,
    Pose2D,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    ACTION_STOP,
    PolicyAction,
)
from dimos.navigation.experimental.active_vln.task30_closed_loop import (
    EndReason,
    EpisodeBudget,
    MAX_MODEL_REQUESTS,
    MAX_PRIMITIVE_ACTIONS,
    ObservationGuard,
    SUCCESS_RADIUS_M,
    build_task30_messages,
    compute_navigation_metrics,
    parse_task30_response,
)

EXPECTED_MODEL_SHA256 = (
    "cf169fc081de97720151439fa375adfb66e7fe88930e6386cc8c3856585381f6")
EXPECTED_SOURCE_SHA256 = (
    "bab2952c18765e2ebdd5514b2ea58dd416b825ae5a9c8273c1d91c65acf87d59")
MODEL_PATH = "/home/zjf/models/task30/step_0500_hf"
MODEL_NAME = "task30_step500"


def sha256_file(path: Path, *, chunk: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def quat_wxyz_to_yaw(q: list[float]) -> float:
    w, x, y, z = q
    return math.atan2(2.0 * (w * z + x * y),
                      1.0 - 2.0 * (y * y + z * z))


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=1, ensure_ascii=False) + "\n")


def http_json(url: str, *, body: dict | None = None,
              timeout: float = 120.0) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json"},
        method="POST" if body is not None else "GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode())


class RemoteSurface:
    """ReferenceMotionSurface over the local Isaac Unix-socket service."""

    def __init__(self, socket_path: str,
                 collision_map: GridCollisionMap) -> None:
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(120.0)
        self._sock.connect(socket_path)
        self._buffer = b""
        self._collision = collision_map

    def _rpc(self, payload: dict) -> dict:
        self._sock.sendall((json.dumps(payload) + "\n").encode())
        while b"\n" not in self._buffer:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise RuntimeError("Isaac reference service closed the socket")
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        response = json.loads(line)
        if not response.get("ok"):
            raise RuntimeError(
                f"Isaac service error: {response.get('error')}")
        return response

    def get_pose(self) -> Pose2D:
        pose = self._rpc({"cmd": "get_pose"})["pose"]
        return Pose2D(float(pose["x"]), float(pose["y"]),
                      float(pose["yaw"]))

    def set_pose(self, pose: Pose2D) -> None:
        self._rpc({"cmd": "set_pose",
                   "pose": {"x": pose.x, "y": pose.y, "yaw": pose.yaw}})

    def render_capture(self) -> dict:
        return self._rpc({"cmd": "capture"})["capture"]

    @property
    def collision_map(self) -> GridCollisionMap:
        return self._collision

    def close(self) -> None:
        try:
            self._rpc({"cmd": "shutdown"})
        except Exception:
            pass
        try:
            self._sock.close()
        except Exception:
            pass


def start_isaac_service(args: argparse.Namespace, out: Path,
                        socket_path: str) -> tuple[subprocess.Popen, dict]:
    isaac_out = out / "isaac"
    isaac_out.mkdir(parents=True, exist_ok=True)
    ready_path = isaac_out / "ready.json"
    if ready_path.exists():
        ready_path.unlink()
    if os.path.exists(socket_path):
        os.unlink(socket_path)
    log_path = out / "logs" / "isaac_service.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log = log_path.open("wb")
    env = os.environ.copy()
    env["OMNI_KIT_ACCEPT_EULA"] = "YES"
    env["CUDA_VISIBLE_DEVICES"] = "0"
    env["PYTHONPATH"] = str(Path(args.repo_root) / "dimos")
    command = [
        args.isaac_python, args.service_script,
        "--scene", str(Path(args.scene).resolve()),
        "--out", str(isaac_out),
        "--socket", socket_path,
        "--resolution", str(args.resolution),
        "--width", str(args.width),
        "--height", str(args.height),
        "--focal", str(args.focal),
        "--aperture", str(args.aperture),
        "--camera-height", str(args.camera_height),
    ]
    process = subprocess.Popen(
        command, cwd=args.repo_root, env=env,
        stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    deadline = time.time() + 300.0
    while time.time() < deadline:
        if ready_path.exists():
            ready = json.loads(ready_path.read_text())
            return process, ready
        if process.poll() is not None:
            log.close()
            raise RuntimeError(
                f"Isaac service exited before ready: {log_path}")
        time.sleep(1.0)
    process.terminate()
    log.close()
    raise RuntimeError(f"Isaac service readiness timeout: {log_path}")


def load_grid(ready: dict) -> GridCollisionMap:
    import numpy as np
    with np.load(ready["map_npz"]) as data:
        return GridCollisionMap(
            data["obstacle"], data["support"],
            tuple(float(v) for v in data["origin"]),
            float(data["resolution"]),
            tuple(float(v) for v in data["footprint"]))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", default="/home/zjf/workspace/dimos_ws-m3-04e")
    parser.add_argument("--scene", required=True)
    parser.add_argument("--episode", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--socket",
                        default="/home/zjf/.claude/jobs/35a88957/tmp/"
                                "m3_04e_closed_loop.sock")
    parser.add_argument("--isaac-python",
                        default="/home/zjf/miniforge3/envs/vln_isaac51/bin/python")
    parser.add_argument("--service-script", required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8004/v1")
    parser.add_argument("--model", default=MODEL_NAME)
    parser.add_argument("--max-requests", type=int, default=MAX_MODEL_REQUESTS)
    parser.add_argument("--max-primitives", type=int,
                        default=MAX_PRIMITIVE_ACTIONS)
    parser.add_argument("--request-timeout", type=float, default=120.0)
    parser.add_argument("--resolution", type=float, default=0.02)
    parser.add_argument("--width", type=int, default=256)
    parser.add_argument("--height", type=int, default=256)
    parser.add_argument("--focal", type=float, default=18.0)
    parser.add_argument("--aperture", type=float, default=36.0)
    parser.add_argument("--camera-height", type=float, default=1.25)
    parser.add_argument("--skip-model-sha", action="store_true")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for name in ("logs", "requests", "responses", "observations",
                 "actions", "trajectory", "model_manifest", "initial_state"):
        (out / name).mkdir(parents=True, exist_ok=True)
    started_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    episode = json.loads(Path(args.episode).read_text())
    instruction = episode["instruction"]
    start_position = episode["start_position"]
    start_yaw = quat_wxyz_to_yaw(episode["start_orientation_wxyz"])
    start_pose = Pose2D(float(start_position[0]), float(start_position[1]),
                        start_yaw)
    goal = episode["goal"]
    reference_path = episode["reference_path"]
    budget = EpisodeBudget(max_model_requests=args.max_requests,
                           max_primitive_actions=args.max_primitives)
    service: subprocess.Popen | None = None
    surface: RemoteSurface | None = None
    status: dict = {
        "task": "M3-04E-TASK30-DIMOS-CLOSED-LOOP",
        "episode_id": episode["episode_id"],
        "started_at": started_at,
        "status": "NOT_RUN",
        "end_reason": None,
        "model_requests": 0,
        "primitive_actions": 0,
        "observations": 0,
        "collisions": 0,
        "blocked_actions": 0,
        "error": None,
        "declarations": {
            "Real Robot Connection": "NOT_PERFORMED",
            "Real Robot Motion": "NOT_PERFORMED",
            "Model Training": "NOT_PERFORMED",
            "PPO Modification": "NOT_PERFORMED",
            "Existing 8003 Service": "UNCHANGED",
            "Default Policy Path": "UNCHANGED",
            "V2": "OFF",
            "PR Merge": "NOT_AUTHORIZED",
        },
    }
    final_metrics = None
    end_reason = None
    stop_emitted = False
    collisions = 0
    blocked_actions = 0
    observations: list[bytes] = []
    responses: list[str] = []
    predicted_path: list[list[float]] = [
        [start_pose.x, start_pose.y, 0.0]]
    guard = ObservationGuard()
    try:
        service, ready = start_isaac_service(args, out, args.socket)
        write_json(out / "isaac_service_ready.json", ready)
        grid = load_grid(ready)
        surface = RemoteSurface(args.socket, grid)
        surface.set_pose(start_pose)
        cap_a = surface.render_capture()
        check_pose = start_pose.rotated(math.radians(15.0))
        surface.set_pose(check_pose)
        cap_b = surface.render_capture()
        surface.set_pose(start_pose)
        cap0 = surface.render_capture()
        preflight = {
            "start_pose": {"x": start_pose.x, "y": start_pose.y,
                           "yaw": start_pose.yaw},
            "capture_a": cap_a,
            "capture_b_turn15": cap_b,
            "capture_initial": cap0,
            "turn_changed_view": cap_a["sha256"] != cap_b["sha256"],
            "reset_matches_initial": cap_a["sha256"] == cap0["sha256"],
            "grid_shape_yx": list(grid.obstacle.shape),
            "grid_origin_xy": list(grid.origin),
            "grid_resolution_m": grid.resolution,
        }
        write_json(out / "initial_state" / "render_preflight.json", preflight)
        if not preflight["turn_changed_view"]:
            raise RuntimeError("renderer did not change after a 15 degree turn")
        initial_raw = Path(cap0["path"]).read_bytes()
        (out / "initial_state" / "initial_rgb.png").write_bytes(initial_raw)
        (out / "observations" / "obs_000.png").write_bytes(initial_raw)
        write_json(out / "initial_state" / "initial_pose.json", {
            "episode_id": episode["episode_id"],
            "position": [start_pose.x, start_pose.y, 0.0],
            "orientation_wxyz": episode["start_orientation_wxyz"],
            "yaw_rad": start_yaw,
            "yaw_deg": math.degrees(start_yaw),
            "camera": ready["camera"],
            "capture_id": cap0["capture_id"],
            "image_sha256": cap0["sha256"],
        })
        observations.append(initial_raw)
        if not guard.accept(capture_id=cap0["capture_id"],
                            sha256=cap0["sha256"], moved=False):
            raise RuntimeError("initial observation was rejected")
        model_identity = {
            "model_path": MODEL_PATH,
            "served_model": args.model,
            "expected_converted_sha256": EXPECTED_MODEL_SHA256,
            "expected_source_sha256": EXPECTED_SOURCE_SHA256,
            "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                        time.gmtime()),
        }
        model_file = Path(MODEL_PATH) / "model.safetensors"
        if not args.skip_model_sha:
            actual = sha256_file(model_file)
            model_identity["actual_converted_sha256"] = actual
            if actual != EXPECTED_MODEL_SHA256:
                status["end_reason"] = EndReason.MODEL_IDENTITY_ERROR
                raise RuntimeError(
                    f"model checksum mismatch: {actual} != {EXPECTED_MODEL_SHA256}")
        try:
            models = http_json(args.base_url.rstrip("/") + "/models",
                               timeout=15.0)
            model_identity["served_models"] = models
            ids = [item.get("id") for item in models.get("data", [])]
            if args.model not in ids:
                status["end_reason"] = EndReason.MODEL_IDENTITY_ERROR
                raise RuntimeError(
                    f"served model identity mismatch: {ids} does not contain "
                    f"{args.model}")
        except Exception as exc:
            model_identity["error"] = f"{type(exc).__name__}: {exc}"
            status["end_reason"] = EndReason.SERVICE_FAILURE
            write_json(out / "model_manifest" / "model_identity.json",
                       model_identity)
            raise
        write_json(out / "model_manifest" / "model_identity.json",
                   model_identity)
        write_json(out / "model_manifest" / "service_config.json", {
            "base_url": args.base_url,
            "model": args.model,
            "temperature": 0.0,
            "top_p": 1.0,
            "max_completion_tokens": 64,
            "max_model_len": 32768,
            "max_pixels": 65536,
            "min_pixels": 3136,
            "dtype": "bfloat16",
            "history_mode": "full",
            "apply_chat_template": False,
            "prompt_format": "no_think_no_tag",
            "max_actions_per_step": 3,
            "limit_mm_per_prompt": {"image": 16, "video": 0},
        })
        executor = FlashReferenceChunkExecutor(FlashReferenceExecutor(surface))
        request_index = 0
        while request_index < args.max_requests:
            if not budget.begin_request():
                end_reason = EndReason.MAX_MODEL_REQUESTS
                break
            request_index += 1
            messages = build_task30_messages(
                instruction, observations, responses)
            body = {
                "model": args.model,
                "messages": messages,
                "max_completion_tokens": 64,
                "temperature": 0.0,
                "top_p": 1.0,
            }
            request_path = out / "requests" / f"request_{request_index:02d}.json"
            write_json(request_path, body)
            write_json(out / "requests" / f"request_{request_index:02d}_meta.json", {
                "request_index": request_index,
                "n_observations": len(observations),
                "n_responses": len(responses),
                "image_sha256": [
                    hashlib.sha256(raw).hexdigest() for raw in observations],
                "instruction": instruction,
                "user_text_first": (
                    "[Initial Observation]:\n\n\nInstruction: "
                    f"{instruction}\nDecide your next action. \n"
                    "You can take up to 3 actions at a time, separated by ','. "),
                "request_sha256": hashlib.sha256(
                    json.dumps(body, sort_keys=True).encode()).hexdigest(),
            })
            request_started = time.time()
            try:
                response = http_json(
                    args.base_url.rstrip("/") + "/chat/completions",
                    body=body, timeout=args.request_timeout)
                error = None
            except Exception as exc:
                response = None
                error = f"{type(exc).__name__}: {exc}"
            latency = time.time() - request_started
            response_record = {
                "request_index": request_index,
                "status": "ERROR" if error else "OK",
                "error": error,
                "latency_s": latency,
                "response": response,
            }
            write_json(out / "responses" /
                       f"response_{request_index:02d}.json", response_record)
            if error is not None:
                end_reason = EndReason.SERVICE_FAILURE
                status["error"] = error
                break
            try:
                text = response["choices"][0]["message"]["content"] or ""
                finish_reason = response["choices"][0].get("finish_reason")
            except Exception as exc:
                end_reason = EndReason.SERVICE_FAILURE
                status["error"] = f"malformed response: {exc}"
                break
            text = text.strip()
            parsed = parse_task30_response(text)
            write_json(out / "responses" / f"parsed_{request_index:02d}.json", {
                "request_index": request_index,
                "raw_response": text,
                "finish_reason": finish_reason,
                "actions": [action.to_dict() for action in parsed.actions],
                "terminal": parsed.terminal,
                "error": parsed.error,
            })
            if not parsed.ok:
                end_reason = EndReason.UNPARSABLE_ACTION
                status["error"] = parsed.error
                break
            execution_actions = list(parsed.actions)
            if parsed.terminal:
                execution_actions.append(PolicyAction(
                    ACTION_STOP, "stop", 0.0, "none"))
            if not budget.can_execute(len(execution_actions)):
                end_reason = EndReason.MAX_PRIMITIVE_ACTIONS
                status["detail"] = (
                    "primitive action budget would be exceeded; chunk not "
                    "executed and not silently shortened")
                break
            pose_before = surface.get_pose()
            try:
                chunk_result = executor.execute(
                    execution_actions,
                    run_id=f"m3_04e_{episode['episode_id']}",
                    terminal_intent=parsed.terminal)
            except Exception as exc:
                end_reason = EndReason.EXECUTION_PARTIAL
                status["error"] = f"{type(exc).__name__}: {exc}"
                break
            chunk_record = {
                "request_index": request_index,
                "pose_before": pose_before.as_dict(),
                "raw_response": text,
                "terminal": parsed.terminal,
                "execution_actions": [a.to_dict() for a in execution_actions],
                "budget_before": budget.as_dict(),
                "result": chunk_result.as_dict(),
            }
            write_json(out / "actions" /
                       f"chunk_{request_index:02d}.json", chunk_record)
            if chunk_result.status == "BLOCKED":
                end_reason = EndReason.COLLISION_BLOCKED
                collisions += 1
                blocked_actions += len(execution_actions)
                blocked_capture = surface.render_capture()
                (out / "observations" /
                 f"blocked_{request_index:02d}.png").write_bytes(
                    Path(blocked_capture["path"]).read_bytes())
                status["error"] = (
                    f"chunk blocked: {chunk_result.reason}")
                break
            executed = len(chunk_result.actual_poses)
            if chunk_result.status == "PARTIAL":
                for pose in chunk_result.actual_poses:
                    predicted_path.append([pose.x, pose.y, 0.0])
                budget.record_actions(executed)
                end_reason = EndReason.EXECUTION_PARTIAL
                blocked_actions += len(execution_actions) - executed
                status["error"] = (
                    f"execution partial: {chunk_result.reason}")
                break
            if chunk_result.status != "COMPLETED":
                end_reason = EndReason.SCENE_ANOMALY
                status["error"] = (
                    f"unexpected execution status: {chunk_result.status}")
                break
            if executed != len(execution_actions):
                end_reason = EndReason.EXECUTION_PARTIAL
                status["error"] = (
                    f"executed {executed} of {len(execution_actions)} actions")
                break
            for pose in chunk_result.actual_poses:
                predicted_path.append([pose.x, pose.y, 0.0])
            budget.record_actions(executed)
            action_results = chunk_result.action_results
            capture = None
            if action_results:
                diagnostics = action_results[-1].get("diagnostics") or {}
                capture = diagnostics.get("capture")
            if not isinstance(capture, dict) or not capture.get("capture_id"):
                end_reason = EndReason.SCENE_ANOMALY
                status["error"] = "final chunk capture missing"
                break
            moved = any(action.action_id != ACTION_STOP
                        for action in execution_actions)
            if not guard.accept(capture_id=capture["capture_id"],
                                sha256=capture["sha256"], moved=moved):
                end_reason = EndReason.STALE_OBSERVATION
                status["error"] = "capture did not change after motion"
                break
            final_raw = Path(capture["path"]).read_bytes()
            obs_path = out / "observations" / f"obs_{request_index:03d}.png"
            obs_path.write_bytes(final_raw)
            observations.append(final_raw)
            if parsed.terminal:
                stop_emitted = True
                end_reason = EndReason.STOP
                break
            responses.append(text)
        if end_reason is None:
            end_reason = EndReason.MAX_MODEL_REQUESTS
        final_metrics = compute_navigation_metrics(
            predicted_path, reference_path, goal,
            stop_emitted=stop_emitted,
            primitive_actions=budget.primitive_actions,
            model_calls=budget.model_requests,
            collisions=collisions,
            blocked_actions=blocked_actions,
            end_reason=end_reason,
            success_radius=episode.get("success_radius_m",
                                       SUCCESS_RADIUS_M))
        blocked_reasons = {
            EndReason.COLLISION_BLOCKED, EndReason.EXECUTION_PARTIAL,
            EndReason.SCENE_ANOMALY, EndReason.STALE_OBSERVATION,
            EndReason.UNPARSABLE_ACTION, EndReason.SERVICE_FAILURE,
            EndReason.MODEL_IDENTITY_ERROR,
        }
        if end_reason in blocked_reasons:
            label = "BLOCKED"
        elif final_metrics.success and stop_emitted:
            label = "PASS"
        elif budget.model_requests > 0:
            label = "PARTIAL_PASS"
        else:
            label = "NOT_RUN"
        status.update({
            "status": label,
            "end_reason": end_reason,
            "success": final_metrics.success,
            "stop_emitted": stop_emitted,
            "model_requests": budget.model_requests,
            "primitive_actions": budget.primitive_actions,
            "observations": len(observations),
            "collisions": collisions,
            "blocked_actions": blocked_actions,
            "metrics": final_metrics.as_dict(),
            "budget": budget.as_dict(),
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                         time.gmtime()),
        })
        write_json(out / "trajectory" / "trajectory.json", {
            "episode_id": episode["episode_id"],
            "initial_pose": {"x": start_pose.x, "y": start_pose.y,
                             "yaw": start_pose.yaw},
            "predicted_path": predicted_path,
            "reference_path": reference_path,
            "goal": goal,
            "success_radius_m": episode.get("success_radius_m", 3.0),
            "stop_emitted": stop_emitted,
            "end_reason": end_reason,
        })
        write_json(out / "trajectory" / "metrics.json",
                   final_metrics.as_dict())
        write_json(out / "M3_04E_STATUS.json", status)
        write_json(out / "run.json", {
            "args": vars(args),
            "episode": episode,
            "ready": ready,
            "model_identity": model_identity,
            "status": status,
        })
        print(json.dumps(status, indent=1))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        status.update({
            "status": "BLOCKED",
            "end_reason": status.get("end_reason") or "SCENE_ANOMALY",
            "error": f"{type(exc).__name__}: {exc}",
            "model_requests": budget.model_requests,
            "primitive_actions": budget.primitive_actions,
            "observations": len(observations),
            "collisions": collisions,
            "blocked_actions": blocked_actions,
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                         time.gmtime()),
        })
        write_json(out / "M3_04E_STATUS.json", status)
        return 1
    finally:
        if surface is not None:
            surface.close()
        if service is not None:
            try:
                service.wait(timeout=30)
            except Exception:
                service.terminate()
                try:
                    service.wait(timeout=10)
                except Exception:
                    service.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
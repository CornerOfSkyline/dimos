#!/usr/bin/env python3
# Copyright 2026 Dimensional Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""FLASH reference-only ActiveVLN navigation runner."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
from pathlib import Path
import socket
import time
import uuid

from dimos.navigation.experimental.active_vln.flash_motion import (
    ActionChunkCompiler,
    Pose2D,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    ActiveVlnPolicyAdapter,
    PolicyModelIdentity,
)
from dimos.simulation.isaac_go2.observation import (
    ModelObservation,
    ObservationBinder,
    ObservationEnvelope,
    ObservationGateConfig,
)


class ReferenceClient:
    def __init__(self, endpoint: str) -> None:
        self.path = endpoint[len("unix://"):] if endpoint.startswith(
            "unix://") else endpoint
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(120.0)
        self.sock.connect(self.path)
        self._buffer = b""

    def request(self, payload: dict) -> dict:
        self.sock.sendall((json.dumps(payload) + "\n").encode())
        while b"\n" not in self._buffer:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise RuntimeError("reference server closed")
            self._buffer += chunk
        line, self._buffer = self._buffer.split(b"\n", 1)
        response = json.loads(line)
        if not response.get("ok", False):
            raise RuntimeError(f"reference server error: {response}")
        return response

    def close(self) -> None:
        try:
            self.request({"cmd": "close"})
        except Exception:
            pass
        self.sock.close()


def _yaw(pose: dict) -> float:
    q = pose["orientation"]
    x, y, z, w = (float(q[0]), float(q[1]), float(q[2]), float(q[3]))
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


def _pose2d(pose: dict) -> Pose2D:
    return Pose2D(float(pose["position"][0]), float(pose["position"][1]),
                  _yaw(pose))


def _observation(capture: dict, *, run_id: str, seq: int,
                 binder: ObservationBinder) -> tuple[ModelObservation, str]:
    raw = base64.b64decode(capture["image_b64"])
    sha = hashlib.sha256(raw).hexdigest()
    if sha != capture["image_sha256"]:
        raise RuntimeError("image hash mismatch")
    now_wall = time.time()
    envelope = ObservationEnvelope(
        schema_version="m3_02b.observation/2",
        envelope_id=str(uuid.uuid4()),
        capture_id=str(capture["capture_id"]),
        server_id="m3-flash-ref",
        session_epoch=1,
        observation_seq=int(seq),
        capture_wall_time_s=float(capture["wall_time_s"]),
        capture_sim_time_s=float(capture["sim_time_s"]),
        receipt_wall_time_s=now_wall,
        receipt_monotonic_ns=time.monotonic_ns(),
        client_publish_wall_time_s=now_wall,
        server_publish_wall_time_s=None,
        capture_seq=None,
        capture_time_source="flash_reference_camera_capture",
        publish_time_source="local_reference_socket",
        capture_seq_source="reference_world_sequence",
        armed_run_id=run_id,
        armed_run_generation=1,
        image_width=int(capture["width"]),
        image_height=int(capture["height"]),
        image_channels=3,
        image_encoding="raw_rgb8",
        image_format="RGB",
        image_sha256=sha,
        image_bytes=len(raw),
        pose=capture["pose"],
        tf=capture["tf"],
        calibration=capture.get("calibration"),
        health_fresh=True,
        health_stale_s=0.0,
        observed_rest=True,
        backend_kind="flash_reference",
        backend_simulated=True,
    )
    payload = ModelObservation(
        envelope=envelope, image_bytes=raw,
        image_width=envelope.image_width, image_height=envelope.image_height,
        image_format="RGB", frame_id="front_camera_optical",
        image_ts=float(capture["wall_time_s"]))
    binder.submit(payload)
    return payload, envelope.envelope_id


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--instruction", required=True)
    parser.add_argument("--target-x", type=float, required=True)
    parser.add_argument("--target-y", type=float, required=True)
    parser.add_argument("--success-distance", type=float, default=0.75)
    parser.add_argument("--max-turns", type=int, default=12)
    parser.add_argument("--identity", required=True)
    parser.add_argument("--base-url", default="http://localhost:8003/v1")
    parser.add_argument("--model", default="activevln")
    parser.add_argument("--run-id", default="m3-04a-flash")
    parser.add_argument("--task-timeout-s", type=float, default=240.0)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    frames = out / "frames"
    frames.mkdir()
    identity_doc = json.loads(Path(args.identity).read_text())
    identity = PolicyModelIdentity(
        repo=identity_doc["repo"], revision=identity_doc["revision"],
        served_model=args.model, endpoint=args.base_url,
        checkpoint_manifest_sha256=identity_doc["weights_manifest_sha256"])
    client = ReferenceClient(args.endpoint)
    # The reference surface is an explicit fixture (backend_kind
    # "flash_reference"); the M3-02B gate supports fixtures only in the
    # replay clock domain.  The run record marks this explicitly.
    binder = ObservationBinder(
        ObservationGateConfig(expected_width=320, expected_height=240),
        allow_fixture=True, clock_domain="replay")
    policy = ActiveVlnPolicyAdapter(
        base_url=args.base_url, model=args.model, identity=identity,
        require_verified_identity=True, max_pixels=80000,
        temperature=0.2, top_p=0.8, max_completion_tokens=512,
        request_timeout_s=120.0)
    compiler = ActionChunkCompiler()
    record = {
        "task": "M3-04A-LIVE-FLASH", "mode": "FLASH_REFERENCE",
        "reference_only": True, "observation_domain": "replay_fixture",
        "physical_success": False, "instruction": args.instruction,
        "target": {"x": args.target_x, "y": args.target_y},
        "success_distance_m": args.success_distance,
        "run_id": args.run_id, "started_at": time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "max_turns": args.max_turns, "captures": [], "turns": [],
    }
    begun = policy.begin_run(args.instruction, run_id=args.run_id)
    if begun.get("status") != "RUNNING":
        raise SystemExit(f"policy begin failed: {begun}")
    deadline = time.monotonic() + args.task_timeout_s
    current = client.request({"cmd": "reset"})["capture"]
    model_stop = False
    final_pose: Pose2D | None = None
    try:
        for turn in range(1, args.max_turns + 1):
            if time.monotonic() >= deadline:
                record["terminal"] = "TASK_TIMEOUT"
                break
            payload, envelope_id = _observation(
                current, run_id=args.run_id, seq=turn, binder=binder)
            current_pose = _pose2d(payload.envelope.pose)
            input_path = frames / f"turn_{turn:02d}_input.jpg"
            try:
                import numpy as np
                from PIL import Image
                arr = np.frombuffer(payload.image_bytes, dtype=np.uint8).reshape(
                    payload.image_height, payload.image_width, 3)
                Image.fromarray(arr).save(input_path, format="JPEG", quality=92)
            except Exception:
                input_path = None
            result = policy.step_from_binder(
                binder, envelope_id, now_monotonic_ns=time.monotonic_ns(),
                now_wall_s=time.time(), current_server_id="m3-flash-ref",
                current_session_epoch=1, require_live_run=False,
                current_run_generation=1)
            turn_record = {
                "turn": turn, "status": result.status,
                "raw_response": result.raw_response,
                "actions": [a.to_dict() for a in result.actions],
                "terminal": result.terminal,
                "input_image": str(input_path) if input_path else None,
                "start_pose": current_pose.as_dict(), "executed": [],
            }
            if result.status not in ("OK", "STOP"):
                turn_record["error"] = result.reason
                record["turns"].append(turn_record)
                record["terminal"] = "POLICY_ERROR"
                break
            for index, action in enumerate(result.actions):
                if time.monotonic() >= deadline:
                    turn_record["error"] = "task_deadline"
                    break
                raw = action.to_dict()
                try:
                    planned = compiler.compile([raw], current_pose).actions[0]
                except Exception as exc:
                    turn_record["executed"].append({
                        "action": raw, "status": "EXECUTION_ERROR",
                        "reason": f"{type(exc).__name__}: {exc}"})
                    break
                response = client.request({
                    "cmd": "action", "action_id": action.action_id,
                    "magnitude": action.magnitude, "unit": action.unit})
                capture = response["capture"]
                actual = _pose2d(capture["pose"])
                image_path = frames / f"turn_{turn:02d}_a{index}.jpg"
                try:
                    import numpy as np
                    from PIL import Image
                    raw_img = base64.b64decode(capture["image_b64"])
                    arr = np.frombuffer(raw_img, dtype=np.uint8).reshape(
                        capture["height"], capture["width"], 3)
                    Image.fromarray(arr).save(image_path, format="JPEG",
                                              quality=92)
                except Exception:
                    image_path = None
                turn_record["executed"].append({
                    "action": raw, "status": response["status"],
                    "collision": response.get("collision", False),
                    "collision_reason": response.get("collision_reason"),
                    "requested_pose": response.get("requested"),
                    "planned_pose": planned.end_pose.as_dict(),
                    "actual_pose": actual.as_dict(),
                    "capture_id": capture["capture_id"],
                    "image": str(image_path) if image_path else None,
                })
                current_pose = actual
                current = capture
                if response["status"] == "blocked":
                    break
                if action.action_id == 0:
                    model_stop = True
                    break
            record["turns"].append(turn_record)
            record["captures"].append(current["capture_id"])
            if result.terminal or model_stop:
                model_stop = model_stop or result.terminal
                record["terminal"] = "MODEL_STOP"
                break
            if not result.actions:
                record["terminal"] = "EMPTY_ACTION_BLOCK"
                break
        else:
            record["terminal"] = "TURN_BUDGET_EXHAUSTED"
        final_pose = current_pose
    finally:
        try:
            client.close()
        except Exception:
            pass
        policy.cancel()
        record["finished_at"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if final_pose is not None:
            distance = math.hypot(final_pose.x - args.target_x,
                                  final_pose.y - args.target_y)
            record["final_pose"] = final_pose.as_dict()
            record["distance_to_target_m"] = round(distance, 4)
            record["goal_reached"] = distance <= args.success_distance
        record["model_stop_emitted"] = bool(model_stop)
        record["KINEMATIC_REFERENCE_GOAL_REACHED"] = bool(
            record.get("goal_reached", False))
        record["KINEMATIC_REFERENCE_MODEL_STOP"] = bool(model_stop)
        record["KINEMATIC_REFERENCE_NAVIGATION_SUCCESS"] = bool(
            record.get("goal_reached", False) and model_stop)
        record["physical_success"] = False
        record["request_stats"] = policy.request_stats()
        (out / "run_record.json").write_text(
            json.dumps(record, indent=1, sort_keys=True) + "\n")
        print(json.dumps({
            "terminal": record.get("terminal"),
            "distance": record.get("distance_to_target_m"),
            "goal": record.get("goal_reached"),
            "model_stop": record.get("model_stop_emitted"),
            "calls": record["request_stats"].get("sdk_requests"),
            "record": str(out / "run_record.json"),
        }, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

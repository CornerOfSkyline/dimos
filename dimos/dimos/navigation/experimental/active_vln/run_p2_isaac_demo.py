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

"""P2 real ActiveVLN -> Isaac closed-loop runner with the single-axis executor.

Unlike P1's runner, this one uses `IsaacSingleAxisExecutor` (pure forward or
pure turn commands), connects the accepted `VlnTaskRuntime` lifecycle, and
records the same run identity in the runtime handle, the policy adapter and
the Isaac connection.  It still consumes only the existing live
`ModelObservation` path, arm/lease/cancel authority and `cmd_vel` transport;
no model, protocol, PPO or MuJoCo behavior is modified.

Example (server must be started with `--allow-run p2-closed-loop`):

    cd dimos
    PYTHONPATH=$PWD /path/to/.venv/bin/python -m \
      dimos.navigation.experimental.active_vln.run_p2_isaac_demo \
      --endpoint unix:///tmp/dimos_p2_isaac.sock --run-id p2-closed-loop \
      --instruction "Walk forward toward the blue marker and stop." \
      --identity .../model_identity.json \
      --out artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2/demo1 \
      --max-turns 8
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import threading
import time
from typing import Any

from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.navigation.experimental.active_vln.isaac_activevln_loop import (
    CommandVelocitySurface,
    IsaacActiveVlnLoop,
    ObservationQueue,
    PolicyActionExecutor,
)
from dimos.navigation.experimental.active_vln.isaac_arc_turn import (
    HybridIsaacActionExecutor,
    IsaacArcTurnConfig,
    IsaacArcTurnExecutor,
)
from dimos.navigation.experimental.active_vln.isaac_micro_motion import (
    IsaacMotionConfig,
    IsaacSingleAxisExecutor,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    ActiveVlnPolicyAdapter,
    PolicyModelIdentity,
)
from dimos.navigation.experimental.active_vln.run_p2_motion_check import (
    _MemoryTransport,
    _RunAuthority,
)
from dimos.navigation.experimental.vln_task import VlnTaskRuntime
from dimos.simulation.isaac_go2.connection import IsaacGo2Connection
from dimos.simulation.isaac_go2.observation import ObservationBinder


def _wait(predicate: Any, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", default="unix:///tmp/dimos_p2_isaac.sock")
    parser.add_argument("--run-id", default="p2-closed-loop")
    parser.add_argument("--instruction",
                        default="Walk forward toward the blue marker and stop.")
    parser.add_argument("--base-url", default="http://localhost:8003/v1")
    parser.add_argument("--model", default="activevln")
    parser.add_argument("--identity", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--max-turns", type=int, default=8)
    parser.add_argument("--observation-timeout-s", type=float, default=20.0)
    parser.add_argument("--task-timeout-s", type=float, default=120.0)
    parser.add_argument("--failure-streak-limit", type=int, default=3)
    parser.add_argument("--allow-combined-axis", action="store_true",
                        default=False)
    parser.add_argument("--arc-forward-v", type=float, default=0.20)
    parser.add_argument("--target-x", type=float, default=None)
    parser.add_argument("--target-y", type=float, default=None)
    parser.add_argument("--success-distance", type=float, default=None)
    parser.add_argument("--eval-label", default="")
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    frames = out / "front_frames"
    frames.mkdir()
    identity_doc = json.loads(Path(args.identity).read_text())
    identity = PolicyModelIdentity(
        repo=identity_doc["repo"], revision=identity_doc["revision"],
        served_model=args.model, endpoint=args.base_url,
        checkpoint_manifest_sha256=identity_doc["weights_manifest_sha256"])

    module = IsaacGo2Connection(
        endpoint=args.endpoint, ttl_s=0.5, freshness_s=0.5,
        lease_ttl_s=5.0, allow_combined_axis=args.allow_combined_axis)
    transport = _MemoryTransport()
    module.cmd_vel.transport = transport
    module.authority = _RunAuthority(args.run_id)

    binder = ObservationBinder(clock_domain="live")
    queue = ObservationQueue(binder)
    latest_odom: list[Any] = [None]
    observations: list[dict[str, Any]] = []
    trajectory: list[dict[str, Any]] = []

    def on_observation(payload: Any) -> None:
        env = payload.envelope
        raw = bytes(payload.image_bytes)
        path = frames / f"capture_{env.observation_seq:06d}.rgb"
        path.write_bytes(raw)
        try:
            import numpy as np
            from PIL import Image as PILImage
            arr = np.frombuffer(raw, dtype=np.uint8).reshape(
                payload.image_height, payload.image_width, 3)
            PILImage.fromarray(arr).save(
                path.with_suffix(".jpg"), format="JPEG", quality=90)
        except Exception:
            pass
        observations.append({
            "capture_id": env.capture_id,
            "envelope_id": env.envelope_id,
            "server_id": env.server_id,
            "session_epoch": env.session_epoch,
            "observation_seq": env.observation_seq,
            "capture_wall_time_s": env.capture_wall_time_s,
            "capture_sim_time_s": env.capture_sim_time_s,
            "receipt_wall_time_s": env.receipt_wall_time_s,
            "receipt_monotonic_ns": env.receipt_monotonic_ns,
            "armed_run_id": env.armed_run_id,
            "armed_run_generation": env.armed_run_generation,
            "image_sha256": env.image_sha256,
            "frame": str(path),
        })
        queue.submit(payload)

    def on_odom(message: Any) -> None:
        latest_odom[0] = message
        try:
            trajectory.append({
                "wall_time_s": float(message.ts),
                "x": float(message.position.x),
                "y": float(message.position.y),
                "yaw_deg": float(__import__("math").degrees(
                    message.orientation.to_euler().yaw)),
            })
        except Exception:
            pass

    policy = ActiveVlnPolicyAdapter(
        base_url=args.base_url, model=args.model,
        identity=identity, require_verified_identity=True,
        max_pixels=80000, temperature=0.2, top_p=0.8,
        max_completion_tokens=512, request_timeout_s=120.0)

    def status() -> dict[str, Any]:
        return module.status()

    def get_sim_time() -> float | None:
        return status().get("last_sim_time_s")

    motion_cfg = IsaacMotionConfig()
    surface = CommandVelocitySurface(
        publish=lambda twist: transport.broadcast(None, twist),
        get_odom=lambda: latest_odom[0], config=motion_cfg,
        get_sim_time=get_sim_time, get_status=status)
    single = IsaacSingleAxisExecutor(surface, motion_cfg)
    if args.allow_combined_axis:
        hybrid = HybridIsaacActionExecutor(
            single, IsaacArcTurnExecutor(
                surface, IsaacArcTurnConfig(forward_v=args.arc_forward_v)))
        executor = PolicyActionExecutor(hybrid, surface)
    else:
        executor = PolicyActionExecutor(single, surface)

    def identity_provider() -> dict[str, Any]:
        st = status()
        return {
            "server_id": st.get("server_id"),
            "session_epoch": st.get("session_epoch"),
            "run_id": st.get("run_id") or args.run_id,
            "generation": st.get("run_generation"),
        }

    runtime = VlnTaskRuntime("active_vln")
    loop = IsaacActiveVlnLoop(
        policy, queue, executor, max_turns=args.max_turns,
        observation_timeout_s=args.observation_timeout_s,
        task_timeout_s=args.task_timeout_s,
        runtime=runtime, identity_provider=identity_provider,
        require_live_run=True, run_id=args.run_id,
        lease_keepalive=lambda: module.renew()
        if status().get("armed") else None,
        failure_streak_limit=args.failure_streak_limit)

    record: dict[str, Any] = {
        "task": "M3-02DE-P2",
        "kind": "activevln_closed_loop",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "endpoint": args.endpoint,
        "instruction": args.instruction,
        "run_id": args.run_id,
        "max_turns": args.max_turns,
        "policy_endpoint": args.base_url,
        "policy_model": args.model,
        "code_head": None,
        "combined_axis_opt_in": bool(args.allow_combined_axis),
        "motion_config": motion_cfg.__dict__,
    }
    try:
        import subprocess
        record["code_head"] = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True,
            cwd=Path(__file__).resolve().parents[4]).stdout.strip()
    except Exception:
        pass

    stop_lease = threading.Event()

    def lease_loop() -> None:
        while not stop_lease.is_set():
            try:
                if status().get("armed"):
                    module.renew()
            except Exception:
                pass
            stop_lease.wait(0.5)

    lease_thread = threading.Thread(target=lease_loop, daemon=True)
    try:
        module.start()
        module.model_observation.subscribe(on_observation)
        module.odom.subscribe(on_odom)
        if not _wait(lambda: status().get("ready_for_motion") is True, 90.0):
            raise RuntimeError("no fresh observation from Isaac server")
        record["status_before_arm"] = status()
        armed = module.arm(args.run_id)
        record["arm_request"] = armed
        if not armed.get("request_sent") or not _wait(
                lambda: status().get("armed") is True, 10.0):
            raise RuntimeError("Isaac server did not confirm arm")
        queue.clear()
        lease_thread.start()
        loop_result = loop.run(args.instruction)
        record["loop"] = loop_result.as_dict()
        runtime_snapshot = runtime.snapshot(args.run_id)
        record["runtime"] = (runtime_snapshot.as_dict()
                             if runtime_snapshot is not None else None)
        record["status_after_loop"] = status()
        cancel_result = module.cancel()
        record["cancel"] = cancel_result
        _wait(lambda: status().get("armed") is False, 10.0)
        transport.broadcast(None, Twist.zero())
        record["rest_confirmed_after_stop"] = _wait(
            lambda: status().get("last_observed_rest") is True, 20.0)
        record["status_after_stop"] = status()
        stop_status = record["status_after_stop"]
        stop_acks = [
            ack for ack in (stop_status.get("ack_history") or [])
            if cancel_result.get("command_id") is not None
            and ack.get("command_id") == cancel_result.get("command_id")]
        watchdog = stop_status.get("last_watchdog") or {}
        record["stop_evidence"] = {
            "stop_request_sent": bool(cancel_result.get("request_sent")),
            "stop_command_id": cancel_result.get("command_id"),
            "stop_acks": stop_acks,
            "explicit_stop_ack": any(
                ack.get("status") == "accepted"
                and ack.get("reason") == "stop" for ack in stop_acks),
            "already_stopped_ack": any(
                ack.get("status") == "already_stopped"
                for ack in stop_acks),
            "observed_rest_ack": any(
                ack.get("status") == "observed_rest"
                for ack in stop_acks),
            "watchdog_stop": watchdog.get("reason") in (
                "lease_expired", "backend_failure", "stale_telemetry"),
            "last_watchdog": watchdog,
            "measured_rest": bool(
                stop_status.get("last_observed_rest") is True),
            "rest_confirmed_after_stop": record[
                "rest_confirmed_after_stop"],
        }
        final_pose = latest_odom[0]
        final_eval: dict[str, Any] = {}
        if final_pose is not None:
            import math as _math
            fx = float(final_pose.position.x)
            fy = float(final_pose.position.y)
            fyaw = _math.degrees(
                float(final_pose.orientation.to_euler().yaw))
            final_eval["final_pose"] = {"x": fx, "y": fy,
                                        "yaw_deg": fyaw}
            if args.target_x is not None and args.target_y is not None:
                distance = _math.hypot(fx - args.target_x,
                                       fy - args.target_y)
                final_eval["distance_to_target_m"] = round(distance, 4)
                if args.success_distance is not None:
                    final_eval["goal_reached"] = (
                        distance <= float(args.success_distance))
        final_eval["model_stop_emitted"] = any(
            p.get("terminal") for p in loop_result.policy_results)
        stats = loop_result.request_stats or {}
        final_eval["model_sdk_requests"] = int(stats.get("sdk_requests", 0))
        final_eval["model_sdk_responses"] = int(stats.get("sdk_responses", 0))
        final_eval["model_sdk_errors"] = int(stats.get("sdk_errors", 0))
        final_eval["policy_results_count"] = len(loop_result.policy_results)
        final_eval["loop_iterations"] = loop_result.turns
        final_eval["evaluation_target"] = {
            "x": args.target_x,
            "y": args.target_y,
            "success_distance_m": args.success_distance,
        }
        final_eval["completed_actions"] = sum(
            1 for a in loop_result.action_results
            if a.result.status.value == "COMPLETED")
        final_eval["failed_actions"] = sum(
            1 for a in loop_result.action_results
            if a.result.status.value in ("BLOCKED", "TIMEOUT",
                                         "EXECUTION_ERROR",
                                         "SAFETY_REJECTED"))
        final_eval["navigation_success"] = bool(
            final_eval.get("goal_reached") and
            final_eval.get("model_stop_emitted") and
            record.get("rest_confirmed_after_stop"))
        record["evaluation"] = final_eval
        record["trajectory"] = trajectory
        record["stop_confirmed"] = {
            "last_observed_rest": status().get("last_observed_rest"),
            "last_watchdog": status().get("last_watchdog"),
            "last_ack": status().get("last_ack"),
        }
        record["observations"] = observations
        record["finished_at"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        record["result"] = loop_result.status
        record["reason"] = loop_result.reason
        (out / "run_record.json").write_text(
            json.dumps(record, indent=1, sort_keys=True) + "\n")
        print(json.dumps({
            "status": loop_result.status,
            "reason": loop_result.reason,
            "turns": loop_result.turns,
            "observations": len(observations),
            "actions": len(loop_result.action_results),
            "run_record": str(out / "run_record.json"),
        }, indent=1))
        return 0
    except Exception as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"
        record["observations"] = observations
        try:
            module.cancel()
        except Exception:
            pass
        transport.broadcast(None, Twist.zero())
        (out / "run_record.json").write_text(
            json.dumps(record, indent=1, sort_keys=True) + "\n")
        print(json.dumps(record, indent=1)[:4000])
        return 2
    finally:
        stop_lease.set()
        try:
            module.stop()
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())

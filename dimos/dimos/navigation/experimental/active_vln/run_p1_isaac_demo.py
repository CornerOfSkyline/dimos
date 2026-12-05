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

"""P1 real Isaac Go2 + ActiveVLN closed-loop demo runner.

This is the concrete opt-in entry point: it connects the accepted
`IsaacGo2Connection` to the loop module, arms one bounded simulation run,
feeds real `model_observation` payloads into the binder, calls the real
ActiveVLN service, executes model actions through `VlnExecutionAdapter`, and
records two or more live turns.  It never touches a real robot.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from typing import Any

from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.navigation.experimental.active_vln.isaac_activevln_loop import (
    CommandVelocitySurface,
    IsaacActiveVlnLoop,
    ObservationQueue,
    PolicyActionExecutor,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    ActiveVlnPolicyAdapter,
    PolicyModelIdentity,
)
from dimos.simulation.isaac_go2.connection import IsaacGo2Connection
from dimos.simulation.isaac_go2.observation import ObservationBinder


class _MemoryTransport:
    """The connection cmd_vel In transport, driven by the loop surface."""

    def __init__(self) -> None:
        self._subs: list[Any] = []

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self._subs.clear()

    def broadcast(self, selfstream: Any, value: Any) -> None:
        for callback in list(self._subs):
            callback(value)

    def subscribe(self, callback: Any, selfstream: Any | None = None):
        self._subs.append(callback)

        def unsubscribe() -> None:
            if callback in self._subs:
                self._subs.remove(callback)

        return unsubscribe


class _RunAuthority:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id

    def authorize(self, run_id: str) -> bool:
        return run_id == self.run_id


class _NoCostmap:
    def latest(self, now: float) -> None:
        return None


def _wait(predicate: Any, timeout: float, label: str) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", default="unix:///tmp/dimos_p1_isaac.sock")
    parser.add_argument("--run-id", default="p1-closed-loop")
    parser.add_argument("--instruction",
                        default="Walk forward toward the blue marker and stop.")
    parser.add_argument("--base-url", default="http://localhost:8003/v1")
    parser.add_argument("--model", default="activevln")
    parser.add_argument("--identity", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--max-turns", type=int, default=6)
    parser.add_argument("--observation-timeout-s", type=float, default=10.0)
    parser.add_argument("--task-timeout-s", type=float, default=120.0)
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
        lease_ttl_s=5.0)
    transport = _MemoryTransport()
    module.cmd_vel.transport = transport
    module.authority = _RunAuthority(args.run_id)

    binder = ObservationBinder(clock_domain="live")
    queue = ObservationQueue(binder)
    latest_odom: list[Any] = [None]
    observations: list[dict[str, Any]] = []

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

    policy = ActiveVlnPolicyAdapter(
        base_url=args.base_url, model=args.model,
        identity=identity, require_verified_identity=True,
        max_pixels=80000, temperature=0.2, top_p=0.8,
        max_completion_tokens=512, request_timeout_s=120.0)
    cfg = SimpleNamespace(
        costmap_max_age_s=3.0, stale_policy="proceed_unverified",
        safety_margin_m=0.15, blocked_streak_limit=3,
        done_m=0.05, done_deg=3.0, kp_trans=3.0, kd_trans=0.5,
        kp_yaw=3.0, kd_yaw=0.5, max_v=0.25, max_w=0.6,
        drive_hz=50.0, step_timeout=8.0, stuck_m=0.03, stuck_s=2.0)
    surface = CommandVelocitySurface(
        publish=lambda twist: transport.broadcast(None, twist),
        get_odom=lambda: latest_odom[0], config=cfg)
    from dimos.navigation.experimental.vln_execution_adapter import (
        VlnExecutionAdapter,
    )
    executor = PolicyActionExecutor(
        VlnExecutionAdapter(_NoCostmap(), config=cfg), surface)

    def status() -> dict[str, Any]:
        return module.status()

    def identity_provider() -> dict[str, Any]:
        st = status()
        return {
            "server_id": st.get("server_id"),
            "session_epoch": st.get("session_epoch"),
            "run_id": st.get("run_id") or args.run_id,
            "generation": st.get("run_generation"),
        }

    loop = IsaacActiveVlnLoop(
        policy, queue, executor, max_turns=args.max_turns,
        observation_timeout_s=args.observation_timeout_s,
        task_timeout_s=args.task_timeout_s,
        identity_provider=identity_provider, require_live_run=True,
        run_id=args.run_id,
        lease_keepalive=lambda: module.renew() if status().get("armed") else None)

    record: dict[str, Any] = {
        "task": "M3-02DE-P1",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "endpoint": args.endpoint,
        "instruction": args.instruction,
        "run_id": args.run_id,
        "max_turns": args.max_turns,
        "policy_endpoint": args.base_url,
        "policy_model": args.model,
        "code_head": None,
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
        if not _wait(lambda: status().get("ready_for_motion") is True,
                     90.0, "fresh_observation"):
            raise RuntimeError("no fresh observation from Isaac server")
        record["status_before_arm"] = status()
        armed = module.arm(args.run_id)
        record["arm_request"] = armed
        if not armed.get("request_sent") or not _wait(
                lambda: status().get("armed") is True, 10.0, "armed"):
            raise RuntimeError("Isaac server did not confirm arm")
        queue.clear()  # never use pre-arm captures
        lease_thread.start()
        loop_result = loop.run(args.instruction)
        record["loop"] = loop_result.as_dict()
        record["status_after_loop"] = status()
        module.cancel()
        record["cancel"] = {"requested_at": time.time()}
        _wait(lambda: status().get("armed") is False, 10.0, "disarm")
        transport.broadcast(None, Twist.zero())
        record["status_after_stop"] = status()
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
            "status": loop_result.status, "reason": loop_result.reason,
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

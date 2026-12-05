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

"""P2-CONTINUE B diagnostics: isolate Go2 pure-yaw behaviour.

B1/B2: one 45-degree left/right turn from a stable, freshly started stance.
B3: three 15-degree turns with measured-rest confirmation between segments.
B4: a fixed pure-yaw command response test (no action segmentation).

These cases do not call ActiveVLN.  Every command is single-axis, within the
existing 0.5 cap, and goes through the existing tele_cmd_vel/cmd_vel path.
The runner records the Native Backend policy-input diagnostics added for P2-
CONTINUE (policy_velocity_commands, backend target, actions, attitude,
contact if exposed) in the server step record.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import subprocess
import threading
import time
from typing import Any

from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.navigation.experimental.active_vln.isaac_activevln_loop import (
    CommandVelocitySurface,
)
from dimos.navigation.experimental.active_vln.isaac_arc_turn import (
    IsaacArcTurnConfig,
    IsaacArcTurnExecutor,
)
from dimos.navigation.experimental.active_vln.isaac_micro_motion import (
    IsaacMotionConfig,
    IsaacSingleAxisExecutor,
)
from dimos.navigation.experimental.active_vln.run_p2_motion_check import (
    _MemoryTransport,
    _RunAuthority,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionStatus,
    VlnActionRequest,
)
from dimos.simulation.isaac_go2.connection import IsaacGo2Connection


def _wait(predicate: Any, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def _request(action_id: int, magnitude: float, unit: str,
             run_id: str, index: int) -> VlnActionRequest:
    return VlnActionRequest(
        run_id=run_id, turn_id=1, action_id=action_id,
        action_index=index, action_magnitude=magnitude, action_unit=unit,
        skill=None)


def _pose_dict(pose: Any) -> dict[str, float] | None:
    if pose is None:
        return None
    return {
        "x": float(pose.position.x),
        "y": float(pose.position.y),
        "yaw_deg": math.degrees(float(pose.orientation.to_euler().yaw)),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=("B1", "B2", "B3", "B4",
                                           "C1", "C2"), required=True)
    parser.add_argument("--allow-combined-axis", action="store_true",
                        default=False)
    parser.add_argument("--endpoint", default="unix:///tmp/dimos_p2c_isaac.sock")
    parser.add_argument("--run-id", default="p2c-diag")
    parser.add_argument("--out", required=True)
    parser.add_argument("--ready-timeout-s", type=float, default=60.0)
    parser.add_argument("--fixed-yaw-rate", type=float, default=0.25)
    parser.add_argument("--fixed-yaw-sim-s", type=float, default=2.0)
    parser.add_argument("--rest-timeout-s", type=float, default=12.0)
    parser.add_argument("--arc-forward-v", type=float, default=0.05)
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    if args.case in ("C1", "C2") and not args.allow_combined_axis:
        raise SystemExit("C1/C2 require --allow-combined-axis")
    module = IsaacGo2Connection(
        endpoint=args.endpoint, ttl_s=0.5, freshness_s=0.5,
        lease_ttl_s=5.0, allow_combined_axis=args.allow_combined_axis)
    transport = _MemoryTransport()
    module.cmd_vel.transport = transport
    module.authority = _RunAuthority(args.run_id)
    latest_odom: list[Any] = [None]

    def on_odom(message: Any) -> None:
        latest_odom[0] = message

    def status() -> dict[str, Any]:
        return module.status()

    def sim_time() -> float | None:
        return status().get("last_sim_time_s")

    cfg = IsaacMotionConfig()
    surface = CommandVelocitySurface(
        publish=lambda twist: transport.broadcast(None, twist),
        get_odom=lambda: latest_odom[0], config=cfg,
        get_sim_time=sim_time, get_status=status)
    executor = IsaacSingleAxisExecutor(surface, cfg)

    record: dict[str, Any] = {
        "task": "M3-02DE-P2-CONTINUE-B",
        "case": args.case,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "endpoint": args.endpoint,
        "run_id": args.run_id,
        "code_head": None,
        "motion_config": dict(cfg.__dict__),
        "combined_axis_opt_in": bool(args.allow_combined_axis),
    }
    try:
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
        module.odom.subscribe(on_odom)
        if not _wait(lambda: status().get("ready_for_motion") is True,
                     args.ready_timeout_s):
            raise RuntimeError("no fresh observation from Isaac server")
        record["status_before_arm"] = status()
        armed = module.arm(args.run_id)
        record["arm_request"] = armed
        if not armed.get("request_sent") or not _wait(
                lambda: status().get("armed") is True, 10.0):
            raise RuntimeError("Isaac server did not confirm arm")
        lease_thread.start()
        if not _wait(lambda: status().get("last_observed_rest") is True, 10.0):
            raise RuntimeError("robot is not at measured rest before case")
        start_odom = latest_odom[0]
        record["start_pose"] = _pose_dict(start_odom)
        record["start_status"] = status()
        action_results: list[Any] = []

        if args.case in ("B1", "B2", "B3"):
            if args.case == "B1":
                requests = [_request(2, 45.0, "deg", args.run_id, 0)]
            elif args.case == "B2":
                requests = [_request(3, 45.0, "deg", args.run_id, 0)]
            else:
                requests = [_request(2, 15.0, "deg", args.run_id, i)
                            for i in range(3)]
            for request in requests:
                if not _wait(lambda: status().get("last_observed_rest") is True,
                             args.rest_timeout_s):
                    raise RuntimeError("measured rest not confirmed before action")
                result = executor.execute(request)
                action_results.append(result)
                if result.status != ExecutionStatus.COMPLETED:
                    break
        elif args.case in ("C1", "C2"):
            arc = IsaacArcTurnExecutor(
                surface, IsaacArcTurnConfig(forward_v=args.arc_forward_v))
            request = _request(2 if args.case == "C1" else 3, 45.0, "deg",
                               args.run_id, 0)
            if not _wait(lambda: status().get("last_observed_rest") is True,
                         args.rest_timeout_s):
                raise RuntimeError("measured rest not confirmed before C action")
            result = arc.execute(request)
            action_results.append(result)
        else:  # B4 fixed pure-yaw response
            start_sim = sim_time()
            if start_sim is None:
                raise RuntimeError("no simulator clock")
            start_wall = time.monotonic()
            command_log: list[dict[str, Any]] = []
            ack_before = set()
            deadline = start_wall + 20.0
            rate = max(-0.5, min(0.5, float(args.fixed_yaw_rate)))
            while time.monotonic() < deadline:
                now_sim = sim_time()
                if now_sim is not None and now_sim - start_sim >= \
                        args.fixed_yaw_sim_s:
                    break
                if not status().get("ready_for_motion"):
                    raise RuntimeError("motion readiness lost during B4")
                transport.broadcast(None, Twist(
                    linear=Vector3(0.0, 0.0, 0.0),
                    angular=Vector3(0.0, 0.0, rate)))
                ack = status().get("last_ack") or {}
                key = (ack.get("command_id"), ack.get("status"))
                if key not in ack_before:
                    ack_before.add(key)
                    command_log.append({
                        "time_s": time.time(),
                        "sim_time_s": now_sim,
                        "vx": 0.0, "vy": 0.0, "yaw_rate": rate,
                        "ack": ack,
                    })
                time.sleep(0.1)
            transport.broadcast(None, Twist.zero())
            _wait(lambda: status().get("last_observed_rest") is True,
                  args.rest_timeout_s)
            end_odom = latest_odom[0]
            end_pose = _pose_dict(end_odom)
            start_pose = _pose_dict(start_odom)
            delta = None
            if start_pose is not None and end_pose is not None:
                delta = (end_pose["yaw_deg"] - start_pose["yaw_deg"]
                         + 180.0) % 360.0 - 180.0
            record["fixed_yaw"] = {
                "requested_rate_radps": rate,
                "requested_sim_s": args.fixed_yaw_sim_s,
                "sim_elapsed_s": (sim_time() - start_sim
                                  if sim_time() is not None else None),
                "commands": command_log[-300:],
                "start_pose": start_pose,
                "end_pose": end_pose,
                "yaw_delta_deg": delta,
                "expected_yaw_delta_deg": math.degrees(
                    rate * args.fixed_yaw_sim_s),
                "status_after": status(),
            }
        record["actions"] = [{
            "status": r.status.value,
            "failure_reason": r.failure_reason,
            "outcome_reason": r.outcome_reason,
            "start_pose": r.start_pose,
            "end_pose": r.end_pose,
            "heading_error_deg": r.heading_error_deg,
            "position_error_m": r.position_error_m,
            "duration_s": r.duration_s,
            "diagnostics": r.diagnostics,
        } for r in action_results]
        record["all_completed"] = bool(action_results) and all(
            r.status == ExecutionStatus.COMPLETED for r in action_results)
        if args.case in ("C1", "C2"):
            record["arc_turn"] = {
                "in_place_turn_validated": False,
                "arc_turn_pass": bool(record["all_completed"]),
                "translation_m": (
                    (action_results[0].diagnostics or {}).get(
                        "arc_translation_m") if action_results else None),
            }
        record["status_before_stop"] = status()
        module.cancel()
        _wait(lambda: status().get("armed") is False, 10.0)
        transport.broadcast(None, Twist.zero())
        _wait(lambda: status().get("last_observed_rest") is True,
              args.rest_timeout_s)
        record["status_after_stop"] = status()
        record["stop_confirmed"] = {
            "armed": status().get("armed"),
            "last_observed_rest": status().get("last_observed_rest"),
            "last_ack": status().get("last_ack"),
            "last_watchdog": status().get("last_watchdog"),
        }
        record["finished_at"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (out / "run_record.json").write_text(
            json.dumps(record, indent=1, sort_keys=True) + "\n")
        print(json.dumps({
            "case": args.case,
            "all_completed": record["all_completed"],
            "fixed_yaw": record.get("fixed_yaw", {}).get(
                "yaw_delta_deg") if "fixed_yaw" in record else None,
            "out": str(out / "run_record.json"),
        }, indent=1))
        return 0 if record["all_completed"] or "fixed_yaw" in record else 2
    except Exception as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"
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

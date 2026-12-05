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

"""P2 deterministic Isaac Go2 micro-action checks (no ActiveVLN calls).

This runner consumes no model inference budget.  It talks to an independent
Isaac Go2 server through the accepted `IsaacGo2Connection`, arms one bounded
run, and executes the deterministic C0-C7 matrix with the opt-in
`IsaacSingleAxisExecutor`.  Every command goes through the existing
`tele_cmd_vel` -> `cmd_vel` connection path; no new RPC or motion channel.

Example (server must be started with `--allow-run p2-motion`):

    cd dimos
    PYTHONPATH=$PWD /path/to/.venv/bin/python -m \
      dimos.navigation.experimental.active_vln.run_p2_motion_check \
      --endpoint unix:///tmp/dimos_p2_isaac.sock --run-id p2-motion \
      --out artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2/motion
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import threading
import time
from typing import Any

from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.navigation.experimental.active_vln.isaac_activevln_loop import (
    CommandVelocitySurface,
)
from dimos.navigation.experimental.active_vln.isaac_micro_motion import (
    IsaacMotionConfig,
    IsaacSingleAxisExecutor,
)
from dimos.navigation.experimental.vln_execution_adapter import (
    ExecutionStatus,
    VlnActionRequest,
)
from dimos.simulation.isaac_go2.connection import IsaacGo2Connection


class _MemoryTransport:
    """The connection cmd_vel In transport, driven by the runner surface."""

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


def _wait(predicate: Any, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.05)
    return False


def _action(action_id: int, magnitude: float, unit: str,
            *, turn: int, index: int, run_id: str) -> VlnActionRequest:
    return VlnActionRequest(
        run_id=run_id, turn_id=turn, action_id=action_id,
        action_index=index, action_magnitude=magnitude, action_unit=unit,
        skill=None)


def _cases(run_id: str) -> dict[str, list[VlnActionRequest]]:
    def build(name: str) -> list[VlnActionRequest]:
        if name == "C0":
            return [_action(0, 0.0, "none", turn=0, index=0,
                            run_id=run_id)]
        table = {
            "C1": [(1, 25.0, "cm")],
            "C2": [(2, 15.0, "deg")],
            "C3": [(3, 15.0, "deg")],
            "C4": [(2, 45.0, "deg")],
            "C5": [(3, 45.0, "deg")],
            "C6": [(1, 75.0, "cm")],
            "C7": [(1, 25.0, "cm"), (2, 30.0, "deg"),
                   (1, 25.0, "cm"), (0, 0.0, "none")],
        }
        return [_action(a, m, u, turn=0 if name == "C7" else 1,
                        index=i, run_id=run_id)
                for i, (a, m, u) in enumerate(table[name])]

    return {name: build(name) for name in
            ("C0", "C1", "C2", "C3", "C4", "C5", "C6", "C7")}


def _case_pass(name: str, results: list[Any]) -> bool:
    if any(r.status != ExecutionStatus.COMPLETED for r in results):
        return False
    if name == "C0":
        return bool(results) and (results[0].diagnostics or {}).get(
            "attempts", [{}])[-1].get("vx", 1.0) == 0.0
    if name in ("C1", "C6"):
        target = 0.25 if name == "C1" else 0.75
        return abs((results[0].forward_progress_m or 0.0) - target) <= 0.05
    if name in ("C2", "C3", "C4", "C5"):
        magnitude = 15.0 if name in ("C2", "C3") else 45.0
        target = magnitude if name in ("C2", "C4") else -magnitude
        return abs((results[0].heading_drift_deg or 0.0) - target) <= 3.0
    if name == "C7":
        return len(results) == 4 and all(
            r.status == ExecutionStatus.COMPLETED for r in results)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", default="unix:///tmp/dimos_p2_isaac.sock")
    parser.add_argument("--run-id", default="p2-motion")
    parser.add_argument("--out", required=True)
    parser.add_argument("--cases", default="C0,C1,C2,C3,C4,C5,C6,C7")
    parser.add_argument("--stop-on-failure", action="store_true", default=True)
    parser.add_argument("--no-stop-on-failure", dest="stop_on_failure",
                        action="store_false")
    parser.add_argument("--ready-timeout-s", type=float, default=60.0)
    args = parser.parse_args()

    case_names = [c.strip() for c in args.cases.split(",") if c.strip()]
    all_cases = _cases(args.run_id)
    unknown = [c for c in case_names if c not in all_cases]
    if unknown:
        raise SystemExit(f"unknown cases: {unknown}")

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    module = IsaacGo2Connection(
        endpoint=args.endpoint, ttl_s=0.5, freshness_s=0.5,
        lease_ttl_s=5.0)
    transport = _MemoryTransport()
    module.cmd_vel.transport = transport
    module.authority = _RunAuthority(args.run_id)
    latest_odom: list[Any] = [None]

    def on_odom(message: Any) -> None:
        latest_odom[0] = message

    def get_status() -> dict[str, Any]:
        return module.status()

    def get_sim_time() -> float | None:
        return module.status().get("last_sim_time_s")

    cfg = IsaacMotionConfig()
    surface = CommandVelocitySurface(
        publish=lambda twist: transport.broadcast(None, twist),
        get_odom=lambda: latest_odom[0], config=cfg,
        get_sim_time=get_sim_time, get_status=get_status)
    executor = IsaacSingleAxisExecutor(surface, cfg)

    record: dict[str, Any] = {
        "task": "M3-02DE-P2",
        "kind": "deterministic_micro_action_checks",
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "endpoint": args.endpoint,
        "run_id": args.run_id,
        "cases_requested": case_names,
        "code_head": None,
        "host": "local-isaac-sim",
    }
    try:
        record["code_head"] = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True,
            cwd=Path(__file__).resolve().parents[4]).stdout.strip()
    except Exception:
        pass

    results: dict[str, Any] = {}
    passed: dict[str, bool] = {}
    stop_lease = threading.Event()

    def lease_loop() -> None:
        while not stop_lease.is_set():
            try:
                if get_status().get("armed"):
                    module.renew()
            except Exception:
                pass
            stop_lease.wait(0.5)

    lease_thread = threading.Thread(target=lease_loop, daemon=True)
    try:
        module.start()
        module.odom.subscribe(on_odom)
        if not _wait(lambda: get_status().get("ready_for_motion") is True,
                     args.ready_timeout_s):
            raise RuntimeError("no fresh observation from Isaac server")
        record["status_before_arm"] = get_status()
        armed = module.arm(args.run_id)
        record["arm_request"] = armed
        if not armed.get("request_sent") or not _wait(
                lambda: get_status().get("armed") is True, 10.0):
            raise RuntimeError("Isaac server did not confirm arm")
        lease_thread.start()
        for name in case_names:
            if not _wait(lambda: get_status().get("ready_for_motion") is True,
                         15.0):
                results[name] = {"error": "not_ready_for_motion",
                                 "status_after": get_status()}
                passed[name] = False
                if args.stop_on_failure:
                    break
                continue
            case_results: list[Any] = []
            for request in all_cases[name]:
                result = executor.execute(request)
                case_results.append(result)
                if result.status != ExecutionStatus.COMPLETED and \
                        args.stop_on_failure:
                    break
            results[name] = {
                "actions": [{
                    "request": {
                        "action_id": r.commanded_action.get("action_id"),
                        "action_magnitude": r.commanded_action.get(
                            "action_magnitude"),
                        "action_unit": r.commanded_action.get("action_unit"),
                    },
                    "status": r.status.value,
                    "failure_reason": r.failure_reason,
                    "outcome_reason": r.outcome_reason,
                    "start_pose": r.start_pose,
                    "end_pose": r.end_pose,
                    "position_error_m": r.position_error_m,
                    "heading_error_deg": r.heading_error_deg,
                    "forward_progress_m": r.forward_progress_m,
                    "lateral_offset_m": r.lateral_offset_m,
                    "duration_s": r.duration_s,
                    "diagnostics": r.diagnostics,
                } for r in case_results],
                "status_after": get_status(),
            }
            passed[name] = _case_pass(name, case_results)
            if not passed[name] and args.stop_on_failure:
                break
        record["cases"] = results
        record["case_pass"] = passed
        record["motion_primitives_pass"] = (
            bool(case_names) and all(passed.get(name, False)
                                     for name in case_names))
        module.cancel()
        _wait(lambda: get_status().get("armed") is False, 10.0)
        transport.broadcast(None, Twist.zero())
        record["status_after_stop"] = get_status()
        record["stop_confirmed"] = {
            "armed": get_status().get("armed"),
            "last_observed_rest": get_status().get("last_observed_rest"),
            "last_ack": get_status().get("last_ack"),
            "last_watchdog": get_status().get("last_watchdog"),
        }
        record["finished_at"] = time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        (out / "run_record.json").write_text(
            json.dumps(record, indent=1, sort_keys=True) + "\n")
        print(json.dumps({
            "motion_primitives_pass": record["motion_primitives_pass"],
            "case_pass": passed,
            "out": str(out / "run_record.json"),
        }, indent=1))
        return 0 if record["motion_primitives_pass"] else 2
    except Exception as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"
        record["cases"] = results
        record["case_pass"] = passed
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

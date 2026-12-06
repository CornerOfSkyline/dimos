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

"""B-group client for the known-working external Isaac server.

Run the existing ``artifacts/.../tools/isaac_server.py`` process with
``--allow-run m3c-b`` (and ``--allow-combined-axis``), then run this client.
It sends only fixed velocity commands through the existing protocol; the
server core/Native Backend keep TTL, watchdog, lease, generation and
combined-axis authority.  The server records the full actor telemetry in
``server_steps.jsonl``; ``--convert`` turns those records into the same
controller_compare.json shape used by A/A2.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import threading
import time
from typing import Any

from controller_compare import CASES, _BProtocolClient, case_steps


def _client(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = _BProtocolClient(args.endpoint)
    client.run_id = args.run_id
    stop_lease = threading.Event()
    try:
        client.handshake()
        if not client.wait_for_observation(90.0):
            raise RuntimeError("external server sent no observations")

        def lease() -> None:
            while not stop_lease.is_set():
                try:
                    if client.armed:
                        client.renew()
                except Exception:
                    pass
                stop_lease.wait(1.0)

        lease_thread = threading.Thread(target=lease, daemon=True,
                                        name="m3c-b-ext-lease")
        client.arm()
        lease_thread.start()
        bounds: list[dict[str, Any]] = []
        for case in CASES:
            settle_start = client.sim_time()
            deadline = time.monotonic() + 30.0
            while settle_start is None and time.monotonic() < deadline:
                time.sleep(0.05)
                settle_start = client.sim_time()
            if settle_start is None:
                raise RuntimeError("no sim time before settle")
            while (client.sim_time() or settle_start) - settle_start < 1.0:
                if client.errors:
                    raise RuntimeError(f"client errors: {client.errors}")
                if time.monotonic() >= deadline:
                    raise RuntimeError("settle did not advance")
                client.send_velocity(0.0, 0.0, 0.0)
                time.sleep(0.02)
            start = client.sim_time()
            commands = case_steps(case, 0.02)
            case_deadline = time.monotonic() + args.wall_timeout_s
            sent = 0
            timeout = False
            while True:
                elapsed = (client.sim_time() or start) - start
                if elapsed >= 5.0:
                    break
                if time.monotonic() >= case_deadline:
                    timeout = True
                    break
                index = min(round(elapsed / 0.02), len(commands) - 1)
                client.send_velocity(*commands[index])
                sent += 1
                if not client.armed:
                    raise RuntimeError("lease/arm lost during case")
                time.sleep(0.02)
            end = client.sim_time()
            bounds.append({"case": case["id"], "start_sim": start,
                           "end_sim": end, "timeout": timeout,
                           "commands_sent": sent})
            print(f"[B-ext] {case['id']}: {start:.3f}..{end:.3f} "
                  f"sent={sent} timeout={timeout}", flush=True)
        (out / "client_cases.json").write_text(
            json.dumps(bounds, indent=1, sort_keys=True) + "\n")
        client.stop()
        return 0
    finally:
        stop_lease.set()
        client.close()


def _convert(args: argparse.Namespace) -> int:
    from controller_compare import _summary

    out = Path(args.out)
    bounds = json.loads((out / "client_cases.json").read_text())
    steps = [json.loads(line) for line in
             (Path(args.server_steps)).read_text().splitlines() if line]
    cases = []
    for bound in bounds:
        start, end = float(bound["start_sim"]), float(bound["end_sim"])
        rows = []
        for record in steps:
            sim = float(record["sim_time_s"])
            if sim < start or sim > end:
                continue
            obs = record.get("policy_observation")
            rows.append({
                "sim_time_s": sim,
                "target": record["requested_command"],
                "requested_command": record["requested_command"],
                "applied_command": record["applied_command"],
                "actor_velocity_commands": obs[9:12] if obs else None,
                "policy_observation": obs,
                "policy_actions": record["policy_actions"],
                "joint_position_target": record.get("joint_position_target"),
                "joint_positions": record["joint_positions"],
                "joint_velocities": record["joint_velocities"],
                "vx": record["measured_velocity_planar"][0],
                "vy": record["measured_velocity_planar"][1],
                "wz": record["measured_velocity_planar"][2],
                "x": record["position"][0], "y": record["position"][1],
                "height": record["position"][2],
                "yaw": record["yaw"],
                "roll": record["roll_rad"], "pitch": record["pitch_rad"],
                "base_contact": record.get("base_contact"),
                "contact_forces": record["foot_contact_forces"],
                "wall_time_s": record["wall_time_s"],
                "wall_monotonic_s": record["wall_monotonic_s"],
            })
        if not rows:
            cases.append({"case": bound["case"], "group": "B",
                          "timeout": bound["timeout"], "rows": [],
                          "summary": {"samples": 0}})
            continue
        start_pos = (float(rows[0]["x"]), float(rows[0]["y"]))
        start_yaw = float(rows[0]["yaw"])
        commands = [tuple(r["target"]) for r in rows]
        cases.append({
            "case": bound["case"], "group": "B",
            "timeout": bound["timeout"],
            "commands_sent": bound["commands_sent"],
            "summary": _summary(rows, start_pos, start_yaw, commands, 0.02),
            "rows": rows,
        })
    result = {"group": "B", "cases": cases,
              "server_steps": str(args.server_steps),
              "source": "external isaac_server.py (room scene/camera)"}
    (out / "controller_compare.json").write_text(
        json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(out / "controller_compare.json")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=("client", "convert"),
                        required=True)
    parser.add_argument("--endpoint", default="unix:///tmp/m3c_b_ext.sock")
    parser.add_argument("--run-id", default="m3c-b")
    parser.add_argument("--out", required=True)
    parser.add_argument("--wall-timeout-s", type=float, default=90.0)
    parser.add_argument("--server-steps", default="")
    args = parser.parse_args()
    return _client(args) if args.phase == "client" else _convert(args)


if __name__ == "__main__":
    raise SystemExit(main())
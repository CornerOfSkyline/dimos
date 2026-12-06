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

"""Frozen three-group Go2 controller comparison (M3-03C).

This is a diagnostic harness, not a production control path.  It never calls
ActiveVLN, never uses the navigation PD controller and never trains a policy.
Run it only after the operator has approved the frozen matrix in
``docs/engineering/M3_03C_GO2_CONTROLLER_SELECTION.md``.

Groups:
  A  current TorchScript checkpoint in the native Isaac Lab flat-velocity env
  B  current TorchScript checkpoint through DimOS NativeIsaacBackend
  C  a supplied ONNX policy in the same native Isaac Lab env

The script writes per-step target/measured velocity, displacement, yaw,
posture, contact forces, joint actions and the full actor observation.  A
case is stopped at its own wall deadline; a timeout is recorded, never hidden.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import threading
import time
from typing import Any

from dimos.simulation.isaac_go2 import protocol

# Frozen matrix.  A negative yaw is right, positive yaw is left.
CASES: tuple[dict[str, Any], ...] = (
    {"id": "forward_0.25", "segments": ((5.0, (0.25, 0.0, 0.0)),)},
    {"id": "yaw_left_0.15", "segments": ((5.0, (0.0, 0.0, 0.15)),)},
    {"id": "yaw_right_0.15", "segments": ((5.0, (0.0, 0.0, -0.15)),)},
    {"id": "yaw_left_0.25", "segments": ((5.0, (0.0, 0.0, 0.25)),)},
    {"id": "yaw_right_0.25", "segments": ((5.0, (0.0, 0.0, -0.25)),)},
    {"id": "yaw_left_0.50", "segments": ((5.0, (0.0, 0.0, 0.50)),)},
    {"id": "yaw_right_0.50", "segments": ((5.0, (0.0, 0.0, -0.50)),)},
    {"id": "combined_fwd_yaw", "segments": ((5.0, (0.25, 0.0, 0.25)),)},
    {
        "id": "stop_restart_turn",
        "segments": (
            (1.0, (0.25, 0.0, 0.0)),
            (1.0, (0.0, 0.0, 0.0)),
            (1.5, (0.0, 0.0, 0.25)),
            (1.5, (0.0, 0.0, 0.0)),
        ),
    },
    {
        "id": "stop_restart_forward",
        "segments": (
            (1.5, (0.25, 0.0, 0.0)),
            (1.0, (0.0, 0.0, 0.0)),
            (2.5, (0.25, 0.0, 0.0)),
        ),
    },
)

A2_CASES: tuple[dict[str, Any], ...] = (
    {"id": "heading_left_90", "target_yaw_deg": 90.0},
    {"id": "heading_right_90", "target_yaw_deg": -90.0},
)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def case_steps(case: dict[str, Any], step_dt: float) -> list[tuple[float, float, float]]:
    """Expand the frozen segments into one command per policy step."""
    commands: list[tuple[float, float, float]] = []
    for seconds, command in case["segments"]:
        commands.extend([command] * max(1, round(float(seconds) / step_dt)))
    return commands


def _yaw_from_quat(quat: Any) -> float:
    w, x, y, z = (float(quat[0]), float(quat[1]),
                  float(quat[2]), float(quat[3]))
    return math.atan2(2.0 * (w * z + x * y),
                      1.0 - 2.0 * (y * y + z * z))


def _roll_pitch(quat: Any) -> tuple[float, float]:
    w, x, y, z = (float(quat[0]), float(quat[1]),
                  float(quat[2]), float(quat[3]))
    roll = math.atan2(2.0 * (w * x + y * z),
                      1.0 - 2.0 * (x * x + y * y))
    pitch = math.asin(max(-1.0, min(1.0,
                                    2.0 * (w * y - z * x))))
    return roll, pitch


def _wrap(value: float) -> float:
    return (value + math.pi) % (2.0 * math.pi) - math.pi


def _contact_norms(env: Any) -> list[float]:
    sensor = env.scene.sensors.get("contact_forces")
    if sensor is None:
        return []
    try:
        forces = sensor.data.net_forces_w[0]
        return [round(float(force.norm()), 4)
                for force in forces]
    except Exception:
        return []


def _foot_contacts(env: Any) -> list[bool]:
    sensor = env.scene.sensors.get("contact_forces")
    if sensor is None:
        return []
    try:
        return [bool(value) for value in sensor.data.net_forces_w[0].norm(
            dim=-1) > 1.0]
    except Exception:
        return []


def _base_contact(env: Any) -> bool | None:
    sensor = env.scene.sensors.get("contact_forces")
    if sensor is None:
        return None
    try:
        names = list(sensor.body_names)
        index = names.index("base")
        return bool(sensor.data.net_forces_w[0][index].norm() > 1.0)
    except Exception:
        return None


class _NullCamera:
    """Camera-shaped fixture for the Native Backend control-only group."""

    class _Data:
        def __init__(self) -> None:
            import torch

            self.output = {"rgb": torch.zeros(1, 240, 320, 4,
                                              dtype=torch.uint8)}
            self.intrinsic_matrices = torch.tensor([[
                [274.0, 0.0, 160.0],
                [0.0, 274.0, 120.0],
                [0.0, 0.0, 1.0],
            ]])
            self.pos_w = torch.tensor([[0.30, 0.0, 0.10]])
            self.quat_w_ros = torch.tensor(
                [[0.5, -0.5, 0.5, -0.5]])

    def __init__(self) -> None:
        self.data = self._Data()


class _OnnxPolicy:
    def __init__(self, path: Path) -> None:
        import onnxruntime as ort

        self.session = ort.InferenceSession(
            str(path), providers=["CPUExecutionProvider"])
        inputs = self.session.get_inputs()
        if len(inputs) != 1 or inputs[0].shape != [1, 48]:
            raise SystemExit(f"unsupported ONNX input: {inputs}")
        outputs = self.session.get_outputs()
        if len(outputs) != 1 or outputs[0].shape != [1, 12]:
            raise SystemExit(f"unsupported ONNX output: {outputs}")

    def __call__(self, obs: Any) -> Any:
        import numpy as np
        import torch

        array = obs.detach().cpu().numpy().astype(np.float32)
        if array.shape != (1, 48):
            raise RuntimeError(f"ONNX policy expected (1,48), got {array.shape}")
        result = self.session.run(None, {"obs": array})[0]
        return torch.from_numpy(result).to(obs.device)


def _env_for_native(heading: bool = False) -> Any:
    from isaaclab.envs import ManagerBasedRLEnv
    from isaaclab_tasks.manager_based.locomotion.velocity.config.go2.flat_env_cfg import (
        UnitreeGo2FlatEnvCfg_PLAY,
    )

    cfg = UnitreeGo2FlatEnvCfg_PLAY()
    # Use the verified local copy of the official Go2 USD layers.  This is
    # byte-identical to the pinned NVIDIA asset and avoids a network resolver
    # wait during a bounded run.
    asset_override = os.environ.get("M3C_ASSET_PATH")
    local_asset = (Path(asset_override) if asset_override else
                   Path(__file__).resolve().parents[2] /
                   "m3_03_vln_navigation/simple2/server/assets/go2/go2.usd")
    if local_asset.is_file() and os.environ.get(
            "M3C_REMOTE_ASSET") != "1":
        cfg.scene.robot.spawn = cfg.scene.robot.spawn.replace(
            usd_path=str(local_asset))
    cfg.seed = 42
    cfg.scene.num_envs = 1
    cfg.scene.env_spacing = 2.5
    cfg.episode_length_s = 1.0e9
    cfg.terminations.time_out = None
    cfg.terminations.base_contact = None
    cfg.commands.base_velocity.resampling_time_range = (1.0e9, 1.0e9)
    cfg.commands.base_velocity.rel_standing_envs = 0.0
    if heading:
        cfg.commands.base_velocity.heading_command = True
        cfg.commands.base_velocity.rel_heading_envs = 1.0
        cfg.commands.base_velocity.heading_control_stiffness = 0.5
    else:
        cfg.commands.base_velocity.heading_command = False
        cfg.commands.base_velocity.rel_heading_envs = 0.0
    cfg.events.reset_base.params["pose_range"] = {
        "x": (0.0, 0.0), "y": (0.0, 0.0), "yaw": (0.0, 0.0)}
    cfg.events.reset_base.params["velocity_range"] = {
        "x": (0.0, 0.0), "y": (0.0, 0.0), "z": (0.0, 0.0),
        "roll": (0.0, 0.0), "pitch": (0.0, 0.0), "yaw": (0.0, 0.0)}
    cfg.events.reset_robot_joints.params["position_range"] = (1.0, 1.0)
    cfg.events.push_robot = None
    cfg.events.base_external_force_torque = None
    return ManagerBasedRLEnv(cfg=cfg)


def _summary(rows: list[dict[str, Any]], start_pos: tuple[float, float],
             start_yaw: float, commands: list[tuple[float, float, float]],
             step_dt: float) -> dict[str, Any]:
    if not rows:
        return {"samples": 0}
    n = len(rows)
    tail = rows[-max(1, min(n, round(2.0 / step_dt))):]
    def mean(key: str) -> float:
        return sum(float(r[key]) for r in tail) / len(tail)
    end = rows[-1]
    dx = float(end["x"]) - start_pos[0]
    dy = float(end["y"]) - start_pos[1]
    commanded_yaw = [c[2] for c in commands]
    nonzero_yaw_steps = sum(1 for value in commanded_yaw if value != 0.0)
    stalled = False
    if nonzero_yaw_steps:
        moving = [r for r, c in zip(rows, commands) if c[2] != 0.0]
        stalled = all(abs(float(r["wz"])) < 0.02 for r in moving[-50:])
    return {
        "samples": n,
        "mean_vx_last_2s": round(mean("vx"), 4),
        "mean_vy_last_2s": round(mean("vy"), 4),
        "mean_wz_last_2s": round(mean("wz"), 4),
        "total_distance_m": round(math.hypot(dx, dy), 4),
        "total_yaw_change_deg": round(math.degrees(
            _wrap(float(end["yaw"]) - start_yaw)), 2),
        "max_abs_roll_deg": round(math.degrees(max(
            abs(float(r["roll"])) for r in rows)), 2),
        "max_abs_pitch_deg": round(math.degrees(max(
            abs(float(r["pitch"])) for r in rows)), 2),
        "min_height_m": round(min(float(r["height"]) for r in rows), 4),
        "base_contact_samples": sum(
            1 for r in rows if r.get("base_contact") is True),
        "fall_detected": (
            any(r.get("base_contact") is True for r in rows)
            or (all(r.get("base_contact") is None for r in rows)
                and min(float(r["height"]) for r in rows) < 0.15)),
        "stalled_under_yaw_command": stalled,
    }


def _run_native(group: str, policy_path: Path, out: Path,
                args: argparse.Namespace) -> dict[str, Any]:
    import torch
    from isaaclab.app import AppLauncher

    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app
    try:
        print("[B] building native env", flush=True)
        env = _env_for_native()
        print("[B] native env ready", flush=True)
        robot = env.scene["robot"]
        command_term = env.command_manager.get_term("base_velocity")
        action_term = env.action_manager.get_term("joint_pos")
        if group == "C":
            policy: Any = _OnnxPolicy(policy_path)
        else:
            policy = torch.jit.load(str(policy_path), map_location=env.device)
            policy.eval()
        step_dt = float(env.step_dt)
        records: list[dict[str, Any]] = []
        obs, _ = env.reset()
        for case in CASES:
            # Cases run sequentially in one environment; settle to a quiet
            # stance with zero command before each case.  No per-case reset
            # is used, so A and B share the same single-environment policy.
            for _ in range(max(1, round(args.settle_seconds / step_dt))):
                command_term.vel_command_b[0, :] = 0.0
                obs = env.observation_manager.compute()
                with torch.inference_mode():
                    action = policy(obs["policy"])
                obs, *_ = env.step(action)
            start_pos = (float(robot.data.root_pos_w[0, 0]),
                         float(robot.data.root_pos_w[0, 1]))
            start_yaw = _yaw_from_quat(robot.data.root_quat_w[0])
            commands = case_steps(case, step_dt)
            case_rows: list[dict[str, Any]] = []
            timeout = False
            deadline = time.monotonic() + args.wall_timeout_s
            for target in commands:
                if time.monotonic() >= deadline:
                    timeout = True
                    break
                command_term.vel_command_b[0, :] = torch.tensor(
                    target, device=env.device)
                obs = env.observation_manager.compute()
                with torch.inference_mode():
                    action = policy(obs["policy"])
                obs, _reward, terminated, truncated, _extra = env.step(action)
                if bool(terminated.any()) or bool(truncated.any()):
                    raise RuntimeError("native env terminated/truncated")
                lin = robot.data.root_lin_vel_b[0]
                ang = robot.data.root_ang_vel_b[0]
                pos = robot.data.root_pos_w[0]
                quat = robot.data.root_quat_w[0]
                roll, pitch = _roll_pitch(quat)
                case_rows.append({
                    "sim_time_s": float(env.sim.current_time),
                    "target": list(target),
                    "vx": float(lin[0]), "vy": float(lin[1]),
                    "wz": float(ang[2]),
                    "x": float(pos[0]), "y": float(pos[1]),
                    "height": float(pos[2]),
                    "yaw": _yaw_from_quat(quat),
                    "roll": roll, "pitch": pitch,
                    "base_contact": _base_contact(env),
                    "actor_velocity_commands": [
                        float(v) for v in obs["policy"][0, 9:12].tolist()],
                    "policy_observation": [
                        float(v) for v in obs["policy"][0].tolist()],
                    "policy_actions": [
                        float(v) for v in action[0].tolist()],
                    "joint_position_target": [
                        float(v) for v in
                        action_term.processed_actions[0].tolist()],
                    "joint_positions": [
                        float(v) for v in robot.data.joint_pos[0].tolist()],
                    "joint_velocities": [
                        float(v) for v in robot.data.joint_vel[0].tolist()],
                    "contact_forces": _contact_norms(env),
                    "foot_contacts": _foot_contacts(env),
                    "wall_time_s": time.time(),
                    "wall_monotonic_s": time.monotonic(),
                })
            records.append({
                "case": case["id"],
                "group": group,
                "timeout": timeout,
                "summary": _summary(case_rows, start_pos, start_yaw,
                                    commands, step_dt),
                "rows": case_rows,
            })
            print(f"[{group}] {case['id']}: {records[-1]['summary']}",
                  flush=True)
        result = {"group": group, "cases": records,
                  "policy_sha256": sha256(policy_path),
                  "step_dt_s": step_dt,
                  "sim_dt_s": float(env.cfg.sim.dt),
                  "decimation": int(env.cfg.decimation)}
        # Persist before app shutdown: Kit close can be slow, and the case
        # evidence must survive an infrastructure hang.
        (out / "controller_compare.json").write_text(
            json.dumps(result, indent=1, sort_keys=True) + "\n")
        return result
    finally:
        simulation_app.close()


def _run_heading(policy_path: Path, out: Path,
                 args: argparse.Namespace) -> dict[str, Any]:
    """A2: native UniformVelocityCommand heading control, no VLN controller."""
    import torch
    from isaaclab.app import AppLauncher

    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app
    try:
        env = _env_for_native(heading=True)
        robot = env.scene["robot"]
        command_term = env.command_manager.get_term("base_velocity")
        policy = torch.jit.load(str(policy_path), map_location=env.device)
        policy.eval()
        step_dt = float(env.step_dt)
        records: list[dict[str, Any]] = []
        for case in A2_CASES:
            obs, _ = env.reset()
            # Quiet stance, explicitly standing and not heading-controlled.
            command_term.is_standing_env[0] = True
            command_term.is_heading_env[0] = False
            for _ in range(max(1, round(args.settle_seconds / step_dt))):
                command_term.vel_command_b[0, :] = 0.0
                env.command_manager.compute(step_dt)
                obs = env.observation_manager.compute()
                with torch.inference_mode():
                    action = policy(obs["policy"])
                obs, *_ = env.step(action)
            start_pos = (float(robot.data.root_pos_w[0, 0]),
                         float(robot.data.root_pos_w[0, 1]))
            start_yaw = _yaw_from_quat(robot.data.root_quat_w[0])
            target_yaw = _wrap(start_yaw + math.radians(
                float(case["target_yaw_deg"])))
            command_term.is_standing_env[0] = False
            command_term.is_heading_env[0] = True
            command_term.heading_target[0] = target_yaw
            case_rows: list[dict[str, Any]] = []
            timeout = False
            reached = False
            deadline = time.monotonic() + args.wall_timeout_s
            max_steps = max(1, round(10.0 / step_dt))
            for _ in range(max_steps):
                if time.monotonic() >= deadline:
                    timeout = True
                    break
                command_term.vel_command_b[0, 0:2] = 0.0
                env.command_manager.compute(step_dt)
                computed_yaw = float(command_term.command[0, 2])
                obs = env.observation_manager.compute()
                with torch.inference_mode():
                    action = policy(obs["policy"])
                obs, _reward, terminated, truncated, _extra = env.step(action)
                if bool(terminated.any()) or bool(truncated.any()):
                    raise RuntimeError("heading env terminated/truncated")
                pos = robot.data.root_pos_w[0]
                quat = robot.data.root_quat_w[0]
                heading = _yaw_from_quat(quat)
                error = _wrap(target_yaw - heading)
                roll, pitch = _roll_pitch(quat)
                lin = robot.data.root_lin_vel_b[0]
                ang = robot.data.root_ang_vel_b[0]
                case_rows.append({
                    "sim_time_s": float(env.sim.current_time),
                    "heading_target_rad": target_yaw,
                    "heading_target_deg": round(math.degrees(target_yaw), 3),
                    "heading_rad": heading,
                    "heading_deg": round(math.degrees(heading), 3),
                    "heading_error_deg": round(math.degrees(error), 3),
                    "computed_yaw_rate": computed_yaw,
                    "actor_velocity_commands": [
                        float(v) for v in obs["policy"][0, 9:12].tolist()],
                    "vx": float(lin[0]), "vy": float(lin[1]),
                    "wz": float(ang[2]),
                    "x": float(pos[0]), "y": float(pos[1]),
                    "height": float(pos[2]),
                    "roll": roll, "pitch": pitch,
                    "base_contact": _base_contact(env),
                    "policy_observation": [
                        float(v) for v in obs["policy"][0].tolist()],
                    "policy_actions": [
                        float(v) for v in action[0].tolist()],
                    "joint_positions": [
                        float(v) for v in robot.data.joint_pos[0].tolist()],
                    "joint_velocities": [
                        float(v) for v in robot.data.joint_vel[0].tolist()],
                    "contact_forces": _contact_norms(env),
                    "wall_time_s": time.time(),
                    "wall_monotonic_s": time.monotonic(),
                })
                if abs(error) <= math.radians(2.0):
                    reached = True
                    break
            final = case_rows[-1] if case_rows else None
            dx = (float(final["x"]) - start_pos[0]) if final else 0.0
            dy = (float(final["y"]) - start_pos[1]) if final else 0.0
            records.append({
                "case": case["id"],
                "group": "A2",
                "timeout": timeout,
                "target_yaw_deg": float(case["target_yaw_deg"]),
                "start_yaw_deg": round(math.degrees(start_yaw), 3),
                "target_heading_deg": round(math.degrees(target_yaw), 3),
                "reached": reached,
                "final_heading_error_deg": (
                    round(float(final["heading_error_deg"]), 3)
                    if final else None),
                "summary": {
                    "samples": len(case_rows),
                    "sim_time_s": (
                        float(case_rows[-1]["sim_time_s"]) if case_rows else 0.0),
                    "total_yaw_change_deg": (
                        round(math.degrees(_wrap(
                            float(final["heading_rad"]) - start_yaw)), 2)
                        if final else 0.0),
                    "net_translation_m": round(math.hypot(dx, dy), 4),
                    "min_height_m": (
                        round(min(float(r["height"]) for r in case_rows), 4)
                        if case_rows else None),
                    "max_abs_roll_deg": (
                        round(math.degrees(max(abs(float(r["roll"]))
                                               for r in case_rows)), 2)
                        if case_rows else None),
                    "max_abs_pitch_deg": (
                        round(math.degrees(max(abs(float(r["pitch"]))
                                               for r in case_rows)), 2)
                        if case_rows else None),
                    "base_contact_samples": sum(
                        1 for r in case_rows
                        if r.get("base_contact") is True),
                    "stalled": (
                        len(case_rows) >= 50
                        and all(abs(float(r["wz"])) < 0.02
                                for r in case_rows[-50:])),
                },
                "rows": case_rows,
            })
            print(f"[A2] {case['id']}: reached={reached} "
                  f"final_error={records[-1]['final_heading_error_deg']} "
                  f"summary={records[-1]['summary']}", flush=True)
        result = {"group": "A2", "cases": records,
                  "policy_sha256": sha256(policy_path),
                  "step_dt_s": step_dt,
                  "sim_dt_s": float(env.cfg.sim.dt),
                  "decimation": int(env.cfg.decimation)}
        (out / "controller_compare.json").write_text(
            json.dumps(result, indent=1, sort_keys=True) + "\n")
        return result
    finally:
        simulation_app.close()


class _BProtocolClient:
    """Minimal client for the existing DimOS Isaac protocol.

    The bounded B run uses the same server core, Native Backend, TTL,
    watchdog and lease as the DimOS connection, without importing the DimOS
    runtime (the Isaac-only environment does not carry its UI/RPC extras).
    """

    def __init__(self, endpoint: str) -> None:
        from dimos.simulation.isaac_go2.transport import UnixSocketClient

        self._wire = UnixSocketClient(endpoint, connect_timeout_s=5.0)
        self._send_lock = threading.Lock()
        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._reader: threading.Thread | None = None
        self.session_epoch: int | None = None
        self.server_id: str | None = None
        self.capabilities: dict[str, bool] = {}
        self.armed = False
        self.generation: int | None = None
        self.run_id = "m3c-b"
        self.last_sim: float | None = None
        self.last_watchdog: dict[str, Any] | None = None
        self.errors: list[dict[str, Any]] = []
        self._seq = 0

    def handshake(self) -> None:
        self._wire.send(protocol.hello("m3c-b"))
        frame = self._wire.recv(5.0)
        if frame is None:
            raise RuntimeError("B server did not send welcome")
        welcome = protocol.validate_welcome(frame)
        self.session_epoch = welcome["session_epoch"]
        self.server_id = welcome["server_id"]
        self.capabilities = welcome["capabilities"]
        self._reader = threading.Thread(target=self._read, daemon=True,
                                        name="m3c-b-reader")
        self._reader.start()

    def arm(self) -> None:
        payload = protocol.arm(
            session_epoch=self._session(), run_id=self.run_id,
            lease_ttl_s=5.0, server_id=self._server())
        with self._send_lock:
            self._wire.send(payload)
        deadline = time.monotonic() + 10.0
        with self._cond:
            while not self.armed and time.monotonic() < deadline:
                self._cond.wait(timeout=0.1)
        if not self.armed:
            raise RuntimeError("B server did not confirm arm")

    def renew(self) -> None:
        if self.generation is None:
            return
        payload = protocol.renew(
            session_epoch=self._session(), run_id=self.run_id,
            generation=self.generation, server_id=self._server())
        with self._send_lock:
            self._wire.send(payload)

    def send_velocity(self, vx: float, vy: float, yaw_rate: float,
                      ttl_s: float = 0.5) -> None:
        with self._send_lock:
            self._seq += 1
            payload = protocol.command(
                session_epoch=self._session(),
                command_id=f"m3c-b-{self._seq}", seq=self._seq,
                vx=vx, vy=vy, yaw_rate=yaw_rate, ttl_s=ttl_s,
                run_id=self.run_id, generation=self._generation(),
                server_id=self._server())
            self._wire.send(payload)

    def stop(self) -> None:
        with self._send_lock:
            self._seq += 1
            self._wire.send(protocol.stop_command(
                session_epoch=self._session(),
                command_id=f"m3c-stop-{self._seq}", seq=self._seq))

    def close(self) -> None:
        self._stop.set()
        self._wire.close()
        if self._reader is not None:
            self._reader.join(timeout=2.0)

    def sim_time(self) -> float | None:
        with self._cond:
            return self.last_sim

    def wait_for_observation(self, timeout: float) -> bool:
        deadline = time.monotonic() + timeout
        with self._cond:
            while self.last_sim is None and time.monotonic() < deadline:
                self._cond.wait(timeout=0.1)
            return self.last_sim is not None

    def _read(self) -> None:
        while not self._stop.is_set():
            try:
                frame = self._wire.recv(0.2)
            except Exception as exc:
                with self._cond:
                    self.errors.append({"reason": "reader", "detail": str(exc)})
                    self._cond.notify_all()
                return
            if frame is None:
                continue
            kind = frame.get("type")
            with self._cond:
                if kind == "armed":
                    try:
                        armed = protocol.validate_armed(frame)
                    except Exception as exc:
                        self.errors.append({"reason": "armed", "detail": str(exc)})
                    else:
                        self.armed = True
                        self.generation = int(armed["generation"])
                elif kind == "renewed":
                    try:
                        renewed = protocol.validate_renewed(frame)
                    except Exception as exc:
                        self.errors.append({"reason": "renewed", "detail": str(exc)})
                    else:
                        self.generation = int(renewed["generation"])
                elif kind == "watchdog":
                    self.last_watchdog = frame
                    if frame.get("reason") in ("lease_expired", "backend_failure",
                                               "stale_telemetry"):
                        self.armed = False
                elif kind == "ack":
                    if (frame.get("status") == "rejected"
                            and str(frame.get("reason", "")).startswith(
                                ("terminal_latched", "not_armed",
                                 "lease_expired", "faulted"))):
                        self.armed = False
                elif kind == "observation":
                    self.last_sim = float(frame.get("sim_time_s", 0.0))
                elif kind == "error":
                    self.errors.append(frame)
                self._cond.notify_all()

    def _session(self) -> int:
        if self.session_epoch is None:
            raise RuntimeError("B session is not established")
        return self.session_epoch

    def _server(self) -> str:
        if self.server_id is None:
            raise RuntimeError("B server identity is not established")
        return self.server_id

    def _generation(self) -> int:
        if self.generation is None:
            raise RuntimeError("B run generation is not established")
        return self.generation


def _run_backend(policy_path: Path, out: Path,
                 args: argparse.Namespace) -> dict[str, Any]:
    """B: fixed commands through the existing server/Native Backend authority.

    The bounded client below speaks the existing DimOS Isaac protocol, so the
    server core still enforces TTL, watchdog, lease, generation and the
    simulator-only combined-axis opt-in.  It avoids importing the full DimOS
    runtime into the Isaac-only environment; no VLN executor or PD controller
    is used.
    """
    import torch
    from isaaclab.app import AppLauncher

    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app

    # Import DimOS server/backend only after Kit is alive; importing runtime
    # modules before AppLauncher can stall native scene initialization.
    from dimos.simulation.isaac_go2.native_backend import NativeIsaacBackend
    from dimos.simulation.isaac_go2.server import (
        FixtureRunAuthority,
        IsaacGo2Server,
        IsaacGo2ServerCore,
    )
    endpoint = f"unix:///tmp/m3c_b_{os.getpid()}.sock"
    client = None
    server = None
    sim_thread = None
    stop_lease = threading.Event()
    try:
        env = _env_for_native()
        robot = env.scene["robot"]
        command_term = env.command_manager.get_term("base_velocity")
        policy = torch.jit.load(str(policy_path), map_location=env.device)
        policy.eval()
        backend = NativeIsaacBackend(
            env, policy, command_term, robot, _NullCamera(),
            rgb_width=320, rgb_height=240, device=args.device)
        backend.reset()
        print("[B] native backend reset", flush=True)
        run_id = "m3c-b"
        core = IsaacGo2ServerCore(
            backend, rgb_mode=backend.rgb_mode(),
            authority=FixtureRunAuthority((run_id,)),
            observation_freshness_s=0.5, backend_timeout_s=0.5,
            allow_combined_axis=True)
        print("[B] server core ready", flush=True)
        original_advance = core.advance_simulation

        def logged_advance(dt: float) -> float:
            try:
                value = original_advance(dt)
            except Exception as exc:
                print(f"[B] advance error: {type(exc).__name__}: {exc}",
                      flush=True)
                raise
            if int(value * 50) % 25 == 0:
                print(f"[B] sim step {value:.3f} faulted="
                      f"{getattr(backend, 'faulted', None)}", flush=True)
            return value

        core.advance_simulation = logged_advance  # type: ignore[method-assign]
        server = IsaacGo2Server(endpoint, core, tick_s=0.02,
                                sim_rate_hz=50, observation_hz=10)
        server.start_background(include_simulation=False)
        print("[B] server accept thread started", flush=True)

        def simulation() -> None:
            backend.bind_owner_thread()
            server.simulation_loop()

        sim_thread = threading.Thread(target=simulation, daemon=True,
                                      name="m3c-b-native-sim")
        sim_thread.start()
        print("[B] simulation thread started", flush=True)
        socket_path = Path(endpoint[len("unix://"):])
        ready_deadline = time.monotonic() + 30.0
        while not socket_path.exists() and time.monotonic() < ready_deadline:
            time.sleep(0.05)
        print(f"[B] socket exists={socket_path.exists()}", flush=True)
        if not socket_path.exists():
            raise RuntimeError("B server socket was not created")

        client = _BProtocolClient(endpoint)
        print("[B] client created", flush=True)
        client.handshake()
        print("[B] client handshake complete", flush=True)
        if not client.wait_for_observation(60.0):
            raise RuntimeError(
                f"B client received no observations; server_fatal="
                f"{server.fatal_error!r} backend_fault="
                f"{getattr(backend, 'faulted', None)!r} "
                f"backend_error={getattr(backend, 'fault_error', None)!r}")
        print(f"[B] first observation sim={client.sim_time()}", flush=True)
        client.arm()
        print("[B] armed", flush=True)

        def lease() -> None:
            while not stop_lease.is_set():
                try:
                    if client is not None and client.armed:
                        client.renew()
                except Exception:
                    pass
                stop_lease.wait(1.0)

        lease_thread = threading.Thread(target=lease, daemon=True,
                                        name="m3c-b-lease")
        lease_thread.start()

        records: list[dict[str, Any]] = []
        step_dt = float(env.step_dt)
        for case in CASES:
            settle_start = client.sim_time()
            settle_deadline = time.monotonic() + 15.0
            while settle_start is None and time.monotonic() < settle_deadline:
                time.sleep(0.05)
                settle_start = client.sim_time()
            if settle_start is None:
                raise RuntimeError(
                    "B settle has no sim time; server_fatal="
                    f"{server.fatal_error!r} client_errors={client.errors!r}")
            while (client.sim_time() or settle_start) - settle_start < args.settle_seconds:
                if client.errors:
                    raise RuntimeError(
                        f"B client error during settle: {client.errors!r}")
                if time.monotonic() >= settle_deadline:
                    raise RuntimeError(
                        "B settle did not advance sim; server_fatal="
                        f"{server.fatal_error!r} backend_fault="
                        f"{getattr(backend, 'faulted', None)!r} "
                        f"backend_error={getattr(backend, 'fault_error', None)!r}")
                client.send_velocity(0.0, 0.0, 0.0)
                time.sleep(0.02)
            start_sim = client.sim_time()
            start_record = backend.step_records[-1] if backend.step_records else {}
            start_pos = (float(start_record.get("position", [0, 0, 0])[0]),
                         float(start_record.get("position", [0, 0, 0])[1]))
            start_yaw = float(start_record.get("yaw", 0.0))
            start_index = len(backend.step_records)
            commands = case_steps(case, step_dt)
            deadline = time.monotonic() + args.wall_timeout_s
            timeout = False
            sent = 0
            while True:
                elapsed = (client.sim_time() or start_sim) - start_sim
                if elapsed >= 5.0:
                    break
                if time.monotonic() >= deadline:
                    timeout = True
                    break
                index = min(int(round(elapsed / step_dt)), len(commands) - 1)
                client.send_velocity(*commands[index])
                sent += 1
                if not client.armed:
                    raise RuntimeError("B lease/arm was lost during a case")
                time.sleep(0.02)
            end_index = len(backend.step_records)
            case_rows: list[dict[str, Any]] = []
            for record in backend.step_records[start_index:end_index]:
                if float(record["sim_time_s"]) < float(start_sim or 0.0):
                    continue
                obs = record.get("policy_observation")
                case_rows.append({
                    "sim_time_s": record["sim_time_s"],
                    "target": record["requested_command"],
                    "requested_command": record["requested_command"],
                    "applied_command": record["applied_command"],
                    "actor_velocity_commands": (
                        obs[9:12] if obs else None),
                    "policy_observation": obs,
                    "policy_actions": record["policy_actions"],
                    "joint_position_target": record.get(
                        "joint_position_target"),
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
            records.append({
                "case": case["id"],
                "group": "B",
                "timeout": timeout,
                "commands_sent": sent,
                "summary": _summary(
                    case_rows, start_pos, start_yaw,
                    [tuple(r["target"]) for r in case_rows], step_dt),
                "rows": case_rows,
            })
            print(f"[B] {case['id']}: {records[-1]['summary']}",
                  flush=True)
        backend.write_step_records(str(out / "server_steps.jsonl"))
        result = {"group": "B", "cases": records,
                  "policy_sha256": sha256(policy_path),
                  "step_dt_s": step_dt,
                  "sim_dt_s": float(env.cfg.sim.dt),
                  "decimation": int(env.cfg.decimation),
                  "server_endpoint": endpoint,
                  "stable": server.fatal_error is None,
                  "link_failures": server.link_failures,
                  "client_errors": list(client.errors)}
        (out / "controller_compare.json").write_text(
            json.dumps(result, indent=1, sort_keys=True) + "\n")
        return result
    finally:
        stop_lease.set()
        try:
            if client is not None:
                client.stop()
                client.close()
        except Exception:
            pass
        try:
            if server is not None:
                server._stop.set()
                server.shutdown()
        except Exception:
            pass
        try:
            if sim_thread is not None:
                sim_thread.join(timeout=5.0)
        except Exception:
            pass
        simulation_app.close()

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--group", choices=("A", "A2", "B", "C"),
                        required=True)
    parser.add_argument("--policy", required=True,
                        help="TorchScript policy for A/B; ONNX for C")
    parser.add_argument("--out", required=True)
    parser.add_argument("--wall-timeout-s", type=float, default=90.0)
    parser.add_argument("--settle-seconds", type=float, default=1.0)
    from isaaclab.app import AppLauncher

    AppLauncher.add_app_launcher_args(parser)
    args = parser.parse_args()
    args.headless = True
    args.enable_cameras = False
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    policy_path = Path(args.policy)
    if not policy_path.is_file():
        raise SystemExit(f"policy not found: {policy_path}")
    if args.group == "B":
        result = _run_backend(policy_path, out, args)
    elif args.group == "A2":
        result = _run_heading(policy_path, out, args)
    else:
        result = _run_native(args.group, policy_path, out, args)
    result["started_at"] = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    result["policy_path"] = str(policy_path)
    result["case_plan"] = [case["id"] for case in (
        A2_CASES if args.group == "A2" else CASES)]
    result["sim_seconds_per_case"] = 5.0
    result["settle_seconds"] = args.settle_seconds
    result["wall_timeout_s"] = args.wall_timeout_s
    (out / "controller_compare.json").write_text(
        json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(f"wrote {out / 'controller_compare.json'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
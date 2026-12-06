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
from pathlib import Path
import time
from typing import Any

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


def _env_for_native() -> Any:
    from isaaclab.envs import ManagerBasedRLEnv
    from isaaclab_tasks.manager_based.locomotion.velocity.config.go2.flat_env_cfg import (
        UnitreeGo2FlatEnvCfg_PLAY,
    )

    cfg = UnitreeGo2FlatEnvCfg_PLAY()
    cfg.seed = 42
    cfg.scene.num_envs = 1
    cfg.scene.env_spacing = 2.5
    cfg.episode_length_s = 1.0e9
    cfg.terminations.time_out = None
    cfg.terminations.base_contact = None
    cfg.commands.base_velocity.resampling_time_range = (1.0e9, 1.0e9)
    cfg.commands.base_velocity.rel_standing_envs = 0.0
    cfg.commands.base_velocity.rel_heading_envs = 0.0
    cfg.commands.base_velocity.heading_command = False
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
    from isaaclab.sim import SimulationCfg  # noqa: F401  (import after Kit)

    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app
    try:
        env = _env_for_native()
        robot = env.scene["robot"]
        command_term = env.command_manager.get_term("base_velocity")
        if group == "C":
            policy: Any = _OnnxPolicy(policy_path)
        else:
            policy = torch.jit.load(str(policy_path), map_location=env.device)
            policy.eval()
        step_dt = float(env.step_dt)
        records: list[dict[str, Any]] = []
        for case in CASES:
            obs, _ = env.reset()
            # Settle to a quiet stance with zero command.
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
                    "policy_observation": [
                        float(v) for v in obs["policy"][0].tolist()],
                    "policy_actions": [
                        float(v) for v in action[0].tolist()],
                    "joint_positions": [
                        float(v) for v in robot.data.joint_pos[0].tolist()],
                    "joint_velocities": [
                        float(v) for v in robot.data.joint_vel[0].tolist()],
                    "contact_forces": _contact_norms(env),
                    "foot_contacts": _foot_contacts(env),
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
        return {"group": group, "cases": records,
                "policy_sha256": sha256(policy_path),
                "step_dt_s": step_dt,
                "sim_dt_s": float(env.cfg.sim.dt),
                "decimation": int(env.cfg.decimation)}
    finally:
        simulation_app.close()


def _run_backend(policy_path: Path, out: Path,
                 args: argparse.Namespace) -> dict[str, Any]:
    import torch
    from isaaclab.app import AppLauncher

    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app
    try:
        from dimos.simulation.isaac_go2.native_backend import NativeIsaacBackend

        env = _env_for_native()
        robot = env.scene["robot"]
        command_term = env.command_manager.get_term("base_velocity")
        policy = torch.jit.load(str(policy_path), map_location=env.device)
        policy.eval()
        backend = NativeIsaacBackend(
            env, policy, command_term, robot, _NullCamera(),
            rgb_width=320, rgb_height=240, device=args.device)
        backend.bind_owner_thread()
        backend.reset()
        records: list[dict[str, Any]] = []
        step_dt = float(env.step_dt)
        for case in CASES:
            backend.reset()
            for _ in range(max(1, round(args.settle_seconds / step_dt))):
                backend.apply(0.0, 0.0, 0.0, command_id="settle", seq=0,
                              session_epoch=1, generation=1)
                backend.advance(step_dt)
            start = backend.step_records[-1]
            start_pos = (float(start["position"][0]),
                         float(start["position"][1]))
            start_yaw = float(start["yaw"])
            commands = case_steps(case, step_dt)
            case_rows: list[dict[str, Any]] = []
            timeout = False
            deadline = time.monotonic() + args.wall_timeout_s
            for index, target in enumerate(commands):
                if time.monotonic() >= deadline:
                    timeout = True
                    break
                backend.apply(*target, command_id=f"{case['id']}-{index}",
                              seq=index + 1, session_epoch=1, generation=1)
                backend.advance(step_dt)
                record = backend.step_records[-1]
                case_rows.append({
                    "sim_time_s": record["sim_time_s"],
                    "target": list(target),
                    "vx": record["measured_velocity_planar"][0],
                    "vy": record["measured_velocity_planar"][1],
                    "wz": record["measured_velocity_planar"][2],
                    "x": record["position"][0], "y": record["position"][1],
                    "height": record["position"][2],
                    "yaw": record["yaw"],
                    "roll": record["roll_rad"], "pitch": record["pitch_rad"],
                    "base_contact": record.get("base_contact"),
                    "policy_observation": record["policy_observation"],
                    "policy_actions": record["policy_actions"],
                    "joint_positions": record["joint_positions"],
                    "joint_velocities": record["joint_velocities"],
                    "contact_forces": record["foot_contact_forces"],
                    "foot_contacts": [],
                })
            records.append({
                "case": case["id"],
                "group": "B",
                "timeout": timeout,
                "summary": _summary(case_rows, start_pos, start_yaw,
                                    commands, step_dt),
                "rows": case_rows,
            })
            print(f"[B] {case['id']}: {records[-1]['summary']}",
                  flush=True)
        return {"group": "B", "cases": records,
                "policy_sha256": sha256(policy_path),
                "step_dt_s": step_dt,
                "sim_dt_s": float(env.cfg.sim.dt),
                "decimation": int(env.cfg.decimation)}
    finally:
        simulation_app.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--group", choices=("A", "B", "C"), required=True)
    parser.add_argument("--policy", required=True,
                        help="TorchScript policy for A/B; ONNX for C")
    parser.add_argument("--out", required=True)
    parser.add_argument("--device", default="cuda:0")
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
    result = (_run_backend(policy_path, out, args) if args.group == "B"
              else _run_native(args.group, policy_path, out, args))
    result["started_at"] = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    result["policy_path"] = str(policy_path)
    result["case_plan"] = [case["id"] for case in CASES]
    result["sim_seconds_per_case"] = 5.0
    result["settle_seconds"] = args.settle_seconds
    result["wall_timeout_s"] = args.wall_timeout_s
    (out / "controller_compare.json").write_text(
        json.dumps(result, indent=1, sort_keys=True) + "\n")
    print(f"wrote {out / 'controller_compare.json'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
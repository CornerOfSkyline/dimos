"""M3-01C-01 native Isaac Lab Go2 Flat Play smoke.

Launches headless Isaac Sim 5.1 / Isaac Lab 2.3.2 with the native Go2 Flat
Play environment, loads the provisioned TorchScript policy after verifying its
pinned SHA-256, drives fixed external velocity commands, and records pose,
velocity, RGB frames, a demo video and a machine-readable run record.

Not a Dimos integration, not a VLN run, not training.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time

CHECKPOINT_SHA256 = "47ccb2046ec3064257997f879c62d64217b937713c30d827883b2c2f40c50439"
POLICY_SHA256 = "2a41b2ca75ac0ce93a3a97d79d7f5b0b058194f89bbad14e37b1386fd31a6cda"
OBS_DIM = 48
ACTION_DIM = 12


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Native Isaac Lab Go2 Flat smoke")
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--steps-per-phase", type=int, default=100)
    parser.add_argument("--video-fps", type=int, default=10)
    from isaaclab.app import AppLauncher  # noqa: PLC0415

    AppLauncher.add_app_launcher_args(parser)
    args = parser.parse_args()
    args.headless = True
    args.enable_cameras = True
    return args


def preflight(args: argparse.Namespace) -> dict:
    result = {
        "checkpoint": args.checkpoint,
        "checkpoint_sha256": sha256(args.checkpoint),
        "policy": args.policy,
        "policy_sha256": sha256(args.policy),
        "isaacsim": None,
        "isaaclab": None,
        "torch": None,
        "gpu": os.environ.get("CUDA_VISIBLE_DEVICES"),
    }
    if result["checkpoint_sha256"] != CHECKPOINT_SHA256:
        raise SystemExit(f"checkpoint SHA mismatch: {result['checkpoint_sha256']}")
    if result["policy_sha256"] != POLICY_SHA256:
        raise SystemExit(f"policy SHA mismatch: {result['policy_sha256']}")
    import importlib.metadata as metadata  # noqa: PLC0415

    import torch  # noqa: PLC0415

    result["isaacsim"] = metadata.version("isaacsim")
    result["isaaclab"] = metadata.version("isaaclab")
    result["torch"] = torch.__version__
    if result["isaacsim"] != "5.1.0.0" or result["isaaclab"] != "2.3.2":
        raise SystemExit(f"unexpected environment: {result['isaacsim']} / {result['isaaclab']}")
    return result


def main() -> int:
    args = parse_args()
    preflight_result = preflight(args)
    os.makedirs(args.out, exist_ok=True)
    frames_dir = os.path.join(args.out, "frames")
    os.makedirs(frames_dir, exist_ok=True)
    log_path = os.path.join(args.out, "run.log")

    def log(message: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {message}"
        print(line, flush=True)
        with open(log_path, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    log(f"preflight {json.dumps(preflight_result)}")

    from isaaclab.app import AppLauncher  # noqa: PLC0415

    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app
    log("AppLauncher started")

    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415
    import torch  # noqa: PLC0415
    from isaaclab.envs import ManagerBasedRLEnv  # noqa: PLC0415
    from isaaclab.sensors import CameraCfg  # noqa: PLC0415
    from isaaclab.sim import PinholeCameraCfg  # noqa: PLC0415
    from isaaclab.utils import configclass  # noqa: PLC0415
    from isaaclab_assets.robots.unitree import UNITREE_GO2_CFG  # noqa: PLC0415
    from isaaclab_tasks.manager_based.locomotion.velocity.config.go2.flat_env_cfg import (  # noqa: PLC0415
        UnitreeGo2FlatEnvCfg_PLAY,
    )
    from isaaclab_tasks.manager_based.locomotion.velocity.velocity_env_cfg import (  # noqa: PLC0415
        MySceneCfg,
    )

    @configclass
    class SmokeSceneCfg(MySceneCfg):
        front_camera: CameraCfg = CameraCfg(
            prim_path="{ENV_REGEX_NS}/Robot/base/front_camera",
            update_period=0.02,
            height=240,
            width=320,
            data_types=["rgb"],
            spawn=PinholeCameraCfg(
                focal_length=18.0,
                focus_distance=400.0,
                horizontal_aperture=20.955,
                clipping_range=(0.1, 20.0),
            ),
            offset=CameraCfg.OffsetCfg(
                pos=(0.3, 0.0, 0.1), rot=(1.0, 0.0, 0.0, 0.0), convention="ros"
            ),
        )

    cfg = UnitreeGo2FlatEnvCfg_PLAY()
    cfg.seed = 42
    cfg.scene = SmokeSceneCfg(num_envs=1, env_spacing=2.5)
    cfg.scene.robot = UNITREE_GO2_CFG.replace(prim_path="{ENV_REGEX_NS}/Robot")
    cfg.scene.height_scanner = None
    cfg.scene.terrain.terrain_type = "plane"
    cfg.scene.terrain.terrain_generator = None
    cfg.episode_length_s = 1.0e6
    cfg.terminations.time_out = None
    cfg.terminations.base_contact = None
    cfg.commands.base_velocity.resampling_time_range = (1.0e9, 1.0e9)
    cfg.commands.base_velocity.rel_standing_envs = 0.0
    cfg.commands.base_velocity.rel_heading_envs = 0.0
    cfg.commands.base_velocity.heading_command = False
    cfg.events.reset_base.params["pose_range"] = {"x": (0.0, 0.0), "y": (0.0, 0.0), "yaw": (0.0, 0.0)}
    cfg.events.reset_base.params["velocity_range"] = {
        "x": (0.0, 0.0), "y": (0.0, 0.0), "z": (0.0, 0.0),
        "roll": (0.0, 0.0), "pitch": (0.0, 0.0), "yaw": (0.0, 0.0),
    }
    cfg.events.reset_robot_joints.params["position_range"] = (1.0, 1.0)
    cfg.sim.device = args.device

    log("creating native Go2 Flat Play environment")
    env = ManagerBasedRLEnv(cfg=cfg)
    log("environment created")

    robot = env.scene["robot"]
    camera = env.scene["front_camera"]
    action_term = env.action_manager.get_term("joint_pos")
    command_term = env.command_manager.get_term("base_velocity")

    joint_names = list(robot.joint_names)
    obs_terms = list(env.observation_manager.active_terms["policy"])
    obs_dims = list(env.observation_manager.group_obs_dim["policy"])
    action_joint_names = list(action_term._joint_names)

    policy = torch.jit.load(args.policy, map_location=env.device)
    policy.eval()
    log("policy loaded")

    obs, _ = env.reset()
    log(f"env reset; obs policy shape {tuple(obs['policy'].shape)}")
    if tuple(obs["policy"].shape) != (1, OBS_DIM):
        raise SystemExit(f"unexpected obs shape {tuple(obs['policy'].shape)}")

    phases = [
        ("stand", (0.0, 0.0, 0.0)),
        ("forward", (0.3, 0.0, 0.0)),
        ("backward", (-0.2, 0.0, 0.0)),
        ("lateral_left", (0.0, 0.2, 0.0)),
        ("lateral_right", (0.0, -0.2, 0.0)),
        ("turn_left", (0.0, 0.0, 0.3)),
        ("turn_right", (0.0, 0.0, -0.3)),
        ("stop", (0.0, 0.0, 0.0)),
    ]

    frames: list[np.ndarray] = []
    phase_records = []
    step = 0
    wall_start = time.time()
    sim_start = float(env.scene["robot"].data.sim_timestamp) if hasattr(env.scene["robot"].data, "sim_timestamp") else 0.0

    def pose_state() -> dict:
        return {
            "pos": [float(v) for v in robot.data.root_pos_w[0].tolist()],
            "quat_wxyz": [float(v) for v in robot.data.root_quat_w[0].tolist()],
            "lin_vel_b": [float(v) for v in robot.data.root_lin_vel_b[0].tolist()],
            "ang_vel_b": [float(v) for v in robot.data.root_ang_vel_b[0].tolist()],
            "sim_time_s": float(env.sim.current_time),
        }

    def set_command(command: tuple[float, float, float]) -> None:
        command_term.vel_command_b[:, 0] = command[0]
        command_term.vel_command_b[:, 1] = command[1]
        command_term.vel_command_b[:, 2] = command[2]

    def capture_frame() -> None:
        rgb = camera.data.output["rgb"]
        if rgb is None:
            return
        array = rgb[0, ..., :3].detach().cpu().numpy().astype(np.uint8)
        frames.append(array.copy())

    log(f"joint_names {joint_names}")
    log(f"action_joint_names {action_joint_names}")
    log(f"obs_terms {obs_terms} dims {obs_dims}")
    log(f"action_scale {action_term.cfg.scale}")

    for name, command in phases:
        set_command(command)
        start = pose_state()
        phase_velocities = []
        for _ in range(args.steps_per_phase):
            with torch.inference_mode():
                actions = policy(obs["policy"])
                if tuple(actions.shape) != (1, ACTION_DIM):
                    raise SystemExit(f"unexpected action shape {tuple(actions.shape)}")
                obs, _reward, terminated, truncated, _extras = env.step(actions)
            set_command(command)  # keep external command authoritative
            phase_velocities.append(pose_state())
            if step % 5 == 0:
                capture_frame()
            step += 1
            if bool(terminated.any()) or bool(truncated.any()):
                log(f"unexpected termination in phase {name}")
                break
        end = pose_state()
        lin = np.array([s["lin_vel_b"] for s in phase_velocities])
        ang = np.array([s["ang_vel_b"] for s in phase_velocities])
        record = {
            "phase": name,
            "command": list(command),
            "steps": len(phase_velocities),
            "start": start,
            "end": end,
            "mean_lin_vel_b": lin.mean(axis=0).tolist() if len(lin) else [0.0, 0.0, 0.0],
            "mean_ang_vel_b": ang.mean(axis=0).tolist() if len(ang) else [0.0, 0.0, 0.0],
            "delta_pos": (np.array(end["pos"]) - np.array(start["pos"])).tolist(),
            "delta_yaw": float(robot.data.heading_w[0]) if hasattr(robot.data, "heading_w") else None,
        }
        phase_records.append(record)
        log(f"phase {name} {json.dumps(record)}")

    # stop behaviour from the final stop phase velocities
    stop_phase = next(r for r in phase_records if r["phase"] == "stop")
    stop_speeds = [float(np.linalg.norm(s["lin_vel_b"][:2])) for s in phase_velocities]
    stop_record = {
        "max_xy_speed_first_0_25s": max(stop_speeds[:13]) if len(stop_speeds) >= 13 else max(stop_speeds),
        "max_xy_speed_last_0_5s": max(stop_speeds[-25:]) if len(stop_speeds) >= 25 else max(stop_speeds),
        "settled_below_0_02_m_s": bool(stop_speeds[-1] < 0.02),
    }

    wall_elapsed = time.time() - wall_start
    sim_elapsed = float(env.sim.current_time) - sim_start
    control_dt = float(env.cfg.decimation) * float(env.cfg.sim.dt)

    video_path = os.path.join(args.out, "demo.mp4")
    video_ok = False
    if frames:
        height, width = frames[0].shape[:2]
        writer = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*"mp4v"),
                                 args.video_fps, (width, height))
        for i, frame in enumerate(frames):
            writer.write(cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
            if i % 10 == 0:
                cv2.imwrite(os.path.join(frames_dir, f"frame_{i:04d}.png"),
                            cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
        writer.release()
        video_ok = os.path.exists(video_path) and os.path.getsize(video_path) > 0

    run_record = {
        "task_id": "M3-01C-01-NATIVE-ISAAC-GO2-SMOKE",
        "preflight": preflight_result,
        "environment": {
            "env_id": "Isaac-Velocity-Flat-Unitree-Go2-Play-v0",
            "env_cfg": "UnitreeGo2FlatEnvCfg_PLAY + SmokeSceneCfg",
            "isaacsim": preflight_result["isaacsim"],
            "isaaclab": preflight_result["isaaclab"],
            "gpu": preflight_result["gpu"],
            "num_envs": 1,
            "seed": 42,
        },
        "contract": {
            "obs_dim": OBS_DIM,
            "action_dim": ACTION_DIM,
            "obs_terms": obs_terms,
            "obs_dims": obs_dims,
            "joint_names": joint_names,
            "action_joint_names": action_joint_names,
            "action_scale": action_term.cfg.scale,
            "control_dt_s": control_dt,
            "control_hz": 1.0 / control_dt,
            "command_term": "base_velocity",
            "external_command_override": True,
            "automatic_resampling_disabled": True,
            "heading_command_disabled": True,
            "terminations_disabled": ["time_out", "base_contact"],
            "episode_length_s": cfg.episode_length_s,
        },
        "phases": phase_records,
        "stop": stop_record,
        "timing": {"wall_s": wall_elapsed, "sim_s": sim_elapsed, "steps": step},
        "frames": len(frames),
        "video": video_path if video_ok else None,
        "cleanup": "pending",
    }

    # Persist BEFORE closing the Kit app: close may terminate the process.
    record_path = os.path.join(args.out, "run_record.json")
    with open(record_path, "w", encoding="utf-8") as handle:
        json.dump(run_record, handle, indent=2)
    log(f"run record written to {record_path} (pre-close)")
    log("closing environment and simulation app")
    env.close()
    simulation_app.close()
    run_record["cleanup"] = "closed"
    with open(record_path, "w", encoding="utf-8") as handle:
        json.dump(run_record, handle, indent=2)
    log("cleanup complete")
    print("CLEANUP_OK", flush=True)
    return 0


if __name__ == "__main__":
    try:
        _code = main()
    except BaseException:
        import traceback
        traceback.print_exc()
        sys.stdout.flush()
        sys.stderr.flush()
        # A failed Kit launch must not leave the app process hanging.
        os._exit(1)
    raise SystemExit(_code)

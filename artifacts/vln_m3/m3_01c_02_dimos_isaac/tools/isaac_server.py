"""M3-01C-02 Isaac-side server: native Go2 Flat + room + Dimos adapter.

The Kit app and the native environment live in THIS process; physics is
stepped only by the server simulation loop on the main thread. The Dimos
process talks to it over the versioned Unix-socket protocol.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import signal
import sys
import time

CHECKPOINT_SHA256 = "47ccb2046ec3064257997f879c62d64217b937713c30d827883b2c2f40c50439"
POLICY_SHA256 = "2a41b2ca75ac0ce93a3a97d79d7f5b0b058194f89bbad14e37b1386fd31a6cda"


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def look_at_quat(position, target):
    import numpy as np

    pos = np.asarray(position, dtype=float)
    direction = np.asarray(target, dtype=float) - pos
    direction /= np.linalg.norm(direction)
    x_axis = np.array([1.0, 0.0, 0.0])
    axis = np.cross(x_axis, direction)
    axis_norm = np.linalg.norm(axis)
    if axis_norm < 1e-8:
        return (1.0, 0.0, 0.0, 0.0)
    axis /= axis_norm
    angle = math.acos(float(np.dot(x_axis, direction)))
    half = angle / 2.0
    return (math.cos(half), *(axis * math.sin(half)))


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--allow-run", default="r1")
    from isaaclab.app import AppLauncher

    AppLauncher.add_app_launcher_args(parser)
    args = parser.parse_args()
    args.headless = True
    args.enable_cameras = True
    return args


def main() -> int:
    args = parse_args()
    os.makedirs(args.out, exist_ok=True)
    record = {
        "task_id": "M3-01C-02-DIMOS-ISAAC-INTEGRATION",
        "checkpoint_sha256": sha256(args.checkpoint),
        "policy_sha256": sha256(args.policy),
        "checkpoint_expected": CHECKPOINT_SHA256,
        "policy_expected": POLICY_SHA256,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    if record["checkpoint_sha256"] != CHECKPOINT_SHA256:
        raise SystemExit("checkpoint SHA mismatch")
    if record["policy_sha256"] != POLICY_SHA256:
        raise SystemExit("policy SHA mismatch")

    from isaaclab.app import AppLauncher

    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app

    import torch
    from isaaclab.assets import AssetBaseCfg
    # The Go2 USD is already cached from the validated C01 run. The remote
    # availability probe can stall on a flaky network; skip only the probe
    # (the asset path/identity is unchanged).
    import isaaclab.sim.spawners.from_files as _from_files
    _from_files.check_usd_path_with_timeout = (
        lambda usd_path, timeout=300, log_interval=30: True)
    from isaaclab.envs import ManagerBasedRLEnv
    from isaaclab.sensors import CameraCfg
    import isaaclab.sim as sim_utils
    from isaaclab.sim import PinholeCameraCfg
    from isaaclab.utils import configclass
    from isaaclab_assets.robots.unitree import UNITREE_GO2_CFG

    from dimos.simulation.isaac_go2 import protocol
    from dimos.simulation.isaac_go2.native_backend import NativeIsaacBackend
    from dimos.simulation.isaac_go2.server import (
        FixtureRunAuthority,
        IsaacGo2Server,
        IsaacGo2ServerCore,
    )
    from isaaclab_tasks.manager_based.locomotion.velocity.config.go2.flat_env_cfg import (
        UnitreeGo2FlatEnvCfg_PLAY,
    )
    from isaaclab_tasks.manager_based.locomotion.velocity.velocity_env_cfg import (
        MySceneCfg,
    )

    camera_pos = (3.0, 0.0, 2.0)
    camera_target = (0.0, 0.0, 0.3)
    camera_rot = look_at_quat(camera_pos, camera_target)
    calibration = protocol.make_calibration(
        320, 240, fx=274.9, fy=274.9, cx=159.5, cy=119.5)

    @configclass
    class RoomSceneCfg(MySceneCfg):
        camera: CameraCfg = CameraCfg(
            prim_path="/World/envs/env_.*/Camera",
            update_period=0.02,
            height=240,
            width=320,
            data_types=["rgb"],
            spawn=PinholeCameraCfg(
                focal_length=18.0,
                focus_distance=400.0,
                horizontal_aperture=20.955,
                clipping_range=(0.1, 30.0),
            ),
            offset=CameraCfg.OffsetCfg(
                pos=camera_pos, rot=camera_rot, convention="world"),
        )
        wall_back: AssetBaseCfg = AssetBaseCfg(
            prim_path="/World/envs/env_.*/wall_back",
            spawn=sim_utils.CuboidCfg(
                size=(8.0, 0.2, 2.5),
                visual_material=sim_utils.PreviewSurfaceCfg(
                    diffuse_color=(0.55, 0.55, 0.6)),
                collision_props=sim_utils.CollisionPropertiesCfg(),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(pos=(0.0, 4.0, 1.25)),
        )
        wall_front: AssetBaseCfg = AssetBaseCfg(
            prim_path="/World/envs/env_.*/wall_front",
            spawn=sim_utils.CuboidCfg(
                size=(8.0, 0.2, 2.5),
                visual_material=sim_utils.PreviewSurfaceCfg(
                    diffuse_color=(0.55, 0.55, 0.6)),
                collision_props=sim_utils.CollisionPropertiesCfg(),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(pos=(0.0, -4.0, 1.25)),
        )
        wall_left: AssetBaseCfg = AssetBaseCfg(
            prim_path="/World/envs/env_.*/wall_left",
            spawn=sim_utils.CuboidCfg(
                size=(0.2, 8.0, 2.5),
                visual_material=sim_utils.PreviewSurfaceCfg(
                    diffuse_color=(0.55, 0.55, 0.6)),
                collision_props=sim_utils.CollisionPropertiesCfg(),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(pos=(-4.0, 0.0, 1.25)),
        )
        wall_right: AssetBaseCfg = AssetBaseCfg(
            prim_path="/World/envs/env_.*/wall_right",
            spawn=sim_utils.CuboidCfg(
                size=(0.2, 8.0, 2.5),
                visual_material=sim_utils.PreviewSurfaceCfg(
                    diffuse_color=(0.55, 0.55, 0.6)),
                collision_props=sim_utils.CollisionPropertiesCfg(),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(pos=(4.0, 0.0, 1.25)),
        )
        box_a: AssetBaseCfg = AssetBaseCfg(
            prim_path="/World/envs/env_.*/box_a",
            spawn=sim_utils.CuboidCfg(
                size=(0.6, 0.6, 1.0),
                visual_material=sim_utils.PreviewSurfaceCfg(
                    diffuse_color=(0.7, 0.45, 0.3)),
                collision_props=sim_utils.CollisionPropertiesCfg(),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(pos=(1.5, 1.5, 0.5)),
        )
        box_b: AssetBaseCfg = AssetBaseCfg(
            prim_path="/World/envs/env_.*/box_b",
            spawn=sim_utils.CuboidCfg(
                size=(0.5, 0.5, 0.7),
                visual_material=sim_utils.PreviewSurfaceCfg(
                    diffuse_color=(0.35, 0.6, 0.45)),
                collision_props=sim_utils.CollisionPropertiesCfg(),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(pos=(-1.5, -1.5, 0.35)),
        )

    cfg = UnitreeGo2FlatEnvCfg_PLAY()
    cfg.seed = 42
    cfg.scene = RoomSceneCfg(num_envs=1, env_spacing=2.5)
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
    cfg.events.reset_base.params["pose_range"] = {
        "x": (0.0, 0.0), "y": (0.0, 0.0), "yaw": (0.0, 0.0)}
    cfg.events.reset_base.params["velocity_range"] = {
        "x": (0.0, 0.0), "y": (0.0, 0.0), "z": (0.0, 0.0),
        "roll": (0.0, 0.0), "pitch": (0.0, 0.0), "yaw": (0.0, 0.0)}
    cfg.events.reset_robot_joints.params["position_range"] = (1.0, 1.0)
    cfg.sim.device = args.device

    env = ManagerBasedRLEnv(cfg=cfg)
    robot = env.scene["robot"]
    camera = env.scene["camera"]
    policy = torch.jit.load(args.policy, map_location=env.device)
    policy.eval()
    backend = NativeIsaacBackend(
        env, policy, env.command_manager.get_term("base_velocity"), robot,
        camera, rgb_width=320, rgb_height=240, calibration=calibration,
        device=args.device)
    backend.reset()

    core = IsaacGo2ServerCore(
        backend, rgb_mode=backend.rgb_mode(),
        authority=FixtureRunAuthority((args.allow_run,)),
        observation_freshness_s=0.5, backend_timeout_s=0.5)
    server = IsaacGo2Server(args.endpoint, core, tick_s=0.02,
                            sim_rate_hz=50, observation_hz=10)
    record.update({
        "environment": {
            "env_id": "Isaac-Velocity-Flat-Unitree-Go2-Play-v0",
            "num_envs": 1,
            "seed": 42,
            "device": args.device,
            "camera_pos": list(camera_pos),
            "camera_target": list(camera_target),
            "camera_rot_wxyz": list(camera_rot),
            "camera_focal_length": 18.0,
            "camera_horizontal_aperture": 20.955,
            "calibration": calibration,
            "joint_names": list(robot.joint_names),
            "obs_terms": list(env.observation_manager.active_terms["policy"]),
            "control_dt_s": float(cfg.decimation) * float(cfg.sim.dt),
        },
        "endpoint": args.endpoint,
    })
    print("[isaac_server] environment ready; starting server", flush=True)
    server.start_background(include_simulation=False)
    backend.bind_owner_thread()

    def _request_stop(signum, frame):  # noqa: ANN001, ARG001
        server._stop.set()

    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    try:
        server.simulation_loop()
    except KeyboardInterrupt:
        pass
    finally:
        errors = server.shutdown()
        record["shutdown_errors"] = errors
        record["backend"] = {
            "zero_dispatches": backend.zero_dispatches,
            "nonzero_dispatches": backend.nonzero_dispatches,
            "faulted": backend.faulted,
            "fault_error": backend.fault_error,
            "sim_time_s": backend.sim_time_s,
        }
        record["ended_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with open(os.path.join(args.out, "server_record.json"), "w",
                  encoding="utf-8") as handle:
            json.dump(record, handle, indent=2)
        env.close()
        simulation_app.close()
    print("SERVER_CLEANUP_OK", flush=True)
    return 0 if not record.get("shutdown_errors") else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""M3-01C-02 Isaac-side server: native Go2 Flat + room + Dimos adapter.

The Kit app and the native environment live in THIS process; physics is
stepped only by the server simulation loop on the main thread. The Dimos
process talks to it over the versioned Unix-socket protocol.

REWORK-02: the official ``color_image`` comes from a robot-body-mounted front
camera; the external camera is demo-only and is written to a separate video.
All Isaac tensor writes, command commits, policy inference and physics steps
happen on this process's main thread.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import threading
import time

from fiducials import FIDUCIALS

CHECKPOINT_SHA256 = "47ccb2046ec3064257997f879c62d64217b937713c30d827883b2c2f40c50439"
POLICY_SHA256 = "2a41b2ca75ac0ce93a3a97d79d7f5b0b058194f89bbad14e37b1386fd31a6cda"

# Front camera: rigidly mounted on the Go2 body, looking along base +X.
FRONT_CAMERA_POS = (0.30, 0.0, 0.10)
FRONT_CAMERA_ROT_WXYZ = (0.5, -0.5, 0.5, -0.5)  # ROS convention, z->base +X

# Verified local cache of the official Go2 USD layers (no generic bypass).
GO2_CACHE_DIR = os.path.expanduser("~/.cache/ov/client/https")
GO2_ROOT_SIZE = 8142
GO2_ROOT_SHA256 = "ba171c972b987d8c8fb7157ccad2ba9c0c1fed105755d2d8af46bef96cc11c6d"
GO2_MESHES_SIZE = 18802187
GO2_MESHES_SHA256 = (
    "2902646d0f4c13c9ecae3ac9046e32c7d18902eef9679de9829f642a15c93fb5")

# Predeclared acceptance configuration (committed before the live run).
STOP_LINEAR_MPS = 0.05
STOP_ANGULAR_RADPS = 0.10
STOP_SETTLE_WINDOW_SIM_S = 1.0
STOP_SETTLE_WINDOW_WALL_S = 20.0
STOP_CONFIRM_STEPS = 5


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _scan_verified_cache() -> dict | None:
    """Identify the pinned Go2 USD layers by size and full-file SHA256."""
    if not os.path.isdir(GO2_CACHE_DIR):
        return None
    root = None
    meshes = None
    for name in sorted(os.listdir(GO2_CACHE_DIR)):
        if not name.endswith(".usd"):
            continue
        path = os.path.join(GO2_CACHE_DIR, name)
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if size == GO2_ROOT_SIZE:
            root = path
        elif size == GO2_MESHES_SIZE:
            meshes = path
    if root is None or meshes is None:
        return None
    if sha256(root) != GO2_ROOT_SHA256 or sha256(meshes) != GO2_MESHES_SHA256:
        return None
    return {
        "root_path": root,
        "root_size": GO2_ROOT_SIZE,
        "root_sha256": GO2_ROOT_SHA256,
        "meshes_path": meshes,
        "meshes_size": GO2_MESHES_SIZE,
        "meshes_sha256": GO2_MESHES_SHA256,
    }


def prepare_local_go2_asset(verification: dict, out_dir: str) -> dict | None:
    """Copy the verified cached layers into a local asset tree.

    The root layer references ``./Props/instanceable_meshes.usd``; resolving
    the two verified layers locally removes any dependence on the Nucleus/S3
    resolver while preserving the exact official asset bytes (hash-checked).
    """
    cache = verification.get("cache")
    if not cache:
        return None
    local_dir = os.path.join(out_dir, "assets", "go2")
    props_dir = os.path.join(local_dir, "Props")
    os.makedirs(props_dir, exist_ok=True)
    root = os.path.join(local_dir, "go2.usd")
    meshes = os.path.join(props_dir, "instanceable_meshes.usd")
    shutil.copyfile(cache["root_path"], root)
    shutil.copyfile(cache["meshes_path"], meshes)
    if sha256(root) != GO2_ROOT_SHA256:
        raise RuntimeError("local go2.usd copy hash mismatch")
    if sha256(meshes) != GO2_MESHES_SHA256:
        raise RuntimeError("local instanceable_meshes.usd copy hash mismatch")
    return {
        "source": "verified_cached_asset_local_copy",
        "usd_path": root,
        "root_sha256": GO2_ROOT_SHA256,
        "meshes_path": meshes,
        "meshes_sha256": GO2_MESHES_SHA256,
        "cached_root_source": cache["root_path"],
        "cached_meshes_source": cache["meshes_path"],
    }


def verify_go2_asset() -> dict:
    """Use the hashed local cache when present; else a bounded Nucleus probe.

    The local layers are identified by exact size and full-file SHA256, so
    this is an explicitly verified asset identity, not a blanket bypass.  We
    deliberately do not issue a Nucleus stat when the cache is verified: on a
    flaky network that call can block the resolver's first asset open.
    """
    from isaaclab.utils.assets import ISAACLAB_NUCLEUS_DIR
    import omni.client

    url = f"{ISAACLAB_NUCLEUS_DIR}/Robots/Unitree/Go2/go2.usd"
    cache = _scan_verified_cache()
    if cache is not None:
        return {"ok": True, "source": "verified_local_cache", "url": url,
                "cache": cache}
    result: dict = {}
    probe_done = threading.Event()

    def probe() -> None:
        try:
            result["stat"] = omni.client.stat(url.replace(os.sep, "/"))
        except Exception as exc:  # pragma: no cover - live network path
            result["stat_error"] = str(exc)
        finally:
            probe_done.set()

    threading.Thread(target=probe, daemon=True,
                     name="go2-usd-probe").start()
    probe_done.wait(timeout=10.0)
    stat = result.get("stat")
    if stat is not None and stat[0] == omni.client.Result.OK:
        return {"ok": True, "source": "nucleus_stat", "url": url,
                "cache": None}
    return {"ok": False, "source": "unverified", "url": url,
            "nucleus_probe": result.get("stat_error")
            or ("timeout" if not probe_done.is_set() else str(stat)),
            "cache_present": os.path.isdir(GO2_CACHE_DIR)}


def install_verified_asset_probe(verification: dict) -> None:
    """Replace the blind USD probe with an explicitly verified asset identity."""
    import isaaclab.sim.spawners.from_files as _from_files

    original = _from_files.check_usd_path_with_timeout

    def checked(usd_path: str, timeout: float = 300,
                log_interval: float = 30) -> bool:
        if usd_path == verification["url"]:
            if verification.get("ok"):
                return True
            raise RuntimeError(f"Go2 USD asset was not verified: {verification}")
        if os.path.isfile(usd_path):
            return True
        return original(usd_path, timeout=timeout, log_interval=log_interval)

    _from_files.check_usd_path_with_timeout = checked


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
    parser.add_argument("--allow-combined-axis", action="store_true",
                        default=False)
    parser.add_argument("--reference-mode", action="store_true",
                        default=False,
                        help="run the kinematic FLASH reference surface; no PPO")
    from isaaclab.app import AppLauncher

    AppLauncher.add_app_launcher_args(parser)
    args = parser.parse_args()
    args.headless = True
    args.enable_cameras = True
    return args


def main() -> int:
    args = parse_args()
    os.makedirs(args.out, exist_ok=True)
    demo_dir = os.path.join(args.out, "demo_frames")
    os.makedirs(demo_dir, exist_ok=True)
    record = {
        "task_id": "M3-01C-02-DIMOS-ISAAC-INTEGRATION",
        "rework": "M3-01C-02-REWORK-02",
        "checkpoint_sha256": sha256(args.checkpoint),
        "policy_sha256": sha256(args.policy),
        "checkpoint_expected": CHECKPOINT_SHA256,
        "policy_expected": POLICY_SHA256,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "acceptance_predeclared": {
            "stop_linear_mps": STOP_LINEAR_MPS,
            "stop_angular_radps": STOP_ANGULAR_RADPS,
            "settle_window_sim_s": STOP_SETTLE_WINDOW_SIM_S,
            "settle_window_wall_s": STOP_SETTLE_WINDOW_WALL_S,
            "confirm_steps": STOP_CONFIRM_STEPS,
        },
    }
    if record["checkpoint_sha256"] != CHECKPOINT_SHA256:
        raise SystemExit("checkpoint SHA mismatch")
    if record["policy_sha256"] != POLICY_SHA256:
        raise SystemExit("policy SHA mismatch")

    from isaaclab.app import AppLauncher

    app_launcher = AppLauncher(args)
    simulation_app = app_launcher.app

    from isaaclab.assets import AssetBaseCfg
    from isaaclab.envs import ManagerBasedRLEnv
    from isaaclab.sensors import CameraCfg
    import isaaclab.sim as sim_utils
    from isaaclab.sim import PinholeCameraCfg
    from isaaclab.utils import configclass
    from isaaclab_assets.robots.unitree import UNITREE_GO2_CFG
    from isaaclab_tasks.manager_based.locomotion.velocity.config.go2.flat_env_cfg import (
        UnitreeGo2FlatEnvCfg_PLAY,
    )
    from isaaclab_tasks.manager_based.locomotion.velocity.velocity_env_cfg import (
        MySceneCfg,
    )
    import torch

    from dimos.simulation.isaac_go2 import protocol
    from dimos.simulation.isaac_go2.native_backend import NativeIsaacBackend
    from dimos.simulation.isaac_go2.server import (
        FixtureRunAuthority,
        IsaacGo2Server,
        IsaacGo2ServerCore,
    )

    verification = verify_go2_asset()
    local_asset = prepare_local_go2_asset(verification, args.out)
    verification["local_copy"] = local_asset
    record["asset_verification"] = verification
    if not verification["ok"]:
        raise SystemExit(f"Go2 USD asset not verified: {verification}")
    install_verified_asset_probe(verification)

    demo_pos = (3.0, 0.0, 2.0)
    demo_target = (0.8, 0.0, 0.35)
    demo_rot = look_at_quat(demo_pos, demo_target)
    demo_width, demo_height = 320, 240
    front_width, front_height = 320, 240

    @configclass
    class RoomSceneCfg(MySceneCfg):
        # Official Dimos color_image source: rigidly attached to the Go2 body.
        camera: CameraCfg = CameraCfg(
            prim_path="{ENV_REGEX_NS}/Robot/base/front_camera",
            update_period=0.02,
            # IsaacLab defaults to False, which freezes pos_w/quat_w_ros at
            # the initialization pose while the RGB render product keeps
            # updating.  The reference TF must follow the rendered pose.
            update_latest_camera_pose=True,
            height=front_height,
            width=front_width,
            data_types=["rgb"],
            spawn=PinholeCameraCfg(
                focal_length=18.0,
                focus_distance=400.0,
                horizontal_aperture=20.955,
                clipping_range=(0.1, 30.0),
            ),
            offset=CameraCfg.OffsetCfg(
                pos=FRONT_CAMERA_POS, rot=FRONT_CAMERA_ROT_WXYZ,
                convention="ros"),
        )
        # Third-person demo view only; never published as color_image.
        demo_camera: CameraCfg = CameraCfg(
            prim_path="/World/envs/env_.*/DemoCamera",
            update_period=0.1,
            height=demo_height,
            width=demo_width,
            data_types=["rgb"],
            spawn=PinholeCameraCfg(
                focal_length=18.0,
                focus_distance=400.0,
                horizontal_aperture=20.955,
                clipping_range=(0.1, 30.0),
            ),
            offset=CameraCfg.OffsetCfg(
                pos=demo_pos, rot=demo_rot, convention="world"),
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
                    diffuse_color=(0.75, 0.40, 0.15)),
                collision_props=sim_utils.CollisionPropertiesCfg(),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(pos=(1.5, 0.45, 0.5)),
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
        fiducial_red: AssetBaseCfg = AssetBaseCfg(
            prim_path="{ENV_REGEX_NS}/fiducial_red",
            spawn=sim_utils.SphereCfg(
                radius=FIDUCIALS[0]["radius"],
                visual_material=sim_utils.PreviewSurfaceCfg(
                    diffuse_color=FIDUCIALS[0]["rgb"]),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(
                pos=FIDUCIALS[0]["pos"]),
        )
        fiducial_blue: AssetBaseCfg = AssetBaseCfg(
            prim_path="{ENV_REGEX_NS}/fiducial_blue",
            spawn=sim_utils.SphereCfg(
                radius=FIDUCIALS[1]["radius"],
                visual_material=sim_utils.PreviewSurfaceCfg(
                    diffuse_color=FIDUCIALS[1]["rgb"]),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(
                pos=FIDUCIALS[1]["pos"]),
        )
        fiducial_magenta: AssetBaseCfg = AssetBaseCfg(
            prim_path="{ENV_REGEX_NS}/fiducial_magenta",
            spawn=sim_utils.SphereCfg(
                radius=FIDUCIALS[2]["radius"],
                visual_material=sim_utils.PreviewSurfaceCfg(
                    diffuse_color=FIDUCIALS[2]["rgb"]),
            ),
            init_state=AssetBaseCfg.InitialStateCfg(
                pos=FIDUCIALS[2]["pos"]),
        )

    cfg = UnitreeGo2FlatEnvCfg_PLAY()
    cfg.seed = 42
    cfg.scene = RoomSceneCfg(num_envs=1, env_spacing=2.5)
    if getattr(args, "reference_mode", False):
        # Reference-only runs need the physical front camera only; the
        # third-person demo camera adds a second RTX render product.
        cfg.scene.demo_camera = None
    robot_cfg = UNITREE_GO2_CFG.replace(prim_path="{ENV_REGEX_NS}/Robot")
    if local_asset is not None:
        robot_cfg.spawn = UNITREE_GO2_CFG.spawn.replace(
            usd_path=local_asset["usd_path"])
    cfg.scene.robot = robot_cfg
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
    front_camera = env.scene["camera"]
    demo_camera = (None if getattr(args, "reference_mode", False)
                   else env.scene["demo_camera"])

    if args.reference_mode:
        from dimos.simulation.isaac_go2.reference_world import ReferenceIsaacWorld

        record["reference_mode"] = True
        record["policy_loaded"] = False
        world = ReferenceIsaacWorld(
            env, robot, front_camera,
            robot_path="/World/envs/env_0/Robot",
            output=Path(args.out))
        record["reference_world"] = {
            "initial_pose": world._pose_dict(),
            "collision_map_ready": world._map is not None,
            "footprint": list(world.footprint),
            "physical_success": False,
        }
        stop_event = threading.Event()

        def _stop_reference(signum, frame):
            stop_event.set()

        signal.signal(signal.SIGINT, _stop_reference)
        signal.signal(signal.SIGTERM, _stop_reference)
        print("[isaac_reference] ready", flush=True)
        try:
            world.serve(args.endpoint, stop_event)
        finally:
            record["ended_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                               time.gmtime())
            record["captures"] = world._seq
            record["collision_map_ready"] = world._map is not None
            with open(os.path.join(args.out, "server_record.json"), "w",
                      encoding="utf-8") as handle:
                json.dump(record, handle, indent=2)
            env.close()
            simulation_app.close()
        print("REFERENCE_CLEANUP_OK", flush=True)
        return 0

    policy = torch.jit.load(args.policy, map_location=env.device)
    policy.eval()

    demo_frames: list[dict] = []

    def demo_sink(array, sim_time_s: float, wall_time_s: float) -> None:
        import cv2
        index = len(demo_frames) + 1
        path = os.path.join(demo_dir, f"frame_{index:04d}.jpg")
        cv2.imwrite(path, cv2.cvtColor(array, cv2.COLOR_RGB2BGR),
                    [cv2.IMWRITE_JPEG_QUALITY, 85])
        demo_frames.append({"index": index, "path": path,
                            "sim_time_s": sim_time_s,
                            "wall_time_s": wall_time_s})

    backend = NativeIsaacBackend(
        env, policy, env.command_manager.get_term("base_velocity"), robot,
        front_camera, rgb_width=front_width, rgb_height=front_height,
        calibration=None, demo_camera=demo_camera,
        demo_frame_callback=demo_sink, demo_every=5, device=args.device)
    backend.reset()
    calibration = backend.calibration()

    core = IsaacGo2ServerCore(
        backend, rgb_mode=backend.rgb_mode(),
        authority=FixtureRunAuthority((args.allow_run,)),
        observation_freshness_s=0.5, backend_timeout_s=0.5,
        allow_combined_axis=args.allow_combined_axis)
    observations: list[dict] = []
    _original_observation = core.observation

    def observation_logged(wall_time=None):
        frame = _original_observation(wall_time)
        observations.append({
            "seq": frame["seq"],
            "sim_time_s": frame["sim_time_s"],
            "wall_time_s": frame["wall_time_s"],
            "pose": frame["pose"],
            "tf": frame["tf"],
            "calibration": frame.get("calibration"),
            "rgb_sha256": hashlib.sha256(
                base64.b64decode(frame["rgb"]["data_b64"])).hexdigest(),
            "observed_rest": frame["health"]["observed_rest"],
            "fresh": frame["health"]["fresh"],
        })
        return frame

    core.observation = observation_logged  # type: ignore[method-assign]
    server = IsaacGo2Server(args.endpoint, core, tick_s=0.02,
                            sim_rate_hz=50, observation_hz=10)
    record.update({
        "environment": {
            "env_id": "Isaac-Velocity-Flat-Unitree-Go2-Play-v0",
            "num_envs": 1,
            "seed": 42,
            "device": args.device,
            "protocol_version": protocol.PROTOCOL_VERSION,
            "allow_combined_axis": bool(args.allow_combined_axis),
            "front_camera": {
                "prim_path": "{ENV_REGEX_NS}/Robot/base/front_camera",
                "mount_pos_ros": list(FRONT_CAMERA_POS),
                "mount_rot_wxyz_ros": list(FRONT_CAMERA_ROT_WXYZ),
                "width": front_width,
                "height": front_height,
                "calibration": calibration,
                "calibration_source": backend.calibration_source,
                "camera_mount": backend.camera_mount(),
            },
            "demo_camera": {
                "prim_path": "/World/envs/env_.*/DemoCamera",
                "pos": list(demo_pos),
                "target": list(demo_target),
                "rot_wxyz": list(demo_rot),
                "width": demo_width,
                "height": demo_height,
            },
            "joint_names": list(robot.joint_names),
            "fiducials": [
                {"name": item["name"], "pos": list(item["pos"]),
                 "radius": item["radius"], "rgb": list(item["rgb"])}
                for item in FIDUCIALS
            ],
            "obs_terms": list(env.observation_manager.active_terms["policy"]),
            "control_dt_s": float(cfg.decimation) * float(cfg.sim.dt),
        },
        "endpoint": args.endpoint,
    })
    print("[isaac_server] environment ready; starting server", flush=True)
    server.start_background(include_simulation=False)
    backend.bind_owner_thread()

    def _request_stop(signum, frame):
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
        record["fatal_error"] = server.fatal_error
        record["backend"] = {
            "zero_dispatches": backend.zero_dispatches,
            "nonzero_dispatches": backend.nonzero_dispatches,
            "faulted": backend.faulted,
            "fault_error": backend.fault_error,
            "sim_time_s": backend.sim_time_s,
            "capture_failures": backend.capture_failures,
            "demo_frames": backend.demo_frame_count,
            "demo_failures": backend.demo_failures,
            "calibration": backend.calibration(),
            "calibration_source": backend.calibration_source,
            "camera_mount": backend.camera_mount(),
            "camera_tf": backend.camera_tf(),
        }
        record["zero_events"] = list(core.zero_events)
        record["link_failures"] = server.link_failures
        record["step_records"] = backend.write_step_records(
            os.path.join(args.out, "server_steps.jsonl"))
        with open(os.path.join(args.out, "server_observations.jsonl"), "w",
                  encoding="utf-8") as handle:
            for item in observations:
                handle.write(json.dumps(item) + "\n")
        with open(os.path.join(args.out, "server_zero_events.json"), "w",
                  encoding="utf-8") as handle:
            json.dump(core.zero_events, handle, indent=2)
        demo_video = None
        if demo_frames:
            import cv2
            first = cv2.imread(demo_frames[0]["path"])
            if first is not None:
                height, width = first.shape[:2]
                path = os.path.join(args.out, "demo_third_person.mp4")
                writer = cv2.VideoWriter(
                    path, cv2.VideoWriter_fourcc(*"mp4v"), 10.0,
                    (width, height))
                for item in demo_frames:
                    frame = cv2.imread(item["path"])
                    if frame is not None:
                        writer.write(frame)
                writer.release()
                demo_video = {"path": path, "frames": len(demo_frames),
                              "bytes": os.path.getsize(path) if os.path.exists(
                                  path) else 0}
        record["demo_video"] = demo_video
        record["demo_video_meta"] = demo_frames
        record["ended_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                           time.gmtime())
        failed = bool(errors) or bool(record["fatal_error"]) or backend.faulted
        record["exit_ok"] = not failed
        with open(os.path.join(args.out, "server_record.json"), "w",
                  encoding="utf-8") as handle:
            json.dump(record, handle, indent=2)
        env.close()
        simulation_app.close()
    print("SERVER_CLEANUP_OK", flush=True)
    return 0 if record.get("exit_ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())

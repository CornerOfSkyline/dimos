"""M3-01C-02 Dimos-side client: IsaacGo2Connection closed loop.

Runs in the Dimos environment (no Isaac import). Sends fixed velocity phases,
records continuous odometry/TF/RGB/CameraInfo, cancels, and measures stop
settling from finite differences on the received odometry.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import threading
import time
from typing import Any, Callable

from dimos.core.stream import Transport
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3
from dimos.simulation.isaac_go2.connection import IsaacGo2Connection


class _MemoryTransport(Transport[Any]):
    def __init__(self) -> None:
        self.subs: list[Callable[[Any], Any]] = []

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.subs.clear()

    def broadcast(self, selfstream: Any, value: Any) -> None:
        for callback in list(self.subs):
            callback(value)

    def subscribe(self, callback: Callable[[Any], Any],
                  selfstream: Any | None = None) -> Callable[[], None]:
        self.subs.append(callback)

        def unsubscribe() -> None:
            self.subs.remove(callback)

        return unsubscribe


class _AllowAll:
    def authorize(self, run_id: str) -> bool:
        return True


def quat_to_yaw(x: float, y: float, z: float, w: float) -> float:
    return math.atan2(2.0 * (w * z + x * y), 1.0 - 2.0 * (y * y + z * z))


def wrap(angle: float) -> float:
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="r1")
    parser.add_argument("--phase-sim-s", type=float, default=2.0)
    parser.add_argument("--stop-sim-s", type=float, default=1.0)
    parser.add_argument("--video-fps", type=int, default=10)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    os.makedirs(args.out, exist_ok=True)
    frames_dir = os.path.join(args.out, "frames")
    os.makedirs(frames_dir, exist_ok=True)

    module = IsaacGo2Connection(
        endpoint=args.endpoint, ttl_s=0.5, freshness_s=0.5,
        lease_ttl_s=5.0)
    transport = _MemoryTransport()
    module.cmd_vel.transport = transport
    module.authority = _AllowAll()

    records: list[dict[str, Any]] = []
    records_lock = threading.Lock()
    frames: list[Any] = []
    camera_info: dict[str, Any] = {}
    tf_frames: list[dict[str, Any]] = []
    current = {"phase": "init", "command": [0.0, 0.0, 0.0], "index": 0}

    def on_odom(msg: Any) -> None:
        status = module.status()
        entry = {
            "phase": current["phase"],
            "command": list(current["command"]),
            "wall_ts": float(msg.ts),
            "sim_time_s": status.get("last_sim_time_s"),
            "x": float(msg.position.x),
            "y": float(msg.position.y),
            "yaw": quat_to_yaw(float(msg.orientation.x), float(msg.orientation.y),
                               float(msg.orientation.z), float(msg.orientation.w)),
        }
        with records_lock:
            records.append(entry)
            current["index"] += 1

    def on_tf(msg: Any) -> None:
        transforms = []
        for transform in msg.transforms:
            transforms.append({
                "frame_id": transform.frame_id,
                "child_frame_id": transform.child_frame_id,
                "translation": [float(transform.translation.x),
                                float(transform.translation.y),
                                float(transform.translation.z)],
                "ts": float(transform.ts),
            })
        tf_frames.append({"ts": float(msg.transforms[0].ts) if msg.transforms else None,
                          "transforms": transforms})

    def on_image(msg: Any) -> None:
        frames.append(msg.data.copy())
        if len(frames) % 5 == 0:
            import cv2
            cv2.imwrite(os.path.join(frames_dir,
                                     f"frame_{len(frames):04d}.png"),
                        cv2.cvtColor(msg.data, cv2.COLOR_RGB2BGR))

    def on_camera_info(msg: Any) -> None:
        camera_info.clear()
        camera_info.update({
            "width": msg.width, "height": msg.height,
            "distortion_model": msg.distortion_model,
            "D": list(msg.D), "K": list(msg.K), "R": list(msg.R),
            "P": list(msg.P), "frame_id": msg.frame_id,
        })

    module.odom.subscribe(on_odom)
    module.tf.subscribe(on_tf)
    module.color_image.subscribe(on_image)
    module.camera_info.subscribe(on_camera_info)

    module.start()
    phases = [
        ("stand", (0.0, 0.0, 0.0)),
        ("forward", (0.3, 0.0, 0.0)),
        ("backward", (-0.2, 0.0, 0.0)),
        ("lateral_left", (0.0, 0.2, 0.0)),
        ("lateral_right", (0.0, -0.2, 0.0)),
        ("turn_left", (0.0, 0.0, 0.3)),
        ("turn_right", (0.0, 0.0, -0.3)),
        ("stop_command", (0.0, 0.0, 0.0)),
    ]
    phase_records: list[dict[str, Any]] = []
    stop_records: list[dict[str, Any]] = []
    cancel_status: dict[str, Any] = {}
    cancel_wall = 0.0
    try:
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline and not module.status()["ready_for_motion"]:
            time.sleep(0.05)
        if not module.status()["ready_for_motion"]:
            raise SystemExit("no fresh observation from the Isaac server")
        armed = module.arm(args.run_id)
        if not armed.get("request_sent"):
            raise SystemExit(f"arm request failed: {armed}")
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and not module.status()["armed"]:
            time.sleep(0.05)
        if not module.status()["armed"]:
            raise SystemExit("server did not confirm arm")

        last_renew = time.monotonic()
        for name, command in phases:
            current["phase"] = name
            current["command"] = list(command)
            start_record = records[-1] if records else None
            start_sim = module.status().get("last_sim_time_s")
            phase_wall = time.monotonic()
            while True:
                status = module.status()
                now_sim = status.get("last_sim_time_s")
                if (start_sim is not None and now_sim is not None
                        and now_sim - start_sim >= args.phase_sim_s):
                    break
                if time.monotonic() - phase_wall > 60.0:
                    break
                if time.monotonic() - last_renew > 0.5:
                    module.renew()
                    last_renew = time.monotonic()
                transport.broadcast(None, Twist(
                    linear=Vector3(command[0], command[1], 0.0),
                    angular=Vector3(0.0, 0.0, command[2])))
                time.sleep(0.1)
            end_record = records[-1] if records else None
            delta_yaw = 0.0
            delta_pos = [0.0, 0.0]
            if start_record and end_record:
                delta_yaw = wrap(end_record["yaw"] - start_record["yaw"])
                delta_pos = [end_record["x"] - start_record["x"],
                             end_record["y"] - start_record["y"]]
            with records_lock:
                phase_records.append({
                    "phase": name,
                    "command": list(command),
                    "delta_pos": delta_pos,
                    "delta_yaw_wrapped": delta_yaw,
                    "samples": len(records),
                })

        cancel_wall = time.time()
        cancel = module.cancel()
        cancel_sim = module.status().get("last_sim_time_s")
        cancel_time = time.monotonic()
        while True:
            with records_lock:
                stop_records = list(records)
            status = module.status()
            now_sim = status.get("last_sim_time_s")
            if (cancel_sim is not None and now_sim is not None
                    and now_sim - cancel_sim >= args.stop_sim_s):
                break
            if time.monotonic() - cancel_time > 10.0:
                break
            time.sleep(0.05)
        cancel_status = {
            "request_sent": cancel.get("request_sent"),
            "terminal": cancel.get("terminal"),
            "last_ack": cancel.get("last_ack"),
            "last_observed_rest": cancel.get("last_observed_rest"),
        }
    finally:
        module.stop()

    # Finite-difference stop metrics from received odometry.
    stop_samples = [r for r in stop_records
                    if r["phase"] == "stop_command"
                    and r["wall_ts"] >= cancel_wall]
    speeds = []
    for prev, nxt in zip(stop_samples, stop_samples[1:]):
        dt = nxt["wall_ts"] - prev["wall_ts"]
        if dt <= 0:
            continue
        vx = (nxt["x"] - prev["x"]) / dt
        vy = (nxt["y"] - prev["y"]) / dt
        wz = wrap(nxt["yaw"] - prev["yaw"]) / dt
        speeds.append({"t": nxt["wall_ts"], "vxy": math.hypot(vx, vy),
                       "wz": abs(wz)})
    first = [s for s in speeds if s["t"] - speeds[0]["t"] <= 0.25] if speeds else []
    last = [s for s in speeds if s["t"] >= speeds[-1]["t"] - 0.5] if speeds else []
    stop_metrics = {
        "samples": len(speeds),
        "max_vxy_first_0_25s": max((s["vxy"] for s in first), default=None),
        "max_vxy_last_0_5s": max((s["vxy"] for s in last), default=None),
        "max_wz_last_0_5s": max((s["wz"] for s in last), default=None),
        "settled_linear_0_02": (max((s["vxy"] for s in last), default=1e9) < 0.02),
        "settled_angular_0_05": (max((s["wz"] for s in last), default=1e9) < 0.05),
    }

    video_path = os.path.join(args.out, "demo.mp4")
    video_ok = False
    if frames:
        import cv2
        height, width = frames[0].shape[:2]
        writer = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*"mp4v"),
                                 args.video_fps, (width, height))
        for frame in frames:
            writer.write(cv2.cvtColor(frame, cv2.COLOR_RGB2BGR))
        writer.release()
        video_ok = os.path.getsize(video_path) > 0

    with open(os.path.join(args.out, "continuous.jsonl"), "w",
              encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")

    result = {
        "task_id": "M3-01C-02-DIMOS-ISAAC-INTEGRATION",
        "endpoint": args.endpoint,
        "run_id": args.run_id,
        "status": module.status(),
        "phase_records": phase_records,
        "cancel": cancel_status,
        "stop_metrics": stop_metrics,
        "camera_info": camera_info,
        "tf_frames": len(tf_frames),
        "frames": len(frames),
        "video": video_path if video_ok else None,
        "continuous_samples": len(records),
    }
    with open(os.path.join(args.out, "client_record.json"), "w",
              encoding="utf-8") as handle:
        json.dump(result, handle, indent=2)
    print(json.dumps({"phase_records": phase_records,
                      "stop_metrics": stop_metrics,
                      "video": video_path if video_ok else None}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

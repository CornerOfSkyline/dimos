"""M3-01C-02 Dimos-side client: IsaacGo2Connection closed loop.

REWORK-02: the official color_image is the robot-mounted front camera.  This
client records observation seq / receipt monotonic / capture wall time / TF /
commands / ACKs, drives the predeclared motion and invalidation scenarios,
and measures what the Dimos side can see.  Physical stop acceptance is
computed from the Isaac server's per-control-step measured telemetry; the
client never substitutes "stop first, then cancel".
"""

from __future__ import annotations

import argparse
import hashlib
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

from fiducials import FIDUCIALS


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


def quat_mul(a, b):
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return (w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2)


def quat_rotate(q, v):
    w, x, y, z = q
    vx, vy, vz = v
    cv = (y * vz - z * vy, z * vx - x * vz, x * vy - y * vx)
    ccv = (y * cv[2] - z * cv[1], z * cv[0] - x * cv[2],
           x * cv[1] - y * cv[0])
    return (vx + 2.0 * (w * cv[0] + ccv[0]),
            vy + 2.0 * (w * cv[1] + ccv[1]),
            vz + 2.0 * (w * cv[2] + ccv[2]))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="r1")
    parser.add_argument("--mode", default="campaign_a",
                        choices=["campaign_a", "cancel_motion", "cancel_turn", "disconnect"])
    parser.add_argument("--phase-sim-s", type=float, default=1.5)
    parser.add_argument("--stop-window-sim-s", type=float, default=1.2)
    parser.add_argument("--video-fps", type=int, default=10)
    parser.add_argument("--landmark", default="1.5,0.45,0.5")
    parser.add_argument("--landmark-tolerance-px", type=float, default=60.0)
    parser.add_argument("--motion-mad-min", type=float, default=3.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    os.makedirs(args.out, exist_ok=True)
    frames_dir = os.path.join(args.out, "front_frames")
    os.makedirs(frames_dir, exist_ok=True)
    landmark = tuple(float(v) for v in args.landmark.split(","))

    module = IsaacGo2Connection(
        endpoint=args.endpoint, ttl_s=0.5, freshness_s=0.5,
        lease_ttl_s=5.0)
    transport = _MemoryTransport()
    module.cmd_vel.transport = transport
    module.authority = _AllowAll()

    records: list[dict[str, Any]] = []
    images: list[dict[str, Any]] = []
    event_log: list[dict[str, Any]] = []
    phase_records: list[dict[str, Any]] = []
    camera_info: dict[str, Any] = {}
    phase_frames: dict[str, dict[str, Any]] = {}
    failures: list[str] = []
    current = {"phase": "init", "command": [0.0, 0.0, 0.0]}
    lock = threading.RLock()
    video = {"writer": None, "path": os.path.join(args.out, "front_camera.mp4"),
             "frames": 0, "ok": True}
    landmark_stats: list[dict[str, Any]] = []
    landmark_errors: list[str] = []

    def status() -> dict[str, Any]:
        return module.status()

    def project_point(world: tuple[float, float, float]
                      ) -> dict[str, Any] | None:
        st = status()
        tf = st.get("last_tf") or []
        camera = next((link for link in tf
                       if link.get("frame_id") == "base_link"), None)
        K = camera_info.get("K")
        with lock:
            last = records[-1] if records else None
        if camera is None or not K or last is None:
            return None
        q_world_base = (last["orientation_xyzw"][3],
                        last["orientation_xyzw"][0],
                        last["orientation_xyzw"][1],
                        last["orientation_xyzw"][2])
        q_base_cam = tuple(float(v) for v in camera["rotation"])  # xyzw
        q_world_cam_xyzw = quat_mul(
            q_world_base,
            (q_base_cam[3], q_base_cam[0], q_base_cam[1], q_base_cam[2]))
        q_world_cam = q_world_cam_xyzw
        offset = quat_rotate(q_world_base, tuple(camera["translation"]))
        cam_world = (float(last["x"]) + offset[0],
                     float(last["y"]) + offset[1],
                     float(last["z"]) + offset[2])
        rel = (world[0] - cam_world[0], world[1] - cam_world[1],
               world[2] - cam_world[2])
        q_inv = (q_world_cam[0], -q_world_cam[1], -q_world_cam[2],
                 -q_world_cam[3])
        p_cam = quat_rotate(q_inv, rel)
        if p_cam[2] <= 0.1:
            return {"visible": False, "z": p_cam[2]}
        u = K[0] * p_cam[0] / p_cam[2] + K[2]
        v = K[4] * p_cam[1] / p_cam[2] + K[5]
        return {"visible": True, "u": u, "v": v, "z": p_cam[2],
                "inside": 0.0 <= u < float(camera_info["width"])
                and 0.0 <= v < float(camera_info["height"])}

    def projected_landmark() -> dict[str, Any] | None:
        return project_point(landmark)

    def detect_hsv_ranges(hsv, ranges, min_area: int = 8
                          ) -> dict[str, Any] | None:
        import cv2
        import numpy as np
        mask = np.zeros(hsv.shape[:2], dtype=np.uint8)
        for low, high in ranges:
            mask |= cv2.inRange(hsv, tuple(low), tuple(high))
        count, _labels, stats, centroids = cv2.connectedComponentsWithStats(
            mask, connectivity=8)
        if count <= 1:
            return None
        best = max(range(1, count),
                   key=lambda idx: int(stats[idx, cv2.CC_STAT_AREA]))
        area = int(stats[best, cv2.CC_STAT_AREA])
        if area < min_area:
            return None
        return {"u": float(centroids[best][0]),
                "v": float(centroids[best][1]), "area": area}

    def detect_orange(array) -> dict[str, Any] | None:
        import cv2
        hsv = cv2.cvtColor(array, cv2.COLOR_RGB2HSV)
        mask = cv2.inRange(hsv, (5, 90, 60), (30, 255, 255))
        count, _labels, stats, centroids = cv2.connectedComponentsWithStats(
            mask, connectivity=8)
        if count <= 1:
            return None
        best = max(range(1, count),
                   key=lambda idx: int(stats[idx, cv2.CC_STAT_AREA]))
        area = int(stats[best, cv2.CC_STAT_AREA])
        if area < 40:
            return None
        return {"u": float(centroids[best][0]),
                "v": float(centroids[best][1]), "area": area}

    def on_odom(message: Any) -> None:
        st = status()
        entry = {
            "phase": current["phase"],
            "command": list(current["command"]),
            "obs_seq": st.get("last_observation_seq"),
            "obs_wall_time_s": st.get("last_capture_wall_time_s"),
            "recv_monotonic_ns": time.monotonic_ns(),
            "recv_wall_s": time.time(),
            "sim_time_s": st.get("last_sim_time_s"),
            "x": float(message.position.x),
            "y": float(message.position.y),
            "z": float(message.position.z),
            "orientation_xyzw": [
                float(message.orientation.x), float(message.orientation.y),
                float(message.orientation.z), float(message.orientation.w)],
            "yaw": quat_to_yaw(float(message.orientation.x),
                               float(message.orientation.y),
                               float(message.orientation.z),
                               float(message.orientation.w)),
            "tf": st.get("last_tf"),
            "armed": st.get("armed"),
            "ready_for_motion": st.get("ready_for_motion"),
            "last_ack": st.get("last_ack"),
            "observed_rest": st.get("last_observed_rest"),
        }
        with lock:
            records.append(entry)

    def on_tf(_message: Any) -> None:
        pass

    def on_image(message: Any) -> None:
        import cv2
        st = status()
        array = message.data
        phase = current["phase"]
        digest = hashlib.sha256(array.tobytes()).hexdigest()
        projection = None
        try:
            projection = projected_landmark()
        except Exception as exc:
            projection = {"error": str(exc)}
        try:
            blob = detect_orange(array)
        except Exception as exc:
            landmark_errors.append(str(exc))
            blob = None
        hsv = None
        try:
            import cv2
            hsv = cv2.cvtColor(array, cv2.COLOR_RGB2HSV)
        except Exception as exc:
            landmark_errors.append(f"hsv:{exc}")
        fiducial_entries = []
        for fiducial in FIDUCIALS:
            projected = None
            try:
                projected = project_point(tuple(fiducial["pos"]))
            except Exception as exc:
                projected = {"error": str(exc)}
            detected = None
            if hsv is not None:
                try:
                    detected = detect_hsv_ranges(
                        hsv, fiducial["hsv_ranges"])
                except Exception as exc:
                    landmark_errors.append(f"fiducial:{exc}")
            error_px = None
            if (projected and projected.get("visible")
                    and detected is not None):
                error_px = math.hypot(projected["u"] - detected["u"],
                                      projected["v"] - detected["v"])
            fiducial_entries.append({
                "name": fiducial["name"],
                "projected": projected,
                "detected": detected,
                "error_px": error_px,
            })
        landmark_entry = {"u": None, "v": None, "error_px": None}
        if projection and projection.get("visible") and blob is not None:
            error = math.hypot(projection["u"] - blob["u"],
                               projection["v"] - blob["v"])
            landmark_entry = {"u": blob["u"], "v": blob["v"],
                              "projected_u": projection["u"],
                              "projected_v": projection["v"],
                              "error_px": error, "area": blob["area"]}
        entry = {
            "phase": phase,
            "obs_seq": st.get("last_observation_seq"),
            "sim_time_s": st.get("last_sim_time_s"),
            "wall_time_s": float(message.ts),
            "recv_monotonic_ns": time.monotonic_ns(),
            "frame_id": message.frame_id,
            "sha256": digest,
            "projection": projection,
            "landmark": landmark_entry,
            "fiducials": fiducial_entries,
        }
        with lock:
            images.append(entry)
            landmark_stats.append(landmark_entry)
            slot = phase_frames.setdefault(
                phase, {"first": array.copy(), "last": None,
                        "first_sim": entry["sim_time_s"],
                        "last_sim": entry["sim_time_s"]})
            slot["last"] = array.copy()
            slot["last_sim"] = entry["sim_time_s"]
            if video["writer"] is None:
                height, width = array.shape[:2]
                video["writer"] = cv2.VideoWriter(
                    video["path"], cv2.VideoWriter_fourcc(*"mp4v"),
                    float(args.video_fps), (width, height))
                if not video["writer"].isOpened():
                    video["ok"] = False
                    failures.append("front_video_writer_failed")
            video["writer"].write(cv2.cvtColor(array, cv2.COLOR_RGB2BGR))
            video["frames"] += 1
            if len(images) % 5 == 0:
                cv2.imwrite(os.path.join(frames_dir,
                                         f"frame_{len(images):04d}.png"),
                            cv2.cvtColor(array, cv2.COLOR_RGB2BGR))

    def on_camera_info(message: Any) -> None:
        camera_info.clear()
        camera_info.update({
            "width": message.width, "height": message.height,
            "distortion_model": message.distortion_model,
            "D": list(message.D), "K": list(message.K), "R": list(message.R),
            "P": list(message.P), "frame_id": message.frame_id,
            "ts": float(message.ts),
        })

    module.odom.subscribe(on_odom)
    module.tf.subscribe(on_tf)
    module.color_image.subscribe(on_image)
    module.camera_info.subscribe(on_camera_info)

    def wait_for(predicate: Callable[[], bool], timeout: float,
                 what: str) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.02)
        failures.append(f"timeout:{what}")
        return False

    def record_event(name: str, kind: str, **extra: Any) -> dict[str, Any]:
        st = status()
        event = {
            "name": name, "kind": kind,
            "wall_s": time.time(), "monotonic_s": time.monotonic(),
            "sim_time_s": st.get("last_sim_time_s"),
            "obs_seq": st.get("last_observation_seq"),
            "armed": st.get("armed"), "terminal": st.get("terminal"),
            "last_ack": st.get("last_ack"),
            "last_watchdog": st.get("last_watchdog"),
            **extra,
        }
        event_log.append(event)
        return event

    def wait_sim_window(start_sim: float | None, sim_window: float,
                        wall_timeout: float = 30.0,
                        keep_renewing: bool = False) -> None:
        if start_sim is None:
            failures.append("missing_sim_time")
            return
        deadline = time.monotonic() + wall_timeout
        last_renew = 0.0
        while time.monotonic() < deadline:
            st = status()
            if st.get("link_lost"):
                failures.append("link_lost_during_stop_window")
                return
            if (keep_renewing and st.get("armed") is True
                    and time.monotonic() - last_renew > 0.4):
                module.renew()
                last_renew = time.monotonic()
            now_sim = st.get("last_sim_time_s")
            if now_sim is not None and now_sim - start_sim >= sim_window:
                return
            time.sleep(0.02)
        failures.append("timeout:stop_window")

    def run_phase(name: str, command: tuple[float, float, float],
                  sim_s: float, *, renew: bool = True,
                  ttl_override: float | None = None) -> None:
        current["phase"] = name
        current["command"] = list(command)
        with lock:
            start_record = records[-1] if records else None
            start_index = len(records)
        start_sim = status().get("last_sim_time_s")
        started = time.monotonic()
        last_renew = 0.0
        while True:
            st = status()
            if st.get("link_lost"):
                failures.append(f"link_lost_during_phase:{name}")
                break
            now_sim = st.get("last_sim_time_s")
            if (start_sim is not None and now_sim is not None
                    and now_sim - start_sim >= sim_s):
                break
            if time.monotonic() - started > 45.0:
                failures.append(f"phase_timeout:{name}")
                break
            if (renew and st.get("armed") is True
                    and time.monotonic() - last_renew > 0.4):
                module.renew()
                last_renew = time.monotonic()
            if ttl_override is not None:
                module.send_velocity_once(*command, ttl_s=ttl_override)
            else:
                transport.broadcast(None, Twist(
                    linear=Vector3(command[0], command[1], 0.0),
                    angular=Vector3(0.0, 0.0, command[2])))
            time.sleep(0.1)
        with lock:
            end_record = records[-1] if records else None
            end_index = len(records)
        delta_yaw = 0.0
        delta_pos = [0.0, 0.0]
        if start_record and end_record:
            delta_yaw = wrap(end_record["yaw"] - start_record["yaw"])
            delta_pos = [end_record["x"] - start_record["x"],
                         end_record["y"] - start_record["y"]]
        phase_records.append({
            "phase": name, "command": list(command), "delta_pos": delta_pos,
            "delta_yaw_wrapped": delta_yaw,
            "start_sim_time_s": start_sim,
            "end_sim_time_s": status().get("last_sim_time_s"),
            "samples": end_index - start_index,
        })

    def wait_watchdog(reason: str, timeout: float) -> bool:
        return wait_for(
            lambda: (status().get("last_watchdog") or {}).get("reason")
            == reason, timeout, f"watchdog:{reason}")

    def arm_and_wait(timeout: float = 10.0) -> bool:
        armed = module.arm(args.run_id)
        if not armed.get("request_sent"):
            failures.append(f"arm_failed:{armed.get('reason')}")
            return False
        return wait_for(lambda: status().get("armed") is True, timeout,
                        "arm_confirm")

    final_status: dict[str, Any] = {}
    try:
        module.start()
        if not wait_for(lambda: status().get("ready_for_motion") is True,
                        90.0, "fresh_observation"):
            raise SystemExit("no fresh observation from the Isaac server")
        if not arm_and_wait():
            raise SystemExit("server did not confirm arm")
        if args.mode == "campaign_a":
            run_phase("stand", (0.0, 0.0, 0.0), 1.0)
            run_phase("forward", (0.3, 0.0, 0.0), args.phase_sim_s)
            run_phase("backward", (-0.2, 0.0, 0.0), 1.0)
            run_phase("lateral_left", (0.0, 0.2, 0.0), 1.0)
            run_phase("lateral_right", (0.0, -0.2, 0.0), 1.0)
            run_phase("turn_left", (0.0, 0.0, 0.3), 1.0)
            run_phase("turn_right", (0.0, 0.0, -0.3), 1.0)

            # TTL expiry while moving: one short-TTL command, no new commands,
            # lease renewals continue; the server must zero on expiry.
            run_phase("ttl_pre", (0.3, 0.0, 0.0), 1.0)
            module.renew()
            wait_for(lambda: status().get("renew_pending") is False, 2.0,
                     "renew_confirm_ttl")
            record_event("ttl_command", "ttl")
            if module.send_velocity_once(0.3, 0.0, 0.0, ttl_s=0.3) is None:
                failures.append("ttl_command_not_sent")
            current["phase"] = "ttl_expiry"
            if not wait_watchdog("command_ttl_expired", 8.0):
                failures.append("ttl_expiry_not_observed")
            record_event("ttl_trigger", "ttl")
            wait_sim_window(status().get("last_sim_time_s"),
                            args.stop_window_sim_s, keep_renewing=True)

            # Lease expiry while moving: no renewals after the last command.
            run_phase("lease_pre", (0.3, 0.0, 0.0), 1.0)
            module.renew()
            wait_for(lambda: status().get("renew_pending") is False, 2.0,
                     "renew_confirm_lease")
            record_event("lease_command", "lease")
            if module.send_velocity_once(0.3, 0.0, 0.0, ttl_s=1.0) is None:
                failures.append("lease_command_not_sent")
            current["phase"] = "lease_expiry"
            if not wait_watchdog("lease_expired", 10.0):
                failures.append("lease_expiry_not_observed")
            record_event("lease_trigger", "lease")
            wait_sim_window(status().get("last_sim_time_s"),
                            args.stop_window_sim_s)
            if not wait_for(lambda: status().get("armed") is False, 5.0,
                            "lease_disarm"):
                failures.append("lease_did_not_disarm")

        elif args.mode == "cancel_motion":
            run_phase("cancel_motion_pre", (0.3, 0.0, 0.0), 1.5)
            record_event("cancel_motion", "cancel")
            cancel = module.cancel()
            record_event("cancel_ack", "cancel",
                         cancel={k: cancel.get(k) for k in
                                 ("request_sent", "command_id", "terminal",
                                  "last_ack", "last_observed_rest")})
            wait_sim_window(status().get("last_sim_time_s"),
                            args.stop_window_sim_s)
        elif args.mode == "cancel_turn":
            run_phase("turn_pre", (0.0, 0.0, 0.5), 1.0)
            record_event("cancel_turn", "cancel")
            cancel = module.cancel()
            record_event("cancel_ack", "cancel",
                         cancel={k: cancel.get(k) for k in
                                 ("request_sent", "command_id", "terminal",
                                  "last_ack", "last_observed_rest")})
            wait_sim_window(status().get("last_sim_time_s"),
                            args.stop_window_sim_s)
        elif args.mode == "disconnect":
            current["phase"] = "disconnect_pre"
            run_phase("disconnect_pre", (0.3, 0.0, 0.0), 1.5)
            record_event("disconnect", "disconnect")
            module.abort_link()
            # The server owns the stop from here; stay alive long enough for
            # it to detect the close and settle physically.
            time.sleep(8.0)
        final_status = status()
    finally:
        if args.mode != "disconnect":
            module.stop()
        if video["writer"] is not None:
            video["writer"].release()

    selected = [entry for entry in landmark_stats if entry.get("error_px")
                is not None and entry.get("area", 0) >= 40]
    landmark_summary = {
        "samples_with_blob": len(selected),
        "best_error_px": min((e["error_px"] for e in selected), default=None),
        "tolerance_px": args.landmark_tolerance_px,
        "required": args.mode == "campaign_a",
        "passed": bool(selected) and min(
            e["error_px"] for e in selected) <= args.landmark_tolerance_px,
    }
    # The orange-box min-error check is informational only; REWORK-02 camera
    # acceptance uses the per-fiducial median/p95/coverage rule in the
    # campaign summarizer.

    def mad(a, b) -> float | None:
        import numpy as np
        if a is None or b is None:
            return None
        return float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16))))

    if args.mode == "campaign_a":
        motion_pair = (phase_frames.get("stand", {}).get("first"),
                       phase_frames.get("forward", {}).get("last"))
        turn_pair = (phase_frames.get("turn_left", {}).get("first"),
                     phase_frames.get("turn_left", {}).get("last"))
    elif args.mode == "cancel_motion":
        motion_pair = (phase_frames.get("cancel_motion_pre", {}).get("first"),
                       phase_frames.get("cancel_motion_pre", {}).get("last"))
        turn_pair = (None, None)
    elif args.mode == "cancel_turn":
        motion_pair = (None, None)
        turn_pair = (phase_frames.get("turn_pre", {}).get("first"),
                     phase_frames.get("turn_pre", {}).get("last"))
    else:
        motion_pair = (phase_frames.get("disconnect_pre", {}).get("first"),
                       phase_frames.get("disconnect_pre", {}).get("last"))
        turn_pair = (None, None)
    motion_mad = mad(*motion_pair)
    turn_mad = mad(*turn_pair)
    camera_checks = {
        "motion_mad": motion_mad,
        "turn_mad": turn_mad,
        "motion_threshold": args.motion_mad_min,
        "motion_passed": (None if motion_pair[1] is None else
                          motion_mad is not None
                          and motion_mad >= args.motion_mad_min),
        "turn_passed": (None if turn_pair[1] is None else
                        turn_mad is not None
                        and turn_mad >= args.motion_mad_min),
    }
    if camera_checks["motion_passed"] is False:
        failures.append("front_camera_motion_not_observed")
    if camera_checks["turn_passed"] is False:
        failures.append("front_camera_turn_not_observed")

    st = final_status or status()
    if camera_info.get("K") is None:
        failures.append("camera_info_missing")
    if video["frames"] == 0:
        failures.append("front_camera_frames_missing")
    if st.get("link_lost") and args.mode != "disconnect":
        failures.append("unexpected_link_loss")
    if (st.get("last_tf") and not any(
            link.get("frame_id") == "base_link"
            for link in st["last_tf"])):
        failures.append("base_to_camera_tf_missing")
    if st.get("extrinsics_source") != "isaac_observation_tf":
        failures.append("extrinsics_not_from_isaac")

    tf_records = []
    with lock:
        for record in records:
            if record["tf"]:
                tf_records.append({"obs_seq": record["obs_seq"],
                                   "sim_time_s": record["sim_time_s"],
                                   "tf": record["tf"]})
    with open(os.path.join(args.out, "continuous.jsonl"), "w",
              encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record) + "\n")
    with open(os.path.join(args.out, "images.jsonl"), "w",
              encoding="utf-8") as handle:
        for entry in images:
            handle.write(json.dumps(entry) + "\n")
    with open(os.path.join(args.out, "tf.jsonl"), "w",
              encoding="utf-8") as handle:
        for entry in tf_records:
            handle.write(json.dumps(entry) + "\n")

    result = {
        "task_id": "M3-01C-02-DIMOS-ISAAC-INTEGRATION",
        "rework": "M3-01C-02-REWORK-02",
        "mode": args.mode,
        "endpoint": args.endpoint,
        "run_id": args.run_id,
        "status": st,
        "phase_records": phase_records,
        "events": event_log,
        "camera_info": camera_info,
        "camera_checks": camera_checks,
        "landmark_summary": landmark_summary,
        "fiducials": [
            {"name": item["name"], "pos": list(item["pos"]),
             "radius": item["radius"], "rgb": list(item["rgb"])}
            for item in FIDUCIALS
        ],
        "landmark_detection_errors": len(landmark_errors),
        "tf_records": len(tf_records),
        "frames": len(images),
        "video": (video["path"] if video["frames"] and video["ok"] else None),
        "video_frames": video["frames"],
        "continuous_samples": len(records),
        "failures": failures,
        "passed": not failures,
    }
    with open(os.path.join(args.out, "client_record.json"), "w",
              encoding="utf-8") as handle:
        json.dump(result, handle, indent=2)
    print(json.dumps({"mode": args.mode,
                      "phase_records": phase_records,
                      "events": event_log,
                      "camera_checks": camera_checks,
                      "landmark_summary": landmark_summary,
                      "failures": failures}, indent=2))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""M3-02B static Isaac observation capture (no motion, no arm).

Connects to an already-running Isaac Go2 server, receives observations, builds
one atomic ObservationEnvelope per accepted event, records the envelopes and
rejections, saves a few raw RGB frames, verifies the RGB channel order against
the three known fiducials, and disconnects.

This client NEVER calls arm(), renew(), send_velocity() or any stop/command
path.  The only frames it sends are the initial `hello`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import time
from typing import Any

from dimos.simulation.isaac_go2 import observation as obs
from dimos.simulation.isaac_go2 import protocol
from dimos.simulation.isaac_go2.connection import IsaacGo2ClientCore
from dimos.simulation.isaac_go2.transport import UnixSocketClient

FIDUCIALS = {
    "red": (3.8, -0.9, 0.5),
    "blue": (3.8, 0.0, 1.1),
    "magenta": (3.8, -0.5, 1.3),
}


def _quat_wxyz(xyzw: list[float]) -> tuple[float, float, float, float]:
    return (xyzw[3], xyzw[0], xyzw[1], xyzw[2])


def _quat_mul(a: tuple[float, float, float, float],
              b: tuple[float, float, float, float]
              ) -> tuple[float, float, float, float]:
    w1, x1, y1, z1 = a
    w2, x2, y2, z2 = b
    return (w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2,
            w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
            w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
            w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2)


def _quat_rotate(q: tuple[float, float, float, float],
                 v: tuple[float, float, float]
                 ) -> tuple[float, float, float]:
    w, x, y, z = q
    vx, vy, vz = v
    cv = (y * vz - z * vy, z * vx - x * vz, x * vy - y * vx)
    ccv = (y * cv[2] - z * cv[1], z * cv[0] - x * cv[2],
           x * cv[1] - y * cv[0])
    return (vx + 2.0 * (w * cv[0] + ccv[0]),
            vy + 2.0 * (w * cv[1] + ccv[1]),
            vz + 2.0 * (w * cv[2] + ccv[2]))


def project(record: dict[str, Any], world: tuple[float, float, float]
            ) -> tuple[float, float] | None:
    pose = record["pose"]
    camera = next(link for link in record["tf"]
                  if link["frame_id"] == "base_link")
    q_world_base = _quat_wxyz(pose["orientation"])
    q_base_cam = _quat_wxyz(camera["rotation"])
    q_world_cam = _quat_mul(q_world_base, q_base_cam)
    offset = _quat_rotate(q_world_base, tuple(camera["translation"]))
    base = pose["position"]
    cam_world = (base[0] + offset[0], base[1] + offset[1], base[2] + offset[2])
    rel = (world[0] - cam_world[0], world[1] - cam_world[1],
           world[2] - cam_world[2])
    q_inv = (q_world_cam[0], -q_world_cam[1], -q_world_cam[2], -q_world_cam[3])
    p_cam = _quat_rotate(q_inv, rel)
    if p_cam[2] <= 0.1:
        return None
    K = record["calibration"]["K"]
    return (K[0] * p_cam[0] / p_cam[2] + K[2],
            K[4] * p_cam[1] / p_cam[2] + K[5])


def _patch_has_color(patch: Any, name: str) -> bool:
    r = patch[..., 0].astype(int)
    g = patch[..., 1].astype(int)
    b = patch[..., 2].astype(int)
    if name == "red":
        return bool(((r > 140) & (r > g + 50) & (r > b + 50)).any())
    if name == "blue":
        return bool(((b > 140) & (b > r + 50) & (b > g + 50)).any())
    if name == "magenta":
        return bool(((r > 120) & (b > 120) & (r > g + 40)
                     & (b > g + 40)).any())
    raise AssertionError(name)


def color_check(envelope: obs.ObservationEnvelope, raw: bytes) -> dict[str, Any]:
    import numpy as np

    record = {
        "pose": envelope.pose,
        "tf": envelope.tf,
        "calibration": envelope.calibration,
    }
    image = np.frombuffer(raw, dtype=np.uint8).reshape(
        envelope.image_height, envelope.image_width, 3)
    results: dict[str, Any] = {}
    for name, world in FIDUCIALS.items():
        uv = project(record, world)
        if uv is None:
            results[name] = {"visible": False}
            continue
        u, v = round(uv[0]), round(uv[1])
        if not (0 <= u < envelope.image_width and 0 <= v < envelope.image_height):
            results[name] = {"visible": False, "u": u, "v": v}
            continue
        patch = image[max(0, v - 4):v + 5, max(0, u - 4):u + 5]
        results[name] = {
            "visible": True, "u": u, "v": v,
            "dominant": _patch_has_color(patch, name),
        }
    return results


def _save_png(raw: bytes, width: int, height: int, path: Path) -> None:
    from PIL import Image as PILImage

    image = PILImage.frombytes("RGB", (width, height), raw)
    image.save(path, format="PNG")


def _swap_rb(raw: bytes, width: int, height: int) -> bytes:
    import numpy as np

    array = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
    return array[:, :, ::-1].copy().tobytes()


def acceptance_failures(summary: dict[str, Any], requested: int,
                         save_frames: int) -> list[str]:
    """The single acceptance rule for a static capture summary.

    A pass requires the requested count, zero unexpected rejects, an actual
    hello-only send audit, and for EVERY saved frame: visible red/blue/magenta
    positives and visible red/blue negative-swap failures.
    """
    failures: list[str] = []
    if summary.get("envelopes_accepted") != requested:
        failures.append(
            f"requested {requested} observations, got "
            f"{summary.get('envelopes_accepted')}")
    if summary.get("rejections") != 0:
        failures.append(
            f"unexpected rejections: {summary.get('rejections_by_reason')}")
    if summary.get("frame_types_sent") != ["hello"]:
        failures.append(
            f"send audit is not hello-only: {summary.get('frame_types_sent')!r}")
    checks = summary.get("color_checks") or []
    if len(checks) < save_frames:
        failures.append(
            f"only {len(checks)} color-checked frames, expected {save_frames}")
    for item in checks:
        seq = item.get("observation_seq")
        for name in ("red", "blue", "magenta"):
            check = (item.get("checks") or {}).get(name, {})
            if not check.get("visible"):
                failures.append(f"color_not_visible:{seq}:{name}")
            elif not check.get("dominant"):
                failures.append(f"color_order_mismatch:{seq}:{name}")
        for name in ("red", "blue"):
            check = (item.get("negative_swapped") or {}).get(name, {})
            if not check.get("visible"):
                failures.append(f"negative_not_visible:{seq}:{name}")
            elif check.get("dominant"):
                failures.append(f"negative_swap_not_detected:{seq}:{name}")
    return failures


def capture(endpoint: str, out: Path, *, max_observations: int,
            timeout_s: float, save_frames: int) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    frames_dir = out / "frames"
    frames_dir.mkdir(exist_ok=True)
    envelopes_path = out / "envelopes.jsonl"
    rejections_path = out / "rejections.jsonl"
    raw_paths: list[Path] = []
    color_results: list[dict[str, Any]] = []

    client = UnixSocketClient(endpoint, 10.0)
    sent_frames: list[str] = []
    original_send = client.send

    def audited_send(message: dict[str, Any]) -> None:
        sent_frames.append(str(message.get("type")))
        original_send(message)

    client.send = audited_send  # type: ignore[method-assign]
    core = IsaacGo2ClientCore(client.send, freshness_s=2.0)
    gate = obs.ObservationGate(obs.ObservationGateConfig(
        max_receipt_age_s=1.0, max_capture_stale_s=0.25,
        max_clock_skew_s=protocol.MAX_CLOCK_SKEW_S,
        reject_repeated_capture=False))
    summary: dict[str, Any] = {
        "endpoint": endpoint,
        "started_at": time.time(),
        "started_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "requested_observations": max_observations,
        "frame_types_sent": sent_frames,
        "commands_sent": 0,
        "nonzero_commands_sent": 0,
        "armed": False,
        "renewed": False,
        "stopped": False,
        "observations_received": 0,
        "envelopes_accepted": 0,
        "rejections": 0,
        "rejections_by_reason": {},
        "duplicates": 0,
        "out_of_order": 0,
        "stale": 0,
        "session_epochs": [],
        "capture_seq_joined": 0,
        "color_checks": color_results,
        "failures": [],
    }

    try:
        core.hello()
        welcome = client.recv(10.0)
        if welcome is None:
            raise RuntimeError("no welcome within 10s")
        event = core.on_frame(welcome)
        if event is not None:
            raise RuntimeError(f"unexpected welcome event {event!r}")
        summary["server_id"] = core.server_id
        summary["session_epoch"] = core.session_epoch
        summary["capabilities"] = dict(core.capabilities)
        summary["rgb_mode"] = dict(core.rgb_mode)
        summary["welcome_terminal"] = bool(core.terminal)
        gate.bind_session(core.server_id, core.session_epoch)
        deadline = time.monotonic() + timeout_s
        with envelopes_path.open("w", encoding="utf-8") as env_fh, \
                rejections_path.open("w", encoding="utf-8") as rej_fh:
            while (time.monotonic() < deadline
                   and summary["envelopes_accepted"] < max_observations):
                frame = client.recv(0.2)
                if frame is None:
                    continue
                event = core.on_frame(frame)
                if event is None or event.get("type") != "observation":
                    continue
                summary["observations_received"] += 1
                envelope, rejection = gate.accept(
                    event,
                    server_id=core.server_id,
                    armed_run_id=core.run_id,
                    armed_run_generation=core.run_generation,
                    client_publish_wall_time_s=time.time(),
                    require_calibration=bool(core.capabilities.get("calibration")),
                    require_camera_tf=(event.get("backend_kind") == "isaac"))
                if rejection is not None:
                    summary["rejections"] += 1
                    summary["rejections_by_reason"][rejection.reason] = (
                        summary["rejections_by_reason"].get(rejection.reason, 0) + 1)
                    rej_fh.write(json.dumps(rejection.to_dict()) + "\n")
                    rej_fh.flush()
                    continue
                assert envelope is not None
                summary["envelopes_accepted"] += 1
                if envelope.session_epoch not in summary["session_epochs"]:
                    summary["session_epochs"].append(envelope.session_epoch)
                env_fh.write(json.dumps(envelope.to_dict()) + "\n")
                env_fh.flush()
                raw = bytes(event["rgb"]["raw"])
                if len(color_results) < save_frames:
                    raw_path = frames_dir / f"frame_{envelope.observation_seq:06d}.rgb"
                    raw_path.write_bytes(raw)
                    raw_paths.append(raw_path)
                    _save_png(raw, envelope.image_width, envelope.image_height,
                              frames_dir / f"frame_{envelope.observation_seq:06d}.png")
                    negative = _swap_rb(raw, envelope.image_width,
                                        envelope.image_height)
                    color_results.append({
                        "observation_seq": envelope.observation_seq,
                        "envelope_id": envelope.envelope_id,
                        "checks": color_check(envelope, raw),
                        "negative_swapped": color_check(envelope, negative),
                    })
        summary["ended_at"] = time.time()
        summary["duration_s"] = summary["ended_at"] - summary["started_at"]
        summary["sent_non_hello"] = [t for t in sent_frames if t != "hello"]
        failures = acceptance_failures(summary, max_observations, save_frames)
        summary["failures"].extend(failures)
        summary["status"] = "PASS" if not summary["failures"] else "FAIL"
        summary["envelope_sha256"] = [
            {"observation_seq": json.loads(line)["observation_seq"],
             "sha256": json.loads(line)["image_sha256"],
             "envelope_id": json.loads(line)["envelope_id"]}
            for line in envelopes_path.read_text().splitlines() if line.strip()
        ]
        summary["raw_frames"] = [str(p) for p in raw_paths]
        summary["raw_frame_sha256"] = [
            {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
            for p in raw_paths]
        summary["command_path_used"] = False
        summary["arm_called"] = False
        summary["velocity_called"] = False
        summary["stop_called"] = False
        summary["save_frames"] = save_frames
    finally:
        client.close()
    (out / "static_capture.json").write_text(
        json.dumps(summary, indent=2) + "\n")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--max-observations", type=int, default=40)
    parser.add_argument("--timeout-s", type=float, default=120.0)
    parser.add_argument("--save-frames", type=int, default=3)
    args = parser.parse_args()
    summary = capture(args.endpoint, Path(args.out),
                      max_observations=args.max_observations,
                      timeout_s=args.timeout_s,
                      save_frames=args.save_frames)
    print(json.dumps({k: summary[k] for k in (
        "status", "server_id", "session_epoch", "observations_received",
        "envelopes_accepted", "rejections", "rejections_by_reason",
        "commands_sent", "nonzero_commands_sent", "duration_s")}, indent=2))
    return 0 if summary["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())

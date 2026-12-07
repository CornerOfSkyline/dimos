#!/usr/bin/env python3
"""Collect the six M3-04B-LIVE diagnostic frames (one reference instance).

Frames:
  v1_low_narrow   0.49105 m, HFOV 60.406 deg, yaw 0
  v2_low_wide     0.49105 m, HFOV 90 deg,     yaw 0
  v3_high_narrow  1.25 m,    HFOV 60.406 deg, yaw 0
  v4_high_wide    1.25 m,    HFOV 90 deg,     yaw 0
  d5_left         0.49105 m, HFOV 60.406 deg, yaw -20 deg (blue on image left)
  d5_right        0.49105 m, HFOV 60.406 deg, yaw +20 deg (blue on image right)

Each frame is a real render from the independent reference Isaac instance.
The script validates the actual RGB against the projected blue marker for
the requested FOV and for the alternate FOV; a frame whose image does not
match the requested FOV is marked invalid rather than silently accepted.
"""

from __future__ import annotations

import argparse
import base64
import json
import math
from pathlib import Path
import socket
import time
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

WIDTH, HEIGHT = 320, 240
BLUE = (3.80, 0.00, 1.10)
FRAMES = [
    ("v1_low_narrow", 0.49105, 60.406, 0.0),
    ("v2_low_wide", 0.49105, 90.0, 0.0),
    ("v3_high_narrow", 1.25, 60.406, 0.0),
    ("v4_high_wide", 1.25, 90.0, 0.0),
    ("d5_left", 0.49105, 60.406, -20.0),
    ("d5_right", 0.49105, 60.406, 20.0),
]


class Client:
    def __init__(self, endpoint: str) -> None:
        path = endpoint[len("unix://"):] if endpoint.startswith("unix://") \
            else endpoint
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(180.0)
        self.sock.connect(path)
        self.buffer = b""

    def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.sock.sendall((json.dumps(payload) + "\n").encode())
        while b"\n" not in self.buffer:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                raise RuntimeError("reference server closed")
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return json.loads(line)

    def close(self) -> None:
        try:
            self.request({"cmd": "close"})
        except Exception:
            pass
        self.sock.close()


def fx_for(hfov_deg: float) -> float:
    return (WIDTH / 2.0) / math.tan(math.radians(hfov_deg) / 2.0)


def quat_xyzw_matrix(quat: list[float]) -> np.ndarray:
    x, y, z, w = (float(v) for v in quat)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w),
         2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z),
         2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w),
         1 - 2 * (x * x + y * y)],
    ])


def yaw_of(quat: list[float]) -> float:
    x, y, z, w = (float(v) for v in quat)
    return math.atan2(2.0 * (w * z + x * y),
                      1.0 - 2.0 * (y * y + z * z))


def project(point: tuple[float, float, float], pose: dict[str, Any],
            mount_t: np.ndarray, mount_r: np.ndarray,
            fx: float) -> tuple[float, float, float]:
    base = pose["position"]
    yaw = yaw_of(pose["orientation"])
    delta = np.asarray(point, dtype=float) - np.asarray(base, dtype=float)
    c, s = math.cos(-yaw), math.sin(-yaw)
    base_frame = np.array([c * delta[0] - s * delta[1],
                           s * delta[0] + c * delta[1], delta[2]])
    optical = mount_r.T @ (base_frame - mount_t)
    u = fx * optical[0] / optical[2] + WIDTH / 2.0
    v = fx * optical[1] / optical[2] + HEIGHT / 2.0
    return float(u), float(v), float(optical[2])


def blue_centroid(rgb: np.ndarray) -> tuple[float, float, int] | None:
    r = rgb[..., 0].astype(int)
    g = rgb[..., 1].astype(int)
    b = rgb[..., 2].astype(int)
    mask = (b > 110) & (b > r + 60) & (b > g + 60)
    ys, xs = np.nonzero(mask)
    if len(xs) < 12:
        return None
    return float(xs.mean()), float(ys.mean()), len(xs)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    out = Path(args.out)
    (out / "frames").mkdir(parents=True, exist_ok=True)
    client = Client(args.endpoint)
    index: list[dict[str, Any]] = []
    try:
        for name, height_m, hfov_deg, yaw_deg in FRAMES:
            started = time.time()
            response = client.request({
                "cmd": "diag_capture",
                "height_m": height_m,
                "hfov_deg": hfov_deg,
                "yaw_deg": yaw_deg,
            })
            if not response.get("ok"):
                index.append({"id": name, "ok": False,
                              "error": response.get("error"),
                              "requested": {"height_m": height_m,
                                            "hfov_deg": hfov_deg,
                                            "yaw_deg": yaw_deg}})
                continue
            capture = response["capture"]
            diagnostics = response["diagnostics"]
            raw = base64.b64decode(capture["image_b64"])
            rgb = np.frombuffer(raw, dtype=np.uint8).reshape(HEIGHT, WIDTH, 3)
            (out / "frames" / f"{name}.rgb").write_bytes(raw)
            Image.fromarray(rgb).save(out / "frames" / f"{name}.jpg",
                                      format="JPEG", quality=92)
            pose = capture["pose"]
            mount = capture["tf"][0]
            mount_t = np.asarray(mount["translation"], dtype=float)
            mount_r = quat_xyzw_matrix(mount["rotation"])
            requested_fx = fx_for(hfov_deg)
            alternate = 60.406 if hfov_deg == 90.0 else 90.0
            alt_fx = fx_for(alternate)
            u_req, v_req, depth = project(BLUE, pose, mount_t, mount_r,
                                          requested_fx)
            u_alt, v_alt, _ = project(BLUE, pose, mount_t, mount_r, alt_fx)
            observed = blue_centroid(rgb)
            err_req = (math.hypot(observed[0] - u_req, observed[1] - v_req)
                       if observed else None)
            err_alt = (math.hypot(observed[0] - u_alt, observed[1] - v_alt)
                       if observed else None)
            visible = bool(observed) and 0 <= observed[0] < WIDTH \
                and 0 <= observed[1] < HEIGHT
            fov_pass = bool(observed and err_req is not None
                            and err_req <= 10.0
                            and (err_alt is None or err_req < err_alt))
            frame = {
                "id": name,
                "ok": True,
                "requested": {"height_m": height_m,
                              "hfov_deg": hfov_deg,
                              "yaw_deg": yaw_deg},
                "capture": {k: v for k, v in capture.items()
                            if k != "image_b64"},
                "diagnostics": diagnostics,
                "validation": {
                    "blue_visible": visible,
                    "blue_observed_px": (list(observed[:2])
                                         if observed else None),
                    "blue_projected_requested_px": [round(u_req, 2),
                                                    round(v_req, 2)],
                    "blue_projected_alternate_px": [round(u_alt, 2),
                                                    round(v_alt, 2)],
                    "error_requested_px": (round(err_req, 2)
                                           if err_req is not None else None),
                    "error_alternate_px": (round(err_alt, 2)
                                           if err_alt is not None else None),
                    "requested_fx": round(requested_fx, 3),
                    "alternate_fx": round(alt_fx, 3),
                    "fov_pass": fov_pass,
                    "capture_started_wall_s": started,
                    "capture_finished_wall_s": time.time(),
                },
            }
            (out / "frames" / f"{name}.json").write_text(
                json.dumps(frame, indent=1) + "\n")
            index.append({"id": name, "ok": True,
                          "height_m": height_m, "hfov_deg": hfov_deg,
                          "yaw_deg": yaw_deg,
                          "fov_pass": fov_pass, "visible": visible,
                          "error_requested_px": frame["validation"][
                              "error_requested_px"]})
            print(name, "fov_pass", fov_pass, "visible", visible,
                  "err", frame["validation"]["error_requested_px"], flush=True)
    finally:
        client.close()
    (out / "frames" / "index.json").write_text(
        json.dumps({"frames": index, "width": WIDTH, "height": HEIGHT,
                    "target": list(BLUE)}, indent=1) + "\n")

    # 2x2 height x FOV contact sheet (real frames).
    sheet = Image.new("RGB", (WIDTH * 2 + 12, HEIGHT * 2 + 36), "white")
    draw = ImageDraw.Draw(sheet)
    cells = [("v1_low_narrow", 0, 0), ("v2_low_wide", 1, 0),
             ("v3_high_narrow", 0, 1), ("v4_high_wide", 1, 1)]
    for name, col, row in cells:
        path = out / "frames" / f"{name}.jpg"
        if not path.exists():
            continue
        sheet.paste(Image.open(path).convert("RGB"),
                    (col * (WIDTH + 8) + 2, row * (HEIGHT + 20) + 18))
        draw.text((col * (WIDTH + 8) + 4, row * (HEIGHT + 20) + 3),
                  name, fill="black")
    sheet.save(out / "height_fov_grid.jpg", format="JPEG", quality=92)
    return 0 if all(item.get("ok") for item in index) else 1


if __name__ == "__main__":
    raise SystemExit(main())

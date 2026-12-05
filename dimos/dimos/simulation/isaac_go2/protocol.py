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

"""Versioned Dimos <-> Isaac Go2 wire protocol (v0.2.0).

Simulation-only, local-only contract between the Dimos-side connection and
the separate Isaac-Sim process. JSON frames with a 4-byte big-endian length
prefix; no pickle, no code execution.

Semantics frozen in this module:
  * explicit protocol version on every frame and a strict observation schema
    (unknown fields are rejected so ground truth cannot be smuggled in);
  * bounded frame size and bounded numeric fields (finite, |v| <= 0.5);
  * session/epoch identity on every message;
  * an explicit simulation-only arm/lease before any nonzero command; a
    lease expires on the receiver monotonic clock;
  * commands are single-axis only (a software cap, not a controller
    qualification);
  * ACK statuses distinguish acceptance, application and observed rest — an
    ACK is never a physical stop/arrival claim;
  * simulator truth is labelled; goal/scene/oracle GT never enters this
    protocol.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
import json
import math
import struct
from typing import Any

PROTOCOL_VERSION = "dimos.isaac_go2/0.3.1"
MAX_FRAME_BYTES = 1_048_576  # 1 MiB
MAX_ABS_VEL = 0.5  # m/s and rad/s (initial software cap, single-axis only)
MAX_TTL_S = 1.0
MIN_TTL_S = 0.01
MAX_LEASE_S = 5.0
MIN_LEASE_S = 0.05
MAX_CLOCK_SKEW_S = 0.5
#: v0.2.0 carries uncompressed RGB8 only (no decoder dependency). The
#: negotiated fake mode is small; the protocol cap is the native 640x360
#: frame (691,200 bytes); 720p is NOT supported and must not be claimed.
MAX_IMAGE_BYTES = 768 * 1024
MAX_RGB_WIDTH = 640
MAX_RGB_HEIGHT = 360
IMAGE_ENCODINGS = ("raw_rgb8",)

#: Capability flags the server may declare. Anything not declared True is
#: unsupported and must not be implied by the client.
CAP_KEYS = ("rgb", "depth", "imu", "tf", "odometry", "calibration",
            "combined_axis")

#: ACK status values. ``observed_rest`` is a simulation-backend observation,
#: never a physical stop or arrival claim.
ACK_STATUSES = ("accepted", "applied", "rejected", "observed_rest", "already_stopped")

#: Error codes.
ERROR_CODES = (
    "bad_version", "bad_frame", "bad_message", "not_ready", "not_armed",
    "lease_expired", "stale_telemetry", "faulted", "bad_state", "queue_full",
    "stale_run",
)

#: The exact top-level keys an observation may carry. Anything else is a
#: protocol violation (and a potential GT leak).
OBSERVATION_KEYS = frozenset({
    "v", "type", "session_epoch", "seq", "sim_time_s", "wall_time_s",
    "backend", "health", "pose", "tf", "rgb", "calibration",
})


class ProtocolError(ValueError):
    """A protocol violation; carries a stable code and a human detail."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


# ---------------------------------------------------------------- framing


def encode_frame(message: dict[str, Any]) -> bytes:
    payload = json.dumps(message, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(payload) > MAX_FRAME_BYTES:
        raise ProtocolError("bad_frame", f"frame of {len(payload)} bytes exceeds limit")
    return struct.pack(">I", len(payload)) + payload


def decode_frame(frame: bytes) -> dict[str, Any]:
    if len(frame) < 4:
        raise ProtocolError("bad_frame", "missing length prefix")
    (length,) = struct.unpack(">I", frame[:4])
    if length == 0 or length > MAX_FRAME_BYTES:
        raise ProtocolError("bad_frame", f"invalid frame length {length}")
    payload = frame[4:]
    if len(payload) != length:
        raise ProtocolError("bad_frame", "frame length does not match payload")
    try:
        message = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("bad_frame", f"not a JSON object: {exc}") from exc
    if not isinstance(message, dict):
        raise ProtocolError("bad_message", "top-level JSON value must be an object")
    return message


def decode_at(buffer: bytes) -> tuple[dict[str, Any], bytes]:
    """Decode one frame from *buffer*, returning (message, remaining bytes)."""
    if len(buffer) < 4:
        raise ProtocolError("bad_frame", "incomplete length prefix")
    (length,) = struct.unpack(">I", buffer[:4])
    if length == 0 or length > MAX_FRAME_BYTES:
        raise ProtocolError("bad_frame", f"invalid frame length {length}")
    total = 4 + length
    if len(buffer) < total:
        raise ProtocolError("bad_frame", "incomplete frame")
    return decode_frame(buffer[:total]), buffer[total:]


# -------------------------------------------------------------- validation


def _require_version(message: dict[str, Any]) -> None:
    version = message.get("v")
    if version != PROTOCOL_VERSION:
        raise ProtocolError("bad_version",
                            f"expected {PROTOCOL_VERSION!r}, got {version!r}")


def _require_type(message: dict[str, Any], expected: str) -> None:
    _require_version(message)
    kind = message.get("type")
    if kind != expected:
        raise ProtocolError("bad_message", f"expected type {expected!r}, got {kind!r}")


def _finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProtocolError("bad_message", f"{name} must be a finite number")
    try:
        value = float(value)
    except OverflowError as exc:
        raise ProtocolError("bad_message", f"{name} is out of range") from exc
    if not math.isfinite(value):
        raise ProtocolError("bad_message", f"{name} must be finite")
    return value


def as_float(name: str, value: Any) -> float:
    """Public finite-number check (also used by the Dimos-side connection)."""
    return _finite(name, value)


def _bounded_vel(name: str, value: Any) -> float:
    value = _finite(name, value)
    if abs(value) > MAX_ABS_VEL:
        raise ProtocolError("bad_message",
                            f"{name}={value} exceeds the software cap "
                            f"±{MAX_ABS_VEL}")
    return value


def _int_field(name: str, value: Any, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProtocolError("bad_message", f"{name} must be an integer")
    if minimum is not None and value < minimum:
        raise ProtocolError("bad_message", f"{name} must be >= {minimum}")
    return value


def _bool_field(name: str, value: Any) -> bool:
    if not isinstance(value, bool):
        raise ProtocolError("bad_message", f"{name} must be boolean")
    return value


def _str_field(name: str, value: Any, *, max_len: int = 128) -> str:
    if not isinstance(value, str) or not value or len(value) > max_len:
        raise ProtocolError("bad_message", f"{name} must be a non-empty string <= {max_len}")
    return value


def _epoch(value: Any) -> int:
    return _int_field("session_epoch", value, minimum=1)


def validate_capabilities(caps: Any) -> dict[str, bool]:
    if not isinstance(caps, dict):
        raise ProtocolError("bad_message", "capabilities must be an object")
    out: dict[str, bool] = {}
    for key in caps:
        if key not in CAP_KEYS:
            raise ProtocolError("bad_message", f"unknown capability {key!r}")
        out[key] = _bool_field(f"capability {key!r}", caps[key])
    return out


def validate_rgb_mode(mode: Any) -> dict[str, Any]:
    if not isinstance(mode, dict):
        raise ProtocolError("bad_message", "rgb mode must be an object")
    width = _int_field("rgb.width", mode.get("width"))
    height = _int_field("rgb.height", mode.get("height"))
    if not (0 < width <= MAX_RGB_WIDTH and 0 < height <= MAX_RGB_HEIGHT):
        raise ProtocolError(
            "bad_message",
            f"rgb frame {width}x{height} exceeds the negotiated "
            f"{MAX_RGB_WIDTH}x{MAX_RGB_HEIGHT} cap")
    encoding = mode.get("encoding")
    if encoding not in IMAGE_ENCODINGS:
        raise ProtocolError("bad_message", f"rgb.encoding unsupported: {encoding!r}")
    if width * height * 3 > MAX_IMAGE_BYTES:
        raise ProtocolError("bad_message", "rgb mode exceeds the image byte budget")
    return {"width": width, "height": height, "encoding": encoding}


def make_rgb_mode(width: int, height: int) -> dict[str, Any]:
    return {"width": int(width), "height": int(height), "encoding": "raw_rgb8"}


def validate_image(payload: Any, name: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ProtocolError("bad_message", f"{name} must be an object")
    encoding = payload.get("encoding")
    if encoding not in IMAGE_ENCODINGS:
        raise ProtocolError("bad_message", f"{name}.encoding unsupported: {encoding!r}")
    width = _int_field(f"{name}.width", payload.get("width"))
    height = _int_field(f"{name}.height", payload.get("height"))
    channels = _int_field(f"{name}.channels", payload.get("channels"))
    if width <= 0 or height <= 0 or channels != 3:
        raise ProtocolError("bad_message", f"{name} must be non-empty RGB8")
    data = payload.get("data_b64")
    if not isinstance(data, str):
        raise ProtocolError("bad_message", f"{name}.data_b64 must be a string")
    try:
        raw = base64.b64decode(data, validate=True)
    except Exception as exc:
        raise ProtocolError("bad_message", f"{name}.data_b64 is not valid base64") from exc
    if len(raw) > MAX_IMAGE_BYTES:
        raise ProtocolError("bad_message", f"{name} exceeds the image byte budget")
    if len(raw) != width * height * channels:
        raise ProtocolError("bad_message", f"{name} raw payload size mismatch")
    return {"encoding": encoding, "width": width, "height": height,
            "channels": channels, "raw": raw}


def make_image(width: int, height: int, raw: bytes, *, channels: int = 3) -> dict[str, Any]:
    return {"encoding": "raw_rgb8", "width": width, "height": height,
            "channels": channels,
            "data_b64": base64.b64encode(raw).decode("ascii")}


def validate_pose(payload: Any, name: str = "pose") -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ProtocolError("bad_message", f"{name} must be an object")
    pos = payload.get("position")
    quat = payload.get("orientation")
    if not (isinstance(pos, (list, tuple)) and len(pos) == 3):
        raise ProtocolError("bad_message", f"{name}.position must be [x, y, z]")
    if not (isinstance(quat, (list, tuple)) and len(quat) == 4):
        raise ProtocolError("bad_message", f"{name}.orientation must be [x, y, z, w]")
    orientation = [_finite(f"{name}.orientation[{i}]", v) for i, v in enumerate(quat)]
    norm = math.sqrt(sum(v * v for v in orientation))
    if not (0.99 <= norm <= 1.01):
        raise ProtocolError("bad_message", f"{name}.orientation is not a unit quaternion")
    return {
        "frame_id": _str_field(f"{name}.frame_id", payload.get("frame_id"), max_len=64),
        "child_frame_id": _str_field(f"{name}.child_frame_id",
                                     payload.get("child_frame_id"), max_len=64),
        "position": [_finite(f"{name}.position[{i}]", v) for i, v in enumerate(pos)],
        "orientation": orientation,
        "sim_time_s": _finite(f"{name}.sim_time_s", payload.get("sim_time_s")),
    }


def validate_tf_link(payload: Any, name: str) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ProtocolError("bad_message", f"{name} must be an object")
    translation = payload.get("translation")
    rotation = payload.get("rotation")
    if not (isinstance(translation, (list, tuple)) and len(translation) == 3):
        raise ProtocolError("bad_message", f"{name}.translation must be [x, y, z]")
    rotation_values = [_finite(f"{name}.rotation[{i}]", v)
                       for i, v in enumerate(rotation or [])]
    if len(rotation_values) != 4:
        raise ProtocolError("bad_message", f"{name}.rotation must be [x, y, z, w]")
    norm = math.sqrt(sum(v * v for v in rotation_values))
    if not (0.99 <= norm <= 1.01):
        raise ProtocolError("bad_message", f"{name}.rotation is not a unit quaternion")
    return {
        "frame_id": _str_field(f"{name}.frame_id", payload.get("frame_id"), max_len=64),
        "child_frame_id": _str_field(f"{name}.child_frame_id",
                                     payload.get("child_frame_id"), max_len=64),
        "translation": [_finite(f"{name}.translation[{i}]", v)
                        for i, v in enumerate(translation)],
        "rotation": rotation_values,
        "ts": _finite(f"{name}.ts", payload.get("ts")),
    }


def make_calibration(width: int, height: int, fx: float, fy: float,
                     cx: float, cy: float) -> dict[str, Any]:
    """Pinhole calibration payload (fixture for the fake backend)."""
    return {
        "width": int(width), "height": int(height),
        "distortion_model": "plumb_bob", "D": [0.0, 0.0, 0.0, 0.0, 0.0],
        "K": [float(fx), 0.0, float(cx), 0.0, float(fy), float(cy), 0.0, 0.0, 1.0],
        "R": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
        "P": [float(fx), 0.0, float(cx), 0.0,
              0.0, float(fy), float(cy), 0.0,
              0.0, 0.0, 1.0, 0.0],
    }


def validate_calibration(payload: Any, name: str = "calibration") -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ProtocolError("bad_message", f"{name} must be an object")
    width = _int_field(f"{name}.width", payload.get("width"))
    height = _int_field(f"{name}.height", payload.get("height"))
    if width <= 0 or height <= 0:
        raise ProtocolError("bad_message", f"{name} has invalid shape")
    model = payload.get("distortion_model")
    if not isinstance(model, str) or len(model) > 64:
        raise ProtocolError("bad_message", f"{name}.distortion_model invalid")
    out: dict[str, Any] = {"width": width, "height": height,
                           "distortion_model": model}
    for key in ("D", "K", "R", "P"):
        values = payload.get(key)
        if not isinstance(values, (list, tuple)):
            raise ProtocolError("bad_message", f"{name}.{key} must be a list")
        out[key] = [_finite(f"{name}.{key}[{i}]", v) for i, v in enumerate(values)]
    if len(out["K"]) != 9 or len(out["R"]) != 9 or len(out["P"]) != 12:
        raise ProtocolError("bad_message", f"{name} matrix sizes invalid")
    return out


# --------------------------------------------------------------- messages


def hello(client: str = "dimos") -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "hello", "client": client}


def validate_hello(message: dict[str, Any]) -> str:
    _require_type(message, "hello")
    return _str_field("client", message.get("client"), max_len=64)


def welcome(session_epoch: int, capabilities: dict[str, bool], rgb_mode: dict[str, Any],
            *, server_id: str, terminal: bool = False,
            terminal_reason: str | None = None, armed: bool = False) -> dict[str, Any]:
    message: dict[str, Any] = {
        "v": PROTOCOL_VERSION, "type": "welcome",
        "session_epoch": int(session_epoch),
        "server_id": server_id,
        "capabilities": dict(capabilities),
        "rgb": validate_rgb_mode(rgb_mode),
        "armed": bool(armed),
    }
    if terminal:
        message["terminal"] = True
        message["terminal_reason"] = terminal_reason or "latched"
    return message


def validate_welcome(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "welcome")
    terminal = message.get("terminal", False)
    _bool_field("welcome.terminal", terminal)
    reason = message.get("terminal_reason")
    if reason is not None and not isinstance(reason, str):
        raise ProtocolError("bad_message", "welcome.terminal_reason must be a string")
    return {
        "session_epoch": _epoch(message.get("session_epoch")),
        "server_id": _str_field("server_id", message.get("server_id"), max_len=64),
        "capabilities": validate_capabilities(message.get("capabilities")),
        "rgb_mode": validate_rgb_mode(message.get("rgb")),
        "armed": _bool_field("welcome.armed", message.get("armed", False)),
        "terminal": terminal,
        "terminal_reason": reason,
    }


def arm(*, session_epoch: int, run_id: str, lease_ttl_s: float,
        server_id: str) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "arm",
            "session_epoch": int(session_epoch), "run_id": str(run_id),
            "lease_ttl_s": float(lease_ttl_s), "server_id": str(server_id)}


def validate_arm(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "arm")
    lease = _finite("lease_ttl_s", message.get("lease_ttl_s"))
    if not (MIN_LEASE_S <= lease <= MAX_LEASE_S):
        raise ProtocolError("bad_message",
                            f"lease_ttl_s {lease} outside [{MIN_LEASE_S}, {MAX_LEASE_S}]")
    return {"session_epoch": _epoch(message.get("session_epoch")),
            "run_id": _str_field("run_id", message.get("run_id")),
            "lease_ttl_s": lease,
            "server_id": _str_field("server_id", message.get("server_id"),
                                    max_len=64)}


def armed(*, session_epoch: int, run_id: str, lease_s: float,
          generation: int) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "armed",
            "session_epoch": int(session_epoch), "run_id": run_id,
            "lease_s": float(lease_s), "generation": int(generation)}


def validate_armed(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "armed")
    return {"session_epoch": _epoch(message.get("session_epoch")),
            "run_id": _str_field("run_id", message.get("run_id")),
            "lease_s": _finite("lease_s", message.get("lease_s")),
            "generation": _int_field("generation", message.get("generation"),
                                     minimum=1)}


def renew(*, session_epoch: int, run_id: str, generation: int,
          server_id: str) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "renew",
            "session_epoch": int(session_epoch), "run_id": str(run_id),
            "generation": int(generation), "server_id": str(server_id)}


def validate_renew(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "renew")
    return {"session_epoch": _epoch(message.get("session_epoch")),
            "run_id": _str_field("run_id", message.get("run_id")),
            "generation": _int_field("generation", message.get("generation"),
                                     minimum=1),
            "server_id": _str_field("server_id", message.get("server_id"),
                                    max_len=64)}


def renewed(*, session_epoch: int, run_id: str, lease_s: float,
            generation: int) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "renewed",
            "session_epoch": int(session_epoch), "run_id": run_id,
            "lease_s": float(lease_s), "generation": int(generation)}


def validate_renewed(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "renewed")
    return {"session_epoch": _epoch(message.get("session_epoch")),
            "run_id": _str_field("run_id", message.get("run_id")),
            "lease_s": _finite("lease_s", message.get("lease_s")),
            "generation": _int_field("generation", message.get("generation"),
                                     minimum=1)}


def command(*, session_epoch: int, command_id: str, seq: int,
            vx: float, vy: float, yaw_rate: float, ttl_s: float,
            run_id: str, generation: int, server_id: str) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "command",
            "session_epoch": int(session_epoch), "command_id": command_id,
            "seq": int(seq), "vx": float(vx), "vy": float(vy),
            "yaw_rate": float(yaw_rate), "ttl_s": float(ttl_s),
            "run_id": str(run_id), "generation": int(generation),
            "server_id": str(server_id)}


def validate_command(message: dict[str, Any], *,
                     allow_combined_axis: bool = False) -> dict[str, Any]:
    _require_type(message, "command")
    vx = _bounded_vel("vx", message.get("vx"))
    vy = _bounded_vel("vy", message.get("vy"))
    wz = _bounded_vel("yaw_rate", message.get("yaw_rate"))
    nonzero = [axis for axis, value in (("vx", vx), ("vy", vy), ("yaw_rate", wz))
               if value != 0.0]
    if len(nonzero) > 1:
        if not allow_combined_axis:
            raise ProtocolError(
                "bad_message",
                "combined-axis command is outside the single-axis software cap: "
                f"{nonzero}")
        # The simulator opt-in is deliberately narrow: vx + yaw_rate only.
        if vy != 0.0 or vx == 0.0 or wz == 0.0:
            raise ProtocolError(
                "bad_message",
                "combined-axis opt-in supports only vx + yaw_rate (vy=0): "
                f"{nonzero}")
    ttl = _finite("ttl_s", message.get("ttl_s"))
    if not (MIN_TTL_S <= ttl <= MAX_TTL_S):
        raise ProtocolError("bad_message", f"ttl_s {ttl} outside [{MIN_TTL_S}, {MAX_TTL_S}]")
    return {
        "session_epoch": _epoch(message.get("session_epoch")),
        "command_id": _str_field("command_id", message.get("command_id")),
        "seq": _int_field("seq", message.get("seq"), minimum=0),
        "vx": vx, "vy": vy, "yaw_rate": wz, "ttl_s": ttl,
        "run_id": _str_field("run_id", message.get("run_id")),
        "generation": _int_field("generation", message.get("generation"),
                                 minimum=1),
        "server_id": _str_field("server_id", message.get("server_id"),
                                max_len=64),
    }


def stop_command(*, session_epoch: int, command_id: str, seq: int) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "stop",
            "session_epoch": int(session_epoch), "command_id": command_id,
            "seq": int(seq)}


def validate_stop(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "stop")
    return {
        "session_epoch": _epoch(message.get("session_epoch")),
        "command_id": _str_field("command_id", message.get("command_id")),
        "seq": _int_field("seq", message.get("seq"), minimum=0),
    }


def ack(*, session_epoch: int, command_id: str, seq: int, status: str,
        reason: str | None = None) -> dict[str, Any]:
    if status not in ACK_STATUSES:
        raise ProtocolError("bad_message", f"unknown ACK status {status!r}")
    return {"v": PROTOCOL_VERSION, "type": "ack",
            "session_epoch": int(session_epoch), "command_id": command_id,
            "seq": int(seq), "status": status, "reason": reason}


def validate_ack(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "ack")
    status = message.get("status")
    if status not in ACK_STATUSES:
        raise ProtocolError("bad_message", f"unknown ACK status {status!r}")
    return {
        "session_epoch": _epoch(message.get("session_epoch")),
        "command_id": _str_field("command_id", message.get("command_id")),
        "seq": _int_field("seq", message.get("seq"), minimum=0),
        "status": status,
        "reason": message.get("reason"),
    }


def error(*, code: str, detail: str) -> dict[str, Any]:
    if code not in ERROR_CODES:
        raise ProtocolError("bad_message", f"unknown error code {code!r}")
    return {"v": PROTOCOL_VERSION, "type": "error", "code": code, "detail": detail[:500]}


def validate_error(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "error")
    code = message.get("code")
    if code not in ERROR_CODES:
        raise ProtocolError("bad_message", f"unknown error code {code!r}")
    return {"code": code, "detail": str(message.get("detail", ""))[:500]}


def watchdog(*, session_epoch: int, reason: str, ts: float) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "watchdog",
            "session_epoch": int(session_epoch), "reason": reason,
            "ts": float(ts)}


def validate_watchdog(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "watchdog")
    return {"session_epoch": _epoch(message.get("session_epoch")),
            "reason": _str_field("reason", message.get("reason"), max_len=64),
            "ts": _finite("ts", message.get("ts"))}


def validate_observation(message: dict[str, Any],
                         expected_capabilities: dict[str, bool] | None = None,
                         expected_rgb_mode: dict[str, Any] | None = None,
                         ) -> dict[str, Any]:
    """Strict observation schema (R3): exact keys, epoch, clocks, TF, RGB."""
    _require_type(message, "observation")
    unknown = set(message) - OBSERVATION_KEYS
    if unknown:
        raise ProtocolError("bad_message",
                            f"observation carries non-contract fields {sorted(unknown)}")
    epoch = _epoch(message.get("session_epoch"))
    seq = _int_field("seq", message.get("seq"), minimum=0)
    sim_time_s = _finite("sim_time_s", message.get("sim_time_s"))
    if sim_time_s < 0.0:
        raise ProtocolError("bad_message", "sim_time_s must be >= 0")
    wall_time_s = _finite("wall_time_s", message.get("wall_time_s"))
    backend = message.get("backend")
    if not isinstance(backend, dict) or set(backend) != {"kind", "simulated"}:
        raise ProtocolError("bad_message", "backend must be {kind, simulated}")
    backend_kind = _str_field("backend.kind", backend.get("kind"), max_len=64)
    simulated = _bool_field("backend.simulated", backend.get("simulated"))
    if not simulated:
        raise ProtocolError("bad_message", "backend.simulated must be true "
                                           "(simulation-only contract)")
    health = message.get("health")
    if not isinstance(health, dict):
        raise ProtocolError("bad_message", "health must be an object")
    for key in ("fresh", "stale_s", "observed_rest"):
        if key not in health:
            raise ProtocolError("bad_message", f"health.{key} is required")
    fresh = _bool_field("health.fresh", health["fresh"])
    stale_s = _finite("health.stale_s", health["stale_s"])
    if stale_s < 0.0:
        raise ProtocolError("bad_message", "health.stale_s must be >= 0")
    observed_rest = _bool_field("health.observed_rest", health["observed_rest"])
    pose = validate_pose(message.get("pose"))
    tf_raw = message.get("tf", [])
    if not isinstance(tf_raw, Sequence) or isinstance(tf_raw, (str, bytes)):
        raise ProtocolError("bad_message", "tf must be a list")
    tf = [validate_tf_link(link, f"tf[{i}]") for i, link in enumerate(tf_raw)]
    rgb = None
    calibration = None
    if "rgb" in message:
        rgb = validate_image(message["rgb"], "rgb")
        if expected_rgb_mode is not None:
            if (rgb["width"], rgb["height"]) != (expected_rgb_mode["width"],
                                                 expected_rgb_mode["height"]):
                raise ProtocolError("bad_message",
                                    "rgb dimensions do not match the negotiated mode")
    if "calibration" in message:
        calibration = validate_calibration(message["calibration"])
        if rgb is not None and (calibration["width"], calibration["height"]) != (
                rgb["width"], rgb["height"]):
            raise ProtocolError("bad_message",
                                "calibration dimensions do not match the rgb frame")
    if expected_capabilities is not None:
        if expected_capabilities.get("rgb") and rgb is None:
            raise ProtocolError("bad_message", "rgb is declared but missing")
        if expected_capabilities.get("calibration") and calibration is None:
            raise ProtocolError("bad_message", "calibration is declared but missing")
        if not expected_capabilities.get("rgb") and rgb is not None:
            raise ProtocolError("bad_message", "rgb present but capability is unsupported")
        if not expected_capabilities.get("tf") and tf:
            raise ProtocolError("bad_message", "tf present but capability is unsupported")
    return {
        "session_epoch": epoch,
        "seq": seq,
        "sim_time_s": sim_time_s,
        "wall_time_s": wall_time_s,
        "backend_kind": backend_kind,
        "fresh": fresh,
        "stale_s": stale_s,
        "observed_rest": observed_rest,
        "pose": pose,
        "tf": tf,
        "rgb": rgb,
        "calibration": calibration,
    }

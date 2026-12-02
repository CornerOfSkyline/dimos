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

"""Versioned Dimos <-> Isaac Go2 wire protocol (v0.1.0).

Simulation-only, local-only contract between the Dimos-side connection and
the separate Isaac-Sim Python process. JSON frames with a 4-byte big-endian
length prefix; no pickle, no code execution.

Semantics frozen in this module:
  * explicit protocol version on every frame;
  * bounded frame size and bounded numeric fields (finite, |v| <= 0.5);
  * session/epoch identity on every message;
  * commands are single-axis only (the S1 qualification is single-axis);
  * ACK statuses distinguish acceptance, application and observed rest —
    an ACK is never a physical stop/arrival claim;
  * simulator truth is labelled; goal/scene/oracle GT never enters this
    protocol.
"""

from __future__ import annotations

import base64
import json
import math
import struct
from typing import Any

PROTOCOL_VERSION = "dimos.isaac_go2/0.1.0"
MAX_FRAME_BYTES = 1_048_576  # 1 MiB
MAX_ABS_VEL = 0.5  # m/s and rad/s (S1 single-axis qualified envelope)
MAX_TTL_S = 1.0
MIN_TTL_S = 0.01
#: v0.1.0 carries uncompressed RGB8 only (no decoder dependency); the
#: qualified front camera is 640x360x3 = 691,200 bytes.
MAX_IMAGE_BYTES = 768 * 1024
IMAGE_ENCODINGS = ("raw_rgb8",)

#: Capability flags the server may declare. Anything not declared True is
#: unsupported and must not be implied by the client.
CAP_KEYS = ("rgb", "depth", "imu", "tf", "odometry", "calibration")

#: ACK status values. ``observed_rest`` is a simulation-backend observation,
#: never a physical stop or arrival claim.
ACK_STATUSES = ("accepted", "applied", "rejected", "observed_rest", "already_stopped")

#: Error codes.
ERROR_CODES = ("bad_version", "bad_frame", "bad_message", "not_ready", "bad_state")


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
    value = float(value)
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
                            f"{name}={value} exceeds the qualified single-axis bound "
                            f"±{MAX_ABS_VEL}")
    return value


def _int_field(name: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProtocolError("bad_message", f"{name} must be an integer")
    return value


def _str_field(name: str, value: Any, *, max_len: int = 128) -> str:
    if not isinstance(value, str) or not value or len(value) > max_len:
        raise ProtocolError("bad_message", f"{name} must be a non-empty string <= {max_len}")
    return value


def _epoch(value: Any) -> int:
    epoch = _int_field("session_epoch", value)
    if epoch < 1:
        raise ProtocolError("bad_message", "session_epoch must be >= 1")
    return epoch


def validate_capabilities(caps: Any) -> dict[str, bool]:
    if not isinstance(caps, dict):
        raise ProtocolError("bad_message", "capabilities must be an object")
    out: dict[str, bool] = {}
    for key in caps:
        if key not in CAP_KEYS:
            raise ProtocolError("bad_message", f"unknown capability {key!r}")
        if not isinstance(caps[key], bool):
            raise ProtocolError("bad_message", f"capability {key!r} must be boolean")
        out[key] = bool(caps[key])
    return out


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
    return {
        "frame_id": _str_field(f"{name}.frame_id", payload.get("frame_id"), max_len=64),
        "child_frame_id": _str_field(f"{name}.child_frame_id",
                                     payload.get("child_frame_id"), max_len=64),
        "position": [_finite(f"{name}.position[{i}]", v) for i, v in enumerate(pos)],
        "orientation": [_finite(f"{name}.orientation[{i}]", v) for i, v in enumerate(quat)],
        "sim_time_s": _finite(f"{name}.sim_time_s", payload.get("sim_time_s")),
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


def welcome(session_epoch: int, capabilities: dict[str, bool], *,
            terminal: bool = False, terminal_reason: str | None = None) -> dict[str, Any]:
    message: dict[str, Any] = {
        "v": PROTOCOL_VERSION, "type": "welcome",
        "session_epoch": int(session_epoch),
        "capabilities": dict(capabilities),
    }
    if terminal:
        message["terminal"] = True
        message["terminal_reason"] = terminal_reason or "latched"
    return message


def validate_welcome(message: dict[str, Any]) -> tuple[int, dict[str, bool], bool, str | None]:
    _require_type(message, "welcome")
    terminal = message.get("terminal", False)
    if not isinstance(terminal, bool):
        raise ProtocolError("bad_message", "welcome.terminal must be boolean")
    reason = message.get("terminal_reason")
    if reason is not None and not isinstance(reason, str):
        raise ProtocolError("bad_message", "welcome.terminal_reason must be a string")
    return (_epoch(message.get("session_epoch")),
            validate_capabilities(message.get("capabilities")),
            terminal, reason)


def command(*, session_epoch: int, command_id: str, seq: int,
            vx: float, vy: float, yaw_rate: float, ttl_s: float) -> dict[str, Any]:
    return {"v": PROTOCOL_VERSION, "type": "command",
            "session_epoch": int(session_epoch), "command_id": command_id,
            "seq": int(seq), "vx": float(vx), "vy": float(vy),
            "yaw_rate": float(yaw_rate), "ttl_s": float(ttl_s)}


def validate_command(message: dict[str, Any]) -> dict[str, Any]:
    _require_type(message, "command")
    vx = _bounded_vel("vx", message.get("vx"))
    vy = _bounded_vel("vy", message.get("vy"))
    wz = _bounded_vel("yaw_rate", message.get("yaw_rate"))
    nonzero = [axis for axis, value in (("vx", vx), ("vy", vy), ("yaw_rate", wz))
               if value != 0.0]
    if len(nonzero) > 1:
        raise ProtocolError(
            "bad_message",
            "combined-axis command is outside the single-axis qualification: "
            f"{nonzero}")
    ttl = _finite("ttl_s", message.get("ttl_s"))
    if not (MIN_TTL_S <= ttl <= MAX_TTL_S):
        raise ProtocolError("bad_message", f"ttl_s {ttl} outside [{MIN_TTL_S}, {MAX_TTL_S}]")
    return {
        "session_epoch": _epoch(message.get("session_epoch")),
        "command_id": _str_field("command_id", message.get("command_id")),
        "seq": _int_field("seq", message.get("seq")),
        "vx": vx, "vy": vy, "yaw_rate": wz, "ttl_s": ttl,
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
        "seq": _int_field("seq", message.get("seq")),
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
        "seq": _int_field("seq", message.get("seq")),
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

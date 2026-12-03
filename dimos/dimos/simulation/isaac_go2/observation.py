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

"""M3-02B: atomic Isaac observation envelope and binding gate.

One accepted Isaac observation event produces one :class:`ObservationEnvelope`.
The envelope is built from that single event (the same event that carries the
RGB payload), never by joining the latest values of independently published
Dimos streams.

What the v0.3.1 wire actually carries (verified against protocol.py/server.py):

* ``server_id``: the welcome frame (stable per server process);
* ``session_epoch`` and the observation ``seq``: the observation frame;
* ``wall_time_s``/``sim_time_s``: for the native backend these are the
  *camera capture* wall/sim times (``server.observation()`` takes them from
  ``NativeIsaacBackend.rgb_snapshot()``), not the publish time;
* ``pose``/``tf``/``calibration``/``rgb``/``health``: the observation frame.

The wire does **not** carry a camera-capture sequence number or a server
publish timestamp.  The envelope records those as ``None`` with an explicit
source string; it never relabels the observation wall time as a publish time
and never invents a capture sequence.  The client-side receipt wall/monotonic
clocks and the client publish wall clock are recorded separately.

This module changes no wire contract.  It is a Dimos-side contract layer.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
import time
from typing import Any

from dimos.simulation.isaac_go2 import protocol

SCHEMA_VERSION = "m3_02b.observation/1"

#: The native backend supplies capture wall/sim as observation wall/sim.
CAPTURE_TIME_SOURCE = "server_observation_wall_time_s(native_camera_capture)"
#: The v0.3.1 wire has no separate server publish timestamp.
PUBLISH_TIME_SOURCE = "unavailable_on_wire"
#: The v0.3.1 wire has no camera capture sequence number.
CAPTURE_SEQ_SOURCE = "unavailable_on_wire"
IMAGE_FORMAT = "RGB"

# -- rejection reasons ----------------------------------------------------------

MISSING_RGB = "missing_rgb"
MISSING_POSE = "missing_pose"
MISSING_TF = "missing_tf"
MISSING_CALIBRATION = "missing_calibration"
MISSING_HEALTH = "missing_health"
INVALID_NUMBER = "invalid_number"
STALE_CAPTURE = "stale_capture"
STALE_RECEIPT = "stale_receipt"
FUTURE_CAPTURE = "future_capture"
DUPLICATE_SEQ = "duplicate_seq"
OUT_OF_ORDER = "out_of_order"
CROSS_SESSION_OLD = "cross_session_old"
IMAGE_SIZE_MISMATCH = "image_size_mismatch"
CALIBRATION_MISMATCH = "calibration_mismatch"
POSE_TIME_MISMATCH = "pose_time_mismatch"
TF_TIME_MISMATCH = "tf_time_mismatch"
TF_CHAIN_MISSING = "tf_chain_missing"
RESOLUTION_MISMATCH = "resolution_mismatch"
REPEATED_CAPTURE = "repeated_capture"
STALE_INPUT = "stale_input"
REPEATED_CAPTURE_INPUT = "repeated_capture_input"
SESSION_CHANGED_INPUT = "session_changed_input"
IMAGE_NOT_BOUND = "image_not_bound"

REJECTION_REASONS = (
    MISSING_RGB, MISSING_POSE, MISSING_TF, MISSING_CALIBRATION,
    MISSING_HEALTH, INVALID_NUMBER, STALE_CAPTURE, STALE_RECEIPT,
    FUTURE_CAPTURE, DUPLICATE_SEQ, OUT_OF_ORDER, CROSS_SESSION_OLD,
    IMAGE_SIZE_MISMATCH, CALIBRATION_MISMATCH, POSE_TIME_MISMATCH,
    TF_TIME_MISMATCH, TF_CHAIN_MISSING, RESOLUTION_MISMATCH,
    REPEATED_CAPTURE, STALE_INPUT, REPEATED_CAPTURE_INPUT,
    SESSION_CHANGED_INPUT, IMAGE_NOT_BOUND,
)


class ObservationContractError(ValueError):
    """An observation event violates the contract (fail closed)."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True)
class ObservationEnvelope:
    """One atomic observation: identity, clocks, image hash, pose/TF/calibration.

    ``capture_wall_time_s``/``capture_sim_time_s`` are the native camera
    capture clocks carried by the observation event.  ``receipt_wall_time_s``
    and ``receipt_monotonic_ns`` are the client's clocks when that event was
    parsed.  ``client_publish_wall_time_s`` is when the Dimos connection
    published the envelope.  ``server_publish_wall_time_s`` and
    ``capture_seq`` are unavailable on the v0.3.1 wire and stay ``None``.
    """

    schema_version: str
    envelope_id: str
    server_id: str | None
    session_epoch: int
    observation_seq: int
    capture_wall_time_s: float
    capture_sim_time_s: float
    receipt_wall_time_s: float
    receipt_monotonic_ns: int
    client_publish_wall_time_s: float | None
    server_publish_wall_time_s: None
    capture_seq: None
    capture_time_source: str
    publish_time_source: str
    capture_seq_source: str
    armed_run_id: str | None
    armed_run_generation: int | None
    image_width: int
    image_height: int
    image_channels: int
    image_encoding: str
    image_format: str
    image_sha256: str
    image_bytes: int
    pose: dict[str, Any]
    tf: list[dict[str, Any]]
    calibration: dict[str, Any] | None
    health_fresh: bool
    health_stale_s: float
    observed_rest: bool | None
    backend_kind: str
    backend_simulated: bool
    capture_repeat: bool = False
    sequence_gap: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True,
                          separators=(",", ":"))

    @property
    def capture_identity(self) -> str:
        """Content + capture-time identity, usable as a join key."""
        return (f"epoch{self.session_epoch}:seq{self.observation_seq}:"
                f"sim{self.capture_sim_time_s:.9f}:{self.image_sha256}")


@dataclass(frozen=True)
class ObservationRejection:
    """A rejected observation; never silently replaced by a newer frame."""

    reason: str
    detail: str
    server_id: str | None
    session_epoch: int | None
    observation_seq: int | None
    receipt_wall_time_s: float
    receipt_monotonic_ns: int
    image_sha256: str | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ObservationGateConfig:
    #: Reject a capture whose receipt is older than this (wall seconds).
    max_receipt_age_s: float = 1.0
    #: Reject when the server's own stale_s exceeds this (sim seconds).
    max_capture_stale_s: float = 0.25
    #: Allowed capture-wall to receipt-wall skew (seconds).
    max_clock_skew_s: float = protocol.MAX_CLOCK_SKEW_S
    #: Pose/TF timestamps must match the capture sim time within this.
    time_tolerance_s: float = 1e-6
    #: Repeated capture (same image hash, new seq) is flagged; when True the
    #: transport gate rejects it, when False the envelope carries the flag.
    reject_repeated_capture: bool = False
    #: Input gate: maximum age from receipt to model input (wall seconds).
    max_input_age_s: float = 1.0
    #: Input gate: whether a repeated capture may feed the model.
    allow_repeated_capture_input: bool = False
    #: Expected image dimensions (negotiated rgb mode); None disables.
    expected_width: int | None = None
    expected_height: int | None = None


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _finite(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ObservationContractError(INVALID_NUMBER, f"{name} is not a number")
    value = float(value)
    if not math.isfinite(value):
        raise ObservationContractError(INVALID_NUMBER, f"{name} is not finite")
    return value


def _envelope_id(server_id: str | None, session_epoch: int, seq: int,
                 capture_wall_s: float, capture_sim_s: float,
                 image_sha256: str) -> str:
    canonical = json.dumps(
        {
            "schema": SCHEMA_VERSION,
            "server_id": server_id,
            "session_epoch": session_epoch,
            "seq": seq,
            "capture_wall_s": f"{capture_wall_s:.9f}",
            "capture_sim_s": f"{capture_sim_s:.9f}",
            "image_sha256": image_sha256,
        },
        sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_envelope(
    event: dict[str, Any],
    *,
    server_id: str | None,
    armed_run_id: str | None = None,
    armed_run_generation: int | None = None,
    client_publish_wall_time_s: float | None = None,
    require_calibration: bool = True,
    require_camera_tf: bool = False,
    expected_width: int | None = None,
    expected_height: int | None = None,
    capture_repeat: bool = False,
    sequence_gap: int = 0,
    time_tolerance_s: float = 1e-6,
) -> ObservationEnvelope:
    """Build the atomic envelope from one already-validated observation event.

    ``event`` is the dict returned by ``IsaacGo2ClientCore._observation`` (or an
    equivalent replay fixture).  It must carry the RGB raw bytes, pose, TF,
    calibration, health and clocks from the same server event.
    """
    if event.get("stale"):
        raise ObservationContractError(
            STALE_CAPTURE, f"stale event ({event.get('reason')})")

    seq = event.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise ObservationContractError(INVALID_NUMBER, "seq is not a non-negative int")
    session_epoch = event.get("session_epoch")
    if isinstance(session_epoch, bool) or not isinstance(session_epoch, int) \
            or session_epoch < 1:
        raise ObservationContractError(
            INVALID_NUMBER, "session_epoch is not a positive int")

    capture_wall_s = _finite("wall_time_s", event.get("wall_time_s"))
    capture_sim_s = _finite("sim_time_s", event.get("sim_time_s"))
    if capture_sim_s < 0.0:
        raise ObservationContractError(INVALID_NUMBER, "sim_time_s < 0")
    receipt_wall_s = _finite("receipt_wall_s", event.get("receipt_wall_s"))
    receipt_mono_ns = event.get("receipt_monotonic_ns")
    if isinstance(receipt_mono_ns, bool) or not isinstance(receipt_mono_ns, int):
        raise ObservationContractError(
            INVALID_NUMBER, "receipt_monotonic_ns is not an int")

    rgb = event.get("rgb")
    if not isinstance(rgb, dict) or not isinstance(rgb.get("raw"), (bytes, bytearray)):
        raise ObservationContractError(MISSING_RGB, "rgb.raw is missing")
    raw = bytes(rgb["raw"])
    width = rgb.get("width")
    height = rgb.get("height")
    channels = rgb.get("channels")
    encoding = rgb.get("encoding")
    for name, value in (("rgb.width", width), ("rgb.height", height),
                        ("rgb.channels", channels)):
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ObservationContractError(INVALID_NUMBER, f"{name} invalid")
    if channels != 3:
        raise ObservationContractError(IMAGE_SIZE_MISMATCH, "channels != 3")
    if len(raw) != width * height * channels:
        raise ObservationContractError(
            IMAGE_SIZE_MISMATCH,
            f"raw is {len(raw)} bytes, expected {width * height * channels}")
    if expected_width is not None and width != expected_width:
        raise ObservationContractError(
            RESOLUTION_MISMATCH, f"width {width} != expected {expected_width}")
    if expected_height is not None and height != expected_height:
        raise ObservationContractError(
            RESOLUTION_MISMATCH, f"height {height} != expected {expected_height}")
    if encoding != "raw_rgb8":
        raise ObservationContractError(
            IMAGE_SIZE_MISMATCH, f"unexpected encoding {encoding!r}")

    pose = event.get("pose")
    if not isinstance(pose, dict):
        raise ObservationContractError(MISSING_POSE, "pose is missing")
    pose_sim = _finite("pose.sim_time_s", pose.get("sim_time_s"))
    if abs(pose_sim - capture_sim_s) > time_tolerance_s:
        raise ObservationContractError(
            POSE_TIME_MISMATCH,
            f"pose sim {pose_sim} != capture sim {capture_sim_s}")
    tf = event.get("tf")
    if not isinstance(tf, list) or not tf:
        raise ObservationContractError(MISSING_TF, "tf is missing")
    for index, link in enumerate(tf):
        if not isinstance(link, dict):
            raise ObservationContractError(MISSING_TF, f"tf[{index}] is not an object")
        link_ts = _finite(f"tf[{index}].ts", link.get("ts"))
        if abs(link_ts - capture_sim_s) > time_tolerance_s:
            raise ObservationContractError(
                TF_TIME_MISMATCH,
                f"tf[{index}].ts {link_ts} != capture sim {capture_sim_s}")
        translation = link.get("translation")
        rotation = link.get("rotation")
        if not (isinstance(translation, list) and len(translation) == 3):
            raise ObservationContractError(
                MISSING_TF, f"tf[{index}].translation invalid")
        if not (isinstance(rotation, list) and len(rotation) == 4):
            raise ObservationContractError(
                MISSING_TF, f"tf[{index}].rotation invalid")
        for v in translation + rotation:
            _finite(f"tf[{index}] component", v)
    chain = {(link.get("frame_id"), link.get("child_frame_id")) for link in tf}
    required = {("odom", "base_link")}
    if require_camera_tf:
        required.add(("base_link", "front_camera_optical"))
    if not required.issubset(chain):
        raise ObservationContractError(
            TF_CHAIN_MISSING,
            f"required TF chain missing {sorted(required - chain)}: {sorted(chain)}")

    calibration = event.get("calibration")
    if calibration is None:
        if require_calibration:
            raise ObservationContractError(
                MISSING_CALIBRATION, "calibration is missing")
    else:
        if not isinstance(calibration, dict):
            raise ObservationContractError(
                MISSING_CALIBRATION, "calibration is not an object")
        if (calibration.get("width"), calibration.get("height")) != (width, height):
            raise ObservationContractError(
                CALIBRATION_MISMATCH,
                "calibration dimensions do not match the image")

    health = event.get("health")
    if not isinstance(health, dict):
        # The client core flattens fresh/stale_s into the event; accept both.
        if "fresh" not in event or "stale_s" not in event:
            raise ObservationContractError(MISSING_HEALTH, "health is missing")
        fresh = event.get("fresh")
        stale_s = _finite("stale_s", event.get("stale_s"))
    else:
        fresh = health.get("fresh")
        stale_s = _finite("health.stale_s", health.get("stale_s"))
    if not isinstance(fresh, bool):
        raise ObservationContractError(INVALID_NUMBER, "fresh is not a bool")
    if stale_s < 0.0:
        raise ObservationContractError(INVALID_NUMBER, "stale_s < 0")

    observed_rest = event.get("observed_rest")
    if observed_rest is not None and not isinstance(observed_rest, bool):
        raise ObservationContractError(
            INVALID_NUMBER, "observed_rest is not a bool")

    backend_kind = event.get("backend_kind")
    if not isinstance(backend_kind, str) or not backend_kind:
        raise ObservationContractError(MISSING_HEALTH, "backend_kind is missing")
    if event.get("backend_simulated") is not True:
        raise ObservationContractError(
            MISSING_HEALTH, "backend_simulated must be true (simulation-only)")

    image_sha = sha256_bytes(raw)
    return ObservationEnvelope(
        schema_version=SCHEMA_VERSION,
        envelope_id=_envelope_id(server_id, session_epoch, seq,
                                 capture_wall_s, capture_sim_s, image_sha),
        server_id=server_id,
        session_epoch=session_epoch,
        observation_seq=seq,
        capture_wall_time_s=capture_wall_s,
        capture_sim_time_s=capture_sim_s,
        receipt_wall_time_s=receipt_wall_s,
        receipt_monotonic_ns=receipt_mono_ns,
        client_publish_wall_time_s=client_publish_wall_time_s,
        server_publish_wall_time_s=None,
        capture_seq=None,
        capture_time_source=CAPTURE_TIME_SOURCE,
        publish_time_source=PUBLISH_TIME_SOURCE,
        capture_seq_source=CAPTURE_SEQ_SOURCE,
        armed_run_id=armed_run_id,
        armed_run_generation=armed_run_generation,
        image_width=width,
        image_height=height,
        image_channels=channels,
        image_encoding=encoding,
        image_format=IMAGE_FORMAT,
        image_sha256=image_sha,
        image_bytes=len(raw),
        pose=dict(pose),
        tf=[dict(link) for link in tf],
        calibration=dict(calibration) if calibration is not None else None,
        health_fresh=fresh,
        health_stale_s=stale_s,
        observed_rest=observed_rest,
        backend_kind=backend_kind,
        backend_simulated=True,
        capture_repeat=capture_repeat,
        sequence_gap=sequence_gap,
    )


def _rejection(reason: str, detail: str, *, server_id: str | None,
               event: dict[str, Any], receipt_wall_s: float | None = None,
               receipt_mono_ns: int | None = None,
               image_sha256: str | None = None) -> ObservationRejection:
    epoch = event.get("session_epoch")
    seq = event.get("seq")
    if receipt_wall_s is None:
        value = event.get("receipt_wall_s")
        receipt_wall_s = float(value) if isinstance(value, (int, float)) else time.time()
    if receipt_mono_ns is None:
        value = event.get("receipt_monotonic_ns")
        receipt_mono_ns = int(value) if isinstance(value, int) else time.monotonic_ns()
    return ObservationRejection(
        reason=reason,
        detail=detail,
        server_id=server_id,
        session_epoch=epoch if isinstance(epoch, int) else None,
        observation_seq=seq if isinstance(seq, int) else None,
        receipt_wall_time_s=float(receipt_wall_s),
        receipt_monotonic_ns=int(receipt_mono_ns),
        image_sha256=image_sha256,
    )


class ObservationGate:
    """Transport-level and input-level acceptance state machine.

    The transport gate is per-connection state (epoch/seq/hash continuity).
    The input gate is called once per model request with the current time; it
    rejects stale, repeated or session-changed envelopes and requires the exact
    image (by hash) to be bound.
    """

    def __init__(self, config: ObservationGateConfig | None = None) -> None:
        self.config = config or ObservationGateConfig()
        self.last_session_epoch: int | None = None
        self.last_observation_seq: int | None = None
        self.last_image_sha256: str | None = None
        self.last_envelope_id: str | None = None
        self.accepted = 0
        self.rejected = 0
        self.rejections_by_reason: dict[str, int] = {}
        self.session_resets = 0
        self.sequence_gaps = 0
        self.repeated_captures = 0

    def _record_rejection(self, rejection: ObservationRejection) -> None:
        self.rejected += 1
        self.rejections_by_reason[rejection.reason] = \
            self.rejections_by_reason.get(rejection.reason, 0) + 1

    def _precheck(self, event: dict[str, Any], server_id: str | None
                  ) -> ObservationRejection | None:
        rgb = event.get("rgb")
        if not isinstance(rgb, dict) or not isinstance(rgb.get("raw"), (bytes, bytearray)):
            return _rejection(MISSING_RGB, "rgb.raw is missing",
                              server_id=server_id, event=event)
        if not isinstance(event.get("pose"), dict):
            return _rejection(MISSING_POSE, "pose is missing",
                              server_id=server_id, event=event)
        if not isinstance(event.get("tf"), list) or not event.get("tf"):
            return _rejection(MISSING_TF, "tf is missing",
                              server_id=server_id, event=event)
        receipt_wall = event.get("receipt_wall_s")
        if isinstance(receipt_wall, bool) or not isinstance(receipt_wall, (int, float)):
            return _rejection(INVALID_NUMBER, "receipt_wall_s is missing",
                              server_id=server_id, event=event)
        capture_wall = event.get("wall_time_s")
        if isinstance(capture_wall, bool) or not isinstance(capture_wall, (int, float)):
            return _rejection(INVALID_NUMBER, "wall_time_s is missing",
                              server_id=server_id, event=event)
        if float(capture_wall) > float(receipt_wall) + self.config.max_clock_skew_s:
            return _rejection(
                FUTURE_CAPTURE,
                f"capture wall {capture_wall} is ahead of receipt {receipt_wall}",
                server_id=server_id, event=event)
        age = float(receipt_wall) - float(capture_wall)
        if age > self.config.max_receipt_age_s:
            return _rejection(
                STALE_RECEIPT,
                f"receipt age {age:.3f}s > {self.config.max_receipt_age_s}s",
                server_id=server_id, event=event)
        raw = bytes(rgb["raw"])
        if len(raw) != int(rgb.get("width", 0)) * int(rgb.get("height", 0)) * 3:
            return _rejection(
                IMAGE_SIZE_MISMATCH, "raw image size does not match dimensions",
                server_id=server_id, event=event,
                image_sha256=sha256_bytes(raw))
        return None

    def accept(self, event: dict[str, Any], *,
               server_id: str | None = None,
               armed_run_id: str | None = None,
               armed_run_generation: int | None = None,
               client_publish_wall_time_s: float | None = None,
               require_calibration: bool = True,
               require_camera_tf: bool = False
               ) -> tuple[ObservationEnvelope | None, ObservationRejection | None]:
        """Return exactly one of (accepted envelope, rejection)."""
        if event.get("stale"):
            rejection = _rejection(
                STALE_CAPTURE,
                f"stale event ({event.get('reason')})",
                server_id=server_id, event=event)
            self._record_rejection(rejection)
            return None, rejection

        pre = self._precheck(event, server_id)
        if pre is not None:
            self._record_rejection(pre)
            return None, pre

        epoch = event.get("session_epoch")
        seq = event.get("seq")
        if isinstance(epoch, bool) or not isinstance(epoch, int) or epoch < 1:
            rejection = _rejection(INVALID_NUMBER, "session_epoch invalid",
                                   server_id=server_id, event=event)
            self._record_rejection(rejection)
            return None, rejection
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            rejection = _rejection(INVALID_NUMBER, "seq invalid",
                                   server_id=server_id, event=event)
            self._record_rejection(rejection)
            return None, rejection

        if self.last_session_epoch is not None and epoch < self.last_session_epoch:
            rejection = _rejection(
                CROSS_SESSION_OLD,
                f"epoch {epoch} is older than current {self.last_session_epoch}",
                server_id=server_id, event=event)
            self._record_rejection(rejection)
            return None, rejection

        new_session = (self.last_session_epoch is None
                       or epoch > self.last_session_epoch)
        if new_session:
            if self.last_session_epoch is not None:
                self.session_resets += 1
            self.last_observation_seq = None
            self.last_image_sha256 = None
            self.last_envelope_id = None

        gap = 0
        if self.last_observation_seq is not None:
            if seq == self.last_observation_seq:
                rejection = _rejection(
                    DUPLICATE_SEQ, f"seq {seq} was already accepted",
                    server_id=server_id, event=event)
                self._record_rejection(rejection)
                return None, rejection
            if seq < self.last_observation_seq:
                rejection = _rejection(
                    OUT_OF_ORDER,
                    f"seq {seq} < last accepted {self.last_observation_seq}",
                    server_id=server_id, event=event)
                self._record_rejection(rejection)
                return None, rejection
            gap = seq - self.last_observation_seq - 1
            if gap > 0:
                self.sequence_gaps += gap

        health = event.get("health")
        if isinstance(health, dict):
            fresh = health.get("fresh")
            stale_s = health.get("stale_s")
        else:
            fresh = event.get("fresh")
            stale_s = event.get("stale_s")
        if not isinstance(fresh, bool):
            rejection = _rejection(INVALID_NUMBER, "fresh is not a bool",
                                   server_id=server_id, event=event)
            self._record_rejection(rejection)
            return None, rejection
        if not fresh:
            rejection = _rejection(STALE_CAPTURE, "health.fresh is false",
                                   server_id=server_id, event=event)
            self._record_rejection(rejection)
            return None, rejection
        if isinstance(stale_s, (int, float)) and \
                float(stale_s) > self.config.max_capture_stale_s:
            rejection = _rejection(
                STALE_CAPTURE,
                f"stale_s {stale_s} > {self.config.max_capture_stale_s}",
                server_id=server_id, event=event)
            self._record_rejection(rejection)
            return None, rejection

        raw = bytes(event["rgb"]["raw"])
        image_sha = sha256_bytes(raw)
        repeated = self.last_image_sha256 == image_sha
        if repeated:
            self.repeated_captures += 1
            if self.config.reject_repeated_capture:
                rejection = _rejection(
                    REPEATED_CAPTURE,
                    "same image hash as the previous accepted observation",
                    server_id=server_id, event=event, image_sha256=image_sha)
                self._record_rejection(rejection)
                return None, rejection

        try:
            envelope = build_envelope(
                event, server_id=server_id,
                armed_run_id=armed_run_id,
                armed_run_generation=armed_run_generation,
                client_publish_wall_time_s=client_publish_wall_time_s,
                require_calibration=require_calibration,
                require_camera_tf=require_camera_tf,
                expected_width=self.config.expected_width,
                expected_height=self.config.expected_height,
                capture_repeat=repeated, sequence_gap=gap,
                time_tolerance_s=self.config.time_tolerance_s)
        except ObservationContractError as exc:
            rejection = _rejection(
                exc.reason, exc.detail, server_id=server_id, event=event,
                image_sha256=image_sha)
            self._record_rejection(rejection)
            return None, rejection

        self.last_session_epoch = epoch
        self.last_observation_seq = seq
        self.last_image_sha256 = image_sha
        self.last_envelope_id = envelope.envelope_id
        self.accepted += 1
        return envelope, None

    def accept_for_model_input(
        self,
        envelope: ObservationEnvelope,
        *,
        now_monotonic_ns: int,
        now_wall_s: float,
        image_bound: bool,
        current_session_epoch: int | None = None,
    ) -> ObservationRejection | None:
        """Input-level gate; returns a rejection or None to proceed.

        This never fabricates freshness: the caller must pass the exact image
        binding result and the current clocks.
        """
        if current_session_epoch is not None and \
                envelope.session_epoch != current_session_epoch:
            return _rejection(
                SESSION_CHANGED_INPUT,
                f"envelope epoch {envelope.session_epoch} != current "
                f"{current_session_epoch}",
                server_id=envelope.server_id, event={},
                receipt_wall_s=now_wall_s, receipt_mono_ns=now_monotonic_ns,
                image_sha256=envelope.image_sha256)
        age = now_wall_s - envelope.capture_wall_time_s
        if not envelope.health_fresh or age > self.config.max_input_age_s:
            return _rejection(
                STALE_INPUT,
                f"fresh={envelope.health_fresh} age={age:.3f}s "
                f"> {self.config.max_input_age_s}s",
                server_id=envelope.server_id, event={},
                receipt_wall_s=now_wall_s, receipt_mono_ns=now_monotonic_ns,
                image_sha256=envelope.image_sha256)
        if envelope.capture_repeat and not self.config.allow_repeated_capture_input:
            return _rejection(
                REPEATED_CAPTURE_INPUT,
                "repeated capture at model input",
                server_id=envelope.server_id, event={},
                receipt_wall_s=now_wall_s, receipt_mono_ns=now_monotonic_ns,
                image_sha256=envelope.image_sha256)
        if not image_bound:
            return _rejection(
                IMAGE_NOT_BOUND,
                "the exact image bytes (by sha256) are not bound",
                server_id=envelope.server_id, event={},
                receipt_wall_s=now_wall_s, receipt_mono_ns=now_monotonic_ns,
                image_sha256=envelope.image_sha256)
        return None


def envelope_to_dict(envelope: ObservationEnvelope) -> dict[str, Any]:
    """JSON-safe record (no raw image bytes)."""
    return envelope.to_dict()


def envelope_from_event(
    event: dict[str, Any], *, server_id: str | None,
    receipt_wall_time_s: float | None = None,
    receipt_monotonic_ns: int | None = None,
    **kwargs: Any,
) -> ObservationEnvelope:
    """Convenience wrapper used by offline replay fixtures."""
    stored = dict(event)
    if receipt_wall_time_s is not None:
        stored["receipt_wall_s"] = receipt_wall_time_s
    if receipt_monotonic_ns is not None:
        stored["receipt_monotonic_ns"] = receipt_monotonic_ns
    return build_envelope(stored, server_id=server_id, **kwargs)


def event_from_server_record(
    record: dict[str, Any], rgb_raw: bytes, *,
    capability: str = "native",
) -> dict[str, Any]:
    """Reconstruct a builder event from a committed server observation record.

    The committed C02 records carry every envelope field except the raw bytes
    (``rgb_sha256`` instead).  This helper attaches the exact bytes from a
    retained frame/keyframe and verifies the hash matches; it never invents a
    frame.
    """
    expected = record.get("rgb_sha256")
    actual = sha256_bytes(rgb_raw)
    if expected is not None and expected != actual:
        raise ObservationContractError(
            IMAGE_SIZE_MISMATCH,
            f"retained frame hash {actual} != recorded {expected}")
    width = int(record["calibration"]["width"]) if record.get("calibration") else 0
    height = int(record["calibration"]["height"]) if record.get("calibration") else 0
    if width <= 0 or height <= 0:
        raise ObservationContractError(
            MISSING_CALIBRATION, "cannot infer image dimensions")
    return {
        "seq": int(record["seq"]),
        "session_epoch": int(record.get("session_epoch", 1)),
        "sim_time_s": float(record["sim_time_s"]),
        "wall_time_s": float(record["wall_time_s"]),
        "pose": record["pose"],
        "tf": record["tf"],
        "calibration": record.get("calibration"),
        "rgb": {
            "encoding": "raw_rgb8",
            "width": width,
            "height": height,
            "channels": 3,
            "raw": rgb_raw,
        },
        "fresh": bool(record.get("fresh", True)),
        "stale_s": float(record.get("stale_s", 0.0)),
        "observed_rest": record.get("observed_rest"),
        "backend_kind": capability,
        "backend_simulated": True,
        "receipt_wall_s": float(record["wall_time_s"]),
        "receipt_monotonic_ns": 0,
    }

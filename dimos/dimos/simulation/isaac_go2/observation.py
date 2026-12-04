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

"""M3-02B: atomic Isaac observation envelope, production gate and binder.

One accepted Isaac observation event produces one :class:`ObservationEnvelope`.
The envelope is built from that single event (the same event that carries the
RGB payload), never by joining the latest values of independently published
Dimos streams.

What the v0.3.1 wire actually carries (verified against protocol.py/server.py):

* ``server_id``: the welcome frame (stable per server process);
* ``session_epoch`` and the observation ``seq``: the observation frame;
* ``wall_time_s``/``sim_time_s``: for the native backend these are the
  *camera capture* wall/sim times, not the publish time;
* ``pose``/``tf``/``calibration``/``rgb``/``health``: the observation frame.

The wire does **not** carry a camera-capture sequence number or a server
publish timestamp.  The envelope records those as ``None`` with an explicit
source string; it never relabels the observation wall time as a publish time
and never invents a capture sequence.

This module changes no wire contract.  It is a Dimos-side contract layer.

REWORK-01 additions:

* capture identity (server/epoch/capture wall+sim) is distinct from image
  content identity (SHA-256);
* the production connection installs one gate, validates before publishing,
  and binds it to the verified welcome;
* :class:`ObservationBinder` atomically binds the exact RGB bytes to the
  envelope (either arrival order), enforces monotonic receipt freshness and
  rejects duplicate consumption, wrong session/server and fixture input.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
import threading
import time
from typing import Any

from dimos.simulation.isaac_go2 import protocol

SCHEMA_VERSION = "m3_02b.observation/2"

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
CROSS_SERVER = "cross_server"
SESSION_MISMATCH = "session_mismatch"
CAPTURE_TIME_REGRESSION = "capture_time_regression"
CAPTURE_IDENTITY_MISMATCH = "capture_identity_mismatch"
IMAGE_SIZE_MISMATCH = "image_size_mismatch"
CALIBRATION_MISMATCH = "calibration_mismatch"
POSE_TIME_MISMATCH = "pose_time_mismatch"
TF_TIME_MISMATCH = "tf_time_mismatch"
TF_CHAIN_MISSING = "tf_chain_missing"
RESOLUTION_MISMATCH = "resolution_mismatch"
REPEATED_CAPTURE = "repeated_capture"
STALE_INPUT = "stale_input"
MONOTONIC_CLOCK_REGRESSION = "monotonic_clock_regression"
REPEATED_CAPTURE_INPUT = "repeated_capture_input"
DUPLICATE_CONSUMPTION = "duplicate_consumption"
SESSION_CHANGED_INPUT = "session_changed_input"
IMAGE_NOT_BOUND = "image_not_bound"
IMAGE_MISMATCH = "image_mismatch"
IMAGE_FORMAT_MISMATCH = "image_format_mismatch"
IMAGE_FRAME_MISMATCH = "image_frame_mismatch"
IMAGE_TIME_MISMATCH = "image_time_mismatch"
UNKNOWN_ENVELOPE = "unknown_envelope"
FIXTURE_BACKEND = "fixture_backend"
RUN_CONTEXT_MISMATCH = "run_context_mismatch"
RUN_CONTEXT_MISSING = "run_context_missing"
AMBIGUOUS_BINDING = "ambiguous_binding"
CANDIDATE_SUPERSEDED = "candidate_superseded"
NON_FINITE_CLOCK = "non_finite_clock"
MISSING_IMAGE_TIMESTAMP = "missing_image_timestamp"
REPLAY_IN_LIVE_RUN = "replay_in_live_run"
CONSUMED_LEDGER_FULL = "consumed_ledger_full"

REJECTION_REASONS = (
    MISSING_RGB, MISSING_POSE, MISSING_TF, MISSING_CALIBRATION,
    MISSING_HEALTH, INVALID_NUMBER, STALE_CAPTURE, STALE_RECEIPT,
    FUTURE_CAPTURE, DUPLICATE_SEQ, OUT_OF_ORDER, CROSS_SESSION_OLD,
    CROSS_SERVER, SESSION_MISMATCH, CAPTURE_TIME_REGRESSION,
    CAPTURE_IDENTITY_MISMATCH, IMAGE_SIZE_MISMATCH, CALIBRATION_MISMATCH,
    POSE_TIME_MISMATCH, TF_TIME_MISMATCH, TF_CHAIN_MISSING,
    RESOLUTION_MISMATCH, REPEATED_CAPTURE, STALE_INPUT,
    MONOTONIC_CLOCK_REGRESSION, REPEATED_CAPTURE_INPUT,
    DUPLICATE_CONSUMPTION, SESSION_CHANGED_INPUT, IMAGE_NOT_BOUND,
    IMAGE_MISMATCH, IMAGE_FORMAT_MISMATCH, IMAGE_FRAME_MISMATCH,
    IMAGE_TIME_MISMATCH, UNKNOWN_ENVELOPE, FIXTURE_BACKEND,
    RUN_CONTEXT_MISMATCH, RUN_CONTEXT_MISSING, AMBIGUOUS_BINDING,
    CANDIDATE_SUPERSEDED, NON_FINITE_CLOCK, MISSING_IMAGE_TIMESTAMP,
    REPLAY_IN_LIVE_RUN, CONSUMED_LEDGER_FULL,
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
    capture clocks carried by the observation event.  ``capture_id`` is the
    capture identity (server/epoch/wall/sim), distinct from the image content
    hash.  ``receipt_wall_time_s`` and ``receipt_monotonic_ns`` are the
    client's clocks when that event was parsed.  ``client_publish_wall_time_s``
    is when the Dimos connection published the envelope.
    ``server_publish_wall_time_s`` and ``capture_seq`` are unavailable on the
    v0.3.1 wire and stay ``None``.
    """

    schema_version: str
    envelope_id: str
    capture_id: str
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
    content_repeat: bool = False
    capture_duplicate: bool = False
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
    envelope_id: str | None = None
    capture_id: str | None = None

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
    #: Wall-clock tolerance when deciding two captures are the same.
    capture_identity_wall_tolerance_s: float = 1e-3
    #: Sim-clock tolerance when deciding two captures are the same.
    capture_identity_sim_tolerance_s: float = 1e-6
    #: A capture clock that moves backwards by more than this is rejected.
    max_capture_clock_regression_s: float = 0.05
    #: Hard-reject content repeats at the transport gate when True.
    reject_repeated_capture: bool = False
    #: Input binder: maximum receipt age (monotonic and wall seconds).
    max_input_age_s: float = 1.0
    #: Input binder: whether identical content from a new capture is allowed.
    allow_content_repeat_input: bool = True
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


def capture_id_for(server_id: str | None, session_epoch: int,
                   capture_wall_s: float, capture_sim_s: float) -> str:
    """The capture identity: no image content, no fabricated sequence."""
    return (f"{server_id or 'unknown'}:{session_epoch}:"
            f"{capture_wall_s:.6f}:{capture_sim_s:.9f}")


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
    content_repeat: bool = False,
    capture_duplicate: bool = False,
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
    if receipt_wall_s + protocol.MAX_CLOCK_SKEW_S < capture_wall_s:
        raise ObservationContractError(
            FUTURE_CAPTURE, "capture wall is ahead of receipt wall")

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
        capture_id=capture_id_for(server_id, session_epoch,
                                  capture_wall_s, capture_sim_s),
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
        content_repeat=content_repeat,
        capture_duplicate=capture_duplicate,
        sequence_gap=sequence_gap,
    )


def _rejection(reason: str, detail: str, *, server_id: str | None,
               event: dict[str, Any], receipt_wall_s: float | None = None,
               receipt_mono_ns: int | None = None,
               image_sha256: str | None = None,
               envelope_id: str | None = None,
               capture_id: str | None = None) -> ObservationRejection:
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
        envelope_id=envelope_id,
        capture_id=capture_id,
    )


class ObservationGate:
    """Production transport gate: session binding, sequence and capture identity.

    The gate is bound explicitly to a **verified welcome** (server id and
    session epoch).  An event can never reset the state by claiming a new
    epoch; only :meth:`bind_session` does that.  Server identity is tracked
    separately from the integer epoch because different server processes can
    both use epoch 1.
    """

    def __init__(self, config: ObservationGateConfig | None = None) -> None:
        self.config = config or ObservationGateConfig()
        self.bound_server_id: str | None = None
        self.bound_session_epoch: int | None = None
        self.bound = False
        self.last_observation_seq: int | None = None
        self.last_image_sha256: str | None = None
        self.last_capture_id: str | None = None
        self.last_capture_wall_s: float | None = None
        self.last_capture_sim_s: float | None = None
        self.last_envelope_id: str | None = None
        self.accepted = 0
        self.rejected = 0
        self.rejections_by_reason: dict[str, int] = {}
        self.sequence_gaps = 0
        self.content_repeats = 0
        self.capture_duplicates = 0
        self.session_binds = 0
        self._stats_lock = threading.RLock()

    def stats(self) -> dict[str, Any]:
        with self._stats_lock:
            return {
                "bound": self.bound,
                "server_id": self.bound_server_id,
                "session_epoch": self.bound_session_epoch,
                "accepted": self.accepted,
                "rejected": self.rejected,
                "rejections_by_reason": dict(self.rejections_by_reason),
                "sequence_gaps": self.sequence_gaps,
                "content_repeats": self.content_repeats,
                "capture_duplicates": self.capture_duplicates,
            }

    def bind_session(self, server_id: str | None, session_epoch: int) -> None:
        """Bind to a verified welcome. Resets per-session sequence state."""
        self.bound_server_id = server_id
        self.bound_session_epoch = int(session_epoch)
        self.bound = True
        self.last_observation_seq = None
        self.last_image_sha256 = None
        self.last_capture_id = None
        self.last_capture_wall_s = None
        self.last_capture_sim_s = None
        self.last_envelope_id = None
        with self._stats_lock:
            self.session_binds += 1

    def _record_rejection(self, rejection: ObservationRejection) -> None:
        with self._stats_lock:
            self.rejected += 1
            self.rejections_by_reason[rejection.reason] = \
                self.rejections_by_reason.get(rejection.reason, 0) + 1

    def _precheck(self, event: dict[str, Any], server_id: str | None
                  ) -> ObservationRejection | None:
        if not self.bound:
            return _rejection(
                SESSION_MISMATCH, "gate is not bound to a verified welcome",
                server_id=server_id, event=event)
        if server_id != self.bound_server_id:
            return _rejection(
                CROSS_SERVER,
                f"server {server_id!r} != bound {self.bound_server_id!r}",
                server_id=server_id, event=event)
        epoch = event.get("session_epoch")
        if epoch != self.bound_session_epoch:
            return _rejection(
                SESSION_MISMATCH,
                f"epoch {epoch!r} != bound {self.bound_session_epoch!r}",
                server_id=server_id, event=event)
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
        if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
            rejection = _rejection(INVALID_NUMBER, "seq invalid",
                                   server_id=server_id, event=event)
            self._record_rejection(rejection)
            return None, rejection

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
                with self._stats_lock:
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
        capture_wall = float(event["wall_time_s"])
        capture_sim = float(event["sim_time_s"])
        capture_id = capture_id_for(server_id, epoch, capture_wall, capture_sim)

        if self.last_capture_wall_s is not None:
            wall_delta = capture_wall - self.last_capture_wall_s
            sim_delta = capture_sim - (self.last_capture_sim_s or 0.0)
            if wall_delta < -self.config.max_capture_clock_regression_s or \
                    sim_delta < -self.config.capture_identity_sim_tolerance_s:
                rejection = _rejection(
                    CAPTURE_TIME_REGRESSION,
                    f"capture clock regressed (wall {wall_delta:+.6f}s, "
                    f"sim {sim_delta:+.6f}s)",
                    server_id=server_id, event=event,
                    image_sha256=image_sha, capture_id=capture_id)
                self._record_rejection(rejection)
                return None, rejection

        same_capture = (
            self.last_capture_id is not None
            and abs(capture_wall - (self.last_capture_wall_s or 0.0))
            <= self.config.capture_identity_wall_tolerance_s
            and abs(capture_sim - (self.last_capture_sim_s or 0.0))
            <= self.config.capture_identity_sim_tolerance_s)
        content_repeat = self.last_image_sha256 == image_sha
        capture_duplicate = bool(same_capture and content_repeat)
        if same_capture and not content_repeat:
            rejection = _rejection(
                CAPTURE_IDENTITY_MISMATCH,
                f"capture identity {capture_id} now has different bytes",
                server_id=server_id, event=event,
                image_sha256=image_sha, capture_id=capture_id)
            self._record_rejection(rejection)
            return None, rejection
        if content_repeat:
            with self._stats_lock:
                self.content_repeats += 1
            if self.config.reject_repeated_capture and not capture_duplicate:
                rejection = _rejection(
                    REPEATED_CAPTURE,
                    "identical image content from a previous capture",
                    server_id=server_id, event=event,
                    image_sha256=image_sha, capture_id=capture_id)
                self._record_rejection(rejection)
                return None, rejection
        if capture_duplicate:
            with self._stats_lock:
                self.capture_duplicates += 1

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
                content_repeat=content_repeat,
                capture_duplicate=capture_duplicate,
                sequence_gap=gap,
                time_tolerance_s=self.config.time_tolerance_s)
        except ObservationContractError as exc:
            rejection = _rejection(
                exc.reason, exc.detail, server_id=server_id, event=event,
                image_sha256=image_sha, capture_id=capture_id)
            self._record_rejection(rejection)
            return None, rejection

        self.last_observation_seq = seq
        self.last_image_sha256 = image_sha
        self.last_capture_id = capture_id
        self.last_capture_wall_s = capture_wall
        self.last_capture_sim_s = capture_sim
        self.last_envelope_id = envelope.envelope_id
        with self._stats_lock:
            self.accepted += 1
        return envelope, None


@dataclass(frozen=True)
class ModelObservation:
    """The atomic model-facing payload: exact RGB bytes + accepted envelope.

    Built by the connection from the same accepted event that produced the
    envelope; consumers never pair "latest" streams by hash.
    """

    envelope: ObservationEnvelope
    image_bytes: bytes
    image_width: int
    image_height: int
    image_format: str
    frame_id: str
    image_ts: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "envelope": self.envelope.to_dict(),
            "image_bytes": len(self.image_bytes),
            "image_sha256": self.envelope.image_sha256,
            "image_width": self.image_width,
            "image_height": self.image_height,
            "image_format": self.image_format,
            "frame_id": self.frame_id,
        }


@dataclass
class _PendingObservation:
    payload: ModelObservation
    received_monotonic_ns: int
    conflict: bool = False


@dataclass
class _ImageEntry:
    raw: bytes
    width: int
    height: int
    format: str
    frame_id: str
    ts: float
    received_monotonic_ns: int


def _is_finite_number(value: Any) -> bool:
    return (not isinstance(value, bool)
            and isinstance(value, (int, float))
            and math.isfinite(float(value)))


def _envelope_signature(envelope: ObservationEnvelope) -> str:
    """Metadata signature; publish wall time does not change model input."""
    data = envelope.to_dict()
    data.pop("client_publish_wall_time_s", None)
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _image_signature(entry: _ImageEntry) -> tuple[Any, ...]:
    return (sha256_bytes(entry.raw), entry.width, entry.height,
            entry.format, entry.frame_id, round(entry.ts, 9))


def _payload_image_signature(payload: ModelObservation) -> tuple[Any, ...]:
    return (payload.envelope.image_sha256, payload.image_width,
            payload.image_height, payload.image_format, payload.frame_id,
            None if payload.image_ts is None else round(payload.image_ts, 9))


def _payload_signature(payload: ModelObservation) -> tuple[Any, ...]:
    return (_envelope_signature(payload.envelope),
            *_payload_image_signature(payload))


class ObservationBinder:
    """Atomic single-owner consumption of accepted ModelObservation payloads.

    Conflict rules are sticky per observation id: an identical re-submission is
    idempotent, any competing bytes **or metadata** marks the id ambiguous and
    the first cached payload is preserved (never last-write-wins).  ``take``
    performs liveness, identity, run-generation, duplicate and capacity checks
    plus consumption under one lock.

    ``clock_domain="live"`` forbids fixtures and requires a finite image
    timestamp on the atomic payload; ``clock_domain="replay"`` explicitly
    selects recorded/fixture clocks and cannot enter live-run mode.
    """

    def __init__(self, config: ObservationGateConfig | None = None, *,
                 allow_fixture: bool = False, clock_domain: str = "live",
                 max_pending: int = 64,
                 consumed_retention_s: float = 300.0,
                 max_consumed: int = 4096) -> None:
        if clock_domain not in ("live", "replay"):
            raise ValueError(f"unknown clock domain {clock_domain!r}")
        if clock_domain == "live" and allow_fixture:
            raise ValueError("live clock domain cannot allow fixture input; "
                             "use clock_domain='replay' explicitly")
        self.config = config or ObservationGateConfig()
        self.allow_fixture = allow_fixture
        self.clock_domain = clock_domain
        self.max_pending = int(max_pending)
        self.consumed_retention_s = float(consumed_retention_s)
        self.max_consumed = int(max_consumed)
        self._lock = threading.RLock()
        self._pending: dict[str, _PendingObservation] = {}
        self._conflicts: set[str] = set()
        # Explicit-id compatibility path (strict, fixture-oriented): the image
        # names its observation; no hash-only lookup and no last-write-wins.
        self._envelopes: dict[str, ObservationEnvelope] = {}
        self._images: dict[str, _ImageEntry] = {}
        self._consumed: list[tuple[str | None, int, float, float, int]] = []
        self.bound = 0
        self.rejected = 0
        self.rejections_by_reason: dict[str, int] = {}
        self.pending_dropped = 0
        self.consumed_pruned = 0
        self.image_dropped = 0
        self.conflicts = 0

    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    def consumed_count(self) -> int:
        with self._lock:
            return len(self._consumed)

    def conflict_count(self) -> int:
        with self._lock:
            return len(self._conflicts)

    def _reject(self, reason: str, detail: str, *,
                payload: ModelObservation | None = None,
                envelope_id: str | None = None,
                now_wall_s: float, now_monotonic_ns: int
                ) -> ObservationRejection:
        with self._lock:
            self.rejected += 1
            self.rejections_by_reason[reason] = (
                self.rejections_by_reason.get(reason, 0) + 1)
        envelope = payload.envelope if payload is not None else None
        return ObservationRejection(
            reason=reason,
            detail=detail,
            server_id=envelope.server_id if envelope else None,
            session_epoch=envelope.session_epoch if envelope else None,
            observation_seq=envelope.observation_seq if envelope else None,
            receipt_wall_time_s=now_wall_s,
            receipt_monotonic_ns=now_monotonic_ns,
            image_sha256=envelope.image_sha256 if envelope else None,
            envelope_id=envelope_id or (
                envelope.envelope_id if envelope else None),
            capture_id=envelope.capture_id if envelope else None,
        )

    def _mark_conflict_locked(self, envelope_id: str) -> None:
        if envelope_id not in self._conflicts:
            self._conflicts.add(envelope_id)
            self.conflicts += 1

    def _check_cross_path_locked(
            self, envelope_id: str, envelope: ObservationEnvelope,
            image_signature: tuple[Any, ...]) -> None:
        explicit_env = self._envelopes.get(envelope_id)
        if explicit_env is not None and \
                _envelope_signature(explicit_env) != \
                _envelope_signature(envelope):
            self._mark_conflict_locked(envelope_id)
        explicit_image = self._images.get(envelope_id)
        if explicit_image is not None and \
                _image_signature(explicit_image) != image_signature:
            self._mark_conflict_locked(envelope_id)

    def _prune_consumed_locked(self, now_monotonic_ns: int,
                               now_wall_s: float) -> None:
        """Prune only entries safely older than the retention lifecycle.

        Both the local monotonic clock and the observation wall time must have
        moved beyond the retention window; a backwards clock, or a wall-fresh
        capture with a manipulated monotonic value, never frees a record.
        """
        retention_s = max(self.consumed_retention_s,
                          self.config.max_input_age_s * 2.0)
        retention_ns = int(retention_s * 1e9)
        kept = []
        for entry in self._consumed:
            capture_wall = entry[2]
            consumed_ns = entry[4]
            if now_monotonic_ns < consumed_ns or now_wall_s < capture_wall:
                kept.append(entry)
                continue
            if (now_monotonic_ns - consumed_ns > retention_ns
                    and now_wall_s - capture_wall > retention_s):
                self.consumed_pruned += 1
                continue
            kept.append(entry)
        self._consumed = kept

    def submit(self, payload: ModelObservation) -> None:
        """Buffer one atomic payload with idempotent/conflict semantics."""
        envelope = payload.envelope
        if sha256_bytes(payload.image_bytes) != envelope.image_sha256:
            raise ObservationContractError(
                IMAGE_MISMATCH, "payload bytes do not match the envelope hash")
        envelope_id = envelope.envelope_id
        signature = _payload_signature(payload)
        with self._lock:
            if envelope_id in self._conflicts:
                return
            existing = self._pending.get(envelope_id)
            if existing is not None:
                if _payload_signature(existing.payload) != signature:
                    self._mark_conflict_locked(envelope_id)
                    return
                self._check_cross_path_locked(
                    envelope_id, envelope,
                    _payload_image_signature(payload))
                return
            self._check_cross_path_locked(
                envelope_id, envelope, _payload_image_signature(payload))
            self._pending[envelope_id] = _PendingObservation(
                payload=payload, received_monotonic_ns=time.monotonic_ns())
            while len(self._pending) > self.max_pending:
                self._pending.pop(next(iter(self._pending)))
                self.pending_dropped += 1

    def submit_envelope(self, envelope: ObservationEnvelope) -> None:
        """Explicit-id compatibility: buffer an envelope by its own id."""
        envelope_id = envelope.envelope_id
        with self._lock:
            if envelope_id in self._conflicts:
                return
            existing = self._envelopes.get(envelope_id)
            if existing is not None:
                if _envelope_signature(existing) != \
                        _envelope_signature(envelope):
                    self._mark_conflict_locked(envelope_id)
                return
            pending = self._pending.get(envelope_id)
            if pending is not None and \
                    _envelope_signature(pending.payload.envelope) != \
                    _envelope_signature(envelope):
                self._mark_conflict_locked(envelope_id)
                return
            self._envelopes[envelope_id] = envelope
            while len(self._envelopes) > self.max_pending:
                self._envelopes.pop(next(iter(self._envelopes)))
                self.pending_dropped += 1

    def submit_image(self, image: Any, *, observation_id: str) -> None:
        """Explicit-id compatibility: an image must name its observation.

        A second image for the same observation id with different bytes or
        metadata marks a sticky conflict; the first image is preserved.
        """
        import numpy as np

        data = getattr(image, "data", None)
        if not isinstance(data, np.ndarray) or data.ndim < 2:
            raise ObservationContractError(MISSING_RGB, "image data is invalid")
        fmt = getattr(image, "format", None)
        fmt_name = getattr(fmt, "value", str(fmt))
        raw = np.ascontiguousarray(data).tobytes()
        entry = _ImageEntry(
            raw=raw,
            width=int(data.shape[1]),
            height=int(data.shape[0]),
            format=str(fmt_name),
            frame_id=str(getattr(image, "frame_id", "")),
            ts=float(getattr(image, "ts", 0.0)),
            received_monotonic_ns=time.monotonic_ns(),
        )
        signature = _image_signature(entry)
        with self._lock:
            if observation_id in self._conflicts:
                return
            existing = self._images.get(observation_id)
            if existing is not None:
                if _image_signature(existing) != signature:
                    self._mark_conflict_locked(observation_id)
                return
            pending = self._pending.get(observation_id)
            if pending is not None and \
                    _payload_image_signature(pending.payload) != signature:
                self._mark_conflict_locked(observation_id)
                return
            self._images[observation_id] = entry
            while len(self._images) > self.max_pending:
                self._images.pop(next(iter(self._images)))
                self.image_dropped += 1

    def _camera_frame(self, envelope: ObservationEnvelope) -> str | None:
        for link in envelope.tf:
            if link.get("frame_id") == "base_link":
                return str(link.get("child_frame_id"))
        return None

    def _is_consumed_capture_locked(
            self, envelope: ObservationEnvelope) -> bool:
        for server, epoch, wall, sim, _ in self._consumed:
            if server == envelope.server_id and \
                    epoch == envelope.session_epoch and \
                    abs(wall - envelope.capture_wall_time_s) <= \
                    self.config.capture_identity_wall_tolerance_s and \
                    abs(sim - envelope.capture_sim_time_s) <= \
                    self.config.capture_identity_sim_tolerance_s:
                return True
        return False

    def _resolve_payload_locked(
            self, envelope_id: str, now_wall_s: float,
            now_monotonic_ns: int
            ) -> tuple[ModelObservation | None, ObservationRejection | None]:
        if envelope_id in self._conflicts:
            return None, self._reject(
                AMBIGUOUS_BINDING,
                "this observation id has conflicting cached submissions",
                envelope_id=envelope_id, now_wall_s=now_wall_s,
                now_monotonic_ns=now_monotonic_ns)
        pending = self._pending.get(envelope_id)
        explicit_env = self._envelopes.get(envelope_id)
        explicit_image = self._images.get(envelope_id)
        if pending is not None:
            if explicit_env is not None and \
                    _envelope_signature(explicit_env) != \
                    _envelope_signature(pending.payload.envelope):
                self._mark_conflict_locked(envelope_id)
                return None, self._reject(
                    AMBIGUOUS_BINDING,
                    "atomic payload and explicit envelope disagree",
                    payload=pending.payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if explicit_image is not None and \
                    _image_signature(explicit_image) != \
                    _payload_image_signature(pending.payload):
                self._mark_conflict_locked(envelope_id)
                return None, self._reject(
                    AMBIGUOUS_BINDING,
                    "atomic payload and explicit image disagree",
                    payload=pending.payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            return pending.payload, None
        if explicit_env is None:
            return None, self._reject(
                UNKNOWN_ENVELOPE,
                f"no buffered payload {envelope_id!r}",
                envelope_id=envelope_id, now_wall_s=now_wall_s,
                now_monotonic_ns=now_monotonic_ns)
        if explicit_image is None:
            return None, self._reject(
                IMAGE_NOT_BOUND,
                "no image with this explicit observation id",
                envelope_id=envelope_id, now_wall_s=now_wall_s,
                now_monotonic_ns=now_monotonic_ns)
        return ModelObservation(
            envelope=explicit_env,
            image_bytes=explicit_image.raw,
            image_width=explicit_image.width,
            image_height=explicit_image.height,
            image_format=explicit_image.format,
            frame_id=explicit_image.frame_id,
            image_ts=explicit_image.ts), None

    def take(
        self,
        envelope_id: str,
        *,
        now_monotonic_ns: int,
        now_wall_s: float,
        current_server_id: str | None,
        current_session_epoch: int,
        current_run_id: str | None = None,
        current_run_generation: int | None = None,
        require_live_run: bool = False,
    ) -> tuple[ModelObservation | None, ObservationRejection | None]:
        with self._lock:
            if not _is_finite_number(now_monotonic_ns) or \
                    not _is_finite_number(now_wall_s):
                return None, self._reject(
                    NON_FINITE_CLOCK,
                    f"clock inputs are not finite (mono={now_monotonic_ns!r}, "
                    f"wall={now_wall_s!r})",
                    envelope_id=envelope_id, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            payload, rejection = self._resolve_payload_locked(
                envelope_id, now_wall_s, now_monotonic_ns)
            if rejection is not None:
                return None, rejection
            assert payload is not None
            envelope = payload.envelope
            if not (_is_finite_number(envelope.capture_wall_time_s)
                    and _is_finite_number(envelope.capture_sim_time_s)
                    and _is_finite_number(envelope.receipt_wall_time_s)
                    and _is_finite_number(envelope.receipt_monotonic_ns)):
                return None, self._reject(
                    NON_FINITE_CLOCK,
                    "envelope clocks are not finite",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if current_server_id is None or \
                    envelope.server_id != current_server_id:
                return None, self._reject(
                    CROSS_SERVER,
                    f"payload server {envelope.server_id!r} != current "
                    f"{current_server_id!r}",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if envelope.session_epoch != current_session_epoch:
                return None, self._reject(
                    SESSION_CHANGED_INPUT,
                    f"payload epoch {envelope.session_epoch} != current "
                    f"{current_session_epoch}",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if self.clock_domain == "live":
                if self.allow_fixture or envelope.backend_kind != "isaac":
                    return None, self._reject(
                        FIXTURE_BACKEND,
                        f"backend {envelope.backend_kind!r} is not live "
                        "native input",
                        payload=payload, now_wall_s=now_wall_s,
                        now_monotonic_ns=now_monotonic_ns)
                if payload.image_ts is None:
                    return None, self._reject(
                        MISSING_IMAGE_TIMESTAMP,
                        "live atomic payload requires an image timestamp",
                        payload=payload, now_wall_s=now_wall_s,
                        now_monotonic_ns=now_monotonic_ns)
            if require_live_run and self.clock_domain != "live":
                return None, self._reject(
                    REPLAY_IN_LIVE_RUN,
                    "live-run mode is not available in the replay clock domain",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if not self.allow_fixture and envelope.backend_kind != "isaac":
                return None, self._reject(
                    FIXTURE_BACKEND,
                    f"backend {envelope.backend_kind!r} is not live native input",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if require_live_run:
                if current_run_id is None or current_run_generation is None:
                    return None, self._reject(
                        RUN_CONTEXT_MISSING,
                        "live run context (run_id/generation) is required",
                        payload=payload, now_wall_s=now_wall_s,
                        now_monotonic_ns=now_monotonic_ns)
                if envelope.armed_run_id != current_run_id or \
                        envelope.armed_run_generation != current_run_generation:
                    return None, self._reject(
                        RUN_CONTEXT_MISMATCH,
                        f"payload run ({envelope.armed_run_id!r},"
                        f"{envelope.armed_run_generation!r}) != current "
                        f"({current_run_id!r},{current_run_generation!r})",
                        payload=payload, now_wall_s=now_wall_s,
                        now_monotonic_ns=now_monotonic_ns)
            if self.clock_domain == "live":
                age_mono = (float(now_monotonic_ns)
                            - float(envelope.receipt_monotonic_ns)) / 1e9
                if age_mono < -self.config.time_tolerance_s:
                    return None, self._reject(
                        MONOTONIC_CLOCK_REGRESSION,
                        f"monotonic receipt age {age_mono:.6f}s is negative",
                        payload=payload, now_wall_s=now_wall_s,
                        now_monotonic_ns=now_monotonic_ns)
                if age_mono > self.config.max_input_age_s:
                    return None, self._reject(
                        STALE_INPUT,
                        f"monotonic receipt age {age_mono:.3f}s > "
                        f"{self.config.max_input_age_s}s",
                        payload=payload, now_wall_s=now_wall_s,
                        now_monotonic_ns=now_monotonic_ns)
            age_wall = now_wall_s - envelope.capture_wall_time_s
            if age_wall < -self.config.max_clock_skew_s:
                return None, self._reject(
                    FUTURE_CAPTURE,
                    f"capture wall is {-age_wall:.3f}s in the future",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if age_wall > self.config.max_input_age_s:
                return None, self._reject(
                    STALE_INPUT,
                    f"capture age {age_wall:.3f}s > "
                    f"{self.config.max_input_age_s}s",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            self._prune_consumed_locked(now_monotonic_ns, now_wall_s)
            if self._is_consumed_capture_locked(envelope):
                return None, self._reject(
                    DUPLICATE_CONSUMPTION,
                    "this capture identity was already consumed",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if envelope.capture_duplicate:
                return None, self._reject(
                    DUPLICATE_CONSUMPTION,
                    "same capture identity was already accepted",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if sha256_bytes(payload.image_bytes) != envelope.image_sha256:
                return None, self._reject(
                    IMAGE_MISMATCH,
                    "payload bytes do not match the envelope hash",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if len(payload.image_bytes) != envelope.image_bytes or \
                    (payload.image_width, payload.image_height) != (
                        envelope.image_width, envelope.image_height):
                return None, self._reject(
                    IMAGE_MISMATCH,
                    "payload geometry does not match the envelope",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if payload.image_format != IMAGE_FORMAT:
                return None, self._reject(
                    IMAGE_FORMAT_MISMATCH,
                    f"payload format {payload.image_format!r} != {IMAGE_FORMAT!r}",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if payload.image_ts is not None:
                if not _is_finite_number(payload.image_ts):
                    return None, self._reject(
                        NON_FINITE_CLOCK, "image timestamp is not finite",
                        payload=payload, now_wall_s=now_wall_s,
                        now_monotonic_ns=now_monotonic_ns)
                if abs(payload.image_ts - envelope.capture_wall_time_s) > \
                        self.config.time_tolerance_s:
                    return None, self._reject(
                        IMAGE_TIME_MISMATCH,
                        f"image ts {payload.image_ts} != capture wall "
                        f"{envelope.capture_wall_time_s}",
                        payload=payload, now_wall_s=now_wall_s,
                        now_monotonic_ns=now_monotonic_ns)
            camera_frame = self._camera_frame(envelope)
            if camera_frame is None or payload.frame_id != camera_frame:
                return None, self._reject(
                    IMAGE_FRAME_MISMATCH,
                    f"payload frame {payload.frame_id!r} != {camera_frame!r}",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            if len(self._consumed) >= self.max_consumed:
                return None, self._reject(
                    CONSUMED_LEDGER_FULL,
                    f"consumed ledger is full ({len(self._consumed)}/"
                    f"{self.max_consumed}); no safe entry can expire yet",
                    payload=payload, now_wall_s=now_wall_s,
                    now_monotonic_ns=now_monotonic_ns)
            self._consumed.append(
                (envelope.server_id, envelope.session_epoch,
                 envelope.capture_wall_time_s, envelope.capture_sim_time_s,
                 int(now_monotonic_ns)))
            self.bound += 1
            return payload, None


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

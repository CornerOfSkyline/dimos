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

"""M3-02B REWORK-01 observation contract tests.

Covers the production gate, capture identity vs content identity, the atomic
binder (either arrival order), C02 offline replay, the committed static
capture evidence, the RGB/BGR negative counterexample, the rejection matrix,
the real connection publication path and the CBOR round-trip.

No Isaac, torch, model or hardware is imported here.
"""

from __future__ import annotations

from collections.abc import Callable
import hashlib
from itertools import pairwise
import json
from pathlib import Path
import time
from typing import Any

import numpy as np
import pytest

from dimos.core.stream import Transport
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.simulation.isaac_go2 import observation as obs, protocol

REPO_ROOT = Path(__file__).resolve().parents[4]
C02 = REPO_ROOT / "artifacts/vln_m3/m3_01c_02_dimos_isaac/run_rework02"
CAMPAIGN = C02 / "campaign_a"
KEYFRAMES = C02 / "keyframes/campaign_a"
STATIC = REPO_ROOT / "artifacts/vln_m3/m3_02b_observation_contract/run/static"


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


def _raw_frame(width: int = 4, height: int = 3,
               color: tuple[int, int, int] = (10, 20, 30)) -> bytes:
    return bytes(color) * (width * height)


def _calibration(width: int = 4, height: int = 3) -> dict[str, Any]:
    return {
        "width": width, "height": height,
        "distortion_model": "plumb_bob",
        "D": [0.0] * 5,
        "K": [1.0, 0.0, width / 2.0, 0.0, 1.0, height / 2.0, 0.0, 0.0, 1.0],
        "R": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
        "P": [1.0, 0.0, width / 2.0, 0.0, 0.0, 1.0, height / 2.0, 0.0,
              0.0, 0.0, 1.0, 0.0],
    }


def _event(
    *,
    seq: int,
    sim: float,
    wall: float,
    raw: bytes | None = None,
    width: int = 4,
    height: int = 3,
    epoch: int = 1,
    fresh: bool = True,
    stale_s: float = 0.0,
    receipt_wall: float | None = None,
    receipt_mono_ns: int | None = None,
    pose_sim: float | None = None,
    tf_ts: float | None = None,
    calibration: dict[str, Any] | None | bool = True,
    chain: tuple[bool, bool] = (True, True),
    backend_kind: str = "isaac",
    observed_rest: bool | None = False,
) -> dict[str, Any]:
    raw = raw if raw is not None else _raw_frame(width, height)
    pose_sim = sim if pose_sim is None else pose_sim
    tf_ts = sim if tf_ts is None else tf_ts
    tf = [{
        "frame_id": "odom", "child_frame_id": "base_link",
        "translation": [0.0, 0.0, 0.3], "rotation": [0.0, 0.0, 0.0, 1.0],
        "ts": tf_ts,
    }]
    if chain[1]:
        tf.append({
            "frame_id": "base_link", "child_frame_id": "front_camera_optical",
            "translation": [0.3, 0.0, 0.1],
            "rotation": [-0.5, 0.5, -0.5, 0.5], "ts": tf_ts,
        })
    if calibration is True:
        calibration = _calibration(width, height)
    elif calibration is False:
        calibration = None
    return {
        "type": "observation", "stale": False,
        "server_id": "s1", "session_epoch": epoch, "seq": seq,
        "sim_time_s": sim, "wall_time_s": wall,
        "receipt_wall_s": wall if receipt_wall is None else receipt_wall,
        "receipt_monotonic": time.monotonic(),
        "receipt_monotonic_ns": (time.monotonic_ns()
                                 if receipt_mono_ns is None else receipt_mono_ns),
        "pose": {
            "frame_id": "odom", "child_frame_id": "base_link",
            "position": [0.0, 0.0, 0.3],
            "orientation": [0.0, 0.0, 0.0, 1.0],
            "sim_time_s": pose_sim,
        },
        "tf": tf,
        "rgb": {
            "encoding": "raw_rgb8", "width": width, "height": height,
            "channels": 3, "raw": raw,
        },
        "calibration": calibration,
        "fresh": fresh, "stale_s": stale_s,
        "observed_rest": observed_rest,
        "backend_kind": backend_kind, "backend_simulated": True,
    }


def _gate(**kwargs: Any) -> obs.ObservationGate:
    return obs.ObservationGate(obs.ObservationGateConfig(**kwargs))


def _bound_gate(**kwargs: Any) -> obs.ObservationGate:
    gate = _gate(**kwargs)
    gate.bind_session("s1", 1)
    return gate


# -- C02 offline join and RGB order ------------------------------------------------


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _load_keyframe_rgb(name: str) -> np.ndarray:
    from PIL import Image as PILImage

    return np.asarray(PILImage.open(KEYFRAMES / name).convert("RGB"))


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


def _project(record: dict[str, Any], world: tuple[float, float, float]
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


FIDUCIALS = {
    "red": (3.8, -0.9, 0.5),
    "blue": (3.8, 0.0, 1.1),
    "magenta": (3.8, -0.5, 1.3),
}


def _patch_has_color(patch: np.ndarray, name: str) -> bool:
    r = patch[..., 0].astype(int)
    g = patch[..., 1].astype(int)
    b = patch[..., 2].astype(int)
    if name == "red":
        return bool(np.any((r > 140) & (r > g + 50) & (r > b + 50)))
    if name == "blue":
        return bool(np.any((b > 140) & (b > r + 50) & (b > g + 50)))
    if name == "magenta":
        return bool(np.any((r > 120) & (b > 120) & (r > g + 40)
                           & (b > g + 40)))
    raise AssertionError(name)


def _color_check(record: dict[str, Any], image: np.ndarray) -> dict[str, bool]:
    results = {}
    for name, world in FIDUCIALS.items():
        uv = _project(record, world)
        if uv is None:
            results[name] = False
            continue
        u, v = round(uv[0]), round(uv[1])
        patch = image[max(0, v - 4):v + 5, max(0, u - 4):u + 5]
        results[name] = bool(patch.size and _patch_has_color(patch, name))
    return results


def test_c02_join_is_complete_and_exact() -> None:
    server = _load_jsonl(CAMPAIGN / "server/server_observations.jsonl")
    client = _load_jsonl(CAMPAIGN / "client/images.jsonl")
    assert len(server) == len(client) == 331
    for srv, cli in zip(server, client, strict=True):
        assert srv["seq"] == cli["obs_seq"]
        assert srv["rgb_sha256"] == cli["sha256"]
        assert abs(srv["sim_time_s"] - cli["sim_time_s"]) < 1e-9
        assert abs(srv["wall_time_s"] - cli["wall_time_s"]) < 1e-6
        assert srv["fresh"] is True


def test_c02_keyframe_builds_atomic_envelope() -> None:
    image = _load_keyframe_rgb("first.png")
    raw = image.tobytes()
    sha = hashlib.sha256(raw).hexdigest()
    records = _load_jsonl(CAMPAIGN / "server/server_observations.jsonl")
    record = next(r for r in records if r["rgb_sha256"] == sha)
    assert record["seq"] == 4

    event = obs.event_from_server_record(record, raw)
    event["receipt_wall_s"] = record["wall_time_s"] + 0.01
    event["receipt_monotonic_ns"] = 12345
    envelope = obs.build_envelope(
        event, server_id="srv-c02", require_calibration=True,
        require_camera_tf=True,
        client_publish_wall_time_s=record["wall_time_s"] + 0.02)

    assert envelope.schema_version == obs.SCHEMA_VERSION
    assert envelope.server_id == "srv-c02"
    assert envelope.session_epoch == 1
    assert envelope.observation_seq == record["seq"]
    assert envelope.capture_wall_time_s == record["wall_time_s"]
    assert envelope.capture_sim_time_s == record["sim_time_s"]
    assert envelope.capture_id == obs.capture_id_for(
        "srv-c02", 1, record["wall_time_s"], record["sim_time_s"])
    assert envelope.receipt_wall_time_s == record["wall_time_s"] + 0.01
    assert envelope.receipt_monotonic_ns == 12345
    assert envelope.capture_seq is None
    assert envelope.server_publish_wall_time_s is None
    assert envelope.capture_time_source == obs.CAPTURE_TIME_SOURCE
    assert envelope.publish_time_source == obs.PUBLISH_TIME_SOURCE
    assert envelope.capture_seq_source == obs.CAPTURE_SEQ_SOURCE
    assert envelope.image_sha256 == sha
    assert envelope.image_width == 320 and envelope.image_height == 240
    assert envelope.image_format == "RGB"
    assert envelope.tf and envelope.calibration is not None
    assert envelope.health_fresh is True
    assert envelope.backend_kind == "native"
    assert envelope.backend_simulated is True
    again = obs.build_envelope(event, server_id="srv-c02",
                               require_calibration=True, require_camera_tf=True)
    assert again.envelope_id == envelope.envelope_id
    assert again.capture_id == envelope.capture_id
    assert envelope.to_dict()["capture_seq"] is None


def test_c02_keyframe_rgb_order_matches_projected_fiducials() -> None:
    image = _load_keyframe_rgb("first.png")
    raw = image.tobytes()
    sha = hashlib.sha256(raw).hexdigest()
    records = _load_jsonl(CAMPAIGN / "server/server_observations.jsonl")
    record = next(r for r in records if r["rgb_sha256"] == sha)
    positive = _color_check(record, image)
    assert all(positive.values()), positive
    # Negative counterexample: swapping R/B must break the red and blue
    # checks on the same projected pixels (magenta is R/B symmetric).
    swapped = image[..., ::-1].copy()
    negative = _color_check(record, swapped)
    assert negative["red"] is False
    assert negative["blue"] is False


# -- gate: session binding and continuity --------------------------------------


def test_gate_requires_explicit_session_binding() -> None:
    gate = _gate()
    t = time.time()
    envelope, rejection = gate.accept(_event(seq=0, sim=0.0, wall=t),
                                      server_id="s1")
    assert envelope is None and rejection is not None
    assert rejection.reason == obs.SESSION_MISMATCH
    gate.bind_session("s1", 1)
    envelope, rejection = gate.accept(_event(seq=0, sim=0.0, wall=t),
                                      server_id="s1")
    assert envelope is not None and rejection is None


def test_gate_rejects_cross_server_and_wrong_epoch() -> None:
    gate = _bound_gate()
    t = time.time()
    envelope, rejection = gate.accept(_event(seq=0, sim=0.0, wall=t),
                                      server_id="s2")
    assert envelope is None and rejection.reason == obs.CROSS_SERVER
    envelope, rejection = gate.accept(_event(seq=0, sim=0.0, wall=t, epoch=2),
                                      server_id="s1")
    assert envelope is None and rejection.reason == obs.SESSION_MISMATCH
    # Explicit re-bind is the only way to accept another server/epoch.
    gate.bind_session("s2", 2)
    envelope, rejection = gate.accept(_event(seq=0, sim=0.0, wall=t, epoch=2),
                                      server_id="s2")
    assert envelope is not None and rejection is None
    assert gate.session_binds == 2


def test_gate_accepts_contiguous_sequence_and_classifies_captures() -> None:
    gate = _bound_gate()
    t = time.time()
    e0, r0 = gate.accept(_event(seq=0, sim=0.0, wall=t), server_id="s1")
    assert e0 is not None and r0 is None

    raw1 = _raw_frame(color=(1, 2, 3))
    e1, r1 = gate.accept(_event(seq=1, sim=0.02, wall=t, raw=raw1),
                         server_id="s1")
    assert e1 is not None and r1 is None
    assert e1.content_repeat is False and e1.capture_duplicate is False

    # Same pixels, NEW capture (wall/sim advanced): a real new observation.
    e2, r2 = gate.accept(
        _event(seq=2, sim=0.04, wall=t + 0.02, raw=raw1), server_id="s1")
    assert e2 is not None and r2 is None
    assert e2.content_repeat is True
    assert e2.capture_duplicate is False
    assert e2.capture_id != e1.capture_id

    # Same capture identity, new observation seq: transport accepts (the
    # observation is fresh) but it is flagged as a duplicate capture and the
    # binder will refuse it as a new model input.
    e3, r3 = gate.accept(
        _event(seq=3, sim=0.04, wall=t + 0.02, raw=raw1), server_id="s1")
    assert e3 is not None and r3 is None
    assert e3.capture_duplicate is True
    assert e3.capture_id == e2.capture_id

    # A skipped sequence is reported as a gap, not hidden.
    e5, r5 = gate.accept(
        _event(seq=5, sim=0.10, wall=t + 0.05,
               raw=_raw_frame(color=(4, 5, 6))), server_id="s1")
    assert e5 is not None and r5 is None
    assert e5.sequence_gap == 1
    assert gate.sequence_gaps == 1
    assert gate.content_repeats == 2  # e2 content repeat + e3 duplicate capture
    assert gate.capture_duplicates == 1


def test_gate_same_capture_different_bytes_is_rejected() -> None:
    gate = _bound_gate()
    t = time.time()
    gate.accept(_event(seq=0, sim=0.0, wall=t,
                       raw=_raw_frame(color=(1, 2, 3))), server_id="s1")
    envelope, rejection = gate.accept(
        _event(seq=1, sim=0.0, wall=t, raw=_raw_frame(color=(9, 9, 9))),
        server_id="s1")
    assert envelope is None and rejection is not None
    assert rejection.reason == obs.CAPTURE_IDENTITY_MISMATCH


def test_gate_rejects_capture_clock_regression() -> None:
    gate = _bound_gate()
    t = time.time()
    gate.accept(_event(seq=0, sim=1.0, wall=t + 1.0), server_id="s1")
    envelope, rejection = gate.accept(
        _event(seq=1, sim=0.5, wall=t + 0.5,
               raw=_raw_frame(color=(4, 4, 4))), server_id="s1")
    assert envelope is None and rejection is not None
    assert rejection.reason == obs.CAPTURE_TIME_REGRESSION


def test_gate_duplicate_and_out_of_order() -> None:
    gate = _bound_gate()
    t = time.time()
    gate.accept(_event(seq=5, sim=0.1, wall=t), server_id="s1")
    envelope, rejection = gate.accept(_event(seq=5, sim=0.1, wall=t),
                                      server_id="s1")
    assert envelope is None and rejection.reason == obs.DUPLICATE_SEQ
    envelope, rejection = gate.accept(_event(seq=4, sim=0.08, wall=t),
                                      server_id="s1")
    assert envelope is None and rejection.reason == obs.OUT_OF_ORDER


# -- gate: rejection matrix ---------------------------------------------------------


@pytest.mark.parametrize("mutate,reason", [
    (lambda e: e.pop("rgb"), obs.MISSING_RGB),
    (lambda e: e.pop("pose"), obs.MISSING_POSE),
    (lambda e: e.pop("tf"), obs.MISSING_TF),
    (lambda e: e.update(fresh=False), obs.STALE_CAPTURE),
    (lambda e: e.update(stale_s=1.0), obs.STALE_CAPTURE),
    (lambda e: e.update(receipt_wall_s=e["wall_time_s"] + 5.0),
     obs.STALE_RECEIPT),
    (lambda e: e.update(wall_time_s=e["receipt_wall_s"] + 5.0),
     obs.FUTURE_CAPTURE),
    (lambda e: e["rgb"].update(raw=b"\x00" * 7), obs.IMAGE_SIZE_MISMATCH),
    (lambda e: e["calibration"].update(width=99), obs.CALIBRATION_MISMATCH),
    (lambda e: e["pose"].update(sim_time_s=99.0), obs.POSE_TIME_MISMATCH),
    (lambda e: e["tf"][0].update(ts=99.0), obs.TF_TIME_MISMATCH),
    (lambda e: e.update(tf=[e["tf"][0]]), obs.TF_CHAIN_MISSING),
    (lambda e: e.update(calibration=None), obs.MISSING_CALIBRATION),
    (lambda e: e.update(seq=-1), obs.INVALID_NUMBER),
    (lambda e: e["pose"].update(sim_time_s=float("nan")),
     obs.INVALID_NUMBER),
])
def test_gate_rejection_matrix(mutate: Callable[[dict[str, Any]], Any],
                               reason: str) -> None:
    gate = _bound_gate()
    t = time.time()
    event = _event(seq=0, sim=0.0, wall=t)
    mutate(event)
    envelope, rejection = gate.accept(
        event, server_id="s1", require_camera_tf=True)
    assert envelope is None, f"unexpected acceptance for {reason}"
    assert rejection is not None
    assert rejection.reason == reason, (rejection.reason, reason)


def test_gate_rejects_resolution_mismatch_via_config() -> None:
    gate = _bound_gate(expected_width=8, expected_height=6)
    t = time.time()
    envelope, rejection = gate.accept(
        _event(seq=0, sim=0.0, wall=t, width=4, height=3), server_id="s1")
    assert envelope is None and rejection is not None
    assert rejection.reason == obs.RESOLUTION_MISMATCH


def test_gate_requires_camera_tf_when_asked() -> None:
    gate = _bound_gate()
    t = time.time()
    envelope, rejection = gate.accept(
        _event(seq=0, sim=0.0, wall=t, chain=(True, False)),
        server_id="s1", require_camera_tf=True)
    assert envelope is None and rejection.reason == obs.TF_CHAIN_MISSING
    envelope, rejection = gate.accept(
        _event(seq=1, sim=0.02, wall=t, chain=(True, False)),
        server_id="s1", require_camera_tf=False)
    assert rejection is None and envelope is not None


def test_gate_reject_repeated_capture_config() -> None:
    gate = _bound_gate(reject_repeated_capture=True)
    t = time.time()
    gate.accept(_event(seq=0, sim=0.0, wall=t), server_id="s1")
    envelope, rejection = gate.accept(
        _event(seq=1, sim=0.02, wall=t + 0.01), server_id="s1")
    assert envelope is None and rejection is not None
    assert rejection.reason == obs.REPEATED_CAPTURE


# -- atomic payload and binder ------------------------------------------------------


def _envelope(t: float, *, seq: int = 0, sim: float = 0.0,
              raw: bytes | None = None, epoch: int = 1,
              backend_kind: str = "isaac") -> obs.ObservationEnvelope:
    gate = _gate()
    gate.bind_session("s1", epoch)
    event = _event(seq=seq, sim=sim, wall=t, raw=raw, epoch=epoch,
                   backend_kind=backend_kind)
    event["receipt_monotonic_ns"] = time.monotonic_ns()
    envelope, rejection = gate.accept(
        event, server_id="s1", require_camera_tf=True)
    assert envelope is not None and rejection is None
    return envelope

def _payload(envelope: obs.ObservationEnvelope,
             raw: bytes | None = None) -> obs.ModelObservation:
    raw = _raw_frame() if raw is None else raw
    return obs.ModelObservation(
        envelope=envelope,
        image_bytes=raw,
        image_width=envelope.image_width,
        image_height=envelope.image_height,
        image_format="RGB",
        frame_id="front_camera_optical",
        image_ts=envelope.capture_wall_time_s)


def _explicit_image(envelope: obs.ObservationEnvelope,
                    raw: bytes | None = None) -> Image:
    data = np.frombuffer(raw or _raw_frame(), dtype=np.uint8).reshape(
        envelope.image_height, envelope.image_width, 3).copy()
    return Image(data=data, format=ImageFormat.RGB,
                 frame_id="front_camera_optical",
                 ts=envelope.capture_wall_time_s)


def _capture_envelopes(count: int, t: float) -> list[obs.ObservationEnvelope]:
    gate = _gate()
    gate.bind_session("s1", 1)
    envelopes = []
    for seq in range(count):
        event = _event(seq=seq, sim=seq * 0.5, wall=t + seq * 0.5)
        envelope, rejection = gate.accept(event, server_id="s1")
        assert envelope is not None and rejection is None
        envelopes.append(envelope)
    return envelopes


def _take(binder: obs.ObservationBinder, envelope: obs.ObservationEnvelope,
          **kwargs: Any) -> tuple[Any, Any]:
    now_mono = kwargs.pop("now_monotonic_ns",
                          envelope.receipt_monotonic_ns + 1_000_000)
    now_wall = kwargs.pop("now_wall_s",
                          envelope.capture_wall_time_s + 0.01)
    return binder.take(envelope.envelope_id, now_monotonic_ns=now_mono,
                       now_wall_s=now_wall,
                       current_server_id=kwargs.pop("current_server_id", "s1"),
                       current_session_epoch=kwargs.pop(
                           "current_session_epoch", envelope.session_epoch),
                       **kwargs)


def test_binder_accepts_atomic_payload() -> None:
    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit(_payload(envelope))
    bound, rejection = _take(binder, envelope)
    assert rejection is None, rejection
    assert bound is not None
    assert bound.envelope.envelope_id == envelope.envelope_id
    assert bound.image_bytes == _raw_frame()
    assert bound.image_width == envelope.image_width
    assert bound.image_format == "RGB"
    assert bound.frame_id == "front_camera_optical"


def test_binder_explicit_identity_either_arrival_order() -> None:
    t = time.time()
    envelope = _envelope(t)
    for image_first in (True, False):
        binder = obs.ObservationBinder()
        image = Image(data=np.frombuffer(
            _raw_frame(), dtype=np.uint8).reshape(3, 4, 3).copy(),
            format=ImageFormat.RGB, frame_id="front_camera_optical",
            ts=envelope.capture_wall_time_s)
        if image_first:
            binder.submit_image(image, observation_id=envelope.envelope_id)
            binder.submit_envelope(envelope)
        else:
            binder.submit_envelope(envelope)
            binder.submit_image(image, observation_id=envelope.envelope_id)
        bound, rejection = _take(binder, envelope)
        assert rejection is None, (image_first, rejection)
        assert bound is not None
        assert bound.image_bytes == _raw_frame()


def test_binder_equal_pixels_different_captures_stay_distinct() -> None:
    t = time.time()
    gate = _gate()
    gate.bind_session("s1", 1)
    e0, _ = gate.accept(_event(seq=0, sim=0.0, wall=t), server_id="s1")
    e1, _ = gate.accept(_event(seq=1, sim=0.5, wall=t + 0.5),
                        server_id="s1")
    assert e0 is not None and e1 is not None
    assert e0.image_sha256 == e1.image_sha256
    binder = obs.ObservationBinder()
    binder.submit(_payload(e0))
    binder.submit(_payload(e1))
    assert binder.pending_count() == 2
    bound0, rej0 = _take(binder, e0)
    bound1, rej1 = _take(binder, e1, now_wall_s=t + 0.51)
    assert rej0 is None and rej1 is None
    assert bound0 is not None and bound1 is not None
    assert bound0.envelope.capture_id != bound1.envelope.capture_id


def test_binder_duplicate_consumption_and_capture_duplicate() -> None:
    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit(_payload(envelope))
    bound, rejection = _take(binder, envelope)
    assert bound is not None and rejection is None
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.DUPLICATE_CONSUMPTION

    gate = _gate()
    gate.bind_session("s1", 1)
    e0, _ = gate.accept(_event(seq=0, sim=0.0, wall=t), server_id="s1")
    e1, _ = gate.accept(_event(seq=1, sim=0.0, wall=t), server_id="s1")
    assert e0 is not None and e1 is not None and e1.capture_duplicate
    binder2 = obs.ObservationBinder()
    binder2.submit(_payload(e1))
    bound, rejection = _take(binder2, e1)
    assert bound is None and rejection.reason == obs.DUPLICATE_CONSUMPTION


def test_binder_cross_server_same_pixels_and_timestamp() -> None:
    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit(_payload(envelope))
    bound, rejection = _take(binder, envelope, current_server_id="s2")
    assert bound is None and rejection.reason == obs.CROSS_SERVER

    # Explicit-id path: an image submitted for observation A must never bind
    # observation B from another server, even with identical bytes/time.
    other_gate = _gate()
    other_gate.bind_session("s2", 1)
    other, rej = other_gate.accept(_event(seq=0, sim=0.0, wall=t),
                                   server_id="s2")
    assert other is not None and rej is None
    binder2 = obs.ObservationBinder()
    binder2.submit_image(
        Image(data=np.frombuffer(_raw_frame(), dtype=np.uint8).reshape(
            3, 4, 3).copy(), format=ImageFormat.RGB,
            frame_id="front_camera_optical", ts=t),
        observation_id=envelope.envelope_id)
    binder2.submit_envelope(other)
    bound, rejection = _take(binder2, other, current_server_id="s2")
    assert bound is None and rejection.reason == obs.IMAGE_NOT_BOUND


def test_binder_ambiguous_conflicting_payload() -> None:
    import dataclasses

    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit(_payload(envelope))
    conflicting = dataclasses.replace(envelope, image_sha256="0" * 64)
    binder.submit_envelope(conflicting)
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.AMBIGUOUS_BINDING

    # A payload whose bytes do not match its envelope hash is refused at the
    # boundary rather than buffered ambiguously.
    bad = obs.ModelObservation(
        envelope=envelope,
        image_bytes=_raw_frame(color=(9, 9, 9)),
        image_width=envelope.image_width,
        image_height=envelope.image_height,
        image_format="RGB",
        frame_id="front_camera_optical",
        image_ts=envelope.capture_wall_time_s)
    with pytest.raises(obs.ObservationContractError):
        obs.ObservationBinder().submit(bad)


def test_binder_run_generation_is_enforced() -> None:
    t = time.time()
    gate = _gate()
    gate.bind_session("s1", 1)
    envelope, rejection = gate.accept(
        _event(seq=0, sim=0.0, wall=t), server_id="s1",
        require_camera_tf=True, armed_run_id="run-1",
        armed_run_generation=3)
    assert envelope is not None and rejection is None
    binder = obs.ObservationBinder()
    binder.submit(_payload(envelope))
    bound, rejection = _take(binder, envelope, current_run_id="run-1",
                             current_run_generation=4,
                             require_live_run=True)
    assert bound is None and rejection.reason == obs.RUN_CONTEXT_MISMATCH
    bound, rejection = _take(binder, envelope, current_run_id=None,
                             current_run_generation=None,
                             require_live_run=True)
    assert bound is None and rejection.reason == obs.RUN_CONTEXT_MISSING
    bound, rejection = _take(binder, envelope, current_run_id="run-1",
                             current_run_generation=3,
                             require_live_run=True)
    assert bound is not None and rejection is None


def test_binder_nonfinite_clocks_and_timestamps() -> None:
    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit(_payload(envelope))
    bound, rejection = _take(binder, envelope, now_monotonic_ns=float("nan"))
    assert bound is None and rejection.reason == obs.NON_FINITE_CLOCK
    bound, rejection = _take(binder, envelope, now_wall_s=float("inf"))
    assert bound is None and rejection.reason == obs.NON_FINITE_CLOCK

    import dataclasses
    bad = dataclasses.replace(envelope, capture_wall_time_s=float("nan"))
    binder2 = obs.ObservationBinder()
    binder2.submit(_payload(bad))
    bound, rejection = _take(binder2, bad)
    assert bound is None and rejection.reason == obs.NON_FINITE_CLOCK

    bad_ts = _payload(envelope)
    object.__setattr__(bad_ts, "image_ts", float("nan"))
    binder3 = obs.ObservationBinder()
    binder3.submit(bad_ts)
    bound, rejection = _take(binder3, envelope)
    assert bound is None and rejection.reason == obs.NON_FINITE_CLOCK


def test_binder_capacity_and_consumed_lifecycle() -> None:
    t = time.time()
    gate = _gate()
    gate.bind_session("s1", 1)
    envelopes = []
    for seq in range(3):
        event = _event(seq=seq, sim=float(seq), wall=t + seq)
        env, rej = gate.accept(event, server_id="s1")
        assert env is not None and rej is None
        envelopes.append(env)
    binder = obs.ObservationBinder(max_pending=2)
    for env in envelopes:
        binder.submit(_payload(env))
    assert binder.pending_count() == 2
    assert binder.pending_dropped == 1

    binder2 = obs.ObservationBinder(consumed_retention_s=10.0,
                                    max_consumed=2)
    env = envelopes[0]
    binder2.submit(_payload(env))
    bound, rejection = _take(binder2, env)
    assert bound is not None and rejection is None
    assert binder2.consumed_count() == 1
    # A still-valid consumed capture cannot be re-taken.
    bound, rejection = _take(binder2, env)
    assert bound is None and rejection.reason == obs.DUPLICATE_CONSUMPTION
    # Pruning only removes entries older than the retention window.
    binder2.take(env.envelope_id, now_monotonic_ns=time.monotonic_ns(),
                 now_wall_s=env.capture_wall_time_s + 1.0,
                 current_server_id="s1", current_session_epoch=1)
    assert binder2.consumed_count() == 1


def test_binder_image_checks_on_explicit_path() -> None:
    t = time.time()
    envelope = _envelope(t)
    raw = np.frombuffer(_raw_frame(), dtype=np.uint8).reshape(3, 4, 3)
    for image, reason in (
        (Image(data=raw.copy(), format=ImageFormat.RGB,
               frame_id="wrong", ts=t), obs.IMAGE_FRAME_MISMATCH),
        (Image(data=raw.copy(), format=ImageFormat.BGR,
               frame_id="front_camera_optical", ts=t),
         obs.IMAGE_FORMAT_MISMATCH),
        (Image(data=raw.copy(), format=ImageFormat.RGB,
               frame_id="front_camera_optical", ts=0.0),
         obs.IMAGE_TIME_MISMATCH),
    ):
        binder = obs.ObservationBinder()
        binder.submit_envelope(envelope)
        binder.submit_image(image, observation_id=envelope.envelope_id)
        bound, rejection = _take(binder, envelope)
        assert bound is None and rejection.reason == reason, rejection


def test_binder_fixture_only_with_explicit_replay_mode() -> None:
    t = time.time()
    fixture = _envelope(t, seq=1, sim=0.5, backend_kind="fake")
    binder = obs.ObservationBinder()
    binder.submit(_payload(fixture))
    bound, rejection = _take(binder, fixture)
    assert bound is None and rejection.reason == obs.FIXTURE_BACKEND
    replay = obs.ObservationBinder(allow_fixture=True,
                                   clock_domain="replay")
    replay.submit(_payload(fixture))
    bound, rejection = _take(replay, fixture)
    assert bound is not None and rejection is None


def test_binder_identical_submission_is_idempotent() -> None:
    t = time.time()
    envelope = _envelope(t)
    payload = _payload(envelope)
    binder = obs.ObservationBinder()
    binder.submit(payload)
    binder.submit(payload)
    assert binder.pending_count() == 1
    assert binder.conflict_count() == 0
    bound, rejection = _take(binder, envelope)
    assert bound is not None and rejection is None


def test_binder_same_id_conflicting_metadata_is_sticky() -> None:
    import dataclasses

    t = time.time()
    envelope = _envelope(t)
    first = _payload(envelope)
    same_bytes_new_ts = dataclasses.replace(
        first, image_ts=envelope.capture_wall_time_s + 1.0)
    binder = obs.ObservationBinder()
    binder.submit(first)
    binder.submit(same_bytes_new_ts)
    assert binder.conflict_count() == 1
    # An identical re-submission must not clear the conflict.
    binder.submit(first)
    assert binder.conflict_count() == 1
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.AMBIGUOUS_BINDING

    # Envelope metadata (same id, same bytes) is also a conflict.
    other_env = dataclasses.replace(
        envelope, pose={**envelope.pose, "position": [1.0, 2.0, 3.0]})
    second = dataclasses.replace(first, envelope=other_env)
    binder2 = obs.ObservationBinder()
    binder2.submit(first)
    binder2.submit(second)
    assert binder2.conflict_count() == 1
    bound, rejection = _take(binder2, envelope)
    assert bound is None and rejection.reason == obs.AMBIGUOUS_BINDING


def test_binder_explicit_path_conflicts() -> None:
    import dataclasses

    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit_envelope(envelope)
    binder.submit_image(_explicit_image(envelope),
                        observation_id=envelope.envelope_id)
    # A competing image for the same id (different bytes) is sticky.
    binder.submit_image(_explicit_image(envelope, _raw_frame(color=(9, 9, 9))),
                        observation_id=envelope.envelope_id)
    assert binder.conflict_count() == 1
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.AMBIGUOUS_BINDING

    # Competing envelopes for the same id (different metadata).
    binder2 = obs.ObservationBinder()
    binder2.submit_envelope(envelope)
    other = dataclasses.replace(
        envelope, pose={**envelope.pose, "position": [4.0, 5.0, 6.0]})
    binder2.submit_envelope(other)
    assert binder2.conflict_count() == 1
    bound, rejection = _take(binder2, envelope)
    assert bound is None and rejection.reason == obs.AMBIGUOUS_BINDING

    # Atomic payload plus a conflicting explicit envelope.
    binder3 = obs.ObservationBinder()
    binder3.submit(_payload(envelope))
    binder3.submit_envelope(other)
    assert binder3.conflict_count() == 1
    bound, rejection = _take(binder3, envelope)
    assert bound is None and rejection.reason == obs.AMBIGUOUS_BINDING


def test_binder_live_and_replay_clock_boundaries() -> None:
    import dataclasses

    t = time.time()
    envelope = _envelope(t)
    payload = dataclasses.replace(_payload(envelope), image_ts=None)
    binder = obs.ObservationBinder()
    binder.submit(payload)
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.MISSING_IMAGE_TIMESTAMP

    fixture = _envelope(t, seq=1, sim=0.5, backend_kind="fake")
    live = obs.ObservationBinder()
    live.submit(_payload(fixture))
    bound, rejection = _take(live, fixture)
    assert bound is None and rejection.reason == obs.FIXTURE_BACKEND

    replay = obs.ObservationBinder(allow_fixture=True, clock_domain="replay")
    replay.submit(_payload(fixture))
    bound, rejection = _take(replay, fixture, current_run_id="run-1",
                             current_run_generation=1,
                             require_live_run=True)
    assert bound is None and rejection.reason == obs.REPLAY_IN_LIVE_RUN

    with pytest.raises(ValueError):
        obs.ObservationBinder(allow_fixture=True)


def test_binder_consumed_ledger_is_hard_capped() -> None:
    t = time.time()
    envelopes = _capture_envelopes(3, t)
    binder = obs.ObservationBinder(max_consumed=2,
                                   consumed_retention_s=300.0)
    for envelope in envelopes:
        binder.submit(_payload(envelope))
    first, rej0 = _take(binder, envelopes[0])
    second, rej1 = _take(binder, envelopes[1],
                         now_wall_s=envelopes[1].capture_wall_time_s + 0.01)
    assert rej0 is None and rej1 is None
    assert first is not None and second is not None
    third, rej2 = _take(binder, envelopes[2],
                        now_wall_s=envelopes[2].capture_wall_time_s + 0.01)
    assert third is None and rej2.reason == obs.CONSUMED_LEDGER_FULL
    assert binder.consumed_count() == 2


def test_binder_ledger_pressure_does_not_resurrect_consumed() -> None:
    t = time.time()
    envelopes = _capture_envelopes(3, t)
    binder = obs.ObservationBinder(max_consumed=2,
                                   consumed_retention_s=300.0)
    for envelope in envelopes:
        binder.submit(_payload(envelope))
    _take(binder, envelopes[0])
    _take(binder, envelopes[1],
          now_wall_s=envelopes[1].capture_wall_time_s + 0.01)
    _take(binder, envelopes[2],
          now_wall_s=envelopes[2].capture_wall_time_s + 0.01)
    assert binder.consumed_count() == 2
    # After capacity pressure, the two consumed captures remain blocked.
    for envelope in envelopes[:2]:
        bound, rejection = _take(
            binder, envelope,
            now_wall_s=envelope.capture_wall_time_s + 0.01)
        assert bound is None and rejection.reason == obs.DUPLICATE_CONSUMPTION

    # A manipulated-forward monotonic value cannot free a wall-fresh consumed
    # record (replay domain skips the live monotonic age check, so this
    # exercises the dual-clock prune guard directly).
    replay = obs.ObservationBinder(clock_domain="replay", max_consumed=2,
                                   consumed_retention_s=1.0)
    for envelope in envelopes:
        replay.submit(_payload(envelope))
    _take(replay, envelopes[0])
    _take(replay, envelopes[1],
          now_wall_s=envelopes[1].capture_wall_time_s + 0.01)
    bound, rejection = _take(
        replay, envelopes[2],
        now_monotonic_ns=time.monotonic_ns() + 10**12,
        now_wall_s=envelopes[2].capture_wall_time_s + 0.01)
    assert bound is None and rejection.reason == obs.CONSUMED_LEDGER_FULL
    assert replay.consumed_count() == 2


def test_binder_concurrent_take_has_one_winner() -> None:
    import threading

    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit(_payload(envelope))
    barrier = threading.Barrier(2)
    results: list[Any] = []

    def worker() -> None:
        barrier.wait(timeout=2.0)
        results.append(_take(binder, envelope))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5.0)
    assert len(results) == 2
    winners = [r for r in results if r[0] is not None]
    losers = [r for r in results if r[1] is not None]
    assert len(winners) == 1
    assert len(losers) == 1
    assert losers[0][1].reason == obs.DUPLICATE_CONSUMPTION


def test_model_observation_cbor_roundtrip_keeps_rgb_bytes() -> None:
    from dimos.protocol.encode import cbor

    t = time.time()
    envelope = _envelope(t)
    payload = _payload(envelope)
    decoded = cbor.decode(cbor.encode(payload))
    assert isinstance(decoded, obs.ModelObservation)
    assert decoded.envelope.envelope_id == envelope.envelope_id
    assert decoded.envelope.capture_id == envelope.capture_id
    assert decoded.image_bytes == payload.image_bytes
    assert decoded.image_width == envelope.image_width
    assert decoded.image_height == envelope.image_height
    assert decoded.image_format == "RGB"
    assert decoded.frame_id == "front_camera_optical"
    assert decoded.image_ts == envelope.capture_wall_time_s


# -- production connection path -----------------------------------------------------


class _CoreStub:
    server_id = "s1"
    session_epoch = 1
    capabilities = {"rgb": True, "depth": False, "imu": False, "tf": True,
                    "odometry": True, "calibration": True}
    rgb_mode = {"width": 4, "height": 3}
    run_id: str | None = None
    run_generation = 0
    ready_for_motion = True
    last_rejection: str | None = None
    connected = False

    def receipt_context(self) -> dict[str, Any]:
        return {"run_id": self.run_id, "generation": self.run_generation,
                "armed": False}

    def note_observation_rejected(self, reason: str) -> None:
        self.last_rejection = reason
        self.ready_for_motion = False

    def commit_observation(self, seq: int, receipt_monotonic_ns: int) -> bool:
        self.committed = (seq, receipt_monotonic_ns)
        self.ready_for_motion = True
        return True

    def reject_observation(self, seq: int, reason: str) -> None:
        self.last_rejection = reason
        self.ready_for_motion = False

    def status(self) -> dict[str, Any]:
        return {"connected": False}

    def link_lost(self) -> None:
        self.connected = False

    def send_stop(self) -> None:
        pass


def _connection_with_stub() -> tuple[Any, _CoreStub, dict[str, list[Any]]]:
    from dimos.simulation.isaac_go2.connection import IsaacGo2Connection

    module = IsaacGo2Connection(endpoint="unix:///tmp/m3_02b_stub.sock")
    stub = _CoreStub()
    module._core = stub  # type: ignore[assignment]
    gate = obs.ObservationGate(obs.ObservationGateConfig(
        expected_width=4, expected_height=3))
    gate.bind_session("s1", 1)
    module._observation_gate = gate  # type: ignore[assignment]
    streams: dict[str, list[Any]] = {
        "observation": [], "model_observation": [], "odom": [], "tf": [],
        "color_image": [], "camera_info": []}
    for name in streams:
        stream = getattr(module, name)
        stream.transport = _MemoryTransport()
        stream.subscribe(streams[name].append)
    return module, stub, streams


def test_production_connection_gates_before_publishing() -> None:
    module, stub, streams = _connection_with_stub()
    t = time.time()
    try:
        valid = _event(seq=0, sim=0.0, wall=t)
        module._publish_observation(valid)
        assert len(streams["observation"]) == 1
        assert len(streams["model_observation"]) == 1
        assert len(streams["color_image"]) == 1
        assert len(streams["odom"]) == 1
        envelope = streams["observation"][0]
        assert envelope.image_sha256 == hashlib.sha256(
            _raw_frame()).hexdigest()
        payload = streams["model_observation"][0]
        assert payload.envelope.envelope_id == envelope.envelope_id
        assert payload.image_bytes == _raw_frame()
        assert payload.image_ts == envelope.capture_wall_time_s

        before = {name: len(items) for name, items in streams.items()}
        invalid = _event(seq=1, sim=0.02, wall=t + 0.02)
        invalid.pop("rgb")
        module._publish_observation(invalid)
        assert stub.last_rejection == obs.MISSING_RGB
        assert stub.ready_for_motion is False
        assert {name: len(items) for name, items in streams.items()} == before
        assert module.status()["last_observation_rejection"]["reason"] == \
            obs.MISSING_RGB

        # Gap / content repeat / capture duplicate are flagged on the real
        # publication path.
        gap = _event(seq=2, sim=0.5, wall=t + 0.5,
                     raw=_raw_frame(color=(1, 1, 1)))
        module._publish_observation(gap)
        assert streams["observation"][-1].sequence_gap == 1

        repeat = _event(seq=3, sim=0.6, wall=t + 0.6,
                        raw=_raw_frame(color=(1, 1, 1)))
        module._publish_observation(repeat)
        assert streams["observation"][-1].content_repeat is True
        assert streams["observation"][-1].capture_duplicate is False

        duplicate = _event(seq=4, sim=0.6, wall=t + 0.6,
                           raw=_raw_frame(color=(1, 1, 1)))
        module._publish_observation(duplicate)
        assert streams["observation"][-1].capture_duplicate is True

        # A same-capture event with different bytes is rejected before any
        # stream publication.
        before = {name: len(items) for name, items in streams.items()}
        mismatch = _event(seq=6, sim=0.6, wall=t + 0.6,
                          raw=_raw_frame(color=(9, 9, 9)))
        module._publish_observation(mismatch)
        assert stub.last_rejection == obs.CAPTURE_IDENTITY_MISMATCH
        assert {name: len(items) for name, items in streams.items()} == before
    finally:
        module.stop()


def _wire_observation(*, seq: int, sim: float, wall: float,
                      raw: bytes | None = None, epoch: int = 1,
                      width: int = 4, height: int = 3) -> dict[str, Any]:
    raw = raw if raw is not None else _raw_frame(width, height)
    return {
        "v": protocol.PROTOCOL_VERSION, "type": "observation",
        "session_epoch": epoch, "seq": seq,
        "sim_time_s": sim, "wall_time_s": wall,
        "backend": {"kind": "isaac", "simulated": True},
        "health": {"fresh": True, "stale_s": 0.0, "observed_rest": False},
        "pose": {
            "frame_id": "odom", "child_frame_id": "base_link",
            "position": [0.0, 0.0, 0.3],
            "orientation": [0.0, 0.0, 0.0, 1.0],
            "sim_time_s": sim,
        },
        "tf": [{
            "frame_id": "odom", "child_frame_id": "base_link",
            "translation": [0.0, 0.0, 0.3],
            "rotation": [0.0, 0.0, 0.0, 1.0], "ts": sim,
        }, {
            "frame_id": "base_link", "child_frame_id": "front_camera_optical",
            "translation": [0.3, 0.0, 0.1],
            "rotation": [-0.5, 0.5, -0.5, 0.5], "ts": sim,
        }],
        "rgb": protocol.make_image(width, height, raw),
        "calibration": protocol.make_calibration(
            width, height, 1.0, 1.0, width / 2.0, height / 2.0),
    }


def _core_for_readiness(recorder: list[dict[str, Any]]) -> Any:
    from dimos.simulation.isaac_go2.connection import IsaacGo2ClientCore
    from dimos.simulation.isaac_go2.server import FAKE_CAPABILITIES

    core = IsaacGo2ClientCore(lambda message: recorder.append(message),
                              freshness_s=2.0)
    core.connected = True
    core.session_epoch = 1
    core.server_id = "s1"
    core.capabilities = dict(FAKE_CAPABILITIES)
    core.rgb_mode = protocol.make_rgb_mode(4, 3)
    core.armed = True
    core.run_id = "run-1"
    core.run_generation = 1
    return core


def test_core_readiness_commits_only_after_gate() -> None:
    from dimos.simulation.isaac_go2.connection import IsaacGo2ConnectionError

    recorder: list[dict[str, Any]] = []
    core = _core_for_readiness(recorder)
    wall = time.time()
    event = core.on_frame(_wire_observation(seq=0, sim=0.0, wall=wall),
                          now=wall, commit_ready=False)
    assert event is not None and event["candidate"] is True
    assert core.ready_for_motion is False
    with pytest.raises(IsaacGo2ConnectionError):
        core.send_velocity(0.2, 0.0, 0.0, now=wall)
    assert recorder == []

    assert core.commit_observation(event["seq"],
                                   event["receipt_monotonic_ns"]) is True
    assert core.ready_for_motion is True
    command_id = core.send_velocity(0.2, 0.0, 0.0, now=wall)
    assert command_id.startswith("cmd-")
    assert [frame["type"] for frame in recorder] == ["command"]

    # Rejection path: the candidate never refreshes readiness or freshness.
    wall2 = wall + 0.1
    event2 = core.on_frame(_wire_observation(seq=1, sim=0.1, wall=wall2),
                           now=wall2, commit_ready=False)
    assert event2 is not None
    core.reject_observation(event2["seq"], "test_reject")
    assert core.ready_for_motion is False
    with pytest.raises(IsaacGo2ConnectionError):
        core.send_velocity(0.2, 0.0, 0.0, now=wall2)
    assert len(recorder) == 1

    # A superseded candidate can never commit later.
    core3 = _core_for_readiness([])
    wall3 = time.time()
    first = core3.on_frame(_wire_observation(seq=0, sim=0.0, wall=wall3),
                           now=wall3, commit_ready=False)
    second = core3.on_frame(
        _wire_observation(seq=1, sim=0.01, wall=wall3 + 0.01),
        now=wall3 + 0.01, commit_ready=False)
    assert first is not None and second is not None
    assert core3.commit_observation(first["seq"],
                                    first["receipt_monotonic_ns"]) is False
    assert core3.ready_for_motion is False
    assert core3.commit_observation(second["seq"],
                                    second["receipt_monotonic_ns"]) is True
    assert core3.ready_for_motion is True

    # Core-rejected events keep their real identity and reason.
    stale = core3.on_frame(_wire_observation(seq=0, sim=0.0, wall=wall3),
                           now=wall3 + 1.0)
    assert stale is not None and stale["stale"] is True
    assert stale["reason"] == "out_of_order"
    assert stale["seq"] == 0
    assert stale["session_epoch"] == 1
    assert stale["server_id"] == "s1"
    assert "receipt_wall_s" in stale


def test_paused_gate_never_authorizes_motion() -> None:
    import threading

    from dimos.simulation.isaac_go2.connection import (
        IsaacGo2Connection,
        IsaacGo2ConnectionError,
    )

    recorder: list[dict[str, Any]] = []
    core = _core_for_readiness(recorder)
    module = IsaacGo2Connection(endpoint="unix:///tmp/m3_02b_paused.sock")
    module._core = core  # type: ignore[assignment]
    gate = obs.ObservationGate(obs.ObservationGateConfig(
        expected_width=4, expected_height=3))
    gate.bind_session("s1", 1)
    module._observation_gate = gate  # type: ignore[assignment]
    streams: dict[str, list[Any]] = {}
    for name in ("observation", "model_observation", "odom", "tf",
                 "color_image", "camera_info"):
        stream = getattr(module, name)
        stream.transport = _MemoryTransport()
        items: list[Any] = []
        streams[name] = items
        stream.subscribe(items.append)
    try:
        wall = time.time()
        event = core.on_frame(_wire_observation(seq=0, sim=0.0, wall=wall),
                              now=wall, commit_ready=False)
        assert event is not None and core.ready_for_motion is False

        entered = threading.Event()
        release = threading.Event()
        real_accept = gate.accept

        def paused_accept(candidate: dict[str, Any], **kwargs: Any
                          ) -> tuple[Any, Any]:
            entered.set()
            release.wait(timeout=5.0)
            bad = dict(candidate)
            bad.pop("rgb", None)
            return real_accept(bad, **kwargs)

        module._observation_gate.accept = paused_accept  # type: ignore[method-assign]
        worker = threading.Thread(
            target=module._publish_observation, args=(event,))
        worker.start()
        assert entered.wait(timeout=2.0)
        # The reader is paused inside the gate: the candidate must not
        # authorize a nonzero command.
        with pytest.raises(IsaacGo2ConnectionError):
            core.send_velocity(0.2, 0.0, 0.0, now=wall)
        assert recorder == []
        release.set()
        worker.join(timeout=5.0)
        assert not worker.is_alive()
        assert core.ready_for_motion is False
        assert recorder == []
        assert streams["observation"] == []
        assert streams["model_observation"] == []
        assert module.status()["last_observation_rejection"]["reason"] == \
            obs.MISSING_RGB

        # A valid observation through the same path commits readiness.
        module._observation_gate.accept = real_accept  # type: ignore[method-assign]
        wall2 = wall + 0.1
        event2 = core.on_frame(_wire_observation(seq=1, sim=0.1,
                                                 wall=wall2),
                               now=wall2, commit_ready=False)
        assert event2 is not None
        module._publish_observation(event2)
        assert core.ready_for_motion is True
        command_id = core.send_velocity(0.2, 0.0, 0.0, now=wall2)
        assert command_id.startswith("cmd-")
        assert [frame["type"] for frame in recorder] == ["command"]
        assert len(streams["observation"]) == 1
        assert len(streams["model_observation"]) == 1
    finally:
        module.stop()


class _AnomalyBackend:
    """Protocol-valid observations whose capture identity is inconsistent."""

    kind = "fake"
    simulated = True
    requires_fresh_rgb = True

    def __init__(self) -> None:
        from dimos.simulation.isaac_go2.server import FakeRuntimeBackend

        self._inner = FakeRuntimeBackend()
        self.snapshots = 0
        self._capture_wall = 0.0
        self._capture_sim = 0.0

    @property
    def pose(self) -> Any:
        return self._inner.pose

    @property
    def velocity(self) -> Any:
        return self._inner.velocity

    @property
    def sim_time_s(self) -> float:
        return self._inner.sim_time_s

    @property
    def capture_ready(self) -> bool:
        return True

    def apply(self, *args: Any, **kwargs: Any) -> None:
        self._inner.apply(*args, **kwargs)

    def advance(self, dt: float) -> None:
        self._inner.advance(dt)

    def stop(self) -> None:
        self._inner.stop()

    def calibration(self) -> dict[str, Any]:
        return protocol.make_calibration(64, 36, 64.0, 64.0, 32.0, 18.0)

    def rgb_snapshot(self) -> dict[str, Any]:
        self.snapshots += 1
        if self.snapshots == 1:
            self._capture_wall = time.time()
            self._capture_sim = 0.0
            color = (10, 20, 30)
        elif self.snapshots == 2:
            color = (99, 99, 99)  # same capture identity, different bytes
        else:
            self._capture_wall = time.time()
            self._capture_sim += 0.1
            color = (1, 2, 3)
        raw = bytes(color) * (64 * 36)
        return {
            "raw": raw, "width": 64, "height": 36,
            "seq": self.snapshots,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "capture_wall_s": self._capture_wall,
            "capture_sim_s": self._capture_sim,
            "stale_s": 0.0,
        }


def test_socket_anomaly_replay_through_core_gate_and_out(tmp_path: Any) -> None:
    from dimos.simulation.isaac_go2.connection import IsaacGo2Connection
    from dimos.simulation.isaac_go2.server import (
        FixtureRunAuthority,
        IsaacGo2Server,
        IsaacGo2ServerCore,
    )

    endpoint_path = tmp_path / "go2_anomaly.sock"
    endpoint = f"unix://{endpoint_path}"
    core = IsaacGo2ServerCore(
        _AnomalyBackend(), authority=FixtureRunAuthority(("run-1",)),
        server_id="s1")
    server = IsaacGo2Server(endpoint, core, tick_s=0.02, sim_rate_hz=50,
                            observation_hz=20)
    server.start_background()
    module = IsaacGo2Connection(endpoint=endpoint, ttl_s=0.5,
                                freshness_s=2.0, lease_ttl_s=2.0)
    module.cmd_vel.transport = _MemoryTransport()
    envelopes: list[Any] = []
    payloads: list[Any] = []
    for name in ("observation", "model_observation", "odom", "tf",
                 "color_image", "camera_info"):
        getattr(module, name).transport = _MemoryTransport()
    module.observation.subscribe(envelopes.append)
    module.model_observation.subscribe(payloads.append)

    def wait_for(predicate: Callable[[], bool], timeout: float = 8.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    assert wait_for(lambda: getattr(server, "_srv", None) is not None
                    and endpoint_path.exists())
    module.start()
    try:
        assert wait_for(lambda: len(envelopes) >= 1)
        assert wait_for(lambda: module.status()["observation_gate"][
            "rejections_by_reason"].get(
                obs.CAPTURE_IDENTITY_MISMATCH, 0) >= 1)
        assert wait_for(lambda: len(envelopes) >= 2)
        status = module.status()
        rejection = status["last_observation_rejection"]
        assert rejection["reason"] == obs.CAPTURE_IDENTITY_MISMATCH
        assert rejection["server_id"] == "s1"
        assert rejection["session_epoch"] == 1
        assert rejection["observation_seq"] == 1
        # The rejected wire observation never reached any Out stream.
        assert all(env.observation_seq != 1 for env in envelopes)
        assert all(payload.envelope.observation_seq != 1 for payload in payloads)
        assert len(envelopes) == len(payloads)
    finally:
        module.stop()
        assert server.shutdown() == []


# -- committed static evidence re-verification --------------------------------------


def test_static_capture_evidence_is_consistent_and_color_checked() -> None:
    session = json.loads((STATIC / "session.json").read_text())
    capture = json.loads((STATIC / "client/static_capture.json").read_text())
    envelopes = _load_jsonl(STATIC / "client/envelopes.jsonl")
    joins = _load_jsonl(STATIC / "client/camera_seq_join.jsonl")
    steps = _load_jsonl(STATIC / "server/server_steps.jsonl")
    server_obs = _load_jsonl(STATIC / "server/server_observations.jsonl")
    assert session["status"] == "PASS"
    assert session["server_exit"] == 0 and session["socket_removed"]
    assert capture["commands_sent"] == 0
    assert capture["nonzero_commands_sent"] == 0
    assert not capture["armed"] and not capture["renewed"] and not capture["stopped"]
    assert capture["envelopes_accepted"] == session["max_observations"] == 40
    assert capture["rejections"] == 0
    assert len(envelopes) == len(joins) == 40
    # The preserved run predates the sent-frame audit; record, do not invent.
    assert capture.get("frame_types_sent") is None
    assert all(e["capture_seq"] is None for e in envelopes)
    assert all(e["server_publish_wall_time_s"] is None for e in envelopes)
    capture_ids = {
        obs.capture_id_for(e["server_id"], e["session_epoch"],
                           e["capture_wall_time_s"], e["capture_sim_time_s"])
        for e in envelopes}
    assert len(capture_ids) == 40
    assert all(a["capture_sim_time_s"] <= b["capture_sim_time_s"]
               for a, b in pairwise(envelopes))

    # Actual exact joins, recomputed (not just the committed join label).
    obs_by_seq = {int(r["seq"]): r for r in server_obs}
    steps_by_key = {
        (round(float(s["camera_capture_wall_s"]), 6),
         round(float(s["camera_capture_sim_s"]), 9),
         s["camera_sha256"]): s for s in steps}
    join_by_seq = {int(j["observation_seq"]): j for j in joins}
    for env in envelopes:
        seq = int(env["observation_seq"])
        rec = obs_by_seq[seq]
        assert rec["rgb_sha256"] == env["image_sha256"]
        assert abs(float(rec["sim_time_s"]) - float(env["capture_sim_time_s"])) < 1e-9
        assert abs(float(rec["wall_time_s"]) - float(env["capture_wall_time_s"])) < 1e-6
        assert bool(rec["fresh"]) is True
        key = (round(float(env["capture_wall_time_s"]), 6),
               round(float(env["capture_sim_time_s"]), 9),
               env["image_sha256"])
        assert key in steps_by_key
        assert join_by_seq[seq]["join"] == "exact_capture_time_and_sha256"
        assert join_by_seq[seq]["server_camera_seq"] == \
            steps_by_key[key]["camera_seq"]
    # Required evidence fields must exist; never default a missing command to 0.
    assert all("applied_command" in step for step in steps)
    nonzero = [s for s in steps
               if any(abs(float(v)) > 0 for v in s["applied_command"])]
    assert nonzero == []

    # Positive and negative color checks on the committed raw frames; every
    # required marker/negative check must actually be visible.
    assert len(capture["color_checks"]) == 3
    for item in capture["color_checks"]:
        checks = item["checks"]
        for name in ("red", "blue", "magenta"):
            assert checks[name]["visible"] is True, (item, name)
            assert checks[name]["dominant"] is True, (item, name)
        seq = int(item["observation_seq"])
        env = next(e for e in envelopes
                   if int(e["observation_seq"]) == seq)
        record = {"pose": env["pose"], "tf": env["tf"],
                  "calibration": env["calibration"]}
        # The preserved run predates the tool's negative field; recompute it
        # and require the markers to be actually visible before asserting the
        # swap failure (an invisible marker cannot prove the gate).
        for name in ("red", "blue", "magenta"):
            uv = _project(record, FIDUCIALS[name])
            assert uv is not None, (seq, name)
            u, v = round(uv[0]), round(uv[1])
            assert 0 <= u < env["image_width"], (seq, name)
            assert 0 <= v < env["image_height"], (seq, name)
        raw = (STATIC / "client/frames" /
               f"frame_{seq:06d}.rgb").read_bytes()
        image = np.frombuffer(raw, dtype=np.uint8).reshape(
            env["image_height"], env["image_width"], 3)
        positive = _color_check(record, image)
        assert all(positive.values()), (seq, positive)
        swapped = image[..., ::-1].copy()
        negative = _color_check(record, swapped)
        assert negative["red"] is False and negative["blue"] is False


# -- CBOR ---------------------------------------------------------------------------


def test_envelope_cbor_roundtrip_crosses_worker_boundary() -> None:
    from dimos.protocol.encode import cbor

    t = time.time()
    envelope = _envelope(t)
    encoded = cbor.encode(envelope)
    decoded = cbor.decode(encoded)
    assert isinstance(decoded, obs.ObservationEnvelope)
    assert decoded.envelope_id == envelope.envelope_id
    assert decoded.capture_id == envelope.capture_id
    assert decoded.image_sha256 == envelope.image_sha256
    assert decoded.pose == envelope.pose
    assert decoded.tf == envelope.tf
    assert decoded.capture_seq is None
    assert len(encoded) < 10_000

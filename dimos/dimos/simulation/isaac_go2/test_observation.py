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
from dimos.simulation.isaac_go2 import observation as obs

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


# -- binder -------------------------------------------------------------------------


def _envelope(t: float, *, seq: int = 0, sim: float = 0.0,
              raw: bytes | None = None, epoch: int = 1,
              backend_kind: str = "isaac") -> obs.ObservationEnvelope:
    gate = _gate()
    gate.bind_session("s1", epoch)
    event = _event(seq=seq, sim=sim, wall=t, raw=raw,
                   epoch=epoch, backend_kind=backend_kind)
    event["receipt_monotonic_ns"] = time.monotonic_ns()
    envelope, rejection = gate.accept(
        event, server_id="s1", require_camera_tf=True)
    assert envelope is not None and rejection is None
    return envelope


def _image_for(envelope: obs.ObservationEnvelope,
               raw: bytes | None = None) -> Image:
    data = np.frombuffer(raw or _raw_frame(), dtype=np.uint8).reshape(
        envelope.image_height, envelope.image_width, 3)
    return Image(data=data.copy(), format=ImageFormat.RGB,
                 frame_id="front_camera_optical",
                 ts=envelope.capture_wall_time_s)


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


def test_binder_accepts_either_arrival_order() -> None:
    t = time.time()
    envelope = _envelope(t)
    for image_first in (True, False):
        binder = obs.ObservationBinder()
        if image_first:
            binder.submit_image(_image_for(envelope))
            binder.submit_envelope(envelope)
        else:
            binder.submit_envelope(envelope)
            binder.submit_image(_image_for(envelope))
        bound, rejection = _take(binder, envelope)
        assert rejection is None, (image_first, rejection)
        assert bound is not None
        assert bound.envelope.envelope_id == envelope.envelope_id
        assert bound.image_bytes == _raw_frame()
        assert bound.image_width == envelope.image_width
        assert bound.image_format == "RGB"
        assert bound.frame_id == "front_camera_optical"


def test_binder_rejects_duplicate_consumption_and_capture_duplicate() -> None:
    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit_image(_image_for(envelope))
    binder.submit_envelope(envelope)
    bound, rejection = _take(binder, envelope)
    assert bound is not None and rejection is None
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.DUPLICATE_CONSUMPTION

    # Same capture identity, newer observation seq: the transport envelope is
    # flagged capture_duplicate and the binder refuses it as model input.
    gate = _gate()
    gate.bind_session("s1", 1)
    e0, _ = gate.accept(_event(seq=0, sim=0.0, wall=t), server_id="s1")
    e1, _ = gate.accept(_event(seq=1, sim=0.0, wall=t), server_id="s1")
    assert e0 is not None and e1 is not None and e1.capture_duplicate
    binder2 = obs.ObservationBinder()
    binder2.submit_image(_image_for(e1))
    binder2.submit_envelope(e1)
    bound, rejection = _take(binder2, e1)
    assert bound is None and rejection.reason == obs.DUPLICATE_CONSUMPTION


def test_binder_allows_same_content_from_new_capture() -> None:
    t = time.time()
    gate = _gate()
    gate.bind_session("s1", 1)
    e0, _ = gate.accept(_event(seq=0, sim=0.0, wall=t), server_id="s1")
    e1, _ = gate.accept(_event(seq=1, sim=0.5, wall=t + 0.5),
                        server_id="s1")
    assert e0 is not None and e1 is not None
    assert e1.content_repeat is True and e1.capture_duplicate is False
    binder = obs.ObservationBinder()
    binder.submit_image(_image_for(e1))
    binder.submit_envelope(e1)
    bound, rejection = _take(binder, e1)
    assert bound is not None and rejection is None


def test_binder_rejects_unbound_and_mismatched_images() -> None:
    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit_envelope(envelope)
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.IMAGE_NOT_BOUND

    raw = np.frombuffer(_raw_frame(), dtype=np.uint8).reshape(3, 4, 3)
    bad_frame = Image(data=raw.copy(), format=ImageFormat.RGB,
                      frame_id="wrong", ts=envelope.capture_wall_time_s)
    binder = obs.ObservationBinder()
    binder.submit_envelope(envelope)
    binder.submit_image(bad_frame)
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.IMAGE_FRAME_MISMATCH

    wrong_ts = Image(data=raw.copy(), format=ImageFormat.RGB,
                     frame_id="front_camera_optical", ts=0.0)
    binder = obs.ObservationBinder()
    binder.submit_envelope(envelope)
    binder.submit_image(wrong_ts)
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.IMAGE_TIME_MISMATCH

    bgr = Image(data=raw.copy(), format=ImageFormat.BGR,
                frame_id="front_camera_optical",
                ts=envelope.capture_wall_time_s)
    binder = obs.ObservationBinder()
    binder.submit_envelope(envelope)
    binder.submit_image(bgr)
    bound, rejection = _take(binder, envelope)
    assert bound is None and rejection.reason == obs.IMAGE_FORMAT_MISMATCH


def test_binder_rejects_wrong_session_server_fixture_and_stale() -> None:
    t = time.time()
    envelope = _envelope(t)
    binder = obs.ObservationBinder()
    binder.submit_image(_image_for(envelope))
    binder.submit_envelope(envelope)
    bound, rejection = _take(binder, envelope, current_server_id="s2")
    assert bound is None and rejection.reason == obs.CROSS_SERVER
    bound, rejection = _take(binder, envelope, current_session_epoch=2)
    assert bound is None and rejection.reason == obs.SESSION_CHANGED_INPUT
    bound, rejection = _take(
        binder, envelope,
        now_monotonic_ns=envelope.receipt_monotonic_ns + 5_000_000_000)
    assert bound is None and rejection.reason == obs.STALE_INPUT
    bound, rejection = _take(
        binder, envelope,
        now_monotonic_ns=envelope.receipt_monotonic_ns - 1_000_000)
    assert bound is None and rejection.reason == obs.MONOTONIC_CLOCK_REGRESSION
    bound, rejection = _take(
        binder, envelope,
        now_wall_s=envelope.capture_wall_time_s + 5.0)
    assert bound is None and rejection.reason == obs.STALE_INPUT

    fixture = _envelope(t, seq=1, sim=0.5, backend_kind="fake")
    binder2 = obs.ObservationBinder()
    binder2.submit_image(_image_for(fixture))
    binder2.submit_envelope(fixture)
    bound, rejection = _take(binder2, fixture)
    assert bound is None and rejection.reason == obs.FIXTURE_BACKEND
    allowed = obs.ObservationBinder(allow_fixture=True)
    allowed.submit_image(_image_for(fixture))
    allowed.submit_envelope(fixture)
    bound, rejection = _take(allowed, fixture)
    assert bound is not None and rejection is None


def test_binder_unknown_envelope_records_identity() -> None:
    binder = obs.ObservationBinder()
    bound, rejection = binder.take(
        "missing", now_monotonic_ns=time.monotonic_ns(),
        now_wall_s=time.time(), current_server_id="s1",
        current_session_epoch=1)
    assert bound is None and rejection is not None
    assert rejection.reason == obs.UNKNOWN_ENVELOPE
    assert rejection.envelope_id == "missing"


def test_binder_run_context() -> None:
    t = time.time()
    gate = _gate()
    gate.bind_session("s1", 1)
    event = _event(seq=0, sim=0.0, wall=t)
    envelope, rejection = gate.accept(
        event, server_id="s1", require_camera_tf=True,
        armed_run_id="run-1", armed_run_generation=3)
    assert envelope is not None and rejection is None
    binder = obs.ObservationBinder()
    binder.submit_image(_image_for(envelope))
    binder.submit_envelope(envelope)
    bound, rejection = _take(binder, envelope, run_id="run-2",
                             require_run_context=True)
    assert bound is None and rejection.reason == obs.RUN_CONTEXT_MISMATCH
    bound, rejection = _take(binder, envelope, run_id="run-1",
                             require_run_context=True)
    assert bound is not None and rejection is None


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
        "observation": [], "odom": [], "tf": [], "color_image": [],
        "camera_info": []}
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
        assert len(streams["color_image"]) == 1
        assert len(streams["odom"]) == 1
        envelope = streams["observation"][0]
        assert envelope.image_sha256 == hashlib.sha256(
            _raw_frame()).hexdigest()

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


def test_socket_connection_rejects_and_flags_on_production_path(
        tmp_path: Any) -> None:
    from dimos.simulation.isaac_go2.connection import IsaacGo2Connection
    from dimos.simulation.isaac_go2.server import (
        FakeRuntimeBackend,
        FixtureRunAuthority,
        IsaacGo2Server,
        IsaacGo2ServerCore,
    )

    endpoint_path = tmp_path / "go2.sock"
    endpoint = f"unix://{endpoint_path}"
    core = IsaacGo2ServerCore(
        FakeRuntimeBackend(), authority=FixtureRunAuthority(("run-1",)),
        server_id="s1")
    server = IsaacGo2Server(endpoint, core, tick_s=0.02, sim_rate_hz=50,
                            observation_hz=20)
    server.start_background()
    module = IsaacGo2Connection(endpoint=endpoint, ttl_s=0.5,
                                freshness_s=2.0, lease_ttl_s=2.0)
    module.cmd_vel.transport = _MemoryTransport()
    envelopes: list[obs.ObservationEnvelope] = []
    for name in ("observation", "odom", "tf", "color_image", "camera_info"):
        getattr(module, name).transport = _MemoryTransport()
    module.observation.subscribe(envelopes.append)

    def wait_for(predicate: Callable[[], bool], timeout: float = 6.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def crafted(seq: int, sim: float, wall: float,
                raw: bytes | None = None) -> dict[str, Any]:
        return _event(seq=seq, sim=sim, wall=wall, raw=raw,
                      width=64, height=36, backend_kind="fake")

    assert wait_for(lambda: getattr(server, "_srv", None) is not None
                    and endpoint_path.exists())
    module.start()
    try:
        assert wait_for(lambda: bool(envelopes))
        module._publish_observation(crafted(
            10_000, 100.0, time.time(),
            _raw_frame(64, 36, (1, 2, 3))))
        assert envelopes[-1].observation_seq == 10_000
        assert envelopes[-1].sequence_gap > 0

        before = len(envelopes)
        invalid = crafted(10_001, 100.1, time.time(),
                          _raw_frame(64, 36, (1, 2, 3)))
        invalid.pop("rgb")
        module._publish_observation(invalid)
        assert len(envelopes) == before
        status = module.status()
        assert status["observation_gate"]["rejections_by_reason"].get(
            obs.MISSING_RGB, 0) >= 1
        assert status["observation_gate"]["rejected"] >= 1

        module._publish_observation(crafted(
            10_002, 100.2, time.time() + 0.01,
            _raw_frame(64, 36, (1, 2, 3))))
        assert envelopes[-1].content_repeat is True
        assert envelopes[-1].capture_duplicate is False

        module._publish_observation(crafted(
            10_003, 100.2, time.time() + 0.01,
            _raw_frame(64, 36, (1, 2, 3))))
        assert envelopes[-1].capture_duplicate is True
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
    assert session["status"] == "PASS"
    assert session["server_exit"] == 0 and session["socket_removed"]
    assert capture["commands_sent"] == 0
    assert capture["nonzero_commands_sent"] == 0
    assert not capture["armed"] and not capture["renewed"] and not capture["stopped"]
    assert capture["envelopes_accepted"] == session["max_observations"] == 40
    assert capture["rejections"] == 0
    assert len(envelopes) == len(joins) == 40
    assert all(e["capture_seq"] is None for e in envelopes)
    assert all(e["server_publish_wall_time_s"] is None for e in envelopes)
    capture_ids = {
        obs.capture_id_for(e["server_id"], e["session_epoch"],
                           e["capture_wall_time_s"], e["capture_sim_time_s"])
        for e in envelopes}
    assert len(capture_ids) == 40
    assert all(a["capture_sim_time_s"] <= b["capture_sim_time_s"]
               for a, b in pairwise(envelopes))
    assert all(j["join"] == "exact_capture_time_and_sha256" for j in joins)
    assert all(j["server_camera_seq"] is not None for j in joins)
    nonzero = [s for s in steps
               if any(abs(float(v)) > 0 for v in
                      (s.get("applied_command") or [0, 0, 0]))]
    assert nonzero == []
    # Positive and negative color checks on the committed raw frames.
    checks = {c["observation_seq"]: c["checks"]
              for c in capture["color_checks"]}
    for envelope in envelopes:
        if envelope["observation_seq"] not in checks:
            continue
        raw = (STATIC / "client/frames" /
               f"frame_{envelope['observation_seq']:06d}.rgb").read_bytes()
        image = np.frombuffer(raw, dtype=np.uint8).reshape(
            envelope["image_height"], envelope["image_width"], 3)
        record = {"pose": envelope["pose"], "tf": envelope["tf"],
                  "calibration": envelope["calibration"]}
        positive = _color_check(record, image)
        assert all(positive.values()), (envelope["observation_seq"], positive)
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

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

"""M3-02B observation contract tests.

Covers the atomic envelope, the C02 offline join, the rejection matrix, the
input gate, and the RGB channel order.  No Isaac, torch, model or hardware is
imported here; the C02 data is read from the committed evidence tree.
"""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
from pathlib import Path
import time
from typing import Any

import numpy as np
import pytest

from dimos.core.stream import Transport
from dimos.simulation.isaac_go2 import observation as obs

REPO_ROOT = Path(__file__).resolve().parents[4]
C02 = REPO_ROOT / "artifacts/vln_m3/m3_01c_02_dimos_isaac/run_rework02"
CAMPAIGN = C02 / "campaign_a"
KEYFRAMES = C02 / "keyframes/campaign_a"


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
        "receipt_monotonic_ns": time.monotonic_ns(),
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
    assert record["seq"] == 4  # the committed "first" keyframe is capture 4

    event = obs.event_from_server_record(record, raw)
    event["receipt_wall_s"] = record["wall_time_s"] + 0.01
    event["receipt_monotonic_ns"] = 12345
    envelope = obs.build_envelope(
        event, server_id="srv-c02", require_calibration=True,
        require_camera_tf=True, client_publish_wall_time_s=record["wall_time_s"] + 0.02)

    assert envelope.schema_version == obs.SCHEMA_VERSION
    assert envelope.server_id == "srv-c02"
    assert envelope.session_epoch == 1
    assert envelope.observation_seq == record["seq"]
    assert envelope.capture_wall_time_s == record["wall_time_s"]
    assert envelope.capture_sim_time_s == record["sim_time_s"]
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
    # Deterministic identity.
    again = obs.build_envelope(event, server_id="srv-c02",
                               require_calibration=True, require_camera_tf=True)
    assert again.envelope_id == envelope.envelope_id
    assert envelope.to_dict()["capture_seq"] is None


def test_c02_keyframe_rgb_order_matches_projected_fiducials() -> None:
    image = _load_keyframe_rgb("first.png")
    raw = image.tobytes()
    sha = hashlib.sha256(raw).hexdigest()
    records = _load_jsonl(CAMPAIGN / "server/server_observations.jsonl")
    record = next(r for r in records if r["rgb_sha256"] == sha)

    # The keyframe PNG's decoded RGB bytes hash equal the wire RGB sha, so the
    # pixels below are the exact bytes the model would receive.
    for name, world in FIDUCIALS.items():
        uv = _project(record, world)
        assert uv is not None, name
        u, v = round(uv[0]), round(uv[1])
        patch = image[max(0, v - 4):v + 5, max(0, u - 4):u + 5]
        assert patch.size, name
        assert _patch_has_color(patch, name), (
            f"{name} marker not dominant at ({u},{v}); patch sample "
            f"{patch.reshape(-1, 3)[patch.shape[0] * patch.shape[1] // 2]}")


# -- gate: happy path and continuity ----------------------------------------------


def test_gate_accepts_contiguous_sequence_and_flags_repeat() -> None:
    gate = _gate()
    t = time.time()
    e0, r0 = gate.accept(_event(seq=0, sim=0.0, wall=t), server_id="s1")
    assert e0 is not None and r0 is None
    assert e0.capture_repeat is False and e0.sequence_gap == 0

    raw1 = _raw_frame(color=(1, 2, 3))
    e1, r1 = gate.accept(_event(seq=1, sim=0.02, wall=t, raw=raw1),
                         server_id="s1")
    assert e1 is not None and r1 is None

    # Same bytes, new observation seq: legitimate camera/control rate
    # mismatch; flagged, not silently treated as independent.
    e2, r2 = gate.accept(_event(seq=2, sim=0.04, wall=t, raw=raw1),
                         server_id="s1")
    assert e2 is not None and r2 is None
    assert e2.capture_repeat is True
    assert gate.repeated_captures == 1

    # A skipped observation seq is reported as a gap, not hidden.
    e4, r4 = gate.accept(_event(seq=4, sim=0.08, wall=t,
                                raw=_raw_frame(color=(4, 5, 6))),
                         server_id="s1")
    assert e4 is not None and r4 is None
    assert e4.sequence_gap == 1
    assert gate.sequence_gaps == 1
    assert gate.accepted == 4 and gate.rejected == 0


def test_gate_rejects_duplicate_and_out_of_order() -> None:
    gate = _gate()
    t = time.time()
    gate.accept(_event(seq=5, sim=0.1, wall=t), server_id="s1")
    e, r = gate.accept(_event(seq=5, sim=0.1, wall=t), server_id="s1")
    assert e is None and r is not None and r.reason == obs.DUPLICATE_SEQ
    e, r = gate.accept(_event(seq=4, sim=0.08, wall=t), server_id="s1")
    assert e is None and r is not None and r.reason == obs.OUT_OF_ORDER


def test_gate_rejects_cross_session_and_resets_on_new_epoch() -> None:
    gate = _gate()
    t = time.time()
    e1, _ = gate.accept(_event(seq=9, sim=0.9, wall=t, epoch=2),
                        server_id="s1")
    assert e1 is not None
    e, r = gate.accept(_event(seq=10, sim=0.92, wall=t, epoch=1),
                       server_id="s1")
    assert e is None and r is not None and r.reason == obs.CROSS_SESSION_OLD
    # New epoch starts a new sequence; the old seq state must not leak.
    e3, r3 = gate.accept(_event(seq=0, sim=0.0, wall=t, epoch=3),
                         server_id="s1")
    assert e3 is not None and r3 is None
    assert e3.session_epoch == 3
    assert gate.session_resets == 1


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
    gate = _gate()
    t = time.time()
    event = _event(seq=0, sim=0.0, wall=t)
    mutate(event)
    envelope, rejection = gate.accept(
        event, server_id="s1", require_camera_tf=True)
    assert envelope is None, f"unexpected acceptance for {reason}"
    assert rejection is not None
    assert rejection.reason == reason, (rejection.reason, reason)


def test_gate_rejects_resolution_mismatch_via_config() -> None:
    gate = _gate(expected_width=8, expected_height=6)
    t = time.time()
    envelope, rejection = gate.accept(
        _event(seq=0, sim=0.0, wall=t, width=4, height=3), server_id="s1")
    assert envelope is None and rejection is not None
    assert rejection.reason == obs.RESOLUTION_MISMATCH


def test_gate_requires_camera_tf_when_asked() -> None:
    gate = _gate()
    t = time.time()
    envelope, rejection = gate.accept(
        _event(seq=0, sim=0.0, wall=t, chain=(True, False)),
        server_id="s1", require_camera_tf=True)
    assert envelope is None and rejection is not None
    assert rejection.reason == obs.TF_CHAIN_MISSING
    # The same event is acceptable when the caller does not require the
    # camera link (the fake backend has no camera TF).
    envelope, rejection = gate.accept(
        _event(seq=1, sim=0.02, wall=t, chain=(True, False)),
        server_id="s1", require_camera_tf=False)
    assert rejection is None and envelope is not None


def test_gate_reject_repeated_capture_config() -> None:
    gate = _gate(reject_repeated_capture=True)
    t = time.time()
    gate.accept(_event(seq=0, sim=0.0, wall=t), server_id="s1")
    envelope, rejection = gate.accept(
        _event(seq=1, sim=0.02, wall=t), server_id="s1")
    assert envelope is None and rejection is not None
    assert rejection.reason == obs.REPEATED_CAPTURE


# -- input gate ---------------------------------------------------------------------


def _envelope(t: float) -> obs.ObservationEnvelope:
    gate = _gate()
    envelope, rejection = gate.accept(
        _event(seq=0, sim=0.0, wall=t), server_id="s1")
    assert envelope is not None and rejection is None
    return envelope


def test_input_gate_accepts_fresh_bound_image() -> None:
    t = time.time()
    gate = _gate()
    envelope = _envelope(t)
    rejection = gate.accept_for_model_input(
        envelope, now_monotonic_ns=time.monotonic_ns(), now_wall_s=t + 0.1,
        image_bound=True)
    assert rejection is None


def test_input_gate_rejects_stale_repeat_unbound_and_session_change() -> None:
    t = time.time()
    gate = _gate()
    envelope = _envelope(t)
    rejection = gate.accept_for_model_input(
        envelope, now_monotonic_ns=time.monotonic_ns(), now_wall_s=t + 5.0,
        image_bound=True)
    assert rejection is not None and rejection.reason == obs.STALE_INPUT

    rejection = gate.accept_for_model_input(
        envelope, now_monotonic_ns=time.monotonic_ns(), now_wall_s=t + 0.1,
        image_bound=False)
    assert rejection is not None and rejection.reason == obs.IMAGE_NOT_BOUND

    rejection = gate.accept_for_model_input(
        envelope, now_monotonic_ns=time.monotonic_ns(), now_wall_s=t + 0.1,
        image_bound=True, current_session_epoch=99)
    assert rejection is not None and rejection.reason == obs.SESSION_CHANGED_INPUT

    repeated_gate = _gate(allow_repeated_capture_input=False)
    e0, _ = repeated_gate.accept(_event(seq=0, sim=0.0, wall=t),
                                 server_id="s1")
    e1, _ = repeated_gate.accept(_event(seq=1, sim=0.02, wall=t),
                                 server_id="s1")
    assert e0 is not None and e1 is not None and e1.capture_repeat
    rejection = repeated_gate.accept_for_model_input(
        e1, now_monotonic_ns=time.monotonic_ns(), now_wall_s=t + 0.01,
        image_bound=True)
    assert rejection is not None
    assert rejection.reason == obs.REPEATED_CAPTURE_INPUT


# -- connection publishes the atomic envelope --------------------------------------


def _wait_for(predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_connection_publishes_envelope_with_bound_hash(tmp_path: Any) -> None:
    from dimos.simulation.isaac_go2.connection import IsaacGo2Connection
    from dimos.simulation.isaac_go2.server import (
        FakeRuntimeBackend,
        FixtureRunAuthority,
        IsaacGo2Server,
        IsaacGo2ServerCore,
    )

    path = str(tmp_path / "go2.sock")
    endpoint = f"unix://{path}"
    core = IsaacGo2ServerCore(
        FakeRuntimeBackend(), authority=FixtureRunAuthority(("run-1",)),
        server_id="s1")
    server = IsaacGo2Server(endpoint, core, tick_s=0.02, sim_rate_hz=50,
                            observation_hz=20)
    server.start_background()
    assert _wait_for(lambda: getattr(server, "_srv", None) is not None)
    module = IsaacGo2Connection(endpoint=endpoint, ttl_s=0.5,
                                freshness_s=2.0, lease_ttl_s=2.0)
    module.cmd_vel.transport = _MemoryTransport()
    envelopes: list[obs.ObservationEnvelope] = []
    images: list[Any] = []
    module.observation.transport = _MemoryTransport()
    module.observation.subscribe(envelopes.append)
    module.color_image.subscribe(images.append)
    module.start()
    try:
        assert _wait_for(lambda: bool(envelopes) and bool(images))
        envelope = envelopes[-1]
        image = images[-1]
        assert envelope.image_sha256 == hashlib.sha256(
            image.data.tobytes()).hexdigest()
        assert envelope.image_width == image.data.shape[1]
        assert envelope.image_height == image.data.shape[0]
        assert envelope.server_id == "s1"
        assert envelope.session_epoch == 1
        assert envelope.capture_seq is None
        assert envelope.backend_kind == "fake"
        assert envelope.armed_run_id is None
        assert envelope.receipt_monotonic_ns > 0
        assert envelope.client_publish_wall_time_s is not None
    finally:
        module.stop()
        assert server.shutdown() == []


def test_envelope_cbor_roundtrip_crosses_worker_boundary() -> None:
    from dimos.protocol.encode import cbor

    t = time.time()
    gate = _gate()
    envelope, rejection = gate.accept(
        _event(seq=0, sim=0.0, wall=t), server_id="s1",
        require_camera_tf=True)
    assert envelope is not None and rejection is None
    encoded = cbor.encode(envelope)
    decoded = cbor.decode(encoded)
    assert isinstance(decoded, obs.ObservationEnvelope)
    assert decoded.envelope_id == envelope.envelope_id
    assert decoded.image_sha256 == envelope.image_sha256
    assert decoded.pose == envelope.pose
    assert decoded.tf == envelope.tf
    assert decoded.capture_seq is None
    # The envelope must not carry the raw image bytes; the image is bound by
    # hash on the color_image stream.
    assert len(encoded) < 10_000

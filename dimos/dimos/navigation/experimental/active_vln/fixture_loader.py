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

"""M3-02C replay fixture loader for the frozen M3-02B static evidence.

The preserved static run is schema ``m3_02b.observation/1``.  The current
observation contract derives schema ``/2`` envelopes (capture identity and
content hash).  This loader never invents a server id, receipt clock or
capture time: it reads the original recorded envelope, verifies the retained
raw RGB bytes, and records an explicit source -> derived mapping.

Only the three predeclared cases in ``fixture_manifest.json`` are loaded.  The
loader is offline and never opens a model connection.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

from dimos.simulation.isaac_go2 import observation as obs

SOURCE_SCHEMA = "m3_02b.observation/1"
SOURCE_EVIDENCE_GIT_SHA = "735518e45d279c65af60cd607228da1f522a237a"
SOURCE_EVIDENCE_REPORT_GIT_SHA = "a6fc6fe87fa1608a29bc7e96b8d78dfaaf044a65"
SOURCE_EVIDENCE_RUN = ("artifacts/vln_m3/m3_02b_observation_contract/"
                       "run/static")
SOURCE_EVIDENCE_REPORT = ("artifacts/vln_m3/m3_02b_observation_contract/"
                          "execution_report.json")
REPLAY_WALL_OFFSET_S = 0.01
REPLAY_MONOTONIC_OFFSET_NS = 1_000_000


class FixtureIdentityError(RuntimeError):
    """The preserved fixture does not match its declared identity."""


@dataclass(frozen=True)
class FixtureCase:
    """One verified replay case with original and derived identity."""

    case_id: str
    instruction: str
    observation_seq: int
    source_schema: str
    source_envelope_id: str
    source_server_id: str
    source_session_epoch: int
    source_capture_wall_time_s: float
    source_capture_sim_time_s: float
    source_receipt_wall_time_s: float
    source_receipt_monotonic_ns: int
    source_image_sha256: str
    source_raw_frame: str
    source_raw_frame_sha256: str
    derived_envelope: obs.ObservationEnvelope
    payload: obs.ModelObservation
    mapping: dict[str, Any]
    replay_now_wall_s: float
    replay_now_monotonic_ns: int


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise FixtureIdentityError(message)


def _read_envelopes(path: Path) -> dict[str, dict[str, Any]]:
    envelopes: dict[str, dict[str, Any]] = {}
    for line_number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        record = json.loads(line)
        envelope_id = record.get("envelope_id")
        _require(isinstance(envelope_id, str) and bool(envelope_id),
                 f"{path}:{line_number}: missing envelope_id")
        _require(envelope_id not in envelopes,
                 f"{path}:{line_number}: duplicate envelope_id {envelope_id}")
        envelopes[envelope_id] = record
    _require(bool(envelopes), f"{path}: no envelopes")
    return envelopes


def _event_from_source(source: dict[str, Any], raw: bytes) -> dict[str, Any]:
    return {
        "seq": source["observation_seq"],
        "session_epoch": source["session_epoch"],
        "sim_time_s": source["capture_sim_time_s"],
        "wall_time_s": source["capture_wall_time_s"],
        "receipt_wall_s": source["receipt_wall_time_s"],
        "receipt_monotonic_ns": source["receipt_monotonic_ns"],
        "pose": source["pose"],
        "tf": source["tf"],
        "rgb": {
            "encoding": source["image_encoding"],
            "width": source["image_width"],
            "height": source["image_height"],
            "channels": source["image_channels"],
            "raw": raw,
        },
        "calibration": source["calibration"],
        "fresh": source["health_fresh"],
        "stale_s": source["health_stale_s"],
        "observed_rest": source["observed_rest"],
        "backend_kind": source["backend_kind"],
        "backend_simulated": source["backend_simulated"],
    }


def load_fixture_cases(manifest_path: str | Path,
                       static_root: str | Path) -> list[FixtureCase]:
    """Load, verify and derive the three predeclared replay cases.

    ``static_root`` is the preserved ``run/static`` directory.  Raw frames are
    resolved inside that directory only; the manifest's original repo-relative
    path is retained verbatim in the mapping.
    """
    manifest_path = Path(manifest_path)
    static_root = Path(static_root)
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes)
    cases = manifest.get("cases")
    _require(isinstance(cases, list) and len(cases) == 3,
             "fixture manifest must predeclare exactly three cases")
    _require(manifest.get("source_schema") == SOURCE_SCHEMA,
             f"manifest source_schema != {SOURCE_SCHEMA!r}")
    _require(manifest.get("derived_schema") == obs.SCHEMA_VERSION,
             f"manifest derived_schema != {obs.SCHEMA_VERSION!r}")
    _require(manifest.get("evidence_git_sha") == SOURCE_EVIDENCE_GIT_SHA,
             f"manifest evidence_git_sha != {SOURCE_EVIDENCE_GIT_SHA!r}")
    _require(manifest.get("evidence_static_root", SOURCE_EVIDENCE_RUN)
             == SOURCE_EVIDENCE_RUN,
             "manifest evidence_static_root does not match the preserved run")

    envelopes = _read_envelopes(static_root / "client" / "envelopes.jsonl")
    frames_dir = static_root / "client" / "frames"
    loaded: list[FixtureCase] = []
    seen: set[str] = set()

    for case in cases:
        case_id = case.get("case_id")
        _require(isinstance(case_id, str) and case_id not in seen,
                 f"invalid or duplicate case_id {case_id!r}")
        seen.add(case_id)
        envelope_id = case.get("envelope_id")
        _require(envelope_id in envelopes,
                 f"{case_id}: source envelope {envelope_id!r} not found")
        source = envelopes[envelope_id]
        _require(source.get("schema_version") == SOURCE_SCHEMA,
                 f"{case_id}: source schema is "
                 f"{source.get('schema_version')!r}, expected {SOURCE_SCHEMA!r}")

        raw_name = Path(str(case.get("raw_frame", ""))).name
        _require(bool(raw_name), f"{case_id}: raw_frame is missing")
        raw_path = frames_dir / raw_name
        _require(raw_path.is_file(), f"{case_id}: raw frame {raw_path} missing")
        raw = raw_path.read_bytes()
        raw_sha = _sha256(raw)

        _require(source.get("envelope_id") == envelope_id,
                 f"{case_id}: source envelope id changed in file")
        _require(isinstance(source.get("server_id"), str)
                 and bool(source["server_id"]),
                 f"{case_id}: source server id is missing")
        _require(case.get("server_id") == source["server_id"],
                 f"{case_id}: manifest server id does not match the source")
        _require(case.get("session_epoch") == source["session_epoch"],
                 f"{case_id}: manifest session epoch does not match the source")
        _require(case.get("receipt_wall_time_s")
                 == source["receipt_wall_time_s"],
                 f"{case_id}: manifest receipt wall does not match the source")
        _require(case.get("receipt_monotonic_ns")
                 == source["receipt_monotonic_ns"],
                 f"{case_id}: manifest receipt monotonic does not match "
                 "the source")
        _require(source.get("observation_seq") == case.get("observation_seq"),
                 f"{case_id}: source observation seq mismatch")
        _require(source.get("capture_wall_time_s")
                 == case.get("capture_wall_time_s"),
                 f"{case_id}: source capture wall time mismatch")
        _require(source.get("capture_sim_time_s")
                 == case.get("capture_sim_time_s"),
                 f"{case_id}: source capture sim time mismatch")
        _require(raw_sha == case.get("raw_frame_sha256"),
                 f"{case_id}: raw frame sha256 {raw_sha} != manifest "
                 f"{case.get('raw_frame_sha256')}")
        _require(raw_sha == case.get("image_sha256"),
                 f"{case_id}: raw frame sha256 does not match manifest image")
        _require(raw_sha == source.get("image_sha256"),
                 f"{case_id}: raw frame sha256 does not match source envelope")
        _require(len(raw) == source.get("image_bytes"),
                 f"{case_id}: raw frame length does not match source envelope")
        _require((source.get("image_width"), source.get("image_height"))
                 == (case.get("width", source.get("image_width")),
                     case.get("height", source.get("image_height"))),
                 f"{case_id}: source image dimensions changed")

        event = _event_from_source(source, raw)
        derived = obs.build_envelope(
            event,
            server_id=source["server_id"],
            armed_run_id=source.get("armed_run_id"),
            armed_run_generation=source.get("armed_run_generation"),
            client_publish_wall_time_s=source.get("client_publish_wall_time_s"),
            content_repeat=bool(source.get("capture_repeat", False)),
            sequence_gap=int(source.get("sequence_gap", 0)),
            require_calibration=True,
            require_camera_tf=True,
            expected_width=source["image_width"],
            expected_height=source["image_height"],
        )
        _require(derived.schema_version == obs.SCHEMA_VERSION,
                 f"{case_id}: derived schema {derived.schema_version!r} "
                 f"!= {obs.SCHEMA_VERSION!r}")
        _require(derived.server_id == source["server_id"],
                 f"{case_id}: derived server id was not preserved")
        _require(derived.session_epoch == source["session_epoch"],
                 f"{case_id}: derived session epoch was not preserved")
        _require(derived.observation_seq == source["observation_seq"],
                 f"{case_id}: derived observation seq was not preserved")
        _require(derived.capture_wall_time_s == source["capture_wall_time_s"],
                 f"{case_id}: derived capture wall was not preserved")
        _require(derived.capture_sim_time_s == source["capture_sim_time_s"],
                 f"{case_id}: derived capture sim was not preserved")
        _require(derived.receipt_wall_time_s
                 == source["receipt_wall_time_s"],
                 f"{case_id}: derived receipt wall was not preserved")
        _require(derived.receipt_monotonic_ns
                 == source["receipt_monotonic_ns"],
                 f"{case_id}: derived receipt monotonic was not preserved")
        _require(derived.image_sha256 == raw_sha,
                 f"{case_id}: derived image hash mismatch")
        _require(case.get("derived_envelope_id") == derived.envelope_id,
                 f"{case_id}: derived envelope id does not match the "
                 "declared mapping")
        _require(case.get("derived_capture_id") == derived.capture_id,
                 f"{case_id}: derived capture id does not match the "
                 "declared mapping")

        replay_now_wall_s = (source["capture_wall_time_s"]
                             + REPLAY_WALL_OFFSET_S)
        replay_now_monotonic_ns = (source["receipt_monotonic_ns"]
                                   + REPLAY_MONOTONIC_OFFSET_NS)
        _require(case.get("replay_now_wall_s") == replay_now_wall_s,
                 f"{case_id}: replay wall clock does not match the mapping")
        _require(case.get("replay_now_monotonic_ns")
                 == replay_now_monotonic_ns,
                 f"{case_id}: replay monotonic clock does not match the "
                 "mapping")
        mapping: dict[str, Any] = {
            "source_schema": source["schema_version"],
            "derived_schema": derived.schema_version,
            "source_envelope_id": source["envelope_id"],
            "derived_envelope_id": derived.envelope_id,
            "source_capture_identity": {
                "server_id": source["server_id"],
                "session_epoch": source["session_epoch"],
                "observation_seq": source["observation_seq"],
                "capture_wall_time_s": source["capture_wall_time_s"],
                "capture_sim_time_s": source["capture_sim_time_s"],
            },
            "derived_capture_identity": {
                "server_id": derived.server_id,
                "session_epoch": derived.session_epoch,
                "observation_seq": derived.observation_seq,
                "capture_id": derived.capture_id,
                "capture_wall_time_s": derived.capture_wall_time_s,
                "capture_sim_time_s": derived.capture_sim_time_s,
            },
            "source_receipt_wall_time_s": source["receipt_wall_time_s"],
            "source_receipt_monotonic_ns": source["receipt_monotonic_ns"],
            "derived_receipt_wall_time_s": derived.receipt_wall_time_s,
            "derived_receipt_monotonic_ns": derived.receipt_monotonic_ns,
            "source_image_sha256": source["image_sha256"],
            "derived_image_sha256": derived.image_sha256,
            "source_raw_frame_path": case["raw_frame"],
            "loaded_raw_frame_path": str(raw_path),
            "source_raw_frame_sha256": raw_sha,
            "manifest_sha256": _sha256(manifest_bytes),
            "source_capture_seq": source.get("capture_seq"),
            "source_capture_time_source":
                source.get("capture_time_source"),
            "source_publish_time_source":
                source.get("publish_time_source"),
            "source_capture_seq_source":
                source.get("capture_seq_source"),
            "source_client_publish_wall_time_s":
                source.get("client_publish_wall_time_s"),
            "source_server_publish_wall_time_s":
                source.get("server_publish_wall_time_s"),
            "source_armed_run_id": source.get("armed_run_id"),
            "source_armed_run_generation":
                source.get("armed_run_generation"),
            "evidence_git_sha": SOURCE_EVIDENCE_GIT_SHA,
            "evidence_report_git_sha": SOURCE_EVIDENCE_REPORT_GIT_SHA,
            "evidence_static_root": SOURCE_EVIDENCE_RUN,
            "evidence_report": SOURCE_EVIDENCE_REPORT,
            "replay_clock": {
                "clock_domain": "replay",
                "now_wall_s": replay_now_wall_s,
                "now_wall_source": "source capture_wall_time_s + 0.01 s",
                "now_monotonic_ns": replay_now_monotonic_ns,
                "now_monotonic_source":
                    "source receipt_monotonic_ns + 1,000,000 ns",
                "derived_from_original": True,
                "uses_current_time": False,
            },
        }
        payload = obs.ModelObservation(
            envelope=derived,
            image_bytes=raw,
            image_width=derived.image_width,
            image_height=derived.image_height,
            image_format="RGB",
            frame_id="front_camera_optical",
            image_ts=derived.capture_wall_time_s,
        )
        loaded.append(FixtureCase(
            case_id=case_id,
            instruction=case["instruction"],
            observation_seq=source["observation_seq"],
            source_schema=source["schema_version"],
            source_envelope_id=source["envelope_id"],
            source_server_id=source["server_id"],
            source_session_epoch=source["session_epoch"],
            source_capture_wall_time_s=source["capture_wall_time_s"],
            source_capture_sim_time_s=source["capture_sim_time_s"],
            source_receipt_wall_time_s=source["receipt_wall_time_s"],
            source_receipt_monotonic_ns=source["receipt_monotonic_ns"],
            source_image_sha256=source["image_sha256"],
            source_raw_frame=case["raw_frame"],
            source_raw_frame_sha256=raw_sha,
            derived_envelope=derived,
            payload=payload,
            mapping=mapping,
            replay_now_wall_s=replay_now_wall_s,
            replay_now_monotonic_ns=replay_now_monotonic_ns,
        ))
    return loaded

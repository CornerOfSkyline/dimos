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

"""M3-02C REWORK-01 tests: historical fixture identity and gated runner.

All tests are offline.  The three cases use the real retained RGB bytes from
the frozen M3-02B static run; the model boundary is an offline OpenAI SDK
MockTransport that returns a fixed answer.  No request reaches :8003 and the
C-03 execute path is checked to stop before any client is constructed.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import httpx
import jsonschema
import openai
import pytest

from dimos.navigation.experimental.active_vln import (
    c03_fixture_inference,
    fixture_loader,
    policy_adapter as pa,
)
from dimos.simulation.isaac_go2 import observation as obs

ROOT = Path(__file__).resolve().parents[5]
MANIFEST = (ROOT / "artifacts/vln_m3/m3_02c_activevln_policy_integration"
            / "fixture_manifest.json")
STATIC = (ROOT / "artifacts/vln_m3/m3_02b_observation_contract"
          / "run/static")
IDENTITY = (ROOT / "artifacts/vln_m3/m3_02c_activevln_policy_integration"
            / "model_identity.json")


def _manifest() -> dict[str, Any]:
    return json.loads(MANIFEST.read_text())


def _source_envelopes() -> dict[str, dict[str, Any]]:
    records = [json.loads(line) for line in
               (STATIC / "client/envelopes.jsonl").read_text().splitlines()
               if line.strip()]
    return {record["envelope_id"]: record for record in records}


def _cases() -> list[fixture_loader.FixtureCase]:
    return fixture_loader.load_fixture_cases(MANIFEST, STATIC)


def _offline_adapter(answer: str = "stop"):
    chat_calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={
                "object": "list",
                "data": [{"id": "activevln", "object": "model",
                          "created": 0, "owned_by": "vllm"}],
            })
        chat_calls.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "chatcmpl-replay",
            "object": "chat.completion",
            "created": 0,
            "model": "activevln",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": answer},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1,
                      "total_tokens": 2},
        })

    client = openai.OpenAI(
        api_key="offline-test", base_url="http://offline.test/v1",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    adapter = pa.ActiveVlnPolicyAdapter(
        client_factory=lambda: client, request_timeout_s=5.0)
    return adapter, chat_calls


def test_manifest_predeclares_three_unauthorized_cases() -> None:
    manifest = _manifest()
    assert manifest["c03_status"] == "NOT_RUN_NOT_AUTHORIZED"
    assert manifest["inference_authorized"] is False
    assert manifest["requests"] == []
    assert manifest["responses"] == []
    assert len(manifest["cases"]) == 3
    assert len({case["case_id"] for case in manifest["cases"]}) == 3


def test_loader_preserves_original_identity_and_maps_derivation() -> None:
    manifest = _manifest()
    sources = _source_envelopes()
    cases = _cases()
    assert len(cases) == 3
    for case, declared in zip(cases, manifest["cases"], strict=True):
        source = sources[declared["envelope_id"]]
        assert case.case_id == declared["case_id"]
        assert case.instruction == declared["instruction"]
        assert case.source_schema == "m3_02b.observation/1"
        assert case.source_envelope_id == declared["envelope_id"]
        assert case.source_envelope_id == source["envelope_id"]
        assert case.source_server_id == source["server_id"]
        assert case.source_server_id != "static-c03"
        assert case.source_session_epoch == source["session_epoch"]
        assert case.observation_seq == source["observation_seq"]
        assert case.source_capture_wall_time_s == \
            source["capture_wall_time_s"]
        assert case.source_capture_sim_time_s == \
            source["capture_sim_time_s"]
        assert case.source_receipt_wall_time_s == \
            source["receipt_wall_time_s"]
        assert case.source_receipt_monotonic_ns == \
            source["receipt_monotonic_ns"]
        assert case.source_raw_frame == declared["raw_frame"]
        raw = Path(case.mapping["loaded_raw_frame_path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == \
            case.source_raw_frame_sha256
        assert case.source_raw_frame_sha256 == declared["raw_frame_sha256"]
        assert case.source_image_sha256 == source["image_sha256"]
        assert declared["server_id"] == source["server_id"]
        assert declared["session_epoch"] == source["session_epoch"]
        assert declared["receipt_wall_time_s"] == \
            source["receipt_wall_time_s"]
        assert declared["receipt_monotonic_ns"] == \
            source["receipt_monotonic_ns"]

        derived = case.derived_envelope
        assert derived.schema_version == obs.SCHEMA_VERSION
        assert derived.server_id == source["server_id"]
        assert derived.session_epoch == source["session_epoch"]
        assert derived.observation_seq == source["observation_seq"]
        assert derived.capture_wall_time_s == source["capture_wall_time_s"]
        assert derived.capture_sim_time_s == source["capture_sim_time_s"]
        assert derived.receipt_wall_time_s == source["receipt_wall_time_s"]
        assert derived.receipt_monotonic_ns == \
            source["receipt_monotonic_ns"]
        assert derived.image_sha256 == source["image_sha256"]
        assert derived.capture_id == obs.capture_id_for(
            source["server_id"], source["session_epoch"],
            source["capture_wall_time_s"], source["capture_sim_time_s"])
        assert declared["derived_envelope_id"] == derived.envelope_id
        assert declared["derived_capture_id"] == derived.capture_id

        mapping = case.mapping
        assert mapping["source_schema"] == "m3_02b.observation/1"
        assert mapping["derived_schema"] == obs.SCHEMA_VERSION
        assert mapping["source_envelope_id"] == source["envelope_id"]
        assert mapping["derived_envelope_id"] == derived.envelope_id
        assert mapping["source_capture_identity"]["server_id"] == \
            source["server_id"]
        assert mapping["derived_capture_identity"]["capture_id"] == \
            derived.capture_id
        assert mapping["source_receipt_wall_time_s"] == \
            source["receipt_wall_time_s"]
        assert mapping["source_receipt_monotonic_ns"] == \
            source["receipt_monotonic_ns"]
        assert mapping["derived_receipt_wall_time_s"] == \
            source["receipt_wall_time_s"]
        assert mapping["derived_receipt_monotonic_ns"] == \
            source["receipt_monotonic_ns"]
        assert mapping["evidence_git_sha"] == \
            fixture_loader.SOURCE_EVIDENCE_GIT_SHA
        assert mapping["evidence_git_sha"] == \
            _manifest()["evidence_git_sha"]
        assert mapping["evidence_report_git_sha"] == \
            fixture_loader.SOURCE_EVIDENCE_REPORT_GIT_SHA
        assert mapping["evidence_report_git_sha"] == \
            _manifest()["evidence_report_git_sha"]
        assert mapping["evidence_static_root"] == \
            "artifacts/vln_m3/m3_02b_observation_contract/run/static"
        assert mapping["evidence_report"] == \
            "artifacts/vln_m3/m3_02b_observation_contract/execution_report.json"
        assert mapping["source_capture_seq"] is None
        assert mapping["source_client_publish_wall_time_s"] == \
            source["client_publish_wall_time_s"]
        assert mapping["source_armed_run_id"] is None
        assert mapping["source_armed_run_generation"] == 0
        assert mapping["replay_clock"]["clock_domain"] == "replay"
        assert mapping["replay_clock"]["uses_current_time"] is False
        assert mapping["replay_clock"]["derived_from_original"] is True
        assert case.replay_now_wall_s == pytest.approx(
            source["capture_wall_time_s"]
            + fixture_loader.REPLAY_WALL_OFFSET_S)
        assert case.replay_now_monotonic_ns == \
            source["receipt_monotonic_ns"] + \
            fixture_loader.REPLAY_MONOTONIC_OFFSET_NS


@pytest.mark.parametrize("index", [0, 1, 2])
def test_three_cases_offline_loader_binder_adapter(index: int) -> None:
    case = _cases()[index]
    binder = obs.ObservationBinder(allow_fixture=True, clock_domain="replay")
    binder.submit(case.payload)
    adapter, chat_calls = _offline_adapter("stop")
    begun = adapter.begin_run(case.instruction)
    assert begun["status"] == "RUNNING"
    result = adapter.step_from_binder(
        binder, case.derived_envelope.envelope_id,
        now_monotonic_ns=case.replay_now_monotonic_ns,
        now_wall_s=case.replay_now_wall_s,
        current_server_id=case.source_server_id,
        current_session_epoch=case.source_session_epoch)
    assert result.status == pa.STATUS_STOP
    assert result.terminal is True
    assert result.turn_id == 1
    assert result.actions == []
    assert result.observation is not None
    assert result.observation["envelope_id"] == \
        case.derived_envelope.envelope_id
    assert result.observation["capture_id"] == \
        case.derived_envelope.capture_id
    assert result.observation["server_id"] == case.source_server_id
    assert result.observation["observation_seq"] == case.observation_seq
    assert result.observation["capture_wall_time_s"] == \
        case.source_capture_wall_time_s
    assert result.image is not None
    assert result.image["original_sha256"] == case.source_image_sha256
    assert result.image["jpeg_sha256"] != case.source_image_sha256
    assert result.image["jpeg_bytes"] > 0
    assert result.image["processed_width"] == 320
    assert result.image["processed_height"] == 240
    assert len(chat_calls) == 1
    assert chat_calls[0]["model"] == "activevln"
    assert case.instruction in json.dumps(chat_calls[0]["messages"])


def test_rejection_result_retains_attempted_observation_and_reason() -> None:
    case = _cases()[0]
    binder = obs.ObservationBinder(allow_fixture=True, clock_domain="replay")
    binder.submit(case.payload)
    adapter, chat_calls = _offline_adapter("move forward 25cm")
    assert adapter.begin_run(case.instruction)["status"] == "RUNNING"
    first = adapter.step_from_binder(
        binder, case.derived_envelope.envelope_id,
        now_monotonic_ns=case.replay_now_monotonic_ns,
        now_wall_s=case.replay_now_wall_s,
        current_server_id=case.source_server_id,
        current_session_epoch=case.source_session_epoch)
    assert first.status == pa.STATUS_OK
    rejected = adapter.step_from_binder(
        binder, case.derived_envelope.envelope_id,
        now_monotonic_ns=case.replay_now_monotonic_ns,
        now_wall_s=case.replay_now_wall_s,
        current_server_id=case.source_server_id,
        current_session_epoch=case.source_session_epoch)
    assert rejected.status == pa.STATUS_INVALID_OBSERVATION
    assert rejected.reason == "duplicate_consumption"
    assert rejected.attempted_observation_id == \
        case.derived_envelope.envelope_id
    assert rejected.actions == []
    assert len(chat_calls) == 1
    assert len(adapter._conversation) == 3


def test_policy_result_matches_committed_schema() -> None:
    schema = json.loads(
        (ROOT / "artifacts/vln_m3/m3_02c_activevln_policy_integration"
         / "policy_result_schema.json").read_text())
    case = _cases()[0]
    binder = obs.ObservationBinder(allow_fixture=True, clock_domain="replay")
    binder.submit(case.payload)
    adapter, _ = _offline_adapter("move forward 25cm")
    assert adapter.begin_run(case.instruction)["status"] == "RUNNING"
    result = adapter.step_from_binder(
        binder, case.derived_envelope.envelope_id,
        now_monotonic_ns=case.replay_now_monotonic_ns,
        now_wall_s=case.replay_now_wall_s,
        current_server_id=case.source_server_id,
        current_session_epoch=case.source_session_epoch)
    jsonschema.validate(result.to_dict(), schema)
    rejected = adapter.step_from_binder(
        binder, case.derived_envelope.envelope_id,
        now_monotonic_ns=case.replay_now_monotonic_ns,
        now_wall_s=case.replay_now_wall_s,
        current_server_id=case.source_server_id,
        current_session_epoch=case.source_session_epoch)
    jsonschema.validate(rejected.to_dict(), schema)
    assert rejected.attempted_observation_id == \
        case.derived_envelope.envelope_id


def test_runner_plan_is_offline_and_unauthorized_execute_is_gated(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = c03_fixture_inference.plan(MANIFEST, STATIC, IDENTITY)
    assert payload["status"] == "PLAN_READY"
    assert payload["c03_status"] == "NOT_RUN_NOT_AUTHORIZED"
    assert payload["inference_authorized"] is False
    assert payload["model"]["weights_manifest_sha256"] == \
        c03_fixture_inference.EXPECTED_WEIGHTS_MANIFEST_SHA256
    assert payload["model"]["served_model"] == "activevln"
    assert payload["model"]["endpoint"] == "http://localhost:8003/v1"
    assert len(payload["cases"]) == 3
    assert {case["case_id"] for case in payload["cases"]} == {
        "c03-case-0", "c03-case-1", "c03-case-2"}

    def _must_not_construct(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("adapter constructed before authorization")

    monkeypatch.setattr(
        c03_fixture_inference, "ActiveVlnPolicyAdapter", _must_not_construct)
    code, unauthorized = c03_fixture_inference.execute(
        MANIFEST, STATIC, IDENTITY, authorization_path=None,
        output_dir=tmp_path / "out")
    assert code == 2
    assert unauthorized["status"] == "NOT_AUTHORIZED"
    assert unauthorized["c03_status"] == "NOT_RUN_NOT_AUTHORIZED"
    assert not (tmp_path / "out").exists()

    missing = tmp_path / "missing-authorization.json"
    code, unauthorized = c03_fixture_inference.execute(
        MANIFEST, STATIC, IDENTITY, authorization_path=missing,
        output_dir=tmp_path / "out2")
    assert code == 2
    assert unauthorized["status"] == "NOT_AUTHORIZED"
    assert not (tmp_path / "out2").exists()

    bad = tmp_path / "bad-authorization.json"
    bad.write_text(json.dumps({
        "c03_authorized": True,
        "rights_position_acknowledged": False,
        "operator": "operator",
        "weights_manifest_sha256":
            c03_fixture_inference.EXPECTED_WEIGHTS_MANIFEST_SHA256,
        "model": "activevln",
        "endpoint": "http://localhost:8003/v1",
    }))
    code, unauthorized = c03_fixture_inference.execute(
        MANIFEST, STATIC, IDENTITY, authorization_path=bad,
        output_dir=tmp_path / "out3")
    assert code == 2
    assert unauthorized["status"] == "NOT_AUTHORIZED"
    assert not (tmp_path / "out3").exists()


def test_runner_cli_plan_and_execute_gate(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = c03_fixture_inference.run([
        "--plan", "--manifest", str(MANIFEST), "--static-root", str(STATIC),
        "--identity", str(IDENTITY),
    ])
    assert code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "PLAN_READY"
    assert len(output["cases"]) == 3

    code = c03_fixture_inference.run([
        "--execute", "--manifest", str(MANIFEST),
        "--static-root", str(STATIC), "--identity", str(IDENTITY),
        "--output-dir", str(tmp_path / "execute-out"),
    ])
    assert code == 2
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "NOT_AUTHORIZED"
    assert not (tmp_path / "execute-out").exists()

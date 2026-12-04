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

"""M3-02C REWORK-02 tests for the C-03 authorization and preflight gate.

Every test is offline.  The only model boundary used here is an in-memory fake
client or an injected probe; no OpenAI client is constructed for a real
endpoint and no request reaches :8003.  The authorization files in these tests
are temporary test fixtures, not operator authorizations.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jsonschema
import pytest

from dimos.navigation.experimental.active_vln import c03_fixture_inference as runner

ROOT = Path(__file__).resolve().parents[5]
BASE = ROOT / "artifacts/vln_m3/m3_02c_activevln_policy_integration"
MANIFEST = BASE / "fixture_manifest.json"
STATIC = (ROOT / "artifacts/vln_m3/m3_02b_observation_contract"
          / "run/static")
IDENTITY_PATH = BASE / "model_identity.json"
RIGHTS_PATH = BASE / "model_rights_position.json"
SCHEMA_PATH = BASE / "c03_authorization.schema.json"
TEMPLATE_PATH = BASE / "c03_authorization.template.json"
GPU = "GPU-90119126-a468-d681-b47b-0c74d08a8228"
CODE_SHA = "a" * 40


def _identity() -> dict[str, Any]:
    return json.loads(IDENTITY_PATH.read_text())


def _manifest() -> dict[str, Any]:
    return json.loads(MANIFEST.read_text())


def _valid_auth() -> dict[str, Any]:
    return {
        "schema_version": runner.AUTHORIZATION_SCHEMA_VERSION,
        "task_id": runner.EXPECTED_TASK,
        "authorization_id": "11111111-1111-4111-8111-111111111111",
        "c03_authorized": True,
        "operator": "test-operator",
        "authorized_at": "2026-12-04T20:00:00Z",
        "code": {"git_sha": CODE_SHA, "worktree_clean": True},
        "fixture": {
            "manifest_sha256": runner._sha256_file(MANIFEST),
            "request_config_sha256": runner._request_config_sha256(
                _manifest()),
            "cases": runner._frozen_cases(),
        },
        "model": {
            "repo": runner.EXPECTED_MODEL_REPO,
            "revision": runner.EXPECTED_MODEL_REVISION,
            "weights_manifest_sha256":
                runner.EXPECTED_WEIGHTS_MANIFEST_SHA256,
            "model_identity_file_sha256":
                runner._sha256_file(IDENTITY_PATH),
            "served_model": runner.EXPECTED_SERVED_MODEL,
            "endpoint": runner.EXPECTED_ENDPOINT,
            "gpu_uuids": [GPU],
        },
        "rights": {
            "rights_position_acknowledged": True,
            "model_rights_position_sha256":
                runner._sha256_file(RIGHTS_PATH),
            "use_scope": "internal_non_commercial_research_validation",
            "weight_license_risk_acknowledged": True,
            "operator_authorization_is_not_rights_holder_permission": True,
        },
        "limits": {
            "max_cases": 3,
            "max_requests_per_case": 1,
            "max_total_requests": 3,
            "max_retries": 0,
            "allow_action_execution": False,
            "allow_extra_cases": False,
            "allow_model_or_config_change": False,
        },
    }


def _write_auth(tmp_path: Path, auth: dict[str, Any]) -> Path:
    path = tmp_path / "c03_authorization.json"
    path.write_text(json.dumps(auth))
    return path


def _code_state(**overrides: Any) -> dict[str, Any]:
    state = {"git_sha": CODE_SHA, "worktree_clean": True}
    state.update(overrides)
    return state


def _process_info(model_root: str,
                  host: str | None = None) -> dict[str, Any]:
    cmdline = [
        "/usr/bin/python3", "-m", runner.EXPECTED_VLLM_ENTRYPOINT,
        "--model", model_root,
        "--served-model-name", runner.EXPECTED_SERVED_MODEL,
        "--port", "8003",
    ]
    if host is not None:
        cmdline.extend(["--host", host])
    return {
        "pid": 100,
        "executable": "/usr/bin/python3",
        "cmdline": cmdline,
        "cwd": "/workspace/dimos",
    }


def _passing_probes(*, model_list=None):
    calls = {"model_list": 0}

    def _default_model_list(endpoint: str, timeout_s: float) -> list[str]:
        calls["model_list"] += 1
        return [runner.EXPECTED_SERVED_MODEL]

    def _gpu_inventory() -> list[dict[str, Any]]:
        return [{"index": 1, "uuid": GPU,
                 "name": "NVIDIA GeForce RTX 4090",
                 "memory_total_mib": 24564, "memory_used_mib": 41492}]

    def _compute_apps() -> list[dict[str, Any]]:
        return [{"pid": 101, "gpu_uuid": GPU, "used_memory_mib": 41492}]

    probes = runner.PreflightProbes(
        listener_records=lambda port: [{
            "family": "ipv4", "address": "127.0.0.1", "port": port,
            "inode": "1", "pid": 100}],
        process_info=lambda pid: _process_info(
            _identity()["resolved_snapshot"]),
        is_descendant=lambda pid, ancestor: pid == 101,
        gpu_inventory=_gpu_inventory,
        compute_apps=_compute_apps,
        model_list=model_list or _default_model_list,
    )
    return probes, calls


def _expectation(**overrides: Any) -> runner.ServiceExpectation:
    identity = _identity()
    values: dict[str, Any] = {
        "endpoint": runner.EXPECTED_ENDPOINT,
        "served_model": runner.EXPECTED_SERVED_MODEL,
        "model_root_resolved": identity["resolved_snapshot"],
        "model_root_local": identity["local_path"],
        "gpu_uuids": (GPU,),
        "timeout_s": 5.0,
    }
    values.update(overrides)
    return runner.ServiceExpectation(**values)


def _sentinel_probes() -> runner.PreflightProbes:
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("preflight must not run")

    return runner.PreflightProbes(
        listener_records=_boom, process_info=_boom, is_descendant=_boom,
        gpu_inventory=_boom, compute_apps=_boom, model_list=_boom)


class _FakeModels:
    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)

    def list(self) -> Any:
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(data=[SimpleNamespace(id="activevln")])


class _FakeCompletions:
    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return SimpleNamespace(
            id="chatcmpl-test",
            model=runner.EXPECTED_SERVED_MODEL,
            choices=[SimpleNamespace(
                message=SimpleNamespace(content=item, tool_calls=None),
                finish_reason="stop")],
            usage=SimpleNamespace(
                prompt_tokens=1, completion_tokens=1, total_tokens=2))


class _FakeClient:
    def __init__(self, models_script: list[Any],
                 chat_script: list[Any]) -> None:
        self.models = _FakeModels(models_script)
        self.completions = _FakeCompletions(chat_script)
        self.chat = SimpleNamespace(completions=self.completions)
        self.options: list[dict[str, Any]] = []

    def with_options(self, **kwargs: Any) -> _FakeClient:
        self.options.append(dict(kwargs))
        return self


def _execute(tmp_path: Path, *, auth: dict[str, Any] | None = None,
             code_state: dict[str, Any] | None = None,
             probes: runner.PreflightProbes | None = None,
             client: _FakeClient | None = None,
             stop_after_transport_failure: bool = True,
             output: bool = True, out_name: str = "out",
             auth_name: str = "c03_authorization.json",
             ledger_dir: Path | None = None,
             integrity_check: Any = None,
             integrity_verify: Any = None):
    auth_path = tmp_path / auth_name
    auth_path.write_text(json.dumps(
        auth if auth is not None else _valid_auth()))
    out = tmp_path / out_name if output else None
    probes = probes if probes is not None else _passing_probes()[0]
    client = client if client is not None else _FakeClient(
        [None, None, None], ["stop", "stop", "stop"])
    return runner.execute(
        MANIFEST, STATIC, IDENTITY_PATH, auth_path, out,
        rights_path=RIGHTS_PATH, schema_path=SCHEMA_PATH,
        code_state=code_state if code_state is not None
        else _code_state(),
        preflight_probes=probes,
        client_factory=lambda: client,
        stop_after_transport_failure=stop_after_transport_failure,
        ledger_dir=ledger_dir if ledger_dir is not None
        else tmp_path / "ledger",
        model_integrity_check=integrity_check
        or (lambda: {"status": "PASS", "snapshot": []}),
        model_integrity_verify=integrity_verify
        or (lambda result: {"status": "PASS"}),
    )


# -- authorization schema / binding -----------------------------------------


def test_template_is_not_an_authorization_and_fails_schema() -> None:
    schema = json.loads(SCHEMA_PATH.read_text())
    template = json.loads(TEMPLATE_PATH.read_text())
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(template, schema)
    assert template["c03_authorized"] is False


def test_valid_authorization_matches_schema() -> None:
    jsonschema.validate(_valid_auth(), json.loads(SCHEMA_PATH.read_text()))


@pytest.mark.parametrize("mutate", [
    lambda a: a.pop("limits"),
    lambda a: a["code"].update({"git_sha": "b" * 39}),
    lambda a: a.update({"c03_authorized": False}),
    lambda a: a.update({"operator": ""}),
    lambda a: a["rights"].update({"rights_position_acknowledged": False}),
    lambda a: a["limits"].update({"max_total_requests": 4}),
])
def test_authorization_schema_rejects_bad_documents(mutate: Any) -> None:
    auth = _valid_auth()
    mutate(auth)
    schema = json.loads(SCHEMA_PATH.read_text())
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(auth, schema)


@pytest.mark.parametrize("mutate,reason", [
    (lambda a: a["fixture"].update({"manifest_sha256": "0" * 64}),
     "manifest"),
    (lambda a: a["fixture"].update({"request_config_sha256": "0" * 64}),
     "request config"),
    (lambda a: a["fixture"].update({"cases": list(reversed(
        a["fixture"]["cases"]))}), "cases"),
    (lambda a: a["fixture"]["cases"][0].update(
        {"case_id": "c03-case-1"}), "cases"),
    (lambda a: a["fixture"]["cases"][0].update(
        {"instruction": "Turn slightly right and stop."}), "cases"),
    (lambda a: a["fixture"]["cases"][0].update(
        {"source_envelope_id":
         "c5ff2ad002ad6072527cc10fcd00966f8ecc98ef4bcb46840e5e4e448dc104b6"}),
     "cases"),
    (lambda a: a["fixture"]["cases"][0].update(
        {"source_image_sha256": "0" * 64}), "cases"),
    (lambda a: a["model"].update({"revision": "b" * 40}), "revision"),
    (lambda a: a["model"].update({"weights_manifest_sha256": "0" * 64}),
     "weights"),
    (lambda a: a["model"].update(
        {"model_identity_file_sha256": "0" * 64}), "identity"),
    (lambda a: a["model"].update({"served_model": "other"}), "served_model"),
    (lambda a: a["model"].update(
        {"endpoint": "http://localhost:8004/v1"}), "endpoint"),
    (lambda a: a["rights"].update(
        {"model_rights_position_sha256": "0" * 64}), "rights"),
])
def test_authorization_binding_rejects_mismatch(
        tmp_path: Path, mutate: Any, reason: str) -> None:
    auth = _valid_auth()
    mutate(auth)
    code, payload = _execute(
        tmp_path, auth=auth, probes=_sentinel_probes(),
        client=_FakeClient([], []))
    assert code == 2
    assert payload["status"] == runner.STATUS_NOT_AUTHORIZED
    assert payload["c03_status"] == runner.C03_NOT_RUN_NOT_AUTHORIZED
    assert reason in payload["reason"]
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("code_state,reason", [
    ({"git_sha": "b" * 40, "worktree_clean": True}, "code SHA"),
    ({"git_sha": CODE_SHA, "worktree_clean": False}, "worktree"),
])
def test_authorization_rejects_code_identity(
        tmp_path: Path, code_state: dict[str, Any], reason: str) -> None:
    code, payload = _execute(
        tmp_path, code_state=code_state, probes=_sentinel_probes(),
        client=_FakeClient([], []))
    assert code == 2
    assert payload["status"] == runner.STATUS_NOT_AUTHORIZED
    assert reason in payload["reason"]
    assert not (tmp_path / "out").exists()


def test_authorization_rejects_template(tmp_path: Path) -> None:
    template = json.loads(TEMPLATE_PATH.read_text())
    code, payload = _execute(
        tmp_path, auth=template, probes=_sentinel_probes(),
        client=_FakeClient([], []))
    assert code == 2
    assert payload["status"] == runner.STATUS_NOT_AUTHORIZED
    assert not (tmp_path / "out").exists()


# -- one-time authorization and write-once evidence -------------------------


def test_authorization_is_consumed_exactly_once(tmp_path: Path) -> None:
    first_code, first = _execute(tmp_path, out_name="out-1")
    assert first_code == 0
    assert first["status"] == runner.STATUS_COMPLETED
    records = (tmp_path / "out-1" / "inference_records.jsonl").read_bytes()
    second_code, second = _execute(tmp_path, out_name="out-2")
    assert second_code == 2
    assert second["status"] == runner.STATUS_NOT_AUTHORIZED
    assert "consumed" in second["reason"]
    assert not (tmp_path / "out-2").exists()
    assert (tmp_path / "out-1" / "inference_records.jsonl").read_bytes() == \
        records


def test_concurrent_runners_only_one_claims(tmp_path: Path) -> None:
    auth_path = tmp_path / "auth.json"
    auth_path.write_text(json.dumps(_valid_auth()))
    ledger = tmp_path / "ledger"

    def run(out_name: str):
        client = _FakeClient([None, None, None], ["stop", "stop", "stop"])
        return runner.execute(
            MANIFEST, STATIC, IDENTITY_PATH, auth_path, tmp_path / out_name,
            rights_path=RIGHTS_PATH, schema_path=SCHEMA_PATH,
            code_state=_code_state(), preflight_probes=_passing_probes()[0],
            client_factory=lambda: client, ledger_dir=ledger,
            model_integrity_check=lambda: {
            "status": "PASS", "snapshot": [],
            "snapshot_root": _identity()["resolved_snapshot"]},
            model_integrity_verify=lambda result: {"status": "PASS"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, ["out-a", "out-b"]))
    statuses = sorted(payload["status"] for _, payload in results)
    assert statuses == [runner.STATUS_COMPLETED,
                        runner.STATUS_NOT_AUTHORIZED]
    assert sum((tmp_path / name / "inference_records.jsonl").exists()
               for name in ("out-a", "out-b")) == 1
    assert len(list(ledger.glob("id-*.json"))) == 1
    assert len(list(ledger.glob("scope-*.json"))) == 1


def test_failed_run_still_consumes_authorization(tmp_path: Path) -> None:
    probes, _ = _passing_probes()
    failing = runner.PreflightProbes(
        listener_records=lambda port: [],
        process_info=probes.process_info,
        is_descendant=probes.is_descendant,
        gpu_inventory=probes.gpu_inventory,
        compute_apps=probes.compute_apps,
        model_list=probes.model_list)
    first_code, first = _execute(tmp_path, out_name="out-1", probes=failing)
    assert first_code == 2
    assert first["status"] == runner.STATUS_PREFLIGHT_FAILED
    assert not (tmp_path / "out-1").exists()
    second_code, second = _execute(tmp_path, out_name="out-2")
    assert second_code == 2
    assert second["status"] == runner.STATUS_NOT_AUTHORIZED
    assert "consumed" in second["reason"]
    assert not (tmp_path / "out-2").exists()


def test_exception_after_claim_still_consumes_authorization(
        tmp_path: Path) -> None:
    def _boom() -> dict[str, Any]:
        raise RuntimeError("integrity worker crashed")

    first_code, first = _execute(
        tmp_path, out_name="out-1", integrity_check=_boom)
    assert first_code == 2
    assert first["status"] == runner.STATUS_PREFLIGHT_FAILED
    assert not (tmp_path / "out-1").exists()
    second_code, second = _execute(tmp_path, out_name="out-2")
    assert second_code == 2
    assert second["status"] == runner.STATUS_NOT_AUTHORIZED
    assert "consumed" in second["reason"]


def test_ledger_unavailable_is_rejected(tmp_path: Path) -> None:
    ledger_file = tmp_path / "ledger-file"
    ledger_file.write_text("not a directory")
    code, payload = _execute(tmp_path, ledger_dir=ledger_file)
    assert code == 2
    assert payload["status"] == runner.STATUS_NOT_AUTHORIZED
    assert "ledger" in payload["reason"]
    assert not (tmp_path / "out").exists()


def test_corrupt_ledger_entry_is_rejected(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger"
    ledger.mkdir(mode=0o700)
    (ledger / "id-11111111-1111-4111-8111-111111111111.json").write_text(
        "{not-json")
    code, payload = _execute(tmp_path, ledger_dir=ledger)
    assert code == 2
    assert payload["status"] == runner.STATUS_NOT_AUTHORIZED
    assert "corrupt" in payload["reason"]
    assert not (tmp_path / "out").exists()


def test_existing_output_and_records_are_never_modified(tmp_path: Path) -> None:
    out = tmp_path / "out"
    out.mkdir()
    record = out / "inference_records.jsonl"
    record.write_bytes(b"sentinel-record\n")
    code, payload = _execute(tmp_path)
    assert code == 2
    assert payload["status"] == runner.STATUS_RUNNER_ERROR
    assert "already exists" in payload["reason"]
    assert record.read_bytes() == b"sentinel-record\n"
    assert not (tmp_path / "ledger").exists()


def test_broken_output_symlink_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "out").symlink_to(tmp_path / "missing-target")
    code, payload = _execute(tmp_path)
    assert code == 2
    assert payload["status"] == runner.STATUS_RUNNER_ERROR
    assert not (tmp_path / "ledger").exists()


def test_modified_id_time_or_operator_cannot_reuse_scope(
        tmp_path: Path) -> None:
    first_code, first = _execute(tmp_path, out_name="out-1")
    assert first_code == 0
    base = _valid_auth()
    variants = []
    variant = json.loads(json.dumps(base))
    variant["authorization_id"] = "22222222-2222-4222-8222-222222222222"
    variants.append(variant)
    variant = json.loads(json.dumps(base))
    variant["authorized_at"] = "2026-12-05T00:00:00Z"
    variants.append(variant)
    variant = json.loads(json.dumps(base))
    variant["operator"] = "another-operator"
    variants.append(variant)
    for index, auth in enumerate(variants):
        code, payload = _execute(
            tmp_path, auth=auth, out_name=f"out-{index + 2}",
            auth_name=f"auth-{index}.json")
        assert code == 2
        assert payload["status"] == runner.STATUS_NOT_AUTHORIZED
        assert "consumed" in payload["reason"]
        assert not (tmp_path / f"out-{index + 2}").exists()


# -- model file integrity ---------------------------------------------------


def _integrity_fixture(tmp_path: Path, *, names=("weight-a", "tokenizer")):
    snapshot = tmp_path / "snapshot"
    blobs = tmp_path / "blobs"
    snapshot.mkdir()
    blobs.mkdir()
    files = []
    for index, name in enumerate(names):
        payload = (f"payload-{name}".encode() * (index + 2))
        blob = blobs / f"{name}.blob"
        blob.write_bytes(payload)
        link = snapshot / name
        link.symlink_to(Path("..") / "blobs" / blob.name)
        files.append(runner.ModelFileExpectation(
            name=name,
            kind="weight" if index == 0 else "nonweight",
            size=len(payload),
            sha256=hashlib.sha256(payload).hexdigest()))
    expectation = runner.ModelIntegrityExpectation(
        snapshot=str(snapshot), blob_root=str(blobs),
        files=tuple(files))
    return expectation, snapshot, blobs


def test_model_integrity_passes_on_frozen_fixture(tmp_path: Path) -> None:
    expectation, _, _ = _integrity_fixture(tmp_path)
    result = runner.run_model_integrity_check(expectation)
    assert result["status"] == "PASS"
    assert len(result["snapshot"]) == 2
    assert runner.verify_model_integrity_snapshot(
        result["snapshot"], expectation)["status"] == "PASS"


@pytest.mark.parametrize("mutation", ["content", "content_nonweight",
                                      "missing", "extra", "outside_link",
                                      "directory"])
def test_model_integrity_tamper_fails(tmp_path: Path, mutation: str) -> None:
    expectation, snapshot, blobs = _integrity_fixture(tmp_path)
    if mutation == "content":
        (blobs / "weight-a.blob").write_bytes(b"tampered")
    elif mutation == "content_nonweight":
        (blobs / "tokenizer.blob").write_bytes(b"tampered-tokenizer")
    elif mutation == "missing":
        (snapshot / "tokenizer").unlink()
    elif mutation == "extra":
        (snapshot / "unexpected.json").write_text("{}")
    elif mutation == "directory":
        (snapshot / "tokenizer").unlink()
        (snapshot / "tokenizer").mkdir()
    else:
        outside = tmp_path / "outside.bin"
        outside.write_bytes(b"outside")
        (snapshot / "tokenizer").unlink()
        (snapshot / "tokenizer").symlink_to(outside)
    result = runner.run_model_integrity_check(expectation)
    assert result["status"] == runner.STATUS_PREFLIGHT_FAILED
    assert result["reasons"]


def test_model_integrity_snapshot_detects_late_change(tmp_path: Path) -> None:
    expectation, _, blobs = _integrity_fixture(tmp_path)
    result = runner.run_model_integrity_check(expectation)
    assert result["status"] == "PASS"
    (blobs / "weight-a.blob").write_bytes(b"changed-after-check")
    verify = runner.verify_model_integrity_snapshot(
        result["snapshot"], expectation)
    assert verify["status"] == runner.STATUS_PREFLIGHT_FAILED


def test_model_integrity_manifest_pins_reject_changes(tmp_path: Path) -> None:
    with pytest.raises(runner.RunnerError):
        runner.load_model_integrity_expectation(
            identity=_identity(), expected_integrity_sha256="0" * 64)
    with pytest.raises(runner.RunnerError):
        runner.load_model_integrity_expectation(
            identity=_identity(), expected_weights_sha256="0" * 64)
    with pytest.raises(runner.RunnerError):
        runner.load_model_integrity_expectation(
            identity=_identity(), expected_nonweight_sha256="0" * 64)

    real = json.loads((BASE / "model/integrity_manifest.json").read_text())
    real["files"][0]["sha256"] = "0" * 64
    modified = tmp_path / "integrity_manifest.json"
    modified.write_text(json.dumps(real))
    digest = hashlib.sha256(modified.read_bytes()).hexdigest()
    with pytest.raises(runner.RunnerError):
        runner.load_model_integrity_expectation(
            identity=_identity(), integrity_path=modified,
            expected_integrity_sha256=digest)


def test_integrity_failure_blocks_api_client_and_output(
        tmp_path: Path) -> None:
    called = {"client": False, "preflight": False}

    def _client() -> Any:
        called["client"] = True
        raise AssertionError("client constructed")

    def _probe(*args: Any, **kwargs: Any) -> Any:
        called["preflight"] = True
        raise AssertionError("preflight ran")

    probes = runner.PreflightProbes(
        listener_records=_probe, process_info=_probe, is_descendant=_probe,
        gpu_inventory=_probe, compute_apps=_probe, model_list=_probe)
    code, payload = _execute(
        tmp_path, probes=probes, client=_FakeClient([], []),
        integrity_check=lambda: {
            "status": runner.STATUS_PREFLIGHT_FAILED,
            "reasons": ["weight SHA256 mismatch"]},
        integrity_verify=lambda result: {"status": "PASS"})
    assert code == 2
    assert payload["status"] == runner.STATUS_PREFLIGHT_FAILED
    assert called["client"] is False
    assert called["preflight"] is False
    assert not (tmp_path / "out").exists()


def test_default_integrity_expectation_matches_committed_manifests() -> None:
    expectation = runner.load_model_integrity_expectation(
        identity=_identity())
    assert len(expectation.files) == 16
    assert sum(item.kind == "weight" for item in expectation.files) == 4
    assert sum(item.kind == "nonweight" for item in expectation.files) == 12


# -- service / GPU / API preflight ------------------------------------------


def test_preflight_passes_with_complete_read_only_probes() -> None:
    probes, calls = _passing_probes()
    result = runner.run_service_preflight(_expectation(), probes)
    assert result["status"] == runner.STATUS_PREFLIGHT_PASS
    assert result["checks"]["endpoint_local"] is True
    assert result["checks"]["listener_found"] is True
    assert result["checks"]["process_selected"] is True
    assert result["checks"]["executable_match"] is True
    assert result["checks"]["vllm_entrypoint"] is True
    assert result["checks"]["model_path"] is True
    assert result["checks"]["served_model_arg"] is True
    assert result["checks"]["port_arg"] is True
    assert result["checks"]["authorized_gpus_present"] is True
    assert result["checks"]["service_gpu_authorized"] is True
    assert result["checks"]["api_model_list"] is True
    assert calls["model_list"] == 1


def _assert_preflight_fails(result: dict[str, Any],
                            expected_model_list_calls: int = 0) -> None:
    assert result["status"] == runner.STATUS_PREFLIGHT_FAILED
    assert result["reasons"]
    assert expected_model_list_calls == (1 if result["checks"].get(
        "api_model_list") else 0)


def test_preflight_no_listener_fails_closed() -> None:
    probes, calls = _passing_probes()
    probes = runner.PreflightProbes(
        listener_records=lambda port: [],
        process_info=probes.process_info,
        is_descendant=probes.is_descendant,
        gpu_inventory=probes.gpu_inventory,
        compute_apps=probes.compute_apps,
        model_list=probes.model_list)
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_wrong_port_fails_closed() -> None:
    result = runner.run_service_preflight(
        _expectation(endpoint="http://localhost:8004/v1"),
        _passing_probes()[0])
    _assert_preflight_fails(result)


def test_preflight_no_vllm_entrypoint_fails_closed() -> None:
    probes, calls = _passing_probes()

    def _process(pid: int) -> dict[str, Any]:
        info = _process_info(_identity()["resolved_snapshot"])
        info["cmdline"][2] = "other.module"
        return info

    probes = runner.PreflightProbes(
        listener_records=probes.listener_records, process_info=_process,
        is_descendant=probes.is_descendant,
        gpu_inventory=probes.gpu_inventory,
        compute_apps=probes.compute_apps, model_list=probes.model_list)
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_executable_mismatch_fails_closed() -> None:
    probes, calls = _passing_probes()

    def _process(pid: int) -> dict[str, Any]:
        info = _process_info(_identity()["resolved_snapshot"])
        info["executable"] = "/usr/bin/other-python"
        return info

    probes = runner.PreflightProbes(
        listener_records=probes.listener_records, process_info=_process,
        is_descendant=probes.is_descendant,
        gpu_inventory=probes.gpu_inventory,
        compute_apps=probes.compute_apps, model_list=probes.model_list)
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_model_path_mismatch_fails_closed() -> None:
    probes, calls = _passing_probes()

    def _process(pid: int) -> dict[str, Any]:
        info = _process_info("/some/other/model")
        return info

    probes = runner.PreflightProbes(
        listener_records=probes.listener_records, process_info=_process,
        is_descendant=probes.is_descendant,
        gpu_inventory=probes.gpu_inventory,
        compute_apps=probes.compute_apps, model_list=probes.model_list)
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_gpu_uuid_mismatch_fails_closed() -> None:
    probes, calls = _passing_probes()
    probes = runner.PreflightProbes(
        listener_records=probes.listener_records,
        process_info=probes.process_info,
        is_descendant=probes.is_descendant,
        gpu_inventory=lambda: [{"index": 1, "uuid": "GPU-other",
                                "name": "RTX", "memory_total_mib": 1,
                                "memory_used_mib": 0}],
        compute_apps=lambda: [{"pid": 101, "gpu_uuid": "GPU-other",
                               "used_memory_mib": 1}],
        model_list=probes.model_list)
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_service_gpu_outside_authorization_fails() -> None:
    probes, calls = _passing_probes()
    probes = runner.PreflightProbes(
        listener_records=probes.listener_records,
        process_info=probes.process_info,
        is_descendant=probes.is_descendant,
        gpu_inventory=lambda: [
            {"index": 1, "uuid": GPU, "name": "RTX",
             "memory_total_mib": 1, "memory_used_mib": 0},
            {"index": 2, "uuid": "GPU-not-authorized", "name": "RTX",
             "memory_total_mib": 1, "memory_used_mib": 1},
        ],
        compute_apps=lambda: [{"pid": 101,
                               "gpu_uuid": "GPU-not-authorized",
                               "used_memory_mib": 1}],
        model_list=probes.model_list)
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def _probes_with_listeners(records: list[dict[str, Any]],
                           *, process_host: str | None = None):
    probes, calls = _passing_probes()
    if process_host is not None:
        def process(pid: int) -> dict[str, Any]:
            return _process_info(_identity()["resolved_snapshot"],
                                 host=process_host)
    else:
        process = probes.process_info
    return runner.PreflightProbes(
        listener_records=lambda port: records,
        process_info=process,
        is_descendant=probes.is_descendant,
        gpu_inventory=probes.gpu_inventory,
        compute_apps=probes.compute_apps,
        model_list=probes.model_list), calls


def _listener(address: str = "127.0.0.1", pid: int | None = 100,
              family: str = "ipv4") -> dict[str, Any]:
    return {"family": family, "address": address, "port": 8003,
            "inode": "1", "pid": pid}


@pytest.mark.parametrize("hex_address,family,expected", [
    ("0100007F", "ipv4", "127.0.0.1"),
    ("00000000", "ipv4", "0.0.0.0"),
    ("00000000000000000000000001000000", "ipv6", "::1"),
    ("00000000000000000000000000000000", "ipv6", "::"),
])
def test_proc_address_decoding(hex_address: str, family: str,
                               expected: str) -> None:
    assert runner.SystemProbes._decode_proc_address(
        hex_address, family) == expected


@pytest.mark.parametrize("address,family", [
    ("127.0.0.1", "ipv4"),
    ("::1", "ipv6"),
])
def test_preflight_loopback_addresses_pass(address: str,
                                            family: str) -> None:
    probes, calls = _probes_with_listeners([_listener(address, family=family)])
    result = runner.run_service_preflight(_expectation(), probes)
    assert result["status"] == runner.STATUS_PREFLIGHT_PASS
    assert result["checks"]["listener_loopback"] is True
    assert calls["model_list"] == 1


def test_preflight_same_pid_ipv4_and_ipv6_loopback_pass() -> None:
    probes, calls = _probes_with_listeners([
        _listener("127.0.0.1", family="ipv4"),
        _listener("::1", family="ipv6"),
    ])
    result = runner.run_service_preflight(_expectation(), probes)
    assert result["status"] == runner.STATUS_PREFLIGHT_PASS
    assert calls["model_list"] == 1


@pytest.mark.parametrize("address,family", [
    ("0.0.0.0", "ipv4"),
    ("::", "ipv6"),
    ("203.0.113.5", "ipv4"),
    ("2001:db8::1", "ipv6"),
])
def test_preflight_non_loopback_or_wildcard_fails(address: str,
                                                   family: str) -> None:
    probes, calls = _probes_with_listeners([_listener(address, family=family)])
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_multiple_listener_pids_fails() -> None:
    probes, calls = _probes_with_listeners([
        _listener(pid=100), _listener(pid=200)])
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_unidentified_listener_pid_fails() -> None:
    probes, calls = _probes_with_listeners([_listener(pid=None)])
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_explicit_host_mismatch_fails() -> None:
    probes, calls = _probes_with_listeners(
        [_listener("::1", family="ipv6")], process_host="127.0.0.1")
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_explicit_wildcard_host_fails() -> None:
    probes, calls = _probes_with_listeners(
        [_listener("127.0.0.1")], process_host="0.0.0.0")
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_pid_mismatch_fails_closed() -> None:
    probes, calls = _passing_probes()
    probes = runner.PreflightProbes(
        listener_records=probes.listener_records,
        process_info=probes.process_info,
        is_descendant=lambda pid, ancestor: False,
        gpu_inventory=probes.gpu_inventory,
        compute_apps=probes.compute_apps,
        model_list=probes.model_list)
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_missing_model_in_api_list_fails_closed() -> None:
    calls = {"model_list": 0}

    def _model_list(endpoint: str, timeout_s: float) -> list[str]:
        calls["model_list"] += 1
        return ["other-model"]

    probes, _ = _passing_probes(model_list=_model_list)
    result = runner.run_service_preflight(_expectation(), probes)
    assert result["status"] == runner.STATUS_PREFLIGHT_FAILED
    assert calls["model_list"] == 1


def test_preflight_incomplete_process_info_fails_closed() -> None:
    probes, calls = _passing_probes()
    probes = runner.PreflightProbes(
        listener_records=probes.listener_records,
        process_info=lambda pid: {"pid": pid},
        is_descendant=probes.is_descendant,
        gpu_inventory=probes.gpu_inventory,
        compute_apps=probes.compute_apps,
        model_list=probes.model_list)
    result = runner.run_service_preflight(_expectation(), probes)
    _assert_preflight_fails(result, calls["model_list"])


def test_preflight_rejects_non_local_endpoint_before_probes() -> None:
    probes, calls = _passing_probes()
    result = runner.run_service_preflight(
        _expectation(endpoint="http://10.0.0.5:8003/v1"), probes)
    assert result["status"] == runner.STATUS_PREFLIGHT_FAILED
    assert calls["model_list"] == 0


# -- runner state machine ---------------------------------------------------


def test_all_begin_run_failures_are_not_completed(tmp_path: Path) -> None:
    fake = _FakeClient(
        [RuntimeError("no service"), RuntimeError("no service"),
         RuntimeError("no service")], [])
    code, payload = _execute(tmp_path, client=fake)
    assert code == 1
    assert payload["status"] == runner.STATUS_NOT_RUN
    assert payload["c03_status"] == runner.C03_NOT_RUN
    assert payload["real_requests_made"] == 0
    assert len(payload["cases"]) == 3
    assert all(case["status"] == runner.STATUS_NOT_RUN
               for case in payload["cases"])
    assert all(case["chat_request_attempts"] == 0
               for case in payload["cases"])


def test_first_ok_second_timeout_stops_third(tmp_path: Path) -> None:
    fake = _FakeClient([None, None, None],
                       ["stop", TimeoutError("slow")])
    code, payload = _execute(tmp_path, client=fake)
    assert code == 1
    assert payload["status"] == runner.STATUS_PARTIAL
    assert payload["real_requests_made"] == 2
    assert payload["responses_received"] == 1
    assert payload["cases"][0]["status"] == \
        runner.STATUS_INFERENCE_COMPLETED
    assert payload["cases"][1]["status"] == runner.STATUS_TIMEOUT
    assert payload["cases"][2]["status"] == runner.STATUS_NOT_RUN
    assert payload["cases"][2]["reason"] == \
        "skipped_after_transport_failure"


def test_three_requests_only_two_responses_is_partial(tmp_path: Path) -> None:
    fake = _FakeClient([None, None, None],
                       ["stop", "stop", RuntimeError("connection lost")])
    code, payload = _execute(
        tmp_path, client=fake, stop_after_transport_failure=False)
    assert code == 1
    assert payload["status"] == runner.STATUS_PARTIAL
    assert payload["real_requests_made"] == 3
    assert payload["responses_received"] == 2
    assert payload["cases"][2]["chat_request_attempted"] is True
    assert payload["cases"][2]["response_received"] is False
    assert payload["cases"][2]["status"] == runner.STATUS_ENDPOINT_ERROR


def test_policy_parse_failure_is_policy_error(tmp_path: Path) -> None:
    fake = _FakeClient([None, None, None], ["stop", "stop", "fly up"])
    code, payload = _execute(tmp_path, client=fake)
    assert code == 1
    assert payload["status"] == runner.STATUS_PARTIAL
    assert payload["real_requests_made"] == 3
    assert payload["responses_received"] == 3
    assert payload["cases"][2]["status"] == runner.STATUS_POLICY_ERROR
    assert payload["cases"][2]["strict_actions_parsed"] is False
    assert payload["cases"][2]["response_received"] is True


def test_three_completed_responses_are_completed(tmp_path: Path) -> None:
    fake = _FakeClient([None, None, None], ["stop", "stop", "stop"])
    code, payload = _execute(tmp_path, client=fake)
    assert code == 0
    assert payload["status"] == runner.STATUS_COMPLETED
    assert payload["c03_status"] == runner.C03_RUN_COMPLETED
    assert payload["real_requests_made"] == 3
    assert payload["responses_received"] == 3
    assert all(case["status"] == runner.STATUS_INFERENCE_COMPLETED
               and case["chat_request_attempts"] == 1
               and case["response_received"] for case in payload["cases"])
    records = (tmp_path / "out" / "inference_records.jsonl").read_text()
    assert len(records.splitlines()) == 3


def test_request_exception_records_request_attempted(tmp_path: Path) -> None:
    fake = _FakeClient([None], [RuntimeError("boom")])
    code, payload = _execute(tmp_path, client=fake)
    assert code == 1
    assert payload["status"] == runner.STATUS_PARTIAL
    assert payload["real_requests_made"] == 1
    assert payload["responses_received"] == 0
    case = payload["cases"][0]
    assert case["chat_request_attempted"] is True
    assert case["chat_request_attempts"] == 1
    assert case["status"] == runner.STATUS_ENDPOINT_ERROR
    assert "boom" in (case["error"] or "")


def test_authorization_failure_constructs_no_client(tmp_path: Path) -> None:
    called = {"client": False}

    def _client() -> Any:
        called["client"] = True
        raise AssertionError("client constructed")

    auth_path = _write_auth(tmp_path, _valid_auth())
    code, payload = runner.execute(
        MANIFEST, STATIC, IDENTITY_PATH, auth_path, tmp_path / "out",
        rights_path=RIGHTS_PATH, schema_path=SCHEMA_PATH,
        code_state=_code_state(git_sha="b" * 40),
        preflight_probes=_sentinel_probes(),
        client_factory=_client)
    assert code == 2
    assert payload["status"] == runner.STATUS_NOT_AUTHORIZED
    assert called["client"] is False
    assert not (tmp_path / "out").exists()


def test_preflight_failure_constructs_no_client(tmp_path: Path) -> None:
    called = {"client": False}

    def _client() -> Any:
        called["client"] = True
        raise AssertionError("client constructed")

    probes, _ = _passing_probes()
    failing = runner.PreflightProbes(
        listener_records=lambda port: [],
        process_info=probes.process_info,
        is_descendant=probes.is_descendant,
        gpu_inventory=probes.gpu_inventory,
        compute_apps=probes.compute_apps,
        model_list=probes.model_list)
    auth_path = _write_auth(tmp_path, _valid_auth())
    code, payload = runner.execute(
        MANIFEST, STATIC, IDENTITY_PATH, auth_path, tmp_path / "out",
        rights_path=RIGHTS_PATH, schema_path=SCHEMA_PATH,
        code_state=_code_state(), preflight_probes=failing,
        client_factory=_client, ledger_dir=tmp_path / "ledger",
        model_integrity_check=lambda: {
            "status": "PASS", "snapshot": [],
            "snapshot_root": _identity()["resolved_snapshot"]},
        model_integrity_verify=lambda result: {"status": "PASS"})
    assert code == 2
    assert payload["status"] == runner.STATUS_PREFLIGHT_FAILED
    assert payload["c03_status"] == runner.C03_NOT_RUN_PREFLIGHT_FAILED
    assert payload["real_requests_made"] == 0
    assert called["client"] is False
    assert not (tmp_path / "out").exists()


def test_unpinned_schema_is_rejected(tmp_path: Path) -> None:
    permissive = tmp_path / "permissive.schema.json"
    permissive.write_text(json.dumps({"type": "object"}))
    auth_path = _write_auth(tmp_path, _valid_auth())
    code, payload = runner.execute(
        MANIFEST, STATIC, IDENTITY_PATH, auth_path, tmp_path / "out",
        rights_path=RIGHTS_PATH, schema_path=permissive,
        code_state=_code_state(), preflight_probes=_sentinel_probes(),
        client_factory=lambda: (_ for _ in ()).throw(
            AssertionError("client constructed")))
    assert code == 2
    assert payload["status"] == runner.STATUS_NOT_AUTHORIZED
    assert "pinned" in payload["reason"]
    assert not (tmp_path / "out").exists()


def test_missing_authorization_file_constructs_no_client(
        tmp_path: Path) -> None:
    called = {"client": False}

    def _client() -> Any:
        called["client"] = True
        raise AssertionError("client constructed")

    code, payload = runner.execute(
        MANIFEST, STATIC, IDENTITY_PATH,
        tmp_path / "missing-authorization.json", tmp_path / "out",
        rights_path=RIGHTS_PATH, schema_path=SCHEMA_PATH,
        code_state=_code_state(), preflight_probes=_sentinel_probes(),
        client_factory=_client)
    assert code == 2
    assert payload["status"] == runner.STATUS_NOT_AUTHORIZED
    assert called["client"] is False
    assert not (tmp_path / "out").exists()


def test_instrumented_client_enforces_request_budgets() -> None:
    fake = _FakeClient([], ["stop", "stop", "stop"])
    hub = runner.TraceHub(runner.ClientTrace())
    client = runner._InstrumentedClient(fake, hub)
    for _ in range(3):
        hub.current = runner.ClientTrace()
        client.chat.completions.create()
    assert hub.total_chat_attempts == 3
    assert len(fake.completions.calls) == 3
    hub.current = runner.ClientTrace()
    with pytest.raises(runner.RunnerError):
        client.chat.completions.create()
    assert len(fake.completions.calls) == 3


def test_plan_is_strictly_offline(
        monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("plan touched network/client")

    monkeypatch.setattr(runner, "_default_openai_client", _boom)
    monkeypatch.setattr(runner.urllib.request, "urlopen", _boom)
    payload = runner.plan(MANIFEST, STATIC, IDENTITY_PATH, RIGHTS_PATH)
    assert payload["status"] == "PLAN_READY"
    assert payload["c03_status"] == runner.C03_NOT_RUN_NOT_AUTHORIZED


def test_plan_payload_bindings() -> None:
    payload = runner.plan(MANIFEST, STATIC, IDENTITY_PATH, RIGHTS_PATH)
    assert payload["status"] == "PLAN_READY"
    assert payload["c03_status"] == runner.C03_NOT_RUN_NOT_AUTHORIZED
    assert payload["manifest_sha256"] == runner._sha256_file(MANIFEST)
    assert payload["model_identity_sha256"] == \
        runner._sha256_file(IDENTITY_PATH)
    assert payload["rights_position_sha256"] == \
        runner._sha256_file(RIGHTS_PATH)
    assert payload["request_config_sha256"] == \
        runner._request_config_sha256(_manifest())
    assert payload["frozen_cases"] == runner._frozen_cases()
    assert len(payload["cases"]) == 3
    assert payload["authorization_schema_sha256"] == \
        runner._sha256_file(SCHEMA_PATH)

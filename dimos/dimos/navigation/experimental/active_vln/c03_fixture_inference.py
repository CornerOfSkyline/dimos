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

"""M3-02C C-03 fixture inference entry (gated; not run in REWORK-02).

``--plan`` is strictly offline: it loads the three verified replay fixtures,
the model identity, the rights position and the authorization schema, and
prints the exact requests that would be sent.  It never constructs an OpenAI
client, never accesses a service and never creates an output directory.

``--execute`` is a future, separately authorized path.  It requires a strict,
versioned operator authorization bound to the code SHA, a clean worktree, the
fixture manifest and exact cases, the model identity/rights documents, the
endpoint/model and the authorized GPU UUIDs.  It then performs a read-only
process/GPU/API preflight and only afterward constructs an OpenAI client.

The runner distinguishes a request that was actually attempted from a
``begin_run`` failure.  ``COMPLETED`` requires one real Chat Completions
request and one response for each of the three cases.  No action is executed.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import stat as stat_module
import subprocess
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlparse
import urllib.request
import uuid

import jsonschema

from dimos.navigation.experimental.active_vln.fixture_loader import (
    FixtureCase,
    load_fixture_cases,
)
from dimos.navigation.experimental.active_vln.policy_adapter import (
    ActiveVlnPolicyAdapter,
    PolicyModelIdentity,
)
from dimos.simulation.isaac_go2.observation import ObservationBinder

EXPECTED_TASK = "M3-02C"
AUTHORIZATION_SCHEMA_VERSION = "m3_02c.c03_authorization/1"
EXPECTED_WEIGHTS_MANIFEST_SHA256 = (
    "5d0a42ca346c1e4601268e891a20b96b15769be07e8c56c8034d8fdb0ca3bb41")
EXPECTED_MODEL_REPO = "Arvil/Qwen2.5-VL-3B_rl_r2r_4000"
EXPECTED_MODEL_REVISION = "160987313e3e869705f42400d1b8f28177044518"
EXPECTED_SERVED_MODEL = "activevln"
EXPECTED_ENDPOINT = "http://localhost:8003/v1"
EXPECTED_VLLM_ENTRYPOINT = "vllm.entrypoints.openai.api_server"
EXPECTED_AUTH_SCHEMA_SHA256 = (
    "61c93ddf4f57a35ce62e918d82179e87a583956dcc941a8e0a792638e422bd83")
EXPECTED_WEIGHTS_MANIFEST_FILE_SHA256 = (
    "5d0a42ca346c1e4601268e891a20b96b15769be07e8c56c8034d8fdb0ca3bb41")
EXPECTED_NONWEIGHT_MANIFEST_FILE_SHA256 = (
    "dd7d030fffab9d9b79aac39a49605fe447413f32eea8e0280c14db3436b89763")
EXPECTED_INTEGRITY_MANIFEST_SHA256 = (
    "1b280a1c8457062bb90fb7d636c78883f2a2e8e242b57c064887c97c51467533")

DEFAULT_MANIFEST = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                    "fixture_manifest.json")
DEFAULT_STATIC_ROOT = ("artifacts/vln_m3/m3_02b_observation_contract/"
                       "run/static")
DEFAULT_IDENTITY = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                    "model_identity.json")
DEFAULT_RIGHTS = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                  "model_rights_position.json")
DEFAULT_AUTH_SCHEMA = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                       "c03_authorization.schema.json")
DEFAULT_AUTH_TEMPLATE = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                         "c03_authorization.template.json")
DEFAULT_WEIGHTS_MANIFEST = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                            "model/weights.sha256")
DEFAULT_NONWEIGHT_MANIFEST = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                              "model/nonweight.sha256")
DEFAULT_INTEGRITY_MANIFEST = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                              "model/integrity_manifest.json")

STATUS_NOT_AUTHORIZED = "NOT_AUTHORIZED"
STATUS_PREFLIGHT_FAILED = "PREFLIGHT_FAILED"
STATUS_NOT_RUN = "NOT_RUN"
STATUS_REQUEST_ATTEMPTED = "REQUEST_ATTEMPTED"
STATUS_INFERENCE_COMPLETED = "INFERENCE_COMPLETED"
STATUS_POLICY_ERROR = "POLICY_ERROR"
STATUS_TIMEOUT = "TIMEOUT"
STATUS_ENDPOINT_ERROR = "ENDPOINT_ERROR"
STATUS_PARTIAL = "PARTIAL"
STATUS_COMPLETED = "COMPLETED"
STATUS_RUNNER_ERROR = "RUNNER_ERROR"
STATUS_PREFLIGHT_PASS = "PASS"

C03_NOT_RUN_NOT_AUTHORIZED = "NOT_RUN_NOT_AUTHORIZED"
C03_NOT_RUN_PREFLIGHT_FAILED = "NOT_RUN_PREFLIGHT_FAILED"
C03_NOT_RUN = "NOT_RUN"
C03_PARTIAL = "PARTIAL"
C03_RUN_COMPLETED = "RUN_COMPLETED"

#: Frozen case identity.  The manifest SHA alone is not sufficient: the
#: authorization must bind and the runtime must re-check this exact set.
EXPECTED_FROZEN_CASES: tuple[dict[str, str], ...] = (
    {
        "case_id": "c03-case-0",
        "instruction": "Walk forward toward the far wall and stop.",
        "source_envelope_id":
            "38ad9092068b9ef790cb314a664f069f08cebd0fe210b751d439b6c6b19bd316",
        "source_image_sha256":
            "f4ad3e7bb0decc21223f74c53300049fa024b07f112569a3ed09795f6e5ee211",
    },
    {
        "case_id": "c03-case-1",
        "instruction": "Turn slightly right and stop.",
        "source_envelope_id":
            "c5ff2ad002ad6072527cc10fcd00966f8ecc98ef4bcb46840e5e4e448dc104b6",
        "source_image_sha256":
            "eee7a6847c464eb85267f862eb11e81b389d03c2b01da292af57768a38732810",
    },
    {
        "case_id": "c03-case-2",
        "instruction": "Walk forward and stop near the colored markers.",
        "source_envelope_id":
            "3b42b6f512e805478da181e8553b6014aaa15837de2e41cf01740b62714aa5be",
        "source_image_sha256":
            "0db8abe1b3f1f0af6f15c2353ff1131fbc940512331bcab7e60f1c3ba8af110d",
    },
)


class RunnerError(RuntimeError):
    """The fixture, identity, rights or authorization is not the pinned set."""


class AuthorizationAlreadyConsumedError(RunnerError):
    """This authorization identity or scope has already been claimed."""


# ---------------------------------------------------------------------------
# Small helpers


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[5]


def _resolve(path: str | Path) -> Path:
    candidate = Path(path)
    return candidate if candidate.is_absolute() else _repo_root() / candidate


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: str | Path) -> str:
    return _sha256_bytes(_resolve(path).read_bytes())


def _canonical_sha256(value: Any) -> str:
    return _sha256_bytes(json.dumps(
        value, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def _read_json_with_sha(path: str | Path) -> tuple[dict[str, Any], str]:
    data = _resolve(path).read_bytes()
    return json.loads(data), _sha256_bytes(data)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RunnerError(message)


def _case_identity(cases: list[FixtureCase]) -> list[dict[str, str]]:
    return [{
        "case_id": case.case_id,
        "instruction": case.instruction,
        "source_envelope_id": case.source_envelope_id,
        "source_image_sha256": case.source_image_sha256,
    } for case in cases]


def _manifest_case_identity(manifest: dict[str, Any]) -> list[dict[str, str]]:
    cases = manifest.get("cases")
    _require(isinstance(cases, list), "manifest cases are missing")
    return [{
        "case_id": case.get("case_id"),
        "instruction": case.get("instruction"),
        "source_envelope_id": case.get("envelope_id"),
        "source_image_sha256": case.get("image_sha256"),
    } for case in cases]


def _request_config_sha256(manifest: dict[str, Any]) -> str:
    return _canonical_sha256(manifest["request_config"])


def _frozen_cases() -> list[dict[str, str]]:
    return [dict(case) for case in EXPECTED_FROZEN_CASES]


# ---------------------------------------------------------------------------
# One-time authorization ledger and write-once output


def default_ledger_dir() -> Path:
    xdg = os.environ.get("XDG_STATE_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "state"
    return base / "dimos" / "c03_authorization_ledger"


def authorization_scope_sha256(authorization: dict[str, Any]) -> str:
    """A stable scope digest that ignores id/time/operator changes."""
    scope = {key: value for key, value in authorization.items()
             if key not in ("authorization_id", "authorized_at", "operator")}
    return _canonical_sha256(scope)


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_all(fd: int, payload: bytes) -> None:
    view = memoryview(payload)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _exclusive_write(path: Path, payload: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        _write_all(fd, payload)
        os.fsync(fd)
    finally:
        os.close(fd)


def _read_claim(path: Path) -> dict[str, Any]:
    try:
        record = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise RunnerError(f"authorization ledger entry is corrupt: {exc}")
    if not isinstance(record, dict):
        raise RunnerError("authorization ledger entry is not an object")
    return record


def claim_authorization(authorization: dict[str, Any], *,
                        authorization_sha256: str, code_sha: str,
                        ledger_dir: str | Path | None = None) -> dict[str, Any]:
    """Claim an authorization exactly once using O_CREAT|O_EXCL entries.

    Both the authorization id and a scope digest are claimed.  The latter
    prevents changing an id, timestamp or operator field from reusing the
    same granted scope under a copied file.  Claims are never removed.
    """
    authorization_id = str(authorization.get("authorization_id", ""))
    try:
        uuid.UUID(authorization_id)
    except (ValueError, AttributeError) as exc:
        raise RunnerError(f"invalid authorization_id: {exc}")
    scope_sha = authorization_scope_sha256(authorization)
    ledger = Path(ledger_dir) if ledger_dir is not None else default_ledger_dir()
    if ledger.is_symlink():
        raise RunnerError("authorization ledger must not be a symlink")
    try:
        ledger.mkdir(parents=True, mode=0o700, exist_ok=True)
        os.chmod(ledger, 0o700)
    except OSError as exc:
        raise RunnerError(f"authorization ledger is not usable: {exc}")
    if not ledger.is_dir():
        raise RunnerError("authorization ledger is not a directory")
    if stat_module.S_IMODE(ledger.stat().st_mode) & 0o077:
        raise RunnerError("authorization ledger permissions are not private")

    id_path = ledger / f"id-{authorization_id}.json"
    scope_path = ledger / f"scope-{scope_sha}.json"
    # Pre-checks give a clean rejection in the common sequential case; the
    # exclusive creates below are the actual race-safe gate.
    if id_path.exists():
        _read_claim(id_path)
        raise AuthorizationAlreadyConsumedError(
            "authorization_id has already been consumed")
    if scope_path.exists():
        _read_claim(scope_path)
        raise AuthorizationAlreadyConsumedError(
            "authorization scope has already been consumed")

    record = {
        "authorization_id": authorization_id,
        "authorization_sha256": authorization_sha256,
        "scope_sha256": scope_sha,
        "code_git_sha": code_sha,
        "claimed_at": datetime.now(timezone.utc).isoformat(),
        "run_instance_id": str(uuid.uuid4()),
        "pid": os.getpid(),
    }
    payload = (json.dumps(record, sort_keys=True) + "\n").encode("utf-8")
    try:
        _exclusive_write(id_path, payload)
    except FileExistsError:
        _read_claim(id_path)
        raise AuthorizationAlreadyConsumedError(
            "authorization_id has already been consumed")
    except OSError as exc:
        raise RunnerError(f"authorization ledger is not writable: {exc}")
    _fsync_dir(ledger)
    try:
        _exclusive_write(scope_path, payload)
    except FileExistsError:
        _read_claim(scope_path)
        raise AuthorizationAlreadyConsumedError(
            "authorization scope has already been consumed")
    except OSError as exc:
        raise RunnerError(f"authorization ledger is not writable: {exc}")
    _fsync_dir(ledger)
    return record


def check_output_path(output_dir: str | Path) -> Path:
    """Fail-closed pre-check: the caller's exact path must not exist."""
    path = Path(output_dir)
    if os.path.lexists(path):
        raise RunnerError("output path already exists; refusing to overwrite")
    if not path.parent.is_dir():
        raise RunnerError("output parent directory is not available")
    return path


def create_output_dir(path: Path) -> Path:
    try:
        os.mkdir(path, 0o700)
    except FileExistsError:
        raise RunnerError("output path already exists; refusing to overwrite")
    except OSError as exc:
        raise RunnerError(f"output directory could not be created: {exc}")
    return path


# ---------------------------------------------------------------------------
# Fixture / model / rights loading


def load_verified_identity(identity_path: str | Path) -> dict[str, Any]:
    identity = json.loads(_resolve(identity_path).read_text())
    _require(identity.get("task") == EXPECTED_TASK,
             f"identity task {identity.get('task')!r} != {EXPECTED_TASK!r}")
    _require(identity.get("status") == "VERIFIED_MATCHES_M3_02A",
             "checkpoint identity is not VERIFIED_MATCHES_M3_02A")
    _require(identity.get("weights_manifest_matches_m3_02a") is True,
             "checkpoint identity does not match M3-02A")
    _require(identity.get("repo") == EXPECTED_MODEL_REPO,
             f"identity repo {identity.get('repo')!r} != "
             f"{EXPECTED_MODEL_REPO!r}")
    _require(identity.get("revision") == EXPECTED_MODEL_REVISION,
             f"identity revision {identity.get('revision')!r} != "
             f"{EXPECTED_MODEL_REVISION!r}")
    digest = identity.get("weights_manifest_sha256")
    _require(digest == EXPECTED_WEIGHTS_MANIFEST_SHA256,
             f"weights manifest digest {digest!r} != verified "
             f"{EXPECTED_WEIGHTS_MANIFEST_SHA256}")
    for key in ("resolved_snapshot", "local_path"):
        _require(isinstance(identity.get(key), str) and bool(identity[key]),
                 f"identity {key} is missing")
    return identity


def load_manifest(manifest_path: str | Path) -> dict[str, Any]:
    manifest = json.loads(_resolve(manifest_path).read_text())
    config = manifest.get("request_config")
    _require(isinstance(config, dict), "request_config is missing")
    _require(config.get("model") == EXPECTED_SERVED_MODEL,
             f"request model {config.get('model')!r} != "
             f"{EXPECTED_SERVED_MODEL!r}")
    _require(config.get("base_url") == EXPECTED_ENDPOINT,
             f"request endpoint {config.get('base_url')!r} != "
             f"{EXPECTED_ENDPOINT!r}")
    _require(isinstance(config.get("request_timeout_s"), (int, float))
             and config["request_timeout_s"] > 0,
             "request_timeout_s must be a positive finite value")
    _require(isinstance(config.get("max_pixels"), int)
             and config["max_pixels"] > 0,
             "max_pixels must be a positive integer")
    return manifest


def _validate_rights_document(rights: dict[str, Any]) -> None:
    _require(rights.get("task") == EXPECTED_TASK,
             "rights position task mismatch")
    _require(rights.get("status") == "RESEARCH_POSITION_RECORDED",
             "rights position status is not RESEARCH_POSITION_RECORDED")
    model = rights.get("model")
    _require(isinstance(model, dict), "rights position model is missing")
    _require(model.get("repo") == EXPECTED_MODEL_REPO,
             "rights position model repo mismatch")
    _require(model.get("revision") == EXPECTED_MODEL_REVISION,
             "rights position model revision mismatch")
    operator = rights.get("operator_position")
    _require(isinstance(operator, dict),
             "rights position operator_position is missing")
    use = str(operator.get("use", "")).lower()
    _require("internal non-commercial research" in use,
             "rights position does not state internal non-commercial research")
    _require("not permitted" in str(
        operator.get("redistribution", "")).lower(),
        "rights position does not prohibit redistribution")
    _require("not permitted" in str(
        operator.get("commercial_deployment", "")).lower(),
        "rights position does not prohibit commercial deployment")
    _require(bool(operator.get("residual_risk")),
             "rights position residual risk is missing")
    note = str(operator.get("authorization_note", "")).lower()
    _require("does not replace rights-holder permission" in note,
             "rights position does not state that engineering authorization "
             "is not rights-holder permission")
    layers = rights.get("layers")
    _require(isinstance(layers, dict), "rights position layers are missing")
    rl = layers.get("rl_checkpoint")
    _require(isinstance(rl, dict) and rl.get("license") is None,
             "rights position does not record the missing checkpoint licence")


def load_rights_position(rights_path: str | Path) -> tuple[dict[str, Any], str]:
    rights, digest = _read_json_with_sha(rights_path)
    _validate_rights_document(rights)
    return rights, digest


# ---------------------------------------------------------------------------
# Authorization document / binding validation


def _load_authorization_document(
        authorization_path: str | Path,
        schema_path: str | Path) -> tuple[dict[str, Any] | None, list[str]]:
    path = _resolve(authorization_path)
    if not path.is_file():
        return None, ["authorization file is missing"]
    try:
        schema_bytes = _resolve(schema_path).read_bytes()
        if _sha256_bytes(schema_bytes) != EXPECTED_AUTH_SCHEMA_SHA256:
            return None, ["authorization schema is not the pinned version"]
        schema = json.loads(schema_bytes)
        jsonschema.Draft7Validator.check_schema(schema)
    except (OSError, json.JSONDecodeError, jsonschema.SchemaError) as exc:
        return None, [f"authorization schema is unavailable: {exc}"]
    try:
        authorization = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        return None, [f"authorization file is unreadable: {exc}"]
    validator = jsonschema.Draft7Validator(
        schema, format_checker=jsonschema.FormatChecker())
    errors = [
        f"{'/'.join(str(x) for x in error.path) or '<root>'}: "
        f"{error.message}"
        for error in validator.iter_errors(authorization)
    ]
    if errors:
        return None, errors
    return authorization, []


def read_code_state(repo_root: str | Path | None = None) -> dict[str, Any]:
    root = Path(repo_root) if repo_root is not None else _repo_root()

    def _git(args: list[str]) -> str:
        proc = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True,
            timeout=30)
        if proc.returncode != 0:
            raise RunnerError(
                f"git {' '.join(args)} failed: "
                f"{(proc.stderr or '').strip()[:120]}")
        return (proc.stdout or "").strip()

    return {
        "git_sha": _git(["rev-parse", "HEAD"]),
        "worktree_clean": not bool(_git(["status", "--porcelain"])),
        "branch": _git(["branch", "--show-current"]),
    }


def validate_authorization_bindings(
        authorization: dict[str, Any], *,
        manifest: dict[str, Any],
        manifest_sha256: str,
        identity: dict[str, Any],
        identity_sha256: str,
        rights_sha256: str,
        runtime_cases: list[FixtureCase],
        code_state: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    frozen = _frozen_cases()
    if authorization.get("c03_authorized") is not True:
        errors.append("c03_authorized is not true")
    if authorization.get("schema_version") != \
            AUTHORIZATION_SCHEMA_VERSION:
        errors.append("authorization schema version mismatch")
    if authorization.get("task_id") != EXPECTED_TASK:
        errors.append("authorization task id mismatch")
    if not str(authorization.get("operator", "")).strip():
        errors.append("authorization operator is missing")
    if not str(authorization.get("authorized_at", "")).strip():
        errors.append("authorization time is missing")
    auth_fixture = authorization["fixture"]
    auth_model = authorization["model"]
    auth_rights = authorization["rights"]
    auth_limits = authorization["limits"]

    if auth_fixture.get("manifest_sha256") != manifest_sha256:
        errors.append("fixture manifest SHA256 does not match")
    if auth_fixture.get("request_config_sha256") != \
            _request_config_sha256(manifest):
        errors.append("request config SHA256 does not match")
    if auth_fixture.get("cases") != frozen:
        errors.append("authorization cases are not the frozen three cases")
    if _manifest_case_identity(manifest) != frozen:
        errors.append("manifest cases are not the frozen three cases")
    if _case_identity(runtime_cases) != frozen:
        errors.append("runtime cases are not the frozen three cases")

    if auth_model.get("repo") != identity.get("repo"):
        errors.append("model repo does not match the identity file")
    if auth_model.get("revision") != identity.get("revision"):
        errors.append("model revision does not match the identity file")
    if auth_model.get("weights_manifest_sha256") != \
            identity.get("weights_manifest_sha256"):
        errors.append("weights digest does not match the identity file")
    if auth_model.get("model_identity_file_sha256") != identity_sha256:
        errors.append("model identity file SHA256 does not match")
    if auth_model.get("served_model") != EXPECTED_SERVED_MODEL:
        errors.append("served model does not match")
    if auth_model.get("endpoint") != EXPECTED_ENDPOINT:
        errors.append("endpoint does not match")
    gpu_uuids = auth_model.get("gpu_uuids")
    if not isinstance(gpu_uuids, list) or not gpu_uuids or \
            len(set(gpu_uuids)) != len(gpu_uuids):
        errors.append("authorized GPU UUID list is empty or duplicated")

    if auth_rights.get("model_rights_position_sha256") != rights_sha256:
        errors.append("rights position SHA256 does not match")
    if auth_rights.get("rights_position_acknowledged") is not True:
        errors.append("rights position is not acknowledged")
    if auth_rights.get("use_scope") != \
            "internal_non_commercial_research_validation":
        errors.append("rights use scope is not the bounded research scope")
    if auth_rights.get("weight_license_risk_acknowledged") is not True:
        errors.append("weight licence risk is not acknowledged")
    if auth_rights.get(
            "operator_authorization_is_not_rights_holder_permission") \
            is not True:
        errors.append("operator/rights-holder distinction is not acknowledged")

    expected_limits = {
        "max_cases": 3,
        "max_requests_per_case": 1,
        "max_total_requests": 3,
        "max_retries": 0,
        "allow_action_execution": False,
        "allow_extra_cases": False,
        "allow_model_or_config_change": False,
    }
    if auth_limits != expected_limits:
        errors.append("authorization limits are not the frozen bounded limits")

    auth_code = authorization["code"]
    if auth_code.get("git_sha") != code_state.get("git_sha"):
        errors.append("runtime code SHA does not match the authorization")
    if auth_code.get("worktree_clean") is not True:
        errors.append("authorization requires a clean worktree")
    if code_state.get("worktree_clean") is not True:
        errors.append("runtime worktree is not clean")

    return errors


# ---------------------------------------------------------------------------
# Read-only model file integrity


@dataclass(frozen=True)
class ModelFileExpectation:
    name: str
    kind: str
    size: int
    sha256: str


@dataclass(frozen=True)
class ModelIntegrityExpectation:
    snapshot: str
    blob_root: str
    files: tuple[ModelFileExpectation, ...]


def _sha256_path(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _parse_hash_manifest(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line_number, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise RunnerError(
                f"{path}:{line_number}: malformed hash manifest line")
        digest, name = parts[0].strip(), parts[1].strip()
        name = Path(name).name
        if not name or name in entries:
            raise RunnerError(
                f"{path}:{line_number}: duplicate or empty file name")
        entries[name] = digest
    return entries


def load_model_integrity_expectation(
        *,
        identity: dict[str, Any] | None = None,
        integrity_path: str | Path = DEFAULT_INTEGRITY_MANIFEST,
        expected_integrity_sha256: str = EXPECTED_INTEGRITY_MANIFEST_SHA256,
        weights_path: str | Path = DEFAULT_WEIGHTS_MANIFEST,
        expected_weights_sha256: str = EXPECTED_WEIGHTS_MANIFEST_FILE_SHA256,
        nonweight_path: str | Path = DEFAULT_NONWEIGHT_MANIFEST,
        expected_nonweight_sha256: str =
            EXPECTED_NONWEIGHT_MANIFEST_FILE_SHA256,
        ) -> ModelIntegrityExpectation:
    identity = identity or load_verified_identity(DEFAULT_IDENTITY)
    integrity_file = _resolve(integrity_path)
    integrity_bytes = integrity_file.read_bytes()
    _require(_sha256_bytes(integrity_bytes) == expected_integrity_sha256,
             "model integrity manifest SHA256 is not pinned")
    integrity = json.loads(integrity_bytes)
    _require(integrity.get("repo") == identity.get("repo"),
             "integrity manifest repo mismatch")
    _require(integrity.get("revision") == identity.get("revision"),
             "integrity manifest revision mismatch")
    _require(integrity.get("snapshot_revision") == identity.get("revision"),
             "integrity manifest snapshot revision mismatch")

    weights_file = _resolve(weights_path)
    nonweight_file = _resolve(nonweight_path)
    weights_bytes = weights_file.read_bytes()
    nonweight_bytes = nonweight_file.read_bytes()
    _require(_sha256_bytes(weights_bytes) == expected_weights_sha256,
             "weights manifest SHA256 is not pinned")
    _require(_sha256_bytes(nonweight_bytes) == expected_nonweight_sha256,
             "nonweight manifest SHA256 is not pinned")
    _require(integrity.get("weights_manifest_sha256")
             == expected_weights_sha256,
             "integrity manifest weights manifest digest mismatch")
    _require(integrity.get("nonweight_manifest_sha256")
             == expected_nonweight_sha256,
             "integrity manifest nonweight manifest digest mismatch")
    weights = _parse_hash_manifest(weights_file)
    nonweight = _parse_hash_manifest(nonweight_file)
    _require(len(weights) == 4, "weights manifest must list four shards")
    _require(len(nonweight) == 12,
             "nonweight manifest must list twelve files")

    declared = integrity.get("files")
    _require(isinstance(declared, list), "integrity files are missing")
    by_name: dict[str, ModelFileExpectation] = {}
    for entry in declared:
        _require(isinstance(entry, dict), "integrity file entry is invalid")
        name = str(entry.get("name", ""))
        kind = str(entry.get("kind", ""))
        size = entry.get("size")
        digest = str(entry.get("sha256", ""))
        _require(name and name not in by_name,
                 "integrity file name is empty or duplicated")
        _require(kind in ("weight", "nonweight"),
                 f"unexpected integrity kind for {name}")
        _require(isinstance(size, int) and size >= 0,
                 f"invalid size for {name}")
        by_name[name] = ModelFileExpectation(name, kind, size, digest)

    _require(set(by_name) == set(weights) | set(nonweight),
             "integrity manifest file set is not the frozen file set")
    _require(integrity.get("file_count") == len(by_name),
             "integrity manifest file_count mismatch")
    identity_weights = {
        item.get("file"): item.get("bytes")
        for item in identity.get("weights", [])
        if isinstance(item, dict)
    }
    for name, digest in weights.items():
        entry = by_name[name]
        _require(entry.kind == "weight", f"{name} is not marked as a weight")
        _require(entry.sha256 == digest, f"{name} weight SHA256 mismatch")
        _require(entry.size == identity_weights.get(name),
                 f"{name} weight size does not match model identity")
    for name, digest in nonweight.items():
        entry = by_name[name]
        _require(entry.kind == "nonweight",
                 f"{name} is not marked as non-weight")
        _require(entry.sha256 == digest, f"{name} nonweight SHA256 mismatch")

    snapshot = os.path.realpath(str(identity["resolved_snapshot"]))
    blob_root = str(Path(snapshot).parents[1] / "blobs")
    return ModelIntegrityExpectation(
        snapshot=snapshot, blob_root=blob_root,
        files=tuple(by_name[name] for name in sorted(by_name)))


def run_model_integrity_check(
        expectation: ModelIntegrityExpectation,
        hash_file: Callable[[Path], str] = _sha256_path) -> dict[str, Any]:
    """Hash and verify the exact frozen file set under the model snapshot."""
    root = Path(expectation.snapshot)
    result: dict[str, Any] = {
        "status": STATUS_PREFLIGHT_FAILED,
        "reasons": [],
        "snapshot": [],
        "snapshot_root": str(root),
        "blob_root": str(expectation.blob_root),
        "checks": {},
    }

    def fail(message: str) -> dict[str, Any]:
        result["reasons"].append(message)
        return result

    if not root.is_dir():
        return fail(f"model snapshot is not a directory: {root}")
    if os.path.realpath(root) != os.path.realpath(expectation.snapshot):
        return fail("model snapshot path changed")
    try:
        actual_names = {entry.name for entry in root.iterdir()}
    except OSError as exc:
        return fail(f"cannot list model snapshot: {exc}")
    expected_names = {entry.name for entry in expectation.files}
    if actual_names != expected_names:
        unexpected = sorted(actual_names - expected_names)
        missing = sorted(expected_names - actual_names)
        return fail(f"model file set changed (unexpected={unexpected[:5]}, "
                    f"missing={missing[:5]})")

    allowed_blob_root = Path(expectation.blob_root)
    for entry in expectation.files:
        path = root / entry.name
        try:
            link_stat = path.lstat()
        except OSError as exc:
            return fail(f"{entry.name}: cannot stat: {exc}")
        if stat_module.S_ISLNK(link_stat.st_mode):
            try:
                target = path.resolve(strict=True)
            except OSError as exc:
                return fail(f"{entry.name}: broken symlink: {exc}")
            if not target.is_file():
                return fail(f"{entry.name}: symlink target is not a file")
            if not _is_within(target, allowed_blob_root):
                return fail(f"{entry.name}: symlink target is outside the "
                            "approved model cache")
        elif stat_module.S_ISREG(link_stat.st_mode):
            target = path
            if not _is_within(target, root):
                return fail(f"{entry.name}: regular file escapes the snapshot")
        else:
            return fail(f"{entry.name}: not a regular file or symlink")
        try:
            target_stat = target.stat()
        except OSError as exc:
            return fail(f"{entry.name}: cannot stat target: {exc}")
        if target_stat.st_size != entry.size:
            return fail(f"{entry.name}: size {target_stat.st_size} != "
                        f"{entry.size}")
        try:
            digest = hash_file(target)
        except OSError as exc:
            return fail(f"{entry.name}: cannot read for hashing: {exc}")
        if digest != entry.sha256:
            return fail(f"{entry.name}: SHA256 mismatch")
        result["snapshot"].append({
            "name": entry.name,
            "kind": entry.kind,
            "size": entry.size,
            "sha256": entry.sha256,
            "path": str(path),
            "target": str(target),
            "mtime_ns": target_stat.st_mtime_ns,
            "inode": target_stat.st_ino,
        })
    result["checks"]["file_set"] = True
    result["checks"]["hashes"] = True
    result["status"] = "PASS"
    return result


def verify_model_integrity_snapshot(
        snapshot: list[dict[str, Any]],
        expectation: ModelIntegrityExpectation) -> dict[str, Any]:
    """Confirm no file changed after the full hash check, without rehashing."""
    expected = {entry.name: entry for entry in expectation.files}
    if {item.get("name") for item in snapshot} != set(expected):
        return {"status": STATUS_PREFLIGHT_FAILED,
                "reasons": ["integrity snapshot file set changed"]}
    for item in snapshot:
        name = str(item["name"])
        target = Path(str(item["target"]))
        path = Path(str(item.get("path", item["target"])))
        try:
            current_target = path.resolve(strict=True)
            current = current_target.stat()
        except OSError as exc:
            return {"status": STATUS_PREFLIGHT_FAILED,
                    "reasons": [f"{name}: file disappeared: {exc}"]}
        if current_target != target:
            return {"status": STATUS_PREFLIGHT_FAILED,
                    "reasons": [f"{name}: symlink target changed"]}
        if current.st_size != item.get("size") or                 current.st_mtime_ns != item.get("mtime_ns") or                 current.st_ino != item.get("inode"):
            return {"status": STATUS_PREFLIGHT_FAILED,
                    "reasons": [f"{name}: file changed after integrity check"]}
    return {"status": "PASS", "reasons": []}


def default_model_integrity_check(
        identity: dict[str, Any] | None = None) -> dict[str, Any]:
    identity = identity or load_verified_identity(DEFAULT_IDENTITY)
    expectation = load_model_integrity_expectation(identity=identity)
    return run_model_integrity_check(expectation)


def default_model_integrity_verify(
        result: dict[str, Any],
        identity: dict[str, Any] | None = None) -> dict[str, Any]:
    identity = identity or load_verified_identity(DEFAULT_IDENTITY)
    expectation = load_model_integrity_expectation(identity=identity)
    return verify_model_integrity_snapshot(result.get("snapshot", []),
                                           expectation)


# ---------------------------------------------------------------------------
# Read-only service / GPU / API preflight


@dataclass(frozen=True)
class ServiceExpectation:
    endpoint: str
    served_model: str
    model_root_resolved: str
    model_root_local: str
    gpu_uuids: tuple[str, ...]
    timeout_s: float = 15.0


@dataclass(frozen=True)
class PreflightProbes:
    listener_records: Callable[[int], list[dict[str, Any]]]
    process_info: Callable[[int], dict[str, Any]]
    is_descendant: Callable[[int, int], bool]
    gpu_inventory: Callable[[], list[dict[str, Any]]]
    compute_apps: Callable[[], list[dict[str, Any]]]
    model_list: Callable[[str, float], list[str]]


class SystemProbes:
    """Read-only Linux / nvidia-smi / HTTP probes used by the real runner."""

    @staticmethod
    def _decode_proc_address(address_hex: str, family: str) -> str:
        raw = bytes.fromhex(address_hex)
        if family == "ipv4":
            return str(ipaddress.IPv4Address(raw[::-1]))
        words = b"".join(raw[index:index + 4][::-1]
                         for index in range(0, 16, 4))
        return str(ipaddress.IPv6Address(words))

    @staticmethod
    def listener_records(port: int) -> list[dict[str, Any]]:
        listeners: list[dict[str, Any]] = []
        for name, family in (("/proc/net/tcp", "ipv4"),
                             ("/proc/net/tcp6", "ipv6")):
            try:
                lines = Path(name).read_text().splitlines()[1:]
            except OSError:
                continue
            for line in lines:
                fields = line.split()
                if len(fields) < 10 or fields[3] != "0A":
                    continue
                try:
                    local_address, local_port_hex = fields[1].rsplit(":", 1)
                    local_port = int(local_port_hex, 16)
                    address = SystemProbes._decode_proc_address(
                        local_address, family)
                except (IndexError, ValueError):
                    continue
                if local_port != port:
                    continue
                listeners.append({
                    "family": family,
                    "address": address,
                    "port": local_port,
                    "inode": fields[9],
                })
        if not listeners:
            return []
        inode_pids: dict[str, set[int]] = {
            listener["inode"]: set() for listener in listeners}
        for proc in Path("/proc").iterdir():
            if not proc.name.isdigit():
                continue
            try:
                fds = list((proc / "fd").iterdir())
            except OSError:
                continue
            for fd in fds:
                try:
                    target = os.readlink(fd)
                except OSError:
                    continue
                if target.startswith("socket:["):
                    inode = target[8:-1]
                    if inode in inode_pids:
                        inode_pids[inode].add(int(proc.name))
        result: list[dict[str, Any]] = []
        for listener in listeners:
            pids = sorted(inode_pids.get(listener["inode"], set()))
            if not pids:
                result.append({**listener, "pid": None})
            for pid in pids:
                result.append({**listener, "pid": pid})
        return result

    @staticmethod
    def process_info(pid: int) -> dict[str, Any]:
        base = Path(f"/proc/{pid}")
        cmdline = [part.decode("utf-8", "replace") for part in
                   (base / "cmdline").read_bytes().split(b"\0") if part]
        return {
            "pid": pid,
            "executable": os.readlink(base / "exe"),
            "cmdline": cmdline,
            "cwd": os.readlink(base / "cwd"),
        }

    @staticmethod
    def is_descendant(pid: int, ancestor: int) -> bool:
        current = int(pid)
        for _ in range(32):
            if current == ancestor:
                return True
            try:
                stat = Path(f"/proc/{current}/stat").read_text()
            except OSError:
                return False
            close = stat.rfind(")")
            fields = stat[close + 2:].split()
            if not fields:
                return False
            current = int(fields[1])
            if current <= 1:
                return False
        return False

    @staticmethod
    def _smi(query: str) -> list[list[str]]:
        proc = subprocess.run(
            ["nvidia-smi", f"--query-{query}",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15)
        if proc.returncode != 0:
            raise RunnerError(
                f"nvidia-smi {query} failed: "
                f"{(proc.stderr or '').strip()[:120]}")
        return [line.split(",", 4) for line in
                (proc.stdout or "").splitlines() if line.strip()]

    def gpu_inventory(self) -> list[dict[str, Any]]:
        rows = self._smi("gpu=index,uuid,name,memory.total,memory.used")
        result = []
        for fields in rows:
            if len(fields) < 5:
                raise RunnerError("incomplete nvidia-smi GPU row")
            result.append({
                "index": int(fields[0].strip()),
                "uuid": fields[1].strip(),
                "name": fields[2].strip(),
                "memory_total_mib": int(float(fields[3].strip())),
                "memory_used_mib": int(float(fields[4].strip())),
            })
        return result

    def compute_apps(self) -> list[dict[str, Any]]:
        rows = self._smi("compute-apps=pid,gpu_uuid,used_memory")
        result = []
        for fields in rows:
            if len(fields) < 3:
                raise RunnerError("incomplete nvidia-smi compute-app row")
            result.append({
                "pid": int(fields[0].strip()),
                "gpu_uuid": fields[1].strip(),
                "used_memory_mib": int(float(fields[2].strip())),
            })
        return result

    @staticmethod
    def model_list(endpoint: str, timeout_s: float) -> list[str]:
        url = endpoint.rstrip("/") + "/models"
        with urllib.request.urlopen(url, timeout=timeout_s) as response:
            payload = json.load(response)
        data = payload.get("data")
        if not isinstance(data, list):
            raise RunnerError("/v1/models response has no data list")
        return [item.get("id") for item in data
                if isinstance(item, dict) and isinstance(item.get("id"), str)]


def default_preflight_probes() -> PreflightProbes:
    system = SystemProbes()
    return PreflightProbes(
        listener_records=system.listener_records,
        process_info=system.process_info,
        is_descendant=system.is_descendant,
        gpu_inventory=system.gpu_inventory,
        compute_apps=system.compute_apps,
        model_list=system.model_list,
    )


def _cmdline_value(cmdline: list[str], flag: str) -> str | None:
    for index, arg in enumerate(cmdline):
        if arg == flag and index + 1 < len(cmdline):
            return cmdline[index + 1]
        if arg.startswith(flag + "="):
            return arg.split("=", 1)[1]
    return None


def _cmdline_values(cmdline: list[str], flag: str) -> list[str]:
    value = _cmdline_value(cmdline, flag)
    if value is None:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


def _vllm_entrypoint(cmdline: list[str]) -> str | None:
    for index, arg in enumerate(cmdline):
        if arg == "-m" and index + 1 < len(cmdline):
            return cmdline[index + 1]
        if arg.endswith("vllm/entrypoints/openai/api_server.py"):
            return arg
    return None


def run_service_preflight(
        expectation: ServiceExpectation,
        probes: PreflightProbes | None = None) -> dict[str, Any]:
    """Fail-closed read-only service, GPU and API identity preflight."""
    probes = probes or default_preflight_probes()
    result: dict[str, Any] = {
        "status": STATUS_PREFLIGHT_FAILED,
        "reasons": [],
        "checks": {},
        "endpoint": expectation.endpoint,
        "service": {},
        "gpu": {},
        "api": {},
    }

    def fail(message: str) -> dict[str, Any]:
        result["reasons"].append(message)
        return result

    try:
        parsed = urlparse(expectation.endpoint)
        port = parsed.port
    except ValueError as exc:
        return fail(f"endpoint is not parseable: {exc}")
    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if parsed.scheme != "http" or parsed.hostname not in local_hosts \
            or port is None or parsed.path.rstrip("/") != "/v1":
        return fail("endpoint is not the expected local http://.../v1")
    result["checks"]["endpoint_local"] = True
    port = int(port)

    try:
        listeners = probes.listener_records(port)
    except Exception as exc:
        return fail(f"listener probe failed: {type(exc).__name__}: {exc}")
    if not isinstance(listeners, list) or not listeners:
        return fail(f"no process is listening on port {port}")
    addresses: set[str] = set()
    listener_pids: set[int] = set()
    for record in listeners:
        if not isinstance(record, dict):
            return fail("listener record is not an object")
        address = record.get("address")
        record_port = record.get("port")
        pid_value = record.get("pid")
        inode = record.get("inode")
        if not isinstance(address, str) or not address:
            return fail("listener record has no address")
        try:
            parsed_address = ipaddress.ip_address(address)
        except ValueError:
            return fail(f"listener address is not parseable: {address!r}")
        if parsed_address.is_unspecified or not parsed_address.is_loopback:
            return fail(f"listener address {address} is not a loopback address")
        if record_port != port:
            return fail("listener record port does not match the endpoint")
        if not isinstance(pid_value, int):
            return fail("listener PID cannot be identified")
        if not isinstance(inode, str) or not inode:
            return fail("listener socket inode is missing")
        addresses.add(address)
        listener_pids.add(pid_value)
    result["checks"]["listener_found"] = True
    result["checks"]["listener_loopback"] = True
    if len(listener_pids) != 1:
        return fail("multiple or ambiguous listener PIDs for the same port")
    pid = next(iter(listener_pids))
    result["checks"]["listener_single_pid"] = True
    result["listeners"] = listeners
    try:
        info = probes.process_info(pid)
    except Exception as exc:
        return fail(f"listener process probe failed: "
                    f"{type(exc).__name__}: {exc}")
    cmdline = info.get("cmdline")
    if not isinstance(cmdline, list) or \
            _vllm_entrypoint([str(x) for x in cmdline]) is None:
        return fail("listener process is not the vLLM API server")
    result["checks"]["process_selected"] = True

    cmdline_raw = info.get("cmdline")
    executable = info.get("executable")
    if not isinstance(cmdline_raw, list) or not cmdline_raw or \
            not isinstance(executable, str) or not executable:
        return fail("listener process executable/cmdline is incomplete")
    cmdline = [str(arg) for arg in cmdline_raw]
    result["service"] = {
        "pid": pid,
        "executable": executable,
        "cmdline": cmdline,
        "cwd": info.get("cwd"),
    }

    if os.path.realpath(executable) != os.path.realpath(cmdline[0]):
        return fail("process executable does not match cmdline[0]")
    result["checks"]["executable_match"] = True

    entrypoint = _vllm_entrypoint(cmdline)
    if not (entrypoint == EXPECTED_VLLM_ENTRYPOINT
            or str(entrypoint).endswith(
                "vllm/entrypoints/openai/api_server.py")):
        return fail(f"unexpected vLLM entrypoint {entrypoint!r}")
    result["checks"]["vllm_entrypoint"] = True

    model_arg = _cmdline_value(cmdline, "--model")
    if not model_arg:
        return fail("vLLM command line has no --model path")
    model_real = os.path.realpath(model_arg)
    expected_resolved = os.path.realpath(expectation.model_root_resolved)
    expected_local = os.path.realpath(expectation.model_root_local)
    if model_real not in {expected_resolved, expected_local}:
        return fail("loaded model path does not match the model identity")
    result["checks"]["model_path"] = True
    result["service"]["model_arg"] = model_arg
    result["service"]["model_root_resolved"] = model_real

    served = _cmdline_values(cmdline, "--served-model-name")
    if expectation.served_model not in served:
        return fail("vLLM command line does not serve the expected model name")
    result["checks"]["served_model_arg"] = True

    port_arg = _cmdline_value(cmdline, "--port")
    try:
        if int(port_arg or "-1") != port:
            return fail("vLLM --port does not match the listening port")
    except ValueError:
        return fail("vLLM --port is not an integer")
    result["checks"]["port_arg"] = True

    host_arg = _cmdline_value(cmdline, "--host")
    if host_arg is not None:
        host_value = host_arg.strip().lower()
        if host_value not in {"localhost", "127.0.0.1", "::1"}:
            return fail(f"vLLM --host {host_arg!r} is not a loopback host")
        if host_value == "127.0.0.1" and "127.0.0.1" not in addresses:
            return fail("vLLM --host does not match the listening address")
        if host_value == "::1" and "::1" not in addresses:
            return fail("vLLM --host does not match the listening address")
    result["checks"]["host_arg"] = True

    try:
        inventory = probes.gpu_inventory()
    except Exception as exc:
        return fail(f"GPU inventory probe failed: "
                    f"{type(exc).__name__}: {exc}")
    inventory_by_uuid: dict[str, dict[str, Any]] = {}
    for row in inventory:
        uuid = row.get("uuid")
        if not isinstance(uuid, str) or not uuid:
            return fail("GPU inventory has a row without a UUID")
        if uuid in inventory_by_uuid:
            return fail(f"duplicate GPU UUID {uuid}")
        inventory_by_uuid[uuid] = row
    authorized = set(expectation.gpu_uuids)
    if not authorized:
        return fail("authorization approves no GPU UUIDs")
    missing = authorized - set(inventory_by_uuid)
    if missing:
        return fail(f"authorized GPU UUIDs not present: {sorted(missing)}")
    result["checks"]["authorized_gpus_present"] = True

    try:
        apps = probes.compute_apps()
    except Exception as exc:
        return fail(f"GPU compute-app probe failed: "
                    f"{type(exc).__name__}: {exc}")
    service_apps = []
    for app in apps:
        app_pid = app.get("pid")
        if not isinstance(app_pid, int):
            return fail("compute-app row has no integer PID")
        try:
            descendant = probes.is_descendant(app_pid, pid)
        except Exception as exc:
            return fail(f"process ancestry probe failed: "
                        f"{type(exc).__name__}: {exc}")
        if app_pid == pid or descendant:
            service_apps.append(app)
    if not service_apps:
        return fail("no GPU compute app belongs to the service process")
    service_uuids = {app.get("gpu_uuid") for app in service_apps}
    if not service_uuids <= authorized:
        return fail("service process uses a GPU UUID outside the authorization")
    if not service_uuids <= set(inventory_by_uuid):
        return fail("service process uses a GPU not in the inventory")
    result["checks"]["service_gpu_authorized"] = True
    result["gpu"] = {
        "inventory": inventory,
        "compute_apps": apps,
        "service_apps": service_apps,
        "service_gpu_uuids": sorted(service_uuids),
        "authorized_gpu_uuids": sorted(authorized),
    }

    try:
        model_ids = probes.model_list(
            expectation.endpoint, expectation.timeout_s)
    except Exception as exc:
        return fail(f"/v1/models probe failed: "
                    f"{type(exc).__name__}: {exc}")
    result["api"] = {"models": model_ids,
                     "served_model": expectation.served_model}
    if expectation.served_model not in model_ids:
        return fail("/v1/models does not include the expected served model")
    result["checks"]["api_model_list"] = True
    result["status"] = STATUS_PREFLIGHT_PASS
    return result


# ---------------------------------------------------------------------------
# Non-invasive client instrumentation


@dataclass
class ClientTrace:
    model_list_attempts: int = 0
    model_list_ok: bool = False
    model_list_error: str | None = None
    chat_attempts: int = 0
    response_received: bool = False
    chat_error: str | None = None
    response_id: str | None = None
    finish_reason: str | None = None


@dataclass
class TraceHub:
    current: ClientTrace
    max_requests_per_case: int = 1
    max_total_requests: int = 3
    total_chat_attempts: int = 0


class _InstrumentedModels:
    def __init__(self, inner: Any, hub: TraceHub) -> None:
        self._inner = inner
        self._hub = hub

    def list(self) -> Any:
        trace = self._hub.current
        trace.model_list_attempts += 1
        try:
            result = self._inner.list()
        except Exception as exc:
            trace.model_list_error = f"{type(exc).__name__}: {exc}"
            raise
        trace.model_list_ok = True
        return result


class _InstrumentedCompletions:
    def __init__(self, inner: Any, hub: TraceHub) -> None:
        self._inner = inner
        self._hub = hub

    def create(self, **kwargs: Any) -> Any:
        trace = self._hub.current
        if trace.chat_attempts >= self._hub.max_requests_per_case:
            error = RunnerError("per-case chat request budget exceeded")
            trace.chat_error = f"{type(error).__name__}: {error}"
            raise error
        if self._hub.total_chat_attempts >= self._hub.max_total_requests:
            error = RunnerError("total chat request budget exceeded")
            trace.chat_error = f"{type(error).__name__}: {error}"
            raise error
        trace.chat_attempts += 1
        self._hub.total_chat_attempts += 1
        try:
            response = self._inner.create(**kwargs)
        except Exception as exc:
            trace.chat_error = f"{type(exc).__name__}: {exc}"
            raise
        trace.response_received = True
        trace.response_id = getattr(response, "id", None)
        try:
            trace.finish_reason = response.choices[0].finish_reason
        except Exception:
            trace.finish_reason = None
        return response


class _InstrumentedClient:
    """Delegating client that records model-list and chat-call attempts."""

    def __init__(self, inner: Any, hub: TraceHub) -> None:
        self._inner = inner
        self._hub = hub
        inner_models = getattr(inner, "models", None)
        self.models = (_InstrumentedModels(inner_models, hub)
                       if inner_models is not None else None)
        chat = getattr(inner, "chat", None)
        completions = getattr(chat, "completions", None) if chat else None
        self.chat = (SimpleNamespace(
            completions=_InstrumentedCompletions(completions, hub))
            if completions is not None else None)

    def with_options(self, **kwargs: Any) -> _InstrumentedClient:
        inner = self._inner
        if hasattr(inner, "with_options"):
            inner = inner.with_options(**kwargs)
        return _InstrumentedClient(inner, self._hub)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


# ---------------------------------------------------------------------------
# Plan


def plan(manifest_path: str | Path = DEFAULT_MANIFEST,
         static_root: str | Path = DEFAULT_STATIC_ROOT,
         identity_path: str | Path = DEFAULT_IDENTITY,
         rights_path: str | Path = DEFAULT_RIGHTS) -> dict[str, Any]:
    """Offline plan: verify fixtures/identity/rights; no client or network."""
    manifest_path = _resolve(manifest_path)
    static_root = _resolve(static_root)
    manifest, manifest_sha = _read_json_with_sha(manifest_path)
    load_manifest(manifest_path)
    identity, identity_sha = _read_json_with_sha(identity_path)
    load_verified_identity(identity_path)
    rights, rights_sha = load_rights_position(rights_path)
    cases = load_fixture_cases(manifest_path, static_root)
    if _manifest_case_identity(manifest) != _frozen_cases():
        raise RunnerError("manifest cases are not the frozen three cases")
    if _case_identity(cases) != _frozen_cases():
        raise RunnerError("runtime cases are not the frozen three cases")
    schema_sha = _sha256_file(DEFAULT_AUTH_SCHEMA)
    template_sha = _sha256_file(DEFAULT_AUTH_TEMPLATE)
    return {
        "task": EXPECTED_TASK,
        "mode": "plan",
        "status": "PLAN_READY",
        "c03_status": manifest.get("c03_status",
                                   C03_NOT_RUN_NOT_AUTHORIZED),
        "inference_authorized": bool(manifest.get("inference_authorized")),
        "manifest_sha256": manifest_sha,
        "request_config_sha256": _request_config_sha256(manifest),
        "model_identity_sha256": identity_sha,
        "rights_position_sha256": rights_sha,
        "rights_position_status": rights.get("status"),
        "model": {
            "repo": identity["repo"],
            "revision": identity["revision"],
            "weights_manifest_sha256": identity["weights_manifest_sha256"],
            "model_identity_file_sha256": identity_sha,
            "served_model": manifest["request_config"]["model"],
            "endpoint": manifest["request_config"]["base_url"],
            "gpu_uuids": [],
        },
        "request_config": manifest["request_config"],
        "cases": [_case_plan(case) for case in cases],
        "frozen_cases": _frozen_cases(),
        "authorization_schema": str(_resolve(DEFAULT_AUTH_SCHEMA)),
        "authorization_schema_sha256": schema_sha,
        "authorization_template": str(_resolve(DEFAULT_AUTH_TEMPLATE)),
        "authorization_template_sha256": template_sha,
        "weights_manifest_sha256": _sha256_file(
            DEFAULT_WEIGHTS_MANIFEST),
        "nonweight_manifest_sha256": _sha256_file(
            DEFAULT_NONWEIGHT_MANIFEST),
        "integrity_manifest_sha256": _sha256_file(
            DEFAULT_INTEGRITY_MANIFEST),
        "ledger_dir": str(default_ledger_dir()),
        "evidence_rule": manifest.get("evidence_rule"),
    }


def _case_plan(case: FixtureCase) -> dict[str, Any]:
    return {
        "case_id": case.case_id,
        "instruction": case.instruction,
        "source_schema": case.source_schema,
        "source_envelope_id": case.source_envelope_id,
        "derived_envelope_id": case.derived_envelope.envelope_id,
        "derived_capture_id": case.derived_envelope.capture_id,
        "server_id": case.source_server_id,
        "session_epoch": case.source_session_epoch,
        "observation_seq": case.observation_seq,
        "source_image_sha256": case.source_image_sha256,
        "source_raw_frame": case.source_raw_frame,
        "source_receipt_wall_time_s": case.source_receipt_wall_time_s,
        "source_receipt_monotonic_ns": case.source_receipt_monotonic_ns,
        "replay_now_wall_s": case.replay_now_wall_s,
        "replay_now_monotonic_ns": case.replay_now_monotonic_ns,
        "mapping": case.mapping,
    }


# ---------------------------------------------------------------------------
# Execute


def _model_identity(manifest: dict[str, Any],
                    identity: dict[str, Any]) -> PolicyModelIdentity:
    config = manifest["request_config"]
    return PolicyModelIdentity(
        repo=identity["repo"],
        revision=identity["revision"],
        served_model=config["model"],
        endpoint=config["base_url"],
        checkpoint_manifest_sha256=identity["weights_manifest_sha256"],
    )


def _case_record(case: FixtureCase, *, authorization_passed: bool,
                 preflight_passed: bool,
                 preflight_model_list_passed: bool,
                 config: dict[str, Any]) -> dict[str, Any]:
    return {
        "case_id": case.case_id,
        "instruction": case.instruction,
        "authorization_passed": authorization_passed,
        "service_preflight_passed": preflight_passed,
        "service_preflight_model_list_passed": preflight_model_list_passed,
        "adapter_model_list_attempts": 0,
        "adapter_model_list_ok": False,
        "adapter_model_list_error": None,
        "begin_run_status": None,
        "chat_request_attempted": False,
        "chat_request_attempts": 0,
        "request_phase": "NOT_ATTEMPTED",
        "response_received": False,
        "response_parsed": False,
        "strict_actions_parsed": False,
        "result_status": None,
        "reason": None,
        "error": None,
        "status": STATUS_NOT_RUN,
        "request_config": config,
        "policy_result": None,
        "actions_executed": False,
        "mapping": case.mapping,
    }


def _case_status(begun: dict[str, Any], trace: ClientTrace,
                 result: Any) -> str:
    if begun.get("status") != "RUNNING":
        return STATUS_NOT_RUN
    if trace.chat_attempts == 0:
        return STATUS_NOT_RUN
    if not trace.response_received:
        if result is not None and result.status == "TIMEOUT":
            return STATUS_TIMEOUT
        return STATUS_ENDPOINT_ERROR
    if result is None:
        return STATUS_ENDPOINT_ERROR
    if result.status in ("OK", "STOP"):
        return STATUS_INFERENCE_COMPLETED
    if result.status == "INVALID_RESPONSE":
        return STATUS_POLICY_ERROR
    if result.status == "TIMEOUT":
        return STATUS_TIMEOUT
    return STATUS_ENDPOINT_ERROR


def _summary_status(cases: list[dict[str, Any]], any_chat: bool) -> str:
    if not any_chat:
        return STATUS_NOT_RUN
    if len(cases) == 3 and all(
            case["status"] == STATUS_INFERENCE_COMPLETED
            and case["chat_request_attempts"] == 1
            and case["response_received"] for case in cases):
        return STATUS_COMPLETED
    return STATUS_PARTIAL


def _c03_status(status: str) -> str:
    return {
        STATUS_NOT_AUTHORIZED: C03_NOT_RUN_NOT_AUTHORIZED,
        STATUS_PREFLIGHT_FAILED: C03_NOT_RUN_PREFLIGHT_FAILED,
        STATUS_NOT_RUN: C03_NOT_RUN,
        STATUS_PARTIAL: C03_PARTIAL,
        STATUS_COMPLETED: C03_RUN_COMPLETED,
    }.get(status, C03_NOT_RUN)


def _exit_code(status: str) -> int:
    if status == STATUS_COMPLETED:
        return 0
    if status in (STATUS_PARTIAL, STATUS_NOT_RUN):
        return 1
    return 2


def _not_authorized_summary(manifest: dict[str, Any],
                            reason: str) -> dict[str, Any]:
    config = manifest.get("request_config", {})
    records = []
    for case in manifest.get("cases", []):
        records.append({
            "case_id": case.get("case_id"),
            "instruction": case.get("instruction"),
            "authorization_passed": False,
            "service_preflight_passed": False,
            "service_preflight_model_list_passed": False,
            "adapter_model_list_attempts": 0,
            "adapter_model_list_ok": False,
            "adapter_model_list_error": None,
            "begin_run_status": None,
            "chat_request_attempted": False,
            "chat_request_attempts": 0,
            "request_phase": "NOT_ATTEMPTED",
            "response_received": False,
            "response_parsed": False,
            "strict_actions_parsed": False,
            "result_status": None,
            "reason": reason,
            "error": None,
            "status": STATUS_NOT_RUN,
            "request_config": config,
            "policy_result": None,
            "actions_executed": False,
        })
    return {
        "task": EXPECTED_TASK,
        "mode": "execute",
        "status": STATUS_NOT_AUTHORIZED,
        "c03_status": C03_NOT_RUN_NOT_AUTHORIZED,
        "reason": reason,
        "real_requests_made": 0,
        "responses_received": 0,
        "cases": records,
    }


def _preflight_failed_summary(
        manifest: dict[str, Any], cases: list[FixtureCase],
        preflight: dict[str, Any]) -> dict[str, Any]:
    config = manifest["request_config"]
    records = []
    for case in cases:
        record = _case_record(
            case, authorization_passed=True, preflight_passed=False,
            preflight_model_list_passed=False, config=config)
        record["reason"] = "preflight_failed"
        records.append(record)
    return {
        "task": EXPECTED_TASK,
        "mode": "execute",
        "status": STATUS_PREFLIGHT_FAILED,
        "c03_status": C03_NOT_RUN_PREFLIGHT_FAILED,
        "reason": "service_preflight_failed",
        "preflight": preflight,
        "real_requests_made": 0,
        "responses_received": 0,
        "cases": records,
    }


def _runner_error_summary(manifest: dict[str, Any], reason: str
                           ) -> dict[str, Any]:
    config = manifest.get("request_config", {})
    records = []
    for case in manifest.get("cases", []):
        records.append({
            "case_id": case.get("case_id"),
            "instruction": case.get("instruction"),
            "authorization_passed": True,
            "service_preflight_passed": False,
            "service_preflight_model_list_passed": False,
            "adapter_model_list_attempts": 0,
            "adapter_model_list_ok": False,
            "adapter_model_list_error": None,
            "begin_run_status": None,
            "chat_request_attempted": False,
            "chat_request_attempts": 0,
            "request_phase": "NOT_ATTEMPTED",
            "response_received": False,
            "response_parsed": False,
            "strict_actions_parsed": False,
            "result_status": None,
            "reason": reason,
            "error": None,
            "status": STATUS_NOT_RUN,
            "request_config": config,
            "policy_result": None,
            "actions_executed": False,
        })
    return {
        "task": EXPECTED_TASK,
        "mode": "execute",
        "status": STATUS_RUNNER_ERROR,
        "c03_status": C03_NOT_RUN,
        "reason": reason,
        "real_requests_made": 0,
        "responses_received": 0,
        "cases": records,
    }


def execute(manifest_path: str | Path = DEFAULT_MANIFEST,
            static_root: str | Path = DEFAULT_STATIC_ROOT,
            identity_path: str | Path = DEFAULT_IDENTITY,
            authorization_path: str | Path | None = None,
            output_dir: str | Path | None = None,
            *,
            rights_path: str | Path = DEFAULT_RIGHTS,
            schema_path: str | Path = DEFAULT_AUTH_SCHEMA,
            code_state: dict[str, Any] | None = None,
            preflight_probes: PreflightProbes | None = None,
            client_factory: Callable[[], Any] | None = None,
            stop_after_transport_failure: bool = True,
            ledger_dir: str | Path | None = None,
            model_integrity_check: Callable[[], dict[str, Any]] | None = None,
            model_integrity_verify: Callable[
                [dict[str, Any]], dict[str, Any]] | None = None,
            ) -> tuple[int, dict[str, Any]]:
    """Run only under a strict, operator-supplied authorization; fail closed."""
    manifest_path = _resolve(manifest_path)
    static_root = _resolve(static_root)
    manifest: dict[str, Any] = {"cases": [], "request_config": {}}
    try:
        manifest, manifest_sha = _read_json_with_sha(manifest_path)
        load_manifest(manifest_path)
        identity, identity_sha = _read_json_with_sha(identity_path)
        load_verified_identity(identity_path)
        rights, rights_sha = load_rights_position(rights_path)
    except Exception as exc:
        return 2, _not_authorized_summary(
            manifest, f"trusted input could not be loaded: {exc}")

    if authorization_path is None:
        return 2, _not_authorized_summary(manifest,
                                          "no authorization file")
    authorization, errors = _load_authorization_document(
        authorization_path, schema_path)
    if authorization is None:
        return 2, _not_authorized_summary(
            manifest, "; ".join(errors[:5]) or "authorization invalid")

    if output_dir is None:
        return 2, {
            "task": EXPECTED_TASK,
            "mode": "execute",
            "status": STATUS_RUNNER_ERROR,
            "c03_status": C03_NOT_RUN_NOT_AUTHORIZED,
            "reason": "output directory is required for evidence",
            "real_requests_made": 0,
            "responses_received": 0,
            "cases": [],
        }

    if code_state is None:
        try:
            code_state = read_code_state()
        except Exception as exc:
            return 2, _not_authorized_summary(
                manifest, f"cannot determine code state: {exc}")
    try:
        cases = load_fixture_cases(manifest_path, static_root)
    except Exception as exc:
        return 2, _not_authorized_summary(
            manifest, f"fixture loading failed: {exc}")
    try:
        errors = validate_authorization_bindings(
            authorization, manifest=manifest, manifest_sha256=manifest_sha,
            identity=identity, identity_sha256=identity_sha,
            rights_sha256=rights_sha, runtime_cases=cases,
            code_state=code_state)
    except Exception as exc:
        return 2, _not_authorized_summary(
            manifest, f"authorization structure is invalid: {exc}")
    if errors:
        return 2, _not_authorized_summary(
            manifest, "; ".join(errors[:6]) or "authorization invalid")

    try:
        output_path = check_output_path(output_dir)
    except RunnerError as exc:
        return 2, _runner_error_summary(manifest, str(exc))

    authorization_sha = _sha256_file(authorization_path)
    try:
        claim = claim_authorization(
            authorization, authorization_sha256=authorization_sha,
            code_sha=str(code_state.get("git_sha", "")),
            ledger_dir=ledger_dir)
    except AuthorizationAlreadyConsumedError as exc:
        return 2, _not_authorized_summary(
            manifest, f"authorization already consumed: {exc}")
    except RunnerError as exc:
        return 2, _not_authorized_summary(
            manifest, f"authorization ledger rejected the run: {exc}")

    try:
        integrity = (model_integrity_check
                     or (lambda: default_model_integrity_check(identity)))()
    except Exception as exc:
        integrity = {"status": STATUS_PREFLIGHT_FAILED,
                     "reasons": [f"integrity check failed: "
                                 f"{type(exc).__name__}: {exc}"]}
    if integrity.get("status") != "PASS":
        return 2, _preflight_failed_summary(
            manifest, cases, {"integrity": integrity})

    expectation = ServiceExpectation(
        endpoint=manifest["request_config"]["base_url"],
        served_model=manifest["request_config"]["model"],
        model_root_resolved=identity["resolved_snapshot"],
        model_root_local=identity["local_path"],
        gpu_uuids=tuple(authorization["model"]["gpu_uuids"]),
        timeout_s=15.0,
    )
    preflight = run_service_preflight(expectation, preflight_probes)
    preflight_ok = preflight.get("status") == STATUS_PREFLIGHT_PASS
    if not preflight_ok:
        return 2, _preflight_failed_summary(
            manifest, cases, {"service": preflight, "integrity": integrity})

    try:
        integrity_verify = (
            model_integrity_verify
            or (lambda result: default_model_integrity_verify(
                result, identity)))(integrity)
    except Exception as exc:
        integrity_verify = {"status": STATUS_PREFLIGHT_FAILED,
                            "reasons": [f"integrity re-check failed: "
                                        f"{type(exc).__name__}: {exc}"]}
    if integrity_verify.get("status") != "PASS":
        return 2, _preflight_failed_summary(
            manifest, cases, {"service": preflight, "integrity": integrity,
                              "integrity_verify": integrity_verify})
    integrity_root = integrity.get("snapshot_root")
    service_root = preflight.get("service", {}).get("model_root_resolved")
    if integrity_root and service_root != integrity_root:
        return 2, _preflight_failed_summary(
            manifest, cases, {
                "service": preflight, "integrity": integrity,
                "reason": "service model root != integrity snapshot root"})

    config = manifest["request_config"]
    try:
        out = create_output_dir(output_path)
    except RunnerError as exc:
        return 2, _runner_error_summary(manifest, str(exc))
    records_path = out / "inference_records.jsonl"
    records_fd = os.open(records_path,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    hub = TraceHub(ClientTrace())

    def _factory() -> Any:
        inner = (client_factory() if client_factory is not None
                 else _default_openai_client(config))
        return _InstrumentedClient(inner, hub)

    adapter = ActiveVlnPolicyAdapter(
        base_url=config["base_url"],
        model=config["model"],
        identity=_model_identity(manifest, identity),
        max_pixels=int(config["max_pixels"]),
        temperature=float(config["temperature"]),
        top_p=float(config["top_p"]),
        max_completion_tokens=int(config["max_completion_tokens"]),
        request_timeout_s=float(config["request_timeout_s"]),
        require_verified_identity=True,
        client_factory=_factory,
    )

    records: list[dict[str, Any]] = []
    stop_reason: str | None = None
    for case in cases:
        if stop_reason is not None:
            record = _case_record(
                case, authorization_passed=True, preflight_passed=True,
                preflight_model_list_passed=bool(
                    preflight["checks"].get("api_model_list")),
                config=config)
            record["reason"] = stop_reason
            records.append(record)
            continue
        trace = ClientTrace()
        hub.current = trace
        record = _case_record(
            case, authorization_passed=True, preflight_passed=True,
            preflight_model_list_passed=bool(
                preflight["checks"].get("api_model_list")),
            config=config)
        binder = ObservationBinder(allow_fixture=True, clock_domain="replay")
        binder.submit(case.payload)
        begun = adapter.begin_run(case.instruction)
        record["begin_run_status"] = begun.get("status")
        result = None
        error: str | None = None
        if begun.get("status") == "RUNNING":
            try:
                result = adapter.step_from_binder(
                    binder, case.derived_envelope.envelope_id,
                    now_monotonic_ns=case.replay_now_monotonic_ns,
                    now_wall_s=case.replay_now_wall_s,
                    current_server_id=case.source_server_id,
                    current_session_epoch=case.source_session_epoch)
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
            finally:
                adapter.cancel()
        record["request_phase"] = (
            "RESPONSE_RECEIVED" if trace.response_received
            else "REQUEST_ATTEMPTED" if trace.chat_attempts > 0
            else "NOT_ATTEMPTED")
        record.update({
            "adapter_model_list_attempts": trace.model_list_attempts,
            "adapter_model_list_ok": trace.model_list_ok,
            "adapter_model_list_error": trace.model_list_error,
            "chat_request_attempted": trace.chat_attempts > 0,
            "chat_request_attempts": trace.chat_attempts,
            "response_received": trace.response_received,
            "response_parsed": bool(result is not None
                                    and trace.response_received),
            "strict_actions_parsed": bool(
                result is not None and result.status in ("OK", "STOP")),
            "result_status": result.status if result is not None else None,
            "status": _case_status(begun, trace, result),
            "error": error or trace.chat_error,
            "policy_result": result.to_dict() if result is not None else None,
        })
        if result is not None:
            record["reason"] = result.reason
        elif begun.get("status") != "RUNNING":
            record["reason"] = begun.get("reason")
        else:
            record["reason"] = error or trace.chat_error or "no_result"
        records.append(record)
        _write_all(
            records_fd,
            (json.dumps(record, sort_keys=True) + "\n").encode("utf-8"))
        os.fsync(records_fd)
        if stop_after_transport_failure and record["status"] in (
                STATUS_TIMEOUT, STATUS_ENDPOINT_ERROR) and \
                trace.chat_attempts > 0:
            stop_reason = "skipped_after_transport_failure"

    os.close(records_fd)
    any_chat = any(record["chat_request_attempts"] > 0 for record in records)
    status = _summary_status(records, any_chat)
    summary = {
        "task": EXPECTED_TASK,
        "mode": "execute",
        "status": status,
        "c03_status": _c03_status(status),
        "real_requests_made": sum(
            record["chat_request_attempts"] for record in records),
        "responses_received": sum(
            1 for record in records if record["response_received"]),
        "completed_cases": sum(
            1 for record in records
            if record["status"] == STATUS_INFERENCE_COMPLETED),
        "authorization_sha256": authorization_sha,
        "authorization_id": authorization.get("authorization_id"),
        "authorization_scope_sha256": authorization_scope_sha256(
            authorization),
        "ledger_claim": claim,
        "model_integrity": {
            "status": integrity.get("status"),
            "files": len(integrity.get("snapshot", [])),
            "checks": integrity.get("checks"),
        },
        "code_state": code_state,
        "manifest_sha256": manifest_sha,
        "model_identity_sha256": identity_sha,
        "rights_position_sha256": rights_sha,
        "operator": authorization.get("operator"),
        "authorized_at": authorization.get("authorized_at"),
        "gpu_uuids": authorization["model"]["gpu_uuids"],
        "preflight": preflight,
        "records_path": str(records_path),
        "cases": records,
        "actions_executed": False,
    }
    summary_path = out / "inference_summary.json"
    summary_fd = os.open(summary_path,
                         os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        _write_all(
            summary_fd,
            (json.dumps(summary, indent=1, sort_keys=True) + "\n")
            .encode("utf-8"))
        os.fsync(summary_fd)
    finally:
        os.close(summary_fd)
    _fsync_dir(out)
    return _exit_code(status), summary


def _default_openai_client(config: dict[str, Any]) -> Any:
    from openai import OpenAI

    return OpenAI(api_key="EMPTY", base_url=config["base_url"])


# ---------------------------------------------------------------------------
# CLI


def run(argv: list[str] | None = None) -> int:
    root = _repo_root()
    parser = argparse.ArgumentParser(
        description="M3-02C C-03 gated fixture inference entry")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true",
                      help="verify fixtures/identity/rights offline (default)")
    mode.add_argument("--execute", action="store_true",
                      help="run three real requests (requires authorization)")
    parser.add_argument("--manifest", default=str(root / DEFAULT_MANIFEST))
    parser.add_argument("--static-root", default=str(root / DEFAULT_STATIC_ROOT))
    parser.add_argument("--identity", default=str(root / DEFAULT_IDENTITY))
    parser.add_argument("--rights", default=str(root / DEFAULT_RIGHTS))
    parser.add_argument("--authorization", default=None)
    parser.add_argument("--authorization-schema",
                        default=str(root / DEFAULT_AUTH_SCHEMA))
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--continue-after-transport-failure",
                        action="store_true",
                        help="continue remaining cases after a timeout/"
                             "endpoint failure (default: stop)")
    args = parser.parse_args(argv)
    if args.execute:
        code, payload = execute(
            manifest_path=args.manifest,
            static_root=args.static_root,
            identity_path=args.identity,
            authorization_path=args.authorization,
            output_dir=args.output_dir,
            rights_path=args.rights,
            schema_path=args.authorization_schema,
            stop_after_transport_failure=(
                not args.continue_after_transport_failure))
    else:
        payload = plan(
            manifest_path=args.manifest,
            static_root=args.static_root,
            identity_path=args.identity,
            rights_path=args.rights)
        code = 0
    print(json.dumps(payload, indent=1, sort_keys=True))
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(run())

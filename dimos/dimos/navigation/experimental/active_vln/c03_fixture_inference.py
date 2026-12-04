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

"""M3-02C C-03 fixture inference entry (gated, not run in REWORK-01).

``--plan`` is strictly offline: it loads the three verified replay fixtures and
the verified checkpoint identity and prints the requests that would be sent.
It never constructs an OpenAI client.

``--execute`` requires an explicit operator authorization file containing the
verified weights-manifest digest, the exact endpoint/model and the rights
acknowledgement.  Without it the runner exits ``NOT_AUTHORIZED`` before any
client, request or evidence file exists.  When authorized, it uses exactly the
same fixture loader and policy adapter and records one request per case in a
fresh conversation.  It never executes an action.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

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
EXPECTED_WEIGHTS_MANIFEST_SHA256 = (
    "5d0a42ca346c1e4601268e891a20b96b15769be07e8c56c8034d8fdb0ca3bb41")
EXPECTED_SERVED_MODEL = "activevln"
EXPECTED_ENDPOINT = "http://localhost:8003/v1"
DEFAULT_MANIFEST = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                    "fixture_manifest.json")
DEFAULT_STATIC_ROOT = ("artifacts/vln_m3/m3_02b_observation_contract/"
                       "run/static")
DEFAULT_IDENTITY = ("artifacts/vln_m3/m3_02c_activevln_policy_integration/"
                    "model_identity.json")


class RunnerError(RuntimeError):
    """The fixture manifest or model identity is not the verified frozen set."""


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[5]


def _resolve(path: str | Path) -> Path:
    candidate = Path(path)
    return candidate if candidate.is_absolute() else _repo_root() / candidate


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RunnerError(message)


def load_verified_identity(identity_path: str | Path) -> dict[str, Any]:
    identity = json.loads(_resolve(identity_path).read_text())
    _require(identity.get("task") == EXPECTED_TASK,
             f"identity task {identity.get('task')!r} != {EXPECTED_TASK!r}")
    _require(identity.get("status") == "VERIFIED_MATCHES_M3_02A",
             "checkpoint identity is not VERIFIED_MATCHES_M3_02A")
    _require(identity.get("weights_manifest_matches_m3_02a") is True,
             "checkpoint identity does not match M3-02A")
    digest = identity.get("weights_manifest_sha256")
    _require(isinstance(digest, str) and bool(digest),
             "weights_manifest_sha256 is missing")
    _require(digest == EXPECTED_WEIGHTS_MANIFEST_SHA256,
             f"weights manifest digest {digest} != verified "
             f"{EXPECTED_WEIGHTS_MANIFEST_SHA256}")
    _require(isinstance(identity.get("repo"), str) and bool(identity["repo"]),
             "identity repo is missing")
    _require(isinstance(identity.get("revision"), str)
             and bool(identity["revision"]), "identity revision is missing")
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
    return manifest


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


def plan(manifest_path: str | Path = DEFAULT_MANIFEST,
         static_root: str | Path = DEFAULT_STATIC_ROOT,
         identity_path: str | Path = DEFAULT_IDENTITY) -> dict[str, Any]:
    """Offline plan: verify fixtures and identity; no client is constructed."""
    manifest_path = _resolve(manifest_path)
    static_root = _resolve(static_root)
    manifest = load_manifest(manifest_path)
    identity = load_verified_identity(identity_path)
    cases = load_fixture_cases(manifest_path, static_root)
    return {
        "task": EXPECTED_TASK,
        "mode": "plan",
        "status": "PLAN_READY",
        "c03_status": manifest.get("c03_status",
                                   "NOT_RUN_NOT_AUTHORIZED"),
        "inference_authorized": bool(manifest.get("inference_authorized")),
        "model": {
            "repo": identity["repo"],
            "revision": identity["revision"],
            "weights_manifest_sha256": identity["weights_manifest_sha256"],
            "served_model": manifest["request_config"]["model"],
            "endpoint": manifest["request_config"]["base_url"],
        },
        "request_config": manifest["request_config"],
        "cases": [_case_plan(case) for case in cases],
        "evidence_rule": manifest.get("evidence_rule"),
    }


def _authorized(authorization_path: str | Path,
                identity: dict[str, Any],
                manifest: dict[str, Any]) -> tuple[bool, str]:
    path = Path(authorization_path)
    if not path.is_file():
        return False, "authorization file is missing"
    try:
        authorization = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        return False, f"authorization file is unreadable: {exc}"
    if authorization.get("c03_authorized") is not True:
        return False, "c03_authorized is not true"
    if authorization.get("rights_position_acknowledged") is not True:
        return False, "rights position is not acknowledged"
    if not authorization.get("operator"):
        return False, "operator is missing"
    if (authorization.get("weights_manifest_sha256")
            != identity["weights_manifest_sha256"]):
        return False, "authorization does not reference the verified digest"
    config = manifest["request_config"]
    if authorization.get("model") != config["model"]:
        return False, "authorization model does not match the manifest"
    if authorization.get("endpoint") != config["base_url"]:
        return False, "authorization endpoint does not match the manifest"
    return True, "authorized"


def execute(manifest_path: str | Path = DEFAULT_MANIFEST,
            static_root: str | Path = DEFAULT_STATIC_ROOT,
            identity_path: str | Path = DEFAULT_IDENTITY,
            authorization_path: str | Path | None = None,
            output_dir: str | Path | None = None) -> tuple[int, dict[str, Any]]:
    """Run the three real requests only under explicit operator authorization."""
    manifest_path = _resolve(manifest_path)
    static_root = _resolve(static_root)
    manifest = load_manifest(manifest_path)
    identity = load_verified_identity(identity_path)
    if authorization_path is None:
        return 2, {
            "task": EXPECTED_TASK,
            "mode": "execute",
            "status": "NOT_AUTHORIZED",
            "reason": "no authorization file",
            "c03_status": "NOT_RUN_NOT_AUTHORIZED",
        }
    allowed, reason = _authorized(authorization_path, identity, manifest)
    if not allowed:
        return 2, {
            "task": EXPECTED_TASK,
            "mode": "execute",
            "status": "NOT_AUTHORIZED",
            "reason": reason,
            "c03_status": "NOT_RUN_NOT_AUTHORIZED",
        }
    cases = load_fixture_cases(manifest_path, static_root)
    if output_dir is None:
        return 2, {
            "task": EXPECTED_TASK,
            "mode": "execute",
            "status": "RUNNER_ERROR",
            "reason": "output directory is required for evidence",
            "c03_status": "NOT_RUN_NOT_AUTHORIZED",
        }
    config = manifest["request_config"]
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
    )
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    records_path = out / "inference_records.jsonl"
    records_path.write_text("")
    records: list[dict[str, Any]] = []
    for case in cases:
        binder = ObservationBinder(allow_fixture=True, clock_domain="replay")
        binder.submit(case.payload)
        begun = adapter.begin_run(case.instruction)
        if begun.get("status") != "RUNNING":
            record = {
                "case_id": case.case_id,
                "instruction": case.instruction,
                "status": "BEGIN_RUN_FAILED",
                "begin": begun,
                "mapping": case.mapping,
            }
        else:
            result = adapter.step_from_binder(
                binder, case.derived_envelope.envelope_id,
                now_monotonic_ns=case.replay_now_monotonic_ns,
                now_wall_s=case.replay_now_wall_s,
                current_server_id=case.source_server_id,
                current_session_epoch=case.source_session_epoch)
            adapter.cancel()
            record = {
                "case_id": case.case_id,
                "instruction": case.instruction,
                "status": result.status,
                "request": result.request,
                "mapping": case.mapping,
                "policy_result": result.to_dict(),
                "actions_executed": False,
            }
        records.append(record)
        with records_path.open("a") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
    summary = {
        "task": EXPECTED_TASK,
        "mode": "execute",
        "status": "COMPLETED",
        "c03_status": "RUN",
        "records_path": str(records_path),
        "records": records,
    }
    (out / "inference_summary.json").write_text(
        json.dumps(summary, indent=1, sort_keys=True) + "\n")
    return 0, summary


def run(argv: list[str] | None = None) -> int:
    root = _repo_root()
    parser = argparse.ArgumentParser(
        description="M3-02C C-03 gated fixture inference entry")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", action="store_true",
                      help="verify fixtures/identity offline (default)")
    mode.add_argument("--execute", action="store_true",
                      help="run three real requests (requires authorization)")
    parser.add_argument("--manifest", default=str(root / DEFAULT_MANIFEST))
    parser.add_argument("--static-root", default=str(root / DEFAULT_STATIC_ROOT))
    parser.add_argument("--identity", default=str(root / DEFAULT_IDENTITY))
    parser.add_argument("--authorization", default=None)
    parser.add_argument("--output-dir", default=None)
    args = parser.parse_args(argv)
    if args.execute:
        code, payload = execute(
            manifest_path=args.manifest,
            static_root=args.static_root,
            identity_path=args.identity,
            authorization_path=args.authorization,
            output_dir=args.output_dir)
    else:
        payload = plan(
            manifest_path=args.manifest,
            static_root=args.static_root,
            identity_path=args.identity)
        code = 0
    print(json.dumps(payload, indent=1, sort_keys=True))
    return code


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(run())

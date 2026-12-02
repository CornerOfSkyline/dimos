#!/usr/bin/env python3
"""M3-01A offline preflight — S1 controller identity, fail-closed gates, env/assets.

Read-only. Imports the pinned vln_benchmark source (default
/tmp/vb_ef5b5db/src) and the operator's vln_benchmark checkout for assets.
Never imports torch/isaacsim/isaaclab/omni/pxr; the TorchScript smoke lives in
a separate script that only runs when the qualified artifact is present.

Usage:
  python3 m3_01a_preflight.py \
    --vb-src /tmp/vb_ef5b5db/src \
    --vb-root /tmp/vb_ef5b5db \
    --operator-root /home/zjf/workspace/vln_benchmark_ws/vln_benchmark \
    --out <evidence>/preflight.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

EXPECTED_POLICY_SHA = "3a6cc065ee09d762bfa683903251965ba5bc37be59c7f6065731a74481206cf5"
EXPECTED_FINGERPRINT = "c8afa8cf335430bbe395eddcd910ac27c05c160a9d9138fc0f013b3ebf591b94"
EXPECTED_MANIFEST = "configs/controllers/go2_velocity_policy_v0_1.json"
EXPECTED_ARTIFACT_REL = "artifacts/controllers/go2_velocity/v0_1/policy/policy.pt"
STALE_RUN15_SHA = "eff2d30c4854e664c4f4a8b0616fa49a476fc54a8f3e50e92aab6bdb207a5412"
ISAAC_ENV = Path("/home/zjf/miniforge3/envs/vln_isaac51")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run(cmd: list[str], timeout: int = 30) -> dict:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {"cmd": cmd, "rc": p.returncode,
                "stdout": (p.stdout or "").strip()[:2000],
                "stderr": (p.stderr or "").strip()[:1000]}
    except Exception as exc:  # noqa: BLE001 - preflight records failures
        return {"cmd": cmd, "rc": None, "error": f"{type(exc).__name__}: {exc}"}


def pip_show(pkg: str) -> dict:
    r = run([str(ISAAC_ENV / "bin" / "pip"), "show", pkg], timeout=60)
    info = {}
    if r.get("rc") == 0:
        for line in r.get("stdout", "").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip() in ("Name", "Version", "Location"):
                    info[k.strip()] = v.strip()
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vb-src", default="/tmp/vb_ef5b5db/src")
    ap.add_argument("--vb-root", default="/tmp/vb_ef5b5db")
    ap.add_argument("--operator-root",
                    default="/home/zjf/workspace/vln_benchmark_ws/vln_benchmark")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    vb_src = Path(args.vb_src).resolve()
    vb_root = Path(args.vb_root).resolve()
    op_root = Path(args.operator_root).resolve()
    sys.path.insert(0, str(vb_src))

    checks: list[dict] = []
    out: dict = {
        "task": "M3-01A-S1-ARTIFACT-RECOVERY",
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pinned_source": {"vb_src": str(vb_src), "vb_root": str(vb_root)},
        "operator_root": str(op_root),
        "expected": {
            "policy_sha256": EXPECTED_POLICY_SHA,
            "manifest_fingerprint": EXPECTED_FINGERPRINT,
            "manifest": EXPECTED_MANIFEST,
            "artifact_repo_relative_path": EXPECTED_ARTIFACT_REL,
        },
    }

    def add(cid: str, status: str, detail, **extra) -> None:
        checks.append({"id": cid, "status": status, "detail": detail, **extra})

    # -- environment identity (read-only) ---------------------------------
    out["environment"] = {
        "preflight_python": {"executable": sys.executable,
                             "version": platform.python_version()},
        "isaac_env": str(ISAAC_ENV),
        "isaac_env_python": run([str(ISAAC_ENV / "bin" / "python"), "--version"]),
        "pip": {pkg: pip_show(pkg) for pkg in
                ("isaacsim", "isaaclab", "torch", "torchvision", "numpy")},
        "gpu": run(["nvidia-smi", "--query-gpu=index,name,memory.total,driver_version",
                    "--format=csv,noheader"]),
    }

    # -- storage / writable paths ----------------------------------------
    storage = {}
    for label, path in (("system_disks", "/"), ("data_mount", "/data"),
                        ("isaac_env", str(ISAAC_ENV)),
                        ("vln_benchmark", str(op_root))):
        try:
            du = shutil.disk_usage(path)
            sv = shutil.os.statvfs(path)
            storage[label] = {
                "path": path,
                "free_bytes": du.free, "total_bytes": du.total,
                "free_inodes": sv.f_fstat if hasattr(sv, "f_fstat") else sv.f_files - sv.f_ffree,
                "total_inodes": sv.f_files,
            }
        except Exception as exc:  # noqa: BLE001
            storage[label] = {"path": path, "error": f"{type(exc).__name__}: {exc}"}
    writable = {}
    for label, path in (("tmp", "/tmp"), ("operator_artifacts", str(op_root / "artifacts")),
                        ("isaac_env", str(ISAAC_ENV))):
        try:
            with tempfile.NamedTemporaryFile(dir=path, prefix=".m301a_", delete=True):
                writable[label] = {"path": path, "writable": True}
        except Exception as exc:  # noqa: BLE001
            writable[label] = {"path": path, "writable": False,
                               "error": f"{type(exc).__name__}: {exc}"}
    out["storage"] = storage
    out["writable"] = writable

    # -- pinned source imports (no simulator/torch) ----------------------
    imported = {}
    try:
        from vln_benchmark.adapters.simulators.isaac import go2_velocity_policy as gvp
        from vln_benchmark.assets import bundle as asset_bundle
        imported["ok"] = True
    except Exception as exc:  # noqa: BLE001
        imported = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        out["imports"] = imported
        add("IMPORT_SOURCE", "FAIL", imported)
        Path(args.out).write_text(json.dumps({**out, "checks": checks}, indent=2) + "\n")
        return 1

    forbidden = [m for m in ("torch", "isaacsim", "isaaclab", "omni", "pxr", "Kit")
                 if m in sys.modules]
    out["imports"] = {"ok": True, "forbidden_modules_loaded": forbidden}
    add("IMPORT_ISOLATION", "PASS" if not forbidden else "FAIL",
        "no torch/isaacsim/isaaclab/omni/pxr imported" if not forbidden
        else f"forbidden modules loaded: {forbidden}")

    # -- manifest identity + qualification admission ---------------------
    manifest_path = vb_root / EXPECTED_MANIFEST
    manifest = gvp.load_controller_manifest(manifest_path)
    try:
        gvp.validate_controller_manifest(manifest, require_qualified=True)
        admission = {"ok": True}
    except Exception as exc:  # noqa: BLE001
        admission = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    fp = manifest.get("configuration_fingerprint")
    out["manifest"] = {
        "path": str(manifest_path),
        "controller_id": manifest.get("controller_id"),
        "controller_version": manifest.get("controller_version"),
        "validation_status": manifest.get("validation_status"),
        "physical_robot_validated": manifest.get("physical_robot_validated"),
        "configuration_fingerprint": fp,
        "fingerprint_matches": fp == EXPECTED_FINGERPRINT,
        "qualified_admission": admission,
        "qualified_envelope": manifest.get("qualification", {}).get(
            "qualified_envelope") or manifest.get("command", {}).get("qualified_envelope"),
    }
    add("MANIFEST_ADMISSION",
        "PASS" if admission["ok"] and fp == EXPECTED_FINGERPRINT else "FAIL",
        "require_qualified=True admission passes; fingerprint matches"
        if admission["ok"] and fp == EXPECTED_FINGERPRINT
        else f"admission={admission}, fingerprint_match={fp == EXPECTED_FINGERPRINT}")

    # -- artifact presence at the operator checkout ----------------------
    artifact_path = op_root / EXPECTED_ARTIFACT_REL
    artifact = {"path": str(artifact_path), "exists": artifact_path.is_file()}
    if artifact["exists"]:
        artifact["sha256"] = sha256_file(artifact_path)
        artifact["matches_expected"] = artifact["sha256"] == EXPECTED_POLICY_SHA
    out["artifact"] = artifact
    add("ARTIFACT_EXACT",
        "PASS" if artifact.get("matches_expected") else "BLOCKED",
        "exact qualified artifact present and hash-matching" if artifact.get("matches_expected")
        else f"artifact missing or not the qualified bytes (observed="
             f"{artifact.get('sha256', 'absent')})")

    # -- fail-closed bridge tests (no torch import) ----------------------
    def expect_error(kind: str, fn, needle: str) -> dict:
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            msg = f"{type(exc).__name__}: {exc}"
            return {"kind": kind, "refused": True, "message": msg[:400],
                    "matched": needle in msg}
        return {"kind": kind, "refused": False, "message": "", "matched": False}

    missing = expect_error(
        "missing_artifact",
        lambda: gvp.Go2VelocityPolicyBridge(manifest, repository_root_path=vb_root,
                                            require_qualified=True),
        "policy artifact not found")
    stale = None
    if artifact.get("exists"):
        stale = expect_error(
            "stale_artifact_sha_mismatch",
            lambda: gvp.Go2VelocityPolicyBridge(
                manifest, policy_path=artifact_path, repository_root_path=vb_root,
                require_qualified=True),
            "SHA-256 mismatch")
    tampered = json.loads(json.dumps(manifest))
    tampered["configuration_fingerprint"] = "0" * 64
    tamper = expect_error(
        "tampered_fingerprint",
        lambda: gvp.validate_controller_manifest(tampered, require_qualified=True),
        "configuration_fingerprint")
    out["fail_closed"] = {"missing_artifact": missing, "stale_artifact": stale,
                          "tampered_fingerprint": tamper}
    add("FAIL_CLOSED_GATES",
        "PASS" if missing["refused"] and missing["matched"]
        and (stale is None or (stale["refused"] and stale["matched"]))
        and tamper["refused"] else "FAIL",
        "missing artifact refused; stale artifact refused by SHA; tampered "
        "fingerprint refused" if missing["refused"] and (stale is None or stale["refused"])
        else "one or more fail-closed gates did not refuse")

    # -- Go2 asset bundle (pinned loader, operator assets) ---------------
    try:
        b = asset_bundle.load_robot_asset_bundle(root=op_root)
        generated = {}
        for rel in ("assets/robots/unitree_go2/generated/isaac/go2_base.usd",
                    "assets/robots/unitree_go2/generated/isaac/go2_physics.usda"):
            p = op_root / rel
            generated[rel] = {"exists": p.is_file(),
                              "sha256": sha256_file(p) if p.is_file() else None}
        layers = {}
        for rel in ("assets/robots/unitree_go2/config/asset_manifest.json",
                    "assets/robots/unitree_go2/config/embodiment.json",
                    "assets/robots/unitree_go2/config/sensors.json",
                    "assets/robots/unitree_go2/config/evaluation_geometry.json"):
            p = op_root / rel
            layers[rel] = {"exists": p.is_file(),
                           "sha256": sha256_file(p) if p.is_file() else None}
        out["assets"] = {"bundle_id": b.asset_id, "bundle_version": b.asset_version,
                         "generated": generated, "layers": layers}
        add("ASSET_BUNDLE", "PASS",
            f"bundle {b.asset_id} v{b.asset_version} loads; cross-layer checks pass")
    except Exception as exc:  # noqa: BLE001
        out["assets"] = {"error": f"{type(exc).__name__}: {exc}"}
        add("ASSET_BUNDLE", "FAIL", out["assets"]["error"])

    # -- TorchScript smoke: not run without the exact artifact -----------
    out["torchscript_smoke"] = {
        "status": "NOT_RUN",
        "reason": "qualified artifact absent (blocked); smoke requires the "
                  "exact SHA-256 3a6cc065... and runs in the vln_isaac51 "
                  "interpreter without Kit",
    }
    add("TORCHSCRIPT_SMOKE", "BLOCKED",
        "not run: qualified artifact absent; no substitute model is allowed")

    decision = "BLOCKED" if any(c["status"] in ("FAIL", "BLOCKED") for c in checks) else "READY"
    out["decision"] = decision
    out["checks"] = checks
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps({"decision": decision,
                      "checks": [{"id": c["id"], "status": c["status"]} for c in checks]},
                     indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

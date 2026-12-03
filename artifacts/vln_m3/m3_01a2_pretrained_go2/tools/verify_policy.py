"""Pre-load hash verification and fixed-seed equivalence for the selected policy.

Pins are the values recorded in provisioning.json. The script never writes the
checkpoint or policy and never re-exports; it only verifies and loads them.
"""

import argparse
import hashlib
import json
import os
import sys

import torch
from rsl_rl.networks import MLP

CHECKPOINT_SHA256 = "47ccb2046ec3064257997f879c62d64217b937713c30d827883b2c2f40c50439"
POLICY_SHA256 = "2a41b2ca75ac0ce93a3a97d79d7f5b0b058194f89bbad14e37b1386fd31a6cda"
EXPORTER_SHA256 = "9f58909058b969923921d1ea052f912eb1ae3f7ecbe3d947164c06b584737e16"
EXPECTED_ITER = 299


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fail(message: str) -> None:
    print(json.dumps({"ok": False, "error": message}, indent=2))
    sys.exit(1)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--exporter", required=True)
    args = parser.parse_args()

    checkpoint_sha = sha256(args.checkpoint)
    if checkpoint_sha != CHECKPOINT_SHA256:
        fail(f"checkpoint SHA mismatch: {checkpoint_sha} != {CHECKPOINT_SHA256}")
    policy_sha = sha256(args.policy)
    if policy_sha != POLICY_SHA256:
        fail(f"policy SHA mismatch: {policy_sha} != {POLICY_SHA256}")
    exporter_sha = sha256(args.exporter)
    if exporter_sha != EXPORTER_SHA256:
        fail(f"exporter SHA mismatch: {exporter_sha} != {EXPORTER_SHA256}")

    checkpoint = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    if checkpoint.get("iter") != EXPECTED_ITER:
        fail(f"checkpoint iter {checkpoint.get('iter')} != {EXPECTED_ITER}")
    state = checkpoint["model_state_dict"]
    actor_state = {key[len("actor."):]: value
                   for key, value in state.items() if key.startswith("actor.")}
    actor = MLP(48, 12, [128, 128, 128], "elu")
    actor.load_state_dict(actor_state)
    actor.eval()

    policy = torch.jit.load(args.policy, map_location="cpu")
    policy.eval()

    torch.manual_seed(0)
    cases = {
        "zeros_1": torch.zeros(1, 48),
        "ones_1": torch.ones(1, 48),
        "randn_1": torch.randn(1, 48),
        "randn_64": torch.randn(64, 48),
        "uniform_256": torch.rand(256, 48) * 2.0 - 1.0,
    }
    results = {}
    ok = True
    with torch.no_grad():
        for name, x in cases.items():
            expected = actor(x)
            actual = policy(x)
            diff = float((expected - actual).abs().max())
            shapes_ok = tuple(expected.shape) == (x.shape[0], 12) \
                and tuple(actual.shape) == (x.shape[0], 12)
            finite = bool(torch.isfinite(actual).all())
            results[name] = {
                "input_shape": list(x.shape),
                "output_shape": list(actual.shape),
                "shapes_ok": shapes_ok,
                "finite": finite,
                "max_abs_diff_vs_actor": diff,
            }
            ok = ok and shapes_ok and finite and diff < 1e-6

    output = {
        "ok": ok,
        "checkpoint": args.checkpoint,
        "checkpoint_sha256": checkpoint_sha,
        "policy": args.policy,
        "policy_sha256": policy_sha,
        "exporter_sha256": exporter_sha,
        "checkpoint_iter": checkpoint.get("iter"),
        "torch": torch.__version__,
        "cases": results,
        "reexported": False,
    }
    print(json.dumps(output, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())

"""Offline official-format export for the selected NVIDIA Go2 checkpoint.

Rebuilds the actor MLP from the rsl_rl state dict (no training), then uses
Isaac Lab's official `export_policy_as_jit` exporter loaded by file path so
no Kit/Isaac app import is triggered.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import sys

import torch
from rsl_rl.networks import MLP

ISAACLAB_EXPORTER = (
    "/home/zjf/miniforge3/envs/vln_isaac51/lib/python3.11/site-packages/"
    "isaaclab/source/isaaclab_rl/isaaclab_rl/rsl_rl/exporter.py"
)


class _PolicyShim:
    is_recurrent = False

    def __init__(self, actor: torch.nn.Module) -> None:
        self.actor = actor


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--checkpoint", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args()

    checkpoint = torch.load(args.checkpoint, map_location="cpu", weights_only=False)
    state = checkpoint["model_state_dict"]
    actor_state = {key[len("actor."):]: value
                   for key, value in state.items() if key.startswith("actor.")}
    actor = MLP(48, 12, [128, 128, 128], "elu")
    actor.load_state_dict(actor_state)
    actor.eval()

    spec = importlib.util.spec_from_file_location("isaaclab_exporter",
                                                  ISAACLAB_EXPORTER)
    exporter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(exporter)

    os.makedirs(args.out_dir, exist_ok=True)
    exporter.export_policy_as_jit(_PolicyShim(actor), None, args.out_dir,
                                  "policy.pt")
    out_path = os.path.join(args.out_dir, "policy.pt")
    policy = torch.jit.load(out_path, map_location="cpu")
    policy.eval()

    x = torch.zeros(1, 48, dtype=torch.float32)
    with torch.no_grad():
        expected = actor(x)
        actual = policy(x)
    diff = float((expected - actual).abs().max())
    result = {
        "checkpoint": args.checkpoint,
        "checkpoint_sha256": sha256(args.checkpoint),
        "checkpoint_iter": checkpoint.get("iter"),
        "actor_layers": [[name, list(param.shape)]
                         for name, param in actor.named_parameters()],
        "obs_dim": 48,
        "action_dim": 12,
        "exported_policy": out_path,
        "exported_policy_sha256": sha256(out_path),
        "exported_policy_bytes": os.path.getsize(out_path),
        "forward_input_shape": [1, 48],
        "forward_output_shape": list(actual.shape),
        "finite": bool(torch.isfinite(actual).all()),
        "max_abs_diff_vs_actor": diff,
        "exporter": ISAACLAB_EXPORTER,
        "torch": torch.__version__,
    }
    print(json.dumps(result, indent=2))
    sys.exit(0 if result["finite"] and diff < 1e-5 else 1)


if __name__ == "__main__":
    raise SystemExit(main())

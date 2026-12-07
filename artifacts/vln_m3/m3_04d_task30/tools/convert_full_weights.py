#!/usr/bin/env python3
"""Convert the RLinf task30 consolidated full_weights.pt to a HF checkpoint.

The source is a training checkpoint (FP32, ~16.26 GB).  The task30 export
directory supplies the config/tokenizer/processor; the target is a BF16
single-file safetensors model directory loadable by vLLM.

Run with the activevln-serve venv (torch + safetensors + transformers).
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil

from safetensors.torch import save_file
import torch

CONFIG_FILES = (
    "config.json",
    "generation_config.json",
    "preprocessor_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "added_tokens.json",
    "vocab.json",
    "merges.txt",
    "chat_template.jinja",
)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 24), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_state_dict(obj: object) -> dict[str, torch.Tensor]:
    if not isinstance(obj, dict):
        raise SystemExit(f"unexpected checkpoint type {type(obj).__name__}")
    for key in ("model", "state_dict", "actor", "module"):
        value = obj.get(key)
        if isinstance(value, dict) and value and all(
                isinstance(v, torch.Tensor) for v in value.values()):
            print(f"using state dict under key {key!r}")
            return value
    if obj and all(isinstance(v, torch.Tensor) for v in obj.values()):
        return obj
    print("top-level keys:", list(obj)[:20])
    raise SystemExit("cannot find a tensor state dict in the checkpoint")


def normalize_keys(state: dict[str, torch.Tensor],
                   reference: dict[str, str]) -> dict[str, torch.Tensor]:
    keys = list(state)
    print("state keys:", len(keys), "reference keys:", len(reference))
    missing = sorted(set(reference) - set(keys))
    extra = sorted(set(keys) - set(reference))
    print("missing vs reference:", len(missing), missing[:5])
    print("extra vs reference:", len(extra), extra[:5])
    if not missing and not extra:
        return state
    # transformers 5.x stores the language model under
    # ``model.language_model.`` and the vision tower under ``model.visual.``;
    # the exported index uses ``model.`` and ``visual.``.
    mappings = [
        (("model.language_model.", "model."), ("model.visual.", "visual.")),
        (("model.language_model.", "model."),),
        (("model.visual.", "visual."),),
        (("language_model.", "model."), ("model.visual.", "visual.")),
    ]
    for rules in mappings:
        renamed = dict(state)
        for old, new in rules:
            renamed = {new + k[len(old):] if k.startswith(old) else k: v
                       for k, v in renamed.items()}
        if set(renamed) == set(reference):
            print(f"renaming prefixes {rules}")
            return renamed
    for prefix in ("module.", "_orig_mod."):
        stripped = {k[len(prefix):]: v for k, v in state.items()
                    if k.startswith(prefix)}
        if stripped and not (set(reference) - set(stripped)):
            print(f"stripping prefix {prefix!r}")
            return stripped
    raise SystemExit("state keys do not match the export index; refusing to "
                     "guess")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--weights", required=True)
    parser.add_argument("--export-dir", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    weights = Path(args.weights)
    export = Path(args.export_dir)
    out = Path(args.out)
    if out.exists():
        raise SystemExit(f"output already exists: {out}")
    out.mkdir(parents=True)
    index = json.loads(
        (export / "model.safetensors.index.json").read_text())
    reference = index["weight_map"]
    print("loading", weights, weights.stat().st_size, "bytes")
    obj = torch.load(weights, map_location="cpu", weights_only=True)
    state = extract_state_dict(obj)
    state = normalize_keys(state, reference)
    converted = {}
    dtypes = set()
    for name, tensor in state.items():
        if tensor.is_floating_point():
            dtypes.add(str(tensor.dtype))
            tensor = tensor.to(torch.bfloat16)
        converted[name] = tensor.contiguous()
    print("dtypes in source:", sorted(dtypes))
    target = out / "model.safetensors"
    save_file(converted, str(target))
    for name in CONFIG_FILES:
        source = export / name
        if source.exists():
            shutil.copy2(source, out / name)
    config = json.loads((out / "config.json").read_text())
    config["torch_dtype"] = "bfloat16"
    (out / "config.json").write_text(json.dumps(config, indent=1) + "\n")
    manifest = {
        "source": str(weights),
        "source_bytes": weights.stat().st_size,
        "source_sha256": sha256_file(weights),
        "export_dir": str(export),
        "out_dir": str(out),
        "out_model_bytes": target.stat().st_size,
        "out_model_sha256": sha256_file(target),
        "tensors": len(converted),
        "source_dtypes": sorted(dtypes),
        "target_dtype": "bfloat16",
        "config_files": [name for name in CONFIG_FILES
                         if (out / name).exists()],
    }
    (out / "conversion_manifest.json").write_text(
        json.dumps(manifest, indent=1) + "\n")
    print(json.dumps(manifest, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import hashlib
import json
import sys

import torch

path = sys.argv[1]
policy = torch.jit.load(path, map_location="cpu")
policy.eval()

def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

results = {"policy": path, "sha256": sha(path), "cases": []}
with torch.no_grad():
    for name, x in (
        ("zeros", torch.zeros(1, 48)),
        ("ones", torch.ones(1, 48)),
        ("random", torch.randn(64, 48)),
        ("uniform", (torch.rand(512, 48) * 2.0 - 1.0)),
    ):
        y = policy(x)
        results["cases"].append({
            "name": name,
            "input_shape": list(x.shape),
            "output_shape": list(y.shape),
            "finite": bool(torch.isfinite(y).all()),
            "min": float(y.min()),
            "max": float(y.max()),
        })
    x = torch.randn(1, 48)
    y1 = policy(x)
    y2 = policy(x)
    results["deterministic"] = bool(torch.equal(y1, y2))
results["ok"] = all(c["finite"] for c in results["cases"]) and results["deterministic"]
print(json.dumps(results, indent=2))
sys.exit(0 if results["ok"] else 1)

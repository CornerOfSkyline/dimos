import json
import sys

import torch

path = sys.argv[1]
print("torch", torch.__version__)
print("path", path)
try:
    policy = torch.jit.load(path, map_location="cpu")
    print("FORMAT=jit")
    print("modules", [name for name, _ in policy.named_modules()])
    print("attrs", [a for a in dir(policy) if not a.startswith("_")][:40])
    for dim in (45, 48, 49, 187):
        try:
            out = policy(torch.zeros(1, dim, dtype=torch.float32))
            print("INPUT_OK", dim, "OUTPUT", tuple(out.shape), "FINITE", bool(torch.isfinite(out).all()))
        except Exception as exc:
            print("INPUT_FAIL", dim, type(exc).__name__, str(exc)[:160])
    sys.exit(0)
except Exception as exc:
    print("JIT_LOAD_FAILED", type(exc).__name__, str(exc)[:300])
try:
    obj = torch.load(path, map_location="cpu", weights_only=False)
    print("FORMAT=pickle", type(obj).__name__)
    if isinstance(obj, dict):
        print("KEYS", list(obj.keys())[:20])
        for key, value in obj.items():
            if hasattr(value, "shape"):
                print("TENSOR", key, tuple(value.shape))
    sys.exit(0)
except Exception as exc:
    print("PICKLE_LOAD_FAILED", type(exc).__name__, str(exc)[:300])
sys.exit(2)

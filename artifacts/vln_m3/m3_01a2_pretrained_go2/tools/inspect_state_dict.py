import sys

import torch

obj = torch.load(sys.argv[1], map_location="cpu", weights_only=False)
print("iter", obj.get("iter"))
print("infos", obj.get("infos"))
sd = obj["model_state_dict"]
for key, value in sd.items():
    print(key, tuple(value.shape))

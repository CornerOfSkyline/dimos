# M3-01A — S1 artifact bounded search log

Date: 2026-12-02. Read-only search for the exact S1 exported policy
(SHA-256 `3a6cc065ee09d762bfa683903251965ba5bc37be59c7f6065731a74481206cf5`)
and its source checkpoint (`9ff4699a6a9b2547519f393e297dfeb9f2f054dfecaabc79d2e806cd66c2af5c`).
No files were modified by the search; no unrelated user data was traversed.

## 1. Local workstation (this box: 2× RTX 4090, driver 580.178.04)

Operator vln_benchmark checkout: `/home/zjf/workspace/vln_benchmark_ws/vln_benchmark`
(branch `task/P1-03-go2-velocity-control` @ `49289bc5849228c55f6dab591a570dfcdc228d97`).

- `artifacts/controllers/go2_velocity/v0_1/policy/policy.pt` →
  `eff2d30c4854e664c4f4a8b0616fa49a476fc54a8f3e50e92aab6bdb207a5412`
  = the **stale Run-15** artifact (mtime 2026-10-07), not S1.
- Other local variants: `policy_run12` `5e2441a3…`, `policy_run13`
  `628a808e…`, `policy_run9_diag` `0c8a4428…` — none match S1.
- `artifacts/controllers/go2_velocity/v0_1/characterization.local.json`
  records `qa_passed: false` (the Run-15-era FAIL), i.e. the S1 qualification
  did not produce records in this checkout.
- `artifacts/controllers/go2_velocity/v0_1/train/` contains 62 run dirs, all
  dated ≤ `20261008_231151`; **no `20261011_213856` directory** and no
  `model_1499.pt` with the S1 checkpoint.
- Bounded filesystem search (roots `/home/zjf`, `/data/zjf`; maxdepth 10–14;
  pruned `node_modules`, `.git`, `site-packages`, conda envs, `.cache`,
  `modelscope_cache`, `.venv`) for `policy.pt`, `model_1499.pt`,
  `*go2*velocity*`, `*s1*.pt`, `*policy*.ts`, `*.torchscript`: only the
  known stale variants above; no S1 artifact and no S1 checkpoint.
- Large-archive check (`/home/zjf` ≤ depth 3, ≥ 200 MB; `/data` ≤ depth 2):
  no workspace/artifact backup archive (only unrelated images, Meshroom,
  CUDA/PyTorch installers, a VS Code DB).
- Trash (`~/.local/share/Trash`): empty.

## 2. Previously used training hosts (from operator shell history)

Historical transfers recorded in `~/.bash_history`:
`rsync … zjf@172.23.54.11:~/workspace/vln_benchmark_ws/vln_benchmark ./` and
repeated `rsync ./artifacts … zjf@180.97.68.228:~/workspace/vln_benchmark_ws/vln_benchmark -e "ssh -p 46602"`.

### Host 180.97.68.228:46602 — reachable (read-only probe)

- hostname `is-ddmdgb2vod4i72pf-devmachine-0`; 2× RTX 4090.
- Checkout: `~/workspace/vln_benchmark_ws/vln_benchmark`, branch
  `task/vln-benchmark-mature-locomotion` @ `625890bf74c0fc13eb6c3d264fd653266846c5f7`.
- `artifacts/controllers/go2_velocity/v0_1/policy/policy.pt` →
  `eff2d30c…a5412` (the **stale Run-15** artifact).
- Its committed manifest at that checkout: `not_validated`,
  artifact SHA `eff2d30c…` — i.e. this checkout is the mature-locomotion
  branch state, not the S1 line.
- `find ~ -maxdepth 8 -type d -name "20261011_*"` → none;
  `find ~ -maxdepth 8 -type f -name "policy.pt"` → only the stale variant
  (plus an unrelated Isaac example under `isaacsim/`).
- The host's shell history carries no S1/B1 sync commands (empty result).

### Host 172.23.54.11 — unreachable

- `ping -c 1 -W 2` → 100 % packet loss; `ssh` port 22 → connection timed out
  (BatchMode, 6 s connect timeout).
- This is the host the operator previously pulled the workspace from; per
  `PROJECT_STATUS.md` (S1 Gate-3 record) the S1 training launch ran at HEAD
  `5cf8398` on a 2-GPU host — consistent with a training node now
  unreachable from this workstation.

## 3. Conclusion

The exact S1 exported artifact and its source checkpoint are **not present**
in any locally accessible authorized location. The qualification records show
the S1 run did not execute in the operator's local checkout (its
characterization record is the older FAIL; its policy is Run-15). Recovery
requires either:

1. operator access to the (currently unreachable) S1 training node, or
2. an operator-provided transfer of the exact artifact, or
3. separate authorization to re-export from the source checkpoint — which is
   itself also missing locally.

Per the issue, no unqualified substitute model was used and no re-export was
attempted. Status: **BLOCKED (A2)**.

## 4. Hashes observed during the search

| Path | SHA-256 | Verdict |
|---|---|---|
| local `…/v0_1/policy/policy.pt` | `eff2d30c4854e664c4f4a8b0616fa49a476fc54a8f3e50e92aab6bdb207a5412` | stale Run-15 |
| local `…/v0_1/policy_run12/policy.pt` | `5e2441a3103f5b8f3247c653afc3564ea611f5a79cf186e3bd38685840a2a349` | Run-12 |
| local `…/v0_1/policy_run13/policy.pt` | `628a808e9147226fa2014b3a49d2716264a64c8a3cfc902e0afe8d5bdabd9525` | Run-13 |
| local `…/v0_1/policy_run9_diag/policy.pt` | `0c8a4428327e89bd082b2f01927059e6bacb20204b1cb1ab0466e541a7c31734` | Run-9 diag |
| remote 180.97.68.228 `…/v0_1/policy/policy.pt` | `eff2d30c4854e664c4f4a8b0616fa49a476fc54a8f3e50e92aab6bdb207a5412` | stale Run-15 |
| expected S1 artifact | `3a6cc065ee09d762bfa683903251965ba5bc37be59c7f6065731a74481206cf5` | **not found** |
| expected source checkpoint | `9ff4699a6a9b2547519f393e297dfeb9f2f054dfecaabc79d2e806cd66c2af5c` | **not found** |

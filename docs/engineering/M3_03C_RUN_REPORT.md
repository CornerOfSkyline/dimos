# M3-03C A/B controller run report

- Task: M3-03C Go2 controller independent validation (A/B only)
- Branch: `task/m3-02de-isaac-activevln-closed-loop`
- Pre-run code head: `e776d6a` (A/B harness)
- Current controller: NVIDIA Isaac Lab Go2 Flat PPO, checkpoint
  `47ccb204…`, TorchScript `2a41b2ca…`
- VLN frozen at `708129a…`; no ActiveVLN call, no navigation trial, no
  training, no real robot, no default-path change, no merge.
- GPU: GPU 0, shared with the pre-existing cockpit Isaac server PID
  `3360794`; that server was not stopped or commanded.

## A1 — native Isaac Lab fixed velocity (10 cases)

`UnitreeGo2FlatEnvCfg_PLAY`, one environment, local/pinned Go2 USD,
50 Hz policy (0.02 s), 250 policy steps (5.0 s) per case.  The target is
written to `command_term.vel_command_b` before every actor observation; the
actor's `velocity_commands` slice was compared with the target for every
step: **maximum absolute difference 0.0** in all 10 cases.  Heading command,
standing mask and resampling did not overwrite the fixed target.

| Case | mean actual last 2 s | tracking ratio | total yaw | net translation | yaw stall | falls/base contact |
|---|---:|---:|---:|---:|---:|---|
| forward_0.25 | vx 0.1758 | 0.749 | 9.28° | 0.931 m | 0 s | no/no |
| yaw_left_0.15 | wz −0.0018 | 0.315 | +13.91° | 0.058 m | 3.64 s | no/no |
| yaw_right_0.15 | wz −0.1069 | 0.646 | −28.07° | 0.032 m | 0.16 s | no/no |
| yaw_left_0.25 | wz −0.0024 | 0.384 | +27.95° | 0.026 m | 2.74 s | no/no |
| yaw_right_0.25 | wz −0.0010 | 0.419 | −30.31° | 0.026 m | 2.24 s | no/no |
| yaw_left_0.50 | wz −0.0030 | 0.207 | +30.22° | 0.022 m | 3.50 s | no/no |
| yaw_right_0.50 | wz +0.0012 | 0.223 | −32.27° | 0.023 m | 3.60 s | no/no |
| combined_fwd_yaw | vx 0.1629, wz 0.1815 | 0.703 / 0.787 | +55.83° | 0.844 m | 0 s | no/no |
| stop_restart_turn | wz −0.0138 | 0.533 | +14.69° | 0.124 m | 0.76 s | no/no |
| stop_restart_forward | vx 0.1298 | 0.578 | +2.32° | 0.534 m | 0 s | no/no |

The native fixed-yaw cases do not sustain the commanded yaw rate; they stall
after roughly 28–33° and show 2.2–3.6 s of zero measured yaw under a nonzero
command.  Forward tracking is about 75%, and combined forward+yaw works
materially better than pure yaw.

## A2 — native Heading Command (2 cases)

`heading_command=True`, `rel_heading_envs=1.0`, stiffness 0.5, target ±90°,
vx=vy=0, maximum 10 s (500 steps).

| Case | heading target | final heading | final error | total yaw | net translation | stalled |
|---|---:|---:|---:|---:|---:|---|
| heading_left_90 | 90.455° | 30.340° | 60.115° | +29.88° | 0.017 m | yes |
| heading_right_90 | −89.544° | −26.879° | −62.665° | −27.33° | 0.045 m | yes |

The native heading controller initially commanded ±0.785 rad/s and the policy
initially produced 0.70–0.75 rad/s, then the measured yaw collapsed and the
heading error plateaued near 60°.  The failure is present in the native Isaac
Lab environment, not only in DimOS.

## B — DimOS Native Backend: BLOCKED (no B case ran)

The B harness was implemented through the existing server core and protocol:
the server core and `NativeIsaacBackend` retained TTL, watchdog, lease,
generation and the explicit combined-axis opt-in.  B did not produce a
performance result:

- In-process B reached `native backend reset`, `server core ready`, socket
  creation, client handshake, first observation (`sim=0.03`) and `armed`, but
  the sim thread then stopped advancing before the first fixed-command case.
  No `[B] case` line and no B result JSON were produced.  Attempts are
  preserved as `run/B_attempt{2,3,4,5,6,7,9,10,11,12,13,14,15,16}_*`.
- The external known-working `isaac_server.py` was started with
  `--allow-run m3c-b --allow-combined-axis`; its socket never appeared
  (scene setup stall at 491 MiB GPU allocation).  The attempt is preserved as
  `run/B_server_attempt{1,2}_env_stuck*`.
- These are infrastructure/Isaac runtime stalls, not TTL/lease rejections and
  not controller results.  The pre-existing cockpit Isaac server PID `3360794`
  was not stopped or commanded.  Given the 90-minute A/B wall budget, no
  additional B budget was spent.
- Consequently the B-vs-A deployment-consistency question remains
  **UNRESOLVED**; no claim is made that B matches A.

## Decision

A1 and A2 both fail pure in-place yaw in the native environment.  This is
decision case 3: **stop treating the current checkpoint as a stable
in-place-yaw controller**; do not continue tuning VLN peripheral turn
parameters.  Proceed to a separately authorized C-group controller test.
B is blocked and cannot refine this decision; the native evidence is already
sufficient to reject the current checkpoint as the in-place-yaw baseline.
This is not yet a controller replacement: C has not been run.

## C candidates (static only; not loaded/run)

1. `Helpforce-AI/policy-crosscheck` Go2 v2 ONNX, SHA-256
   `c895c8f1…92dfb`, 48→12.  HV-2026-0002 covers forward walking, payload,
   friction, pushes, latency and sensor noise; **no in-place turn case**.
2. `tatsuya-ogawa/IsaacSim_pretrained_models` `unitree_go2_flat` commit
   `0af4c8bf…`; `policy.pt` SHA-256 `25a3f4b2…26d3b`, different from the
   current `2a41b2ca…`; `env.yaml` is the same 48-dim flat task.  No
   validation report; independent training provenance not proven.
3. `wty-yy/unitree_cpp_deploy` commit `4f71bf3d…` branch `go2`; five ONNX
   policies, sample 6.44 MB; deploy YAML uses observation history 5/10
   (not 48), explicit joint map and 0.1/0.8/−1.5 default pose.  Strong
   real-robot forward/stair demos, but no in-place yaw validation and no
   direct DimOS adapter.

No C policy was loaded or executed; no Unitree-official ready Go2 weight was
found.

## Evidence

- `artifacts/vln_m3/m3_03c_go2_controller/run/A1/controller_compare.json`
- `artifacts/vln_m3/m3_03c_go2_controller/run/A2/controller_compare.json`
- `artifacts/vln_m3/m3_03c_go2_controller/run/analysis/summary.json`
- `artifacts/vln_m3/m3_03c_go2_controller/run/analysis/A1_*.png`,
  `A2_*.png`

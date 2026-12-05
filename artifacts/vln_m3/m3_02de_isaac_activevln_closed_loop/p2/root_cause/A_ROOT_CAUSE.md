# M3-02DE-P2 A — P1 action failure root cause

Status: **CONFIRMED for the command-contract defects; PPO response functional; contact details UNVERIFIED**

This analysis only reads the preserved P1 evidence. P1 was not re-run. The
machine-readable numbers are in `A_ROOT_CAUSE.json`.

## Evidence

- `run/p1/server/server_steps.jsonl` — 12,442 Native Backend step records
- `run/p1/server/server_observations.jsonl` — observations
- `run/p1/server/server_zero_events.json` — 14 zero/stop events
- `run/p1/demo1/run_record.json` — 6 policy results / 6 action results / ACKs
- `run/p1/server_launch.log`, `demo1.log`
- Code: `run_p1_isaac_demo.py`, `active_vln/skill.py:_pd_drive`,
  `isaac_go2/protocol.py`, `isaac_go2/connection.py`

## P1 timing

- P1 window: **36.91 s wall**, **8.02 s simulation**, **RTF 0.217**
  (server lifetime RTF 0.221).
- Native Backend step: **50 Hz simulation** (`sim dt = 0.02 s`); wall-step
  median **0.090 s** (~10.9 Hz wall).
- P1 observations: 211 in window, median **0.181 s** (~5.5 Hz).
- P1 controller: `_pd_drive` at **50 Hz wall**, action timeout **8 s wall**,
  stuck window **2 s wall**, command TTL **0.5 s**.
- At RTF 0.217, the 8 s wall action timeout is only ~1.74 s simulation; the
  2 s wall stuck window is only ~0.43 s simulation.

## A1 — angular velocity cap (CONFIRMED)

P1 runner used `max_w=0.6`; the Isaac protocol cap is
`MAX_ABS_VEL=0.5` (`protocol.py`). `IsaacGo2Connection.send_velocity`
rejects any axis above 0.5 before dispatch; `_on_cmd_vel` swallows the
exception (`connection.py:763-773`).

Server evidence:

- Nonzero requested commands in the P1 window: **5**
- Nonzero **yaw** requests: **0**
- Actions 1, 2, 5 were `left 45°`, `left 45°`, `right 15°`; all ended
  **TIMEOUT** without a single accepted angular command.
- They received only zero/idle targets; there is no nonzero-then-zero turn
  command in the server record.

The exact count of client-side rejected turn attempts is not logged
(UNVERIFIED), but the controller ran 50 Hz for 8.34 s / 8.02 s / 8.02 s
(LIKELY ~1,200 attempts), none accepted.

## A2 — combined-axis commands (CONFIRMED)

Legacy `_pd_drive` publishes `Twist(linear=(v,0,0), angular=(0,0,w))` on
every cycle (`skill.py:1180-1181`). Isaac accepts single-axis commands only
(`protocol.py:485-488`); the connection rejects a combined command before
sending it (`connection.py:470-472`).

Server evidence:

- Combined-axis requested commands: **0**
- Nonzero accepted commands: **5, all `vx=0.25, vy=0, yaw=0`**
- Forward actions:
  - action 3 (25 cm): 2 accepted vx commands (sim 16.83/16.85 s)
  - action 4 (25 cm): 2 accepted vx commands (sim 17.47/17.49 s)
  - action 6 (75 cm): 1 accepted vx command (sim 20.11 s)
- Those commands were legal vx-only pulses; all other forward cycles were
  rejected as combined-axis before the server saw them (exact count not
  logged; UNVERIFIED).
- The accepted commands were too sparse and too short to complete the
  requested distance; actions 3/4/6 ended **BLOCKED** (stuck) after ~2 s
  wall.

## A3 — simulation clock / refresh mismatch (CONFIRMED contributing cause)

- Control was wall-clocked at 50 Hz; the server applied at ~10.9 Hz and
  observed at ~5.5 Hz.
- At RTF 0.217, wall-based timeout/stuck windows do not correspond to the
  simulation time needed for 25–75 cm or 45° turns.
- The server recorded 8 `command_ttl_expired` zero events (plus 4 disconnect
  and 1 shutdown events); command target holds expired after the sparse legal
  commands, so the robot coasted/stopped instead of receiving refreshed
  commands.
- The P2 executor therefore uses 10 Hz wall control, per-action bounded wall
  timeouts, simulation-clock progress/stuck checks, and a single command per
  control tick. It does not disable TTL, watchdog, lease or arm authority.

## A4 — low-level PPO response (LIKELY functional; contact UNVERIFIED)

For the 20 step records with applied `vx=0.25`:

- measured vx ramped **0.081 → 0.251 m/s over 7 steps** (~0.14 s sim,
  ~0.5 s wall); tracking ratio reached ~1.0.
- height stayed **0.227–0.244 m**; no episode termination/fault.
- `observed_rest` was true on 249/402 steps and false on 153/402 steps
  (motion intervals); the robot moved ~8 cm net over the run.

Conclusion: the pretrained PPO controller responds when a legal, sustained
command is applied. The P1 failure is dominated by invalid/short command
delivery, not by a dead low-level policy. Ground contact forces, collision
state and the exact intended standing height are not recorded (UNVERIFIED).

## Root-cause table

| ID | Finding | Status |
|---|---|---|
| A1 | `max_w=0.6` > protocol 0.5; zero accepted yaw commands; turn actions timed out | **CONFIRMED** |
| A2 | Legacy PD emitted combined linear+angular; zero combined commands reached the server; only 5 vx-only commands accepted | **CONFIRMED** |
| A3 | 50 Hz wall controller vs ~10.9 Hz server / RTF 0.217; wall timeout/stuck windows too short in sim time; sparse TTL-limited commands | **CONFIRMED (contributing)** |
| A4 | PPO tracked applied vx=0.25 up to ~0.25 m/s; stable height; no fault | **LIKELY functional / contact UNVERIFIED** |

## P1 action mapping

| Action | Type | Accepted nonzero commands | P1 status |
|---|---|---:|---|
| 1 | left 45° | 0 | TIMEOUT |
| 2 | left 45° | 0 | TIMEOUT |
| 3 | forward 25 cm | 2 (vx=0.25) | BLOCKED |
| 4 | forward 25 cm | 2 (vx=0.25) | BLOCKED |
| 5 | right 15° | 0 | TIMEOUT |
| 6 | forward 75 cm | 1 (vx=0.25) | BLOCKED |

All six action-level results remain **not COMPLETED**; the ~8 cm net motion
is reported as measured motion, not action success.

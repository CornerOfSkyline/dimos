# M3-02DE-P2-CONTINUE execution report

- Final motion/D code heads: D1 `05d707d`, D2 `2043f11`
- PR #32; no new PR
- ActiveVLN D1: 5 model calls; D2: 6 model calls; total **11/16**
- Model reloaded: **no**; real robot: no; training: no

## Status

- **MOTION_PRIMITIVES_PARTIAL**
- **IN_PLACE_TURN_NOT_VALIDATED**
- **ARC_TURN_PASS**
- **CLOSED_LOOP_WITH_COMPLETED_ACTION_PASS**
- **NAVIGATION_SUCCESS_NOT_ESTABLISHED**

## A — corrected root cause

See `root_cause/A_ROOT_CAUSE_CONTINUE.md`. C4 has 167 unique native-applied
yaw command IDs (not 165 applied commands); 165 was client nonzero attempts.
Native Backend now records the policy input command term. Fresh-stance B1/B2
showed `policy_velocity_commands == backend target`, `standing=false`, and
yaw-rate decay while the PPO command stayed nonzero.

## B — fresh-stance single-axis

See `root_cause/B_ROOT_CAUSE.md`.

- B1 fresh left 45°: BLOCKED at ~13.35°; policy input exactly the backend
  target; yaw rate decayed; height stable; no fault.
- B2 fresh right 45°: BLOCKED after the first segment; same input equality and
  yaw-rate decay.
- The old C4 sequence was not the cause. This is a pure-yaw tracking stall
  under the tested single-axis configuration, not a command-transport defect.

## C — opt-in combined-axis experiment

See `root_cause/C_ARC_REPORT.md`.

- Explicit simulator-only opt-in: server `combined_axis=true`, client
  `allow_combined_axis=true`; protocol and default behavior still reject
  combined commands.
- C1b left 45° at vx=0.10 m/s: COMPLETED, yaw 43.52°, error 1.94°,
  translation 0.1925 m.
- C2b right 45° at vx=0.20 m/s: COMPLETED, yaw -42.57°, error 1.97°,
  translation 0.4929 m (just below the 0.50 m bound).
- **ARC_TURN_PASS / IN_PLACE_TURN_NOT_VALIDATED**; the arc translation is
  material and is not presented as an in-place turn.

## D — real ActiveVLN closed loop

### D1 (failed; preserved)

Code `05d707d`; 5 turns / 6 actions; one forward action COMPLETED; arc turns
blocked/timed out; termination `action_failure_budget_exhausted`; stop did not
wait for measured rest.

### D2 (minimum closed-loop PASS)

Code `2043f11`; combined-opt-in server, hybrid single-axis forward + segmented
15° arcs; instruction `Walk forward toward the blue marker and stop.`

- Real ActiveVLN turns: **7**; model calls: **6**; observations: **870**;
  actions: **11**.
- Action results: **5 COMPLETED** (left 15°, forward 25cm ×3, right 15°),
  6 BLOCKED; no TIMEOUT.
- Turn 2 model input capture: sim **5.410 s** (new capture), after action 1
  completed (sim 2.690 s) and action 2 blocked (sim 5.370 s); the loop's
  post-action/new-capture gate remains in force.
- Termination: `LOOP_TIMEOUT / task_timeout` at 120 s; model STOP: **no**.
- Final pose: x=0.9241, y=0.7346, yaw=16.36°; horizontal distance to the blue
  marker (3.8,0) ≈ **2.97 m**; navigation not reached.
- Stop: `armed=false`, zero/stop ACK accepted, **`last_observed_rest=true`**
  after the runner's post-stop wait; reliable measured stop confirmed.
- `CLOSED_LOOP_WITH_COMPLETED_ACTION_PASS` is claimed for the D minimum
  (≥2 real turns, ≥1 completed model motion action, new post-action capture,
  reliable stop). `NAVIGATION_SUCCESS_NOT_ESTABLISHED` is separate.

## Evidence

- `run/p2c/b1`, `b2`; `root_cause/B_ROOT_CAUSE.*`
- `run/p2c/c1`, `c1b`, `c2`, `c2b`; `root_cause/C_ARC_REPORT.*`
- `run/p2c/demo1/run` (D1; gz run record), `demo1/server` (selected gz)
- `run/p2c/demo2/run` (D2; gz run record), `demo2/turn_frames` (6 raw RGB/JPEG),
  `demo2/server` (selected gz records + video)
- `run/p2c/demo2/selected_frames.json`

## Tests

- ActiveVLN/executor/loop/arc: **194 passed**
- Isaac Go2: **186 passed**
- Navigation/runtime: **76 passed**
- Ruff: **clean**

No merge authorization. Default real-robot path unchanged.

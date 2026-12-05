# M3-02DE-P2-CONTINUE — Go2 turn recovery and ActiveVLN

- Branch: `task/m3-02de-isaac-activevln-closed-loop`
- PR: #32 (no new REWORK PR)
- P2 actual C code: `2f558df`
- Status: **MOTION_PRIMITIVES_PARTIAL / IN_PLACE_TURN_NOT_VALIDATED /
  ARC_TURN_PASS / CLOSED_LOOP_WITH_COMPLETED_ACTION_PASS /
  NAVIGATION_SUCCESS_NOT_ESTABLISHED**.

## A — corrected evidence

`p2/root_cause/A_ROOT_CAUSE_CONTINUE.md` records:

- C4 start 1.0465°, end 15.4078°, actual delta 14.3613°, residual 30.6387°.
- 165 is the client executor's nonzero publication attempts; C4 has **167
  unique native-applied yaw command IDs** (167 applied rows).
- Native Backend now records the policy input
  (`policy_velocity_commands`), backend target, command-term standing/time,
  policy actions, height, roll/pitch and contact forces (when exposed).
  This is additive telemetry; no control behavior changed.

## B — fresh-stance single-axis diagnostics

`run/p2c/b1`, `run/p2c/b2`, code `43a699c`:

- B1 fresh left 45°: BLOCKED at ~13.35°; policy input exactly equalled the
  backend target; yaw rate decayed while the command stayed 0.15–0.25 rad/s;
  height stable 0.24–0.26 m; no fault.
- B2 fresh right 45°: BLOCKED; same policy-input equality and yaw-rate decay.
- Conclusion: the C4 sequence was not the cause. The current single-axis
  configuration stalls the PPO yaw tracking at roughly 13–15°. This is not a
  claim of inherent PPO incapability.

B3/B4 were not run because B1/B2 already isolated the policy-input path and
failed; no full C matrix was consumed.

## C — opt-in simulator-only combined axis

Implemented (default remains single-axis):

- `protocol.validate_command(..., allow_combined_axis=False)` keeps rejecting
  combined commands by default. `CAP_KEYS` gains `combined_axis`.
- Server core has `allow_combined_axis=False`; only an explicit server flag
  advertises/accepts it.
- Client config has `allow_combined_axis=False`; the client requires the
  server capability before sending a combined command.
- Per-axis `MAX_ABS_VEL=0.5`, TTL, watchdog, lease, generation, arm/stop
  authority are unchanged.
- External Isaac server flag: `--allow-combined-axis`.
- `IsaacArcTurnExecutor` uses a bounded forward velocity (0.05–0.20 m/s) plus yaw
  rate (≤0.25 rad/s), measures translation and reports
  `ARC_TURN_PASS` / `IN_PLACE_TURN_NOT_VALIDATED`; it never calls an arc an
  in-place turn.

## Results

- B1/B2 fresh single-axis 45° failed; policy input equalled the backend target.
- C1b/C2b opt-in combined arcs completed 45° with 1.94°/1.97° error and
  0.1925 m / 0.4929 m attached translation (ARC_TURN_PASS; not in-place).
- D2: 7 real ActiveVLN turns, 6 model calls, 5 COMPLETED actions,
  LOOP_TIMEOUT at 120 s, model STOP absent; final distance to blue ≈2.97 m;
  stop armed=false and measured rest=true.
- D1 was a failed trial and is preserved.
- Total model calls D1+D2 = 11/16.

See `p2/P2C_RUN_REPORT.md/json` and `run/p2c/`.

## Commands

B:

```bash
cd dimos
PYTHONPATH=$PWD .venv/bin/python -m \
  dimos.navigation.experimental.active_vln.run_p2_continue_diag \
  --case B1 --endpoint unix:///tmp/dimos_p2c_b1.sock --run-id p2c-b1 \
  --out ../artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2c/b1
```

C (server must be started with `--allow-combined-axis`):

```bash
cd dimos
PYTHONPATH=$PWD .venv/bin/python -m \
  dimos.navigation.experimental.active_vln.run_p2_continue_diag \
  --case C1 --allow-combined-axis \
  --endpoint unix:///tmp/dimos_p2c_c1.sock --run-id p2c-c1 \
  --out ../artifacts/vln_m3/m3_02de_isaac_activevln_closed_loop/run/p2c/c1
```

No real robot, training, PPO modification, C-03/P1 rerun, or merge.

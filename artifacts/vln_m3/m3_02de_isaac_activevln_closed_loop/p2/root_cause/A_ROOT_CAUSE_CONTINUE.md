# M3-02DE-P2-CONTINUE A — 45-degree turn failure, corrected evidence

Status: **command-contract and policy-input code path understood; runtime
policy-input verification pending the B diagnostic run.**

## Corrected C4 counts

The reviewer's correction is accepted:

- `nonzero_attempts=165` is the **client executor's nonzero publication
  attempts**, not a count of native applied command IDs.
- Final C run (`motion_r5`, server_r5):
  - 365 applied step rows = 365 unique `commit_command_id`s.
  - 284 applied yaw rows = 284 unique yaw command IDs.
  - C4 window (sim 4.81–8.91 s): **167 unique applied yaw command IDs**
    (167 applied rows).
  - C4 start yaw 1.0465°, end 15.4078° → actual delta **14.3613°**,
    residual **30.6387°**.
- The earlier `165` must not be described as "165 applied commands"; the
  report/PR comment has been corrected in this continuation.

## Policy input / command term

Code path:

- `NativeIsaacBackend._write_target()` writes
  `command_term.vel_command_b` on the physics-owner thread.
- Isaac Lab's `UniformVelocityCommand.command` returns the same
  `vel_command_b`; `generated_commands()` in the policy observation returns
  `env.command_manager.get_command("base_velocity")`.
- The external server config fixes
  `resampling_time_range=(1e9, 1e9)`, `rel_standing_envs=0`,
  `rel_heading_envs=0`, `heading_command=False`.
- Therefore, at the code/config level, the policy's `velocity_commands` term
  should equal the backend target. This is **CONFIRMED code path**, but the
  old C4 step record did not capture the policy observation term. Runtime
  equality is **UNVERIFIED** until the B diagnostic records it.

P2-CONTINUE adds additive Native Backend telemetry (no control change):
`policy_velocity_commands`, `backend_command_target`,
`command_term_time_left_s`, `command_term_standing`, `policy_actions`,
`height_m`, `roll_rad`, `pitch_rad`, and contact forces when exposed.

## Historical P2 attempts / actual budget

| Run | Code head | Cases run | Result |
|---|---|---|---|
| motion_attempt0 | 4b54505 | none (runner serialization error) | no motion |
| motion (r1) | 0821f0f | C0, C1 | C0 PASS, C1 FAIL |
| motion_r2 | 0418337 | C0–C3 | C0–C2 PASS, C3 reporter sign bug |
| motion_r3 | 0fc04d6 | C4 only (continuous 0.5 rad/s) | BLOCKED at 34.6° |
| motion_r4 | 3e8a31f | C0–C4 | C0–C3 PASS, C4 BLOCKED at 15.4° |
| motion_r5 | 2f558df | C0–C4 | C0–C3 PASS, C4 BLOCKED at 15.4° |

These were diagnostic rounds, not an unbounded retry. C5–C7 and D were not
run. The current continuation will use one fresh-stance B experiment per
case and a rest-confirmed 15° sequence, then at most one bounded combined-
axis validation if B still fails.

## What remains uncertain

- Whether a **freshly reset** Go2 can perform 45° pure yaw; C4 was the fourth
  action in a sequential C run. B1/B2 will test fresh stance.
- Whether the policy input `velocity_commands` stays equal to the backend
  target on every control step; the new step telemetry will answer this.
- Whether the stall is caused by policy/action state, contact/attitude, or
  a command-time issue. No claim of inherent PPO incapability is made.

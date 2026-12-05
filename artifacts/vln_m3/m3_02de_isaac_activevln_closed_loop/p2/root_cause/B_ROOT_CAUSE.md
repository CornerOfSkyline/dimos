# M3-02DE-P2-CONTINUE B — fresh-stance pure-yaw diagnostics

Run code head: `43a699c25173e6fcf5b55fbf5120cc4094da571d`.

## B1 (fresh stance, left 45°)

- Status: **BLOCKED** (`no measured progress for 1.52 s`).
- Start yaw 0.4674°, end yaw 13.3476° (actual ~12.88°), remaining ~32.12°.
- Policy input `velocity_commands` was exactly the backend target on every
  inspected step, e.g. `[0,0,0.25]`; `command_term_standing=false`.
- Measured yaw rate decayed from ~0.22 rad/s to ~0.001 rad/s while the
  command remained 0.15–0.25 rad/s; height stayed 0.24–0.26 m; no fault.
- After the action was stopped, the server confirmed `last_observed_rest=true`.

## B2 (fresh stance, right 45°)

- Status: **BLOCKED** (`segment rest was not confirmed` after the first
  attempt); server yaw reached about -13.0°.
- Policy input again equals the backend target; `command_term_standing=false`.
- Same measured yaw-rate decay; no command-term resampling/standing zeroing.

## Conclusion

The old C4 sequence was not the cause: fresh-stance B1/B2 also stall under
the current single-axis configuration. The policy receives the intended
`velocity_commands` (policy input == backend target), and the command term is
not a standing env. The limitation is therefore in the PPO's pure-yaw
tracking under this tested configuration, not in ACK handling or command
transport. This is not a claim of inherent PPO incapability.

B3/B4 were not run because B1/B2 already isolated the policy-input path and
failed; the next step is the explicitly authorized simulator-only combined
vx+wz arc experiment.

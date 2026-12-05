# M3-02DE-P2 execution report — Isaac micro-actions
- Status: **MOTION_PRIMITIVES_PARTIAL**
- C run code head: `2f558df6762bfad2e06fc8c0fd105b9a0ca29ec7`
- C run: `run/p2/motion_r5/run_record.json.gz`
- ActiveVLN D: **NOT RUN** (C4 45-degree turn failed; precondition not met)
- Model calls used: **0**
- Navigation: **NAVIGATION_SUCCESS_NOT_ESTABLISHED**
- Merge: **NOT AUTHORIZED**

## C results

| Case | Action | Result | Measured |
|---|---|---|---|
| C0 | STOP | COMPLETED | zero command; rests |
| C1 | forward 25 cm | **COMPLETED** | 0.2211 m, error 0.0289 m |
| C2 | left 15° | **COMPLETED** | heading error 1.89° |
| C3 | right 15° | **COMPLETED** | heading error -1.93° |
| C4 | left 45° | **BLOCKED** | yaw 15.41°, heading error 30.64°, no progress 1.52 s |
| C5 | right 45° | **NOT RUN** | stop-on-failure after C4 |
| C6 | forward 75 cm | **NOT RUN** | stop-on-failure after C4 |
| C7 | sequence | **NOT RUN** | stop-on-failure after C4 |

C4 used only legal pure-angular commands (max 0.25 rad/s; 165 client nonzero attempts; 167 unique native-applied yaw IDs; ACK acknowledged). The executor completed one 15° segment and its pause, then the second segment produced no yaw progress. An earlier continuous 45° attempt at max 0.5 rad/s reached 34.6° and also stalled (code `0fc04d6`). C2/C3 15° turns passed. This confirms a stall under the tested configuration, not inherent PPO incapability; a fresh-stance B diagnostic is pending.

## ActiveVLN D

Not run. C4 did not pass; running a model-driven route with the known 45° primitive failure would violate the task precondition. The ActiveVLN service was not reloaded and no P2 inference was consumed.

## Stop / server

- C server PID 3631116, independent GPU0 instance, stopped after the run; `server_record.exit_ok=true`.
- Existing ActiveVLN service and cockpit/server were not stopped or restarted.
- C run ended with cancel/zero; `armed=false` after stop. Immediate `last_observed_rest` was false; the server zero/stop record is the stop evidence.

## Root cause A

P1 A1/A2/A3 confirmed: `max_w=0.6` over cap, combined-axis commands, and RTF/control mismatch. P2 fixed those: all C commands were single-axis and within 0.5, and forward C1 completed. The remaining C4 failure is the low-level policy/yaw behavior described above.

## Tests

- ActiveVLN/P2: **191 passed**
- Isaac Go2: **185 passed**
- Navigation/runtime: **76 passed**
- Ruff: **clean**

## Decision required

To continue toward D with 45° turns, the operator must authorize either a combined-axis exception or a PPO/policy adaptation. I did not widen the protocol or modify the PPO checkpoint.

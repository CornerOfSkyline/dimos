# M3-02DE-P2-CONTINUE C — combined-axis arc results

Status: **ARC_TURN_PASS / IN_PLACE_TURN_NOT_VALIDATED**

All runs used the explicit simulator-only combined-axis opt-in:
server capability `combined_axis=true`, client `allow_combined_axis=true`,
per-axis caps unchanged, TTL/watchdog/lease/generation/authority unchanged.

| Run | Command | Result | Measured |
|---|---|---|---|
| c1 | left 45°, vx=0.05 | BLOCKED | yaw 35.88°, translation 0.0943 m |
| c1b | left 45°, vx=0.10 | **COMPLETED** | yaw 43.52°, error 1.94°, translation 0.1925 m |
| c2 | right 45°, vx=0.10 | BLOCKED | yaw -25.89°, translation 0.1257 m |
| c2b | right 45°, vx=0.20 | **COMPLETED** | yaw -42.57°, error 1.97°, translation 0.4929 m |

- Left and right 45° can be completed only with a bounded forward arc, not
  pure in-place yaw; the translation is material (0.19–0.49 m).
- The combined mode is explicit and simulator-only; default single-axis
  behavior still rejects combined commands (protocol/server tests).
- `c2b` translation 0.4929 m is just below the predeclared 0.50 m bound; it
  is reported as a large arc, not an in-place success.
- C1 original and C2 original failures are preserved; no unlimited retry.

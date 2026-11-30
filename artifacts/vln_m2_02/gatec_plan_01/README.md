# VLN-M2-02-GATEC-PLAN-01 — Gate C 真机安全验证方案（设计）

- **Task**: Issue #10 · **Branch**: `task/vln-m2-02-gatec-plan-01`
- **Stacked base**: `task/vln-m2-02-gateb-q5-cal-01` @ `78df3a5bbacc8060d640d258cf8f63ebb241dcfb` (PR #9 head; Gate B ACCEPTED @ Q5-v2)
- **Tested runtime baseline**: `3a384bd89874111306bd8cdaa97aa1230d8729ca` (PR #7 head; Gate A ACCEPTED)
- **Nature**: design/documentation only. **No real Go2 connection, probing, control, or motion; no runtime code change; no V2 default change; no PR merges.**

## Status declarations

| Item | Status |
|---|---|
| Gate C PLAN | **REVIEW_READY** (awaiting independent review) |
| Gate C EXECUTION | **NOT_AUTHORIZED** |
| Real Robot Connection | **NOT_PERFORMED** |
| Real Robot Motion | **NOT_PERFORMED** |
| V2 Default | **OFF** |
| PR #7 / PR #9 | **unmerged** |

## Documents

| File | Content |
|---|---|
| `GATE_C_PLAN.md` | Overall plan: Gate A→B→C relation, control-chain summary, layered safety, staged gates C-G0..C-G5, data flow, deliverables |
| `GATE_C_CONTROL_CHAIN.md` | Code-level real control chain (file:line), who publishes zero / revokes authorization / blocks motion, all alternate motion entries, failure behaviour, HALT vs hardware E-stop, UNKNOWN list |
| `GATE_C_SAFETY_CASE.md` | Safety goals, defence-in-depth, hazard log, abort conditions, post-abort handling, per-layer FMEA, residual risks |
| `GATE_C_TEST_MATRIX.md` | C-G0..C-G4 matrix: S-01..S-07 (static), L-01..L-07 (low-speed stop), A-01..A-10 (abnormal), E-01..E-07 (extended, design only); admission/abort/authorization |
| `GATE_C_METRICS.md` | Real-robot C1/S1/P1/E1 definitions, timestamp/clock/sampling/coverage rules, calibration and QC-v1 freeze procedure; simulation Q5-v2 thresholds explicitly not reused |
| `GATE_C_DATA_SCHEMA.json` | Episode data schema v0.1 (fields, units, fail-closed data-quality gate, SHA256 manifest) |
| `GATE_C_READINESS_CHECKLIST.md` | C-G0 checklist (robot/software, power, sensors, comms, hardware E-stop, site/personnel, authorization signatures) |
| `GATE_C_OPEN_QUESTIONS.md` | UNKNOWN register (hardware/firmware, sensors/time, control planes, metrics, lab/compliance) with resolution methods and blocking gates |
| `execution_report.{md,json}` | Task execution report (collaboration schema) |

## Safe-use boundary

This plan deliberately **does not** declare any real-robot stopping capability. Every hardware behaviour that could not be confirmed from the repository (physical E-stop semantics, firmware link-loss timeout, Damp/StopMove effects, sensor timestamps/rates, multi-controller arbitration) is recorded as **UNKNOWN** and must be resolved by approved, supervised experiments before the corresponding Gate C stage can be authorized.

Gate C PASS belongs to the independent reviewer; this task does not and cannot declare it.

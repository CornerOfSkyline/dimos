# VLN-M2-02-GATEC-PLAN-01 — Gate C 真机安全验证方案（设计）

- **Task**: Issue #10 · **Branch**: `task/vln-m2-02-gatec-plan-01` · **PR**: #11
- **Stacked base**: `task/vln-m2-02-gateb-q5-cal-01` @ `78df3a5bbacc8060d640d258cf8f63ebb241dcfb` (PR #9 head; Gate B ACCEPTED @ Q5-v2)
- **Tested runtime baseline**: `3a384bd89874111306bd8cdaa97aa1230d8729ca` (PR #7 head; Gate A ACCEPTED)
- **Previous reviewed head** (review 7279790665, REWORK_REQUIRED): `4fcaa5fb44189c6d401085ddfe3b989e93b0663c`
- **Rework**: R1–R5 + P2-1/P2-2/P2-3 applied; final head and CI are recorded in the EXECUTION HANDOFF (this bundle cannot embed its own commit SHA).
- **Nature**: design/documentation only. **No real Go2 connection, probing, scan, control or motion; no runtime code change; no V2 default change; no PR merges.**

## Status declarations

| Item | Status |
|---|---|
| Gate C PLAN | **REVIEW_READY** (pending independent review) |
| Gate C EXECUTION | **NOT_AUTHORIZED** |
| Real Robot Connection | **NOT_PERFORMED** |
| Real Robot Motion | **NOT_PERFORMED** |
| V2 Default | **OFF** |
| PR #7 / PR #9 / PR #11 | **OPEN, unmerged** |

## Rework highlights

- **R1 independent containment**: the safety-rated hardware E-stop is split into three verification objectives — **A** presence/self-test/latch, **B** stop-path independence (manufacturer documentation or approved safety architecture; physical appearance or a remote trigger is **not** proof), **C** controlled efficacy on a moving robot. If B cannot be proven, **C-G2/C-G3 remain NO-GO / NOT_AUTHORIZED**. Safety-rated E-stop, software HALT, SPORT Damp (1001), StopMove (1003) and power removal are kept as five distinct mechanisms with distinct consequences.
- **R2 monotonic clock**: all host ordering and durations use `time.monotonic_ns()` (CLOCK_MONOTONIC); UTC wall clock is recorded separately for audit; device timestamps separately when available; clock identity/mapping/uncertainty/drift are recorded; cross-domain subtraction is forbidden without a validated mapping. Eight distinct events replace the ambiguous `t_ack`.
- **R3 fail-closed schema v0.2**: stage-aware requirements for static (C-G1), motion (C-G2/C-G4) and fault-injection (C-G3); deterministic validator + fixtures + 26-case RED/GREEN test suite; missing authorization/operators/traces/coverage/manifest/containment/isolation evidence invalidates a motion record.
- **R4 C-G1**: physical C-G1 is **BLOCKED** until one manufacturer-supported, laboratory-approved, risk-assessed motion-inhibition method exists; otherwise only offline/HIL is executable and the physical chain test is deferred.
- **R5 control-network isolation**: verified by configuration evidence (dedicated VLAN/network, switch/router ACL/allowlist, publisher inventory, hosted teleop and Rerun disabled, no shell topic writer, remote/App ownership declared); no network scanning. If the inventory cannot be established, C-G2/C-G3 remain NO-GO.
- **P2**: the UNKNOWN register is **32 items (H10/S6/C7/M5/L4)** and every document agrees; the documentation checker verifies `MANIFEST.sha256` (coverage, existence, SHA-256 equality, duplicates, traversal); the execution report is synchronized with PR #11 and distinguishes base / implementation / previously-reviewed / final head.

## Documents

| File | Content |
|---|---|
| `GATE_C_PLAN.md` | Overall plan: A→B→C relation, control-chain summary, layered safety (L1a/L1b), stages C-G0..C-G5, data flow (monotonic + fail-closed) |
| `GATE_C_CONTROL_CHAIN.md` | Code-level chain (file:line), five stop mechanisms, R1 A/B/C containment, R5 isolation evidence model, alternate entries, failure behaviour, UNKNOWN |
| `GATE_C_SAFETY_CASE.md` | Safety goals, defence in depth, R1/R4/R5 preconditions, hazard log H-01..H-16, abort conditions, mechanism-separated post-abort handling, FMEA |
| `GATE_C_TEST_MATRIX.md` | C-G0..C-G4: S (static; R4 BLOCKED unless approved), L (low-speed), A (abnormal), E (extended, design only); per-episode R1/R5 evidence |
| `GATE_C_METRICS.md` | Real-robot C1/S1/P1/E1 on the monotonic clock, eight events, clock mapping, data-quality fail-closed, calibration + QC-v1 freeze; simulation Q5-v2 thresholds not reused |
| `GATE_C_DATA_SCHEMA.json` | Episode schema **v0.2** (stage-aware, fail-closed; static/motion/fault-injection) |
| `GATE_C_READINESS_CHECKLIST.md` | C-G0 checklist incl. R1 A/B/C, R5 isolation evidence, R4 motion-inhibition, veto items |
| `GATE_C_OPEN_QUESTIONS.md` | **32** UNKNOWN/UNVERIFIED items (H10/S6/C7/M5/L4) with resolution methods and blocking gates |
| `tools/gatec_schema_validator.py` | Deterministic validator (JSON Schema + cross-field/manifest/data-quality rules) |
| `tools/test_gatec_schema.py` | 26-case deterministic test suite (RED/GREEN logs committed) |
| `tools/check_gatec_docs.py` | Documentation/status/manifest checker |
| `execution_report.{md,json}` | Task execution report (pre-final-head snapshot; authoritative final head + CI in the PR handoff) |

## Safe-use boundary

This plan deliberately **does not** declare any real-robot stopping capability. Every hardware behaviour that could not be confirmed from the repository is recorded as **UNKNOWN**. Gate C PASS belongs to the independent reviewer; this task does not and cannot declare it.

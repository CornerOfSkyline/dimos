# VLN-M2-02-GATEC-PLAN-01 — Gate C 真机安全验证方案（设计）

- **Task**: Issue #10 · **Branch**: `task/vln-m2-02-gatec-plan-01` · **PR**: #11
- **Stacked base**: `task/vln-m2-02-gateb-q5-cal-01` @ `78df3a5bbacc8060d640d258cf8f63ebb241dcfb` (PR #9 head; Gate B ACCEPTED @ Q5-v2)
- **Tested runtime baseline**: `3a384bd89874111306bd8cdaa97aa1230d8729ca` (PR #7 head; Gate A ACCEPTED)
- **Previously reviewed head** (review 7283527159, REWORK_REQUIRED): `8736c3cc1717d392c3547ba711ff851431c1c23e`
- **Rework 02**: R1–R5 applied; final head and CI are recorded in the EXECUTION HANDOFF (this bundle cannot embed its own commit SHA).
- **Nature**: design/documentation/schema/tooling only. **No real Go2 connection, probing, scan, control or motion; no runtime code change; no V2 default change; no PR merges.**

## Status declarations

| Item | Status |
|---|---|
| Gate C PLAN | **REVIEW_READY** (pending independent review) |
| Gate C EXECUTION | **NOT_AUTHORIZED** |
| Real Robot Connection | **NOT_PERFORMED** |
| Real Robot Motion | **NOT_PERFORMED** |
| V2 Default | **OFF** |
| PR #7 / PR #9 / PR #11 | **OPEN, unmerged** |

## Rework 02 highlights (review 7283527159)

- **R1 record validity ≠ test outcome**: schema v0.3 adds `record_integrity` and `test_outcome` (PASS/FAIL/INCONCLUSIVE); a complete failed episode (failed static check, never-settled motion, C1 with no zero command) is a **valid** evidence record. Null metrics require an explicit `state` + `reason` and can never yield PASS; invalid data quality forces INCONCLUSIVE.
- **R2 fault-injection event semantics**: every event carries `state = observed | not_observed | telemetry_unavailable` with a reason; fault records may legitimately lack zero-command events (MCP server/worker/main-process death, link loss) while remaining valid evidence; C1 then FAILs instead of the record being discarded.
- **R3 containment-efficacy admission cycle**: a separate, independently authorized **C-G2Q / Q-01 containment-qualification** stage produces the first R1-C efficacy evidence under a minimal envelope; only a PASS Q-01 `efficacy_evidence_ref` unlocks C-G2/C-G3 (FAIL/INCONCLUSIVE keeps them NO-GO).
- **R4 validator/manifest hardening**: manifest and artifact paths are confined to the bundle root (absolute, traversal and symlink escapes rejected); every manifest entry is validated (format/existence/digest, extras included); malformed nested input returns deterministic errors instead of crashing.
- **R5 portability**: `check_gatec_docs.py` derives the repository root from `__file__` (or `--repo-root`); a portability test runs it from multiple working directories with identical output. No machine-specific path remains.
- **Kept**: 32 UNKNOWN items (H10/S6/C7/M5/L4), R1 A/B/C separation, R5 configuration-based isolation, R4 C-G1 blocked.

## Documents

| File | Content |
|---|---|
| `GATE_C_PLAN.md` | Overall plan: A→B→C, control-chain summary, L1a/L1b, stages C-G0→C-G2Q→C-G2→C-G3→C-G4→C-G5 |
| `GATE_C_CONTROL_CHAIN.md` | Code-level chain (file:line), five stop mechanisms, R1 A/B/C, C-G2Q note, R5 isolation model, alternate entries, failure behaviour |
| `GATE_C_SAFETY_CASE.md` | Safety goals, defence in depth, R1/R4/R5 preconditions, C-G2Q qualification procedure (§2.4), hazard log H-01..H-16, abort conditions, FMEA |
| `GATE_C_TEST_MATRIX.md` | C-G0..C-G4 + C-G2Q: S (static), Q (qualification), L (low-speed), A (abnormal), E (extended); admission/abort/authorization |
| `GATE_C_METRICS.md` | Real C1/S1/P1/E1 on CLOCK_MONOTONIC; eight stateful events; record/data/outcome separation; QC-v1 freeze; sim Q5-v2 not reused |
| `GATE_C_DATA_SCHEMA.json` | Episode schema **v0.3** (outcome-aware, stage-aware, fail-closed; static/motion/fault/qualification) |
| `GATE_C_READINESS_CHECKLIST.md` | C-G0 checklist incl. R1 A/B/C, R5 evidence, R4 inhibition, C-G2Q qualification (E-C), veto items |
| `GATE_C_OPEN_QUESTIONS.md` | **32** UNKNOWN/UNVERIFIED items (H10/S6/C7/M5/L4) |
| `tools/gatec_schema_validator.py` | Deterministic validator (schema + cross-field + manifest containment/symlink + robustness) |
| `tools/test_gatec_schema.py` | **54-case** deterministic suite (RED/GREEN logs committed) |
| `tools/test_gatec_docs_portability.py` | Runs the docs checker from multiple cwds (R5) |
| `tools/check_gatec_docs.py` | Portable documentation/status/manifest checker (`--repo-root` supported) |
| `execution_report.{md,json}` | Task execution report (pre-final-head snapshot; authoritative final head + CI in the PR handoff) |

## Safe-use boundary

This plan deliberately **does not** declare any real-robot stopping capability. Every hardware behaviour that could not be confirmed from the repository is recorded as **UNKNOWN**. Gate C PASS belongs to the independent reviewer; this task does not and cannot declare it.

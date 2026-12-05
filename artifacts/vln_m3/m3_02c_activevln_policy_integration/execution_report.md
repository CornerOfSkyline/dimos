# M3-02C execution report — C-03 real fixture inference
- Task: M3-02C-ACTIVEVLN-POLICY-INTEGRATION (Issue #29)
- PR #31 (stacked on PR #30)
- Execution code head: `1c48e500063059b78bb1fd13878f1efffdfc07cc`
- Implementation SHA: `afeb3a87aad7c0ed208ad330cd1873c93751d0eb`
- Evidence head: `b5d0d49c702502184aea06e6ed100b3ba361f75a`
- Execution status: **REVIEW_READY**
- Task status: **C03_INFERENCE_COMPLETED**
- C-03: **COMPLETED — 3/3 requests/responses**
- C-03 real inference: **RUN**
- Merge: **NOT AUTHORIZED**
## C-03 real results
- `c03-case-0`: INFERENCE_COMPLETED; raw `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees`; actions [('left', 45.0, 'deg'), ('left', 15.0, 'deg'), ('left', 15.0, 'deg')]; terminal=False; latency 850.9 ms; response `chatcmpl-a7c1c7cb4612025b`.
- `c03-case-1`: INFERENCE_COMPLETED; raw `turn right 45 degrees, turn right 15 degrees, turn right 15 degrees`; actions [('right', 45.0, 'deg'), ('right', 15.0, 'deg'), ('right', 15.0, 'deg')]; terminal=False; latency 885.4 ms; response `chatcmpl-a96bfe3f756d1a3f`.
- `c03-case-2`: INFERENCE_COMPLETED; raw `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees`; actions [('left', 45.0, 'deg'), ('left', 45.0, 'deg'), ('left', 15.0, 'deg')]; terminal=False; latency 876.5 ms; response `chatcmpl-8d43dce428bc684e`.

All three answers were strict-parseable non-terminal turn actions; the model did not emit STOP. No action was executed and the outputs were not retried.

## Service recovery / readiness
- Old PID 285680 on 0.0.0.0:8003 stopped by SIGTERM; port released; GPU1 worker released.
- New PID 2474857, worker 2476445, listener **127.0.0.1:8003**, GPU UUID `GPU-90119126-a468-d681-b47b-0c74d08a8228`.
- Only intentional launch delta: `--host 127.0.0.1`; original model/GPU/parameters preserved.
- Model load: 4/4 shards, 2.65 s, 7.16 GiB, dtype torch.bfloat16.
- Readiness preflight PASS; `/v1/models` returned `['activevln']`; model integrity 16/16 PASS; snapshot verify PASS; plan `PLAN_READY`.

## Evidence
- `c03_run/inference_summary.json`, `inference_records.jsonl`, `c03_execute_20261205.log`
- `service_recovery/` (before/after service, stop/launch logs, GPU, integrity, preflight, plan, ledger)

## Status
- C-01 PASS; C-02 PASS; C-03 real inference COMPLETED (3/3; non-terminal policy output).
- C03_REAL_INFERENCE=RUN; MODEL_RELOAD=PERFORMED; SIMULATION=NOT_PERFORMED; MOTION=NOT_PERFORMED; REAL_ROBOT=NOT_CONNECTED; MERGE=NOT_AUTHORIZED.

# M3-02D/E evidence

- `logs/loop_tests.log` — new closed-loop offline tests (13 after P1 fixes).
- `logs/regression_active_vln.log` — existing ActiveVLN/policy/fixture/runner tests.
- `logs/isaac_go2_suite.log` — Isaac Go2 offline suite.
- `logs/navigation_regressions.log` — navigation/authorization regressions.
- `logs/ruff.log` — Ruff.
- `run/p1/` — actual P1 run evidence: run_record.json, selected raw RGB/JPEG turn frames, server/demo logs, post-run stop status.
- `P1_RUN_REPORT.md/json` — P1 result: CLOSED_LOOP_PASS / NAVIGATION_SUCCESS_NOT_ESTABLISHED.
Actual run used an independent Isaac server on GPU0 and the real ActiveVLN service; no real robot, training, V2 or merge.

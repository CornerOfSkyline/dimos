# M3-02DE-P2 evidence

- `root_cause/A_ROOT_CAUSE.md` / `.json` — read-only P1 root-cause analysis
  (A1–A4; no P1 rerun).
- `logs/` — offline test logs and Ruff.
- `run/p2/motion_r5/ (gzipped run record)` — final C0–C4 deterministic evidence (C5–C7 not run).
- `run/p2/server_motion_r5/ (gzipped backend records)` — independent Isaac server record/video.
- `run/p2/demo1/` — ActiveVLN closed-loop evidence (not created; D not run).

Status: **MOTION_PRIMITIVES_PARTIAL**. C0–C3 passed; C4 (left 45°) was
BLOCKED by the Go2 PPO pure-yaw stall; C5–C7 were not run after
stop-on-failure. ActiveVLN D was NOT RUN (C4 precondition); 0 model calls.
Final C evidence: `run/p2/motion_r5/ (gzipped run record)`, `run/p2/server_motion_r5/ (gzipped backend records)`, and
`P2_RUN_REPORT.md/json`.

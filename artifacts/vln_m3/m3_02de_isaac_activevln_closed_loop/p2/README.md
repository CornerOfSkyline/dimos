# M3-02DE-P2 evidence

- `root_cause/A_ROOT_CAUSE.md` / `.json` — read-only P1 root-cause analysis
  (A1–A4; no P1 rerun).
- `logs/` — offline test logs and Ruff.
- `run/motion/` — C0–C7 deterministic Isaac motion evidence (when authorized).
- `run/demo1/` — ActiveVLN closed-loop evidence (when authorized and C passes).
- `run/server/` — independent Isaac server record/video.

Status at implementation submission: P2 code and offline tests REVIEW_READY;
the C/D live runs are NOT YET RUN. The live runs require the operator's
one-time P2 confirmation and use the exact code SHA committed before the run.

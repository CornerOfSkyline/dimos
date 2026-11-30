# VLN-M2-02-SIM-VALIDATION — Gate B evidence bundle (immutable)

- **Tested code SHA**: `3a384bd89874111306bd8cdaa97aa1230d8729ca` (PR #7 head; Gate A ACCEPTED)
- **Bundle branch**: `evidence/vln-m2-02-gateb-3a384bd` (branched FROM the tested SHA; evidence-only commit on top)
- **PR #7 head is unchanged** by this bundle; the task branch `task/vln-m2-02-halt-loop-integration` receives no commits.
- **Gate B verdict addressed**: review 7273556643 — `GATE_B_FAIL under the frozen Q1–Q10 criteria (Q5 only)`; the formal result is preserved, not relabelled.
- **Generated**: 2026-11-30 (UTC), 12 isolated MuJoCo office_555 stacks / 20 episodes (ActiveVLN 10, StreamVLN 10).

## What this bundle contains

| Path | Content |
|---|---|
| `GATE_B_PLAN.md` | Frozen matrix (B1–B7) + quantitative criteria Q1–Q10, frozen before the formal runs (B4-pre amendment recorded) |
| `gateb_report.md` | Result report as submitted in PR #7 comment 7273460516 |
| `gateb_results.json` | 12 profile stacks, 20 episodes, isolation probes, per-episode terminal state/reason/metrics |
| `gateb_analysis.json` | Q1–Q10 pass/fail per episode, quiescent sensitivity, parity |
| `gateb_metric_clarifications.{json,md}` | Review 7273556643 §3: exact Q7 timestamp formula + negative-value explanation, Q3 window definition (plus the `[finished_at, +0.20 s]` interval), post-terminal transient excursion and settling time |
| `gateb_defects.md` | Defect list (no code defects; F1 criterion calibration, F2 out-of-scope PD observation) |
| `tools/` | Harness: `gateb_lib.py` (isolation, stack control, trace recorder), `gateb_run.py` (matrix), `gateb_analyze.py`, `gateb_metric_clarifications.py`, `gateb_rebuild_results.py`, `gateb_smoke.py`, `validate_tokens.py` |
| `runs/<policy>/<profile>/stack/` | Launch argv, PID/PGID, private zenoh bus/domain, MCP port, exit codes, structured `stack.log` |
| `runs/<policy>/<profile>/runtime_main.jsonl` | The stack's DimOS structured runtime log for that profile |
| `runs/<policy>/<profile>/ep_<ID>/episode.json` | Per episode: full state timeline (stage/turn/disposition), `tele_cmd_vel`/`cmd_vel`/`odom` raw traces with timestamps, final `get_vln_task_status` snapshot, stop request/return timing |
| `MANIFEST.sha256` | SHA-256 of every file in this bundle (integrity check) |

## Environment / isolation (as executed)

- `dimos --simulation --zenoh-scout-addr 224.0.0.230:7446 --zenoh-domain gateb_<rand> run unitree-go2-agentic-vln --vln-policy <activevln|streamvln> --disable agent --disable web-input --disable speak-skill --disable rerun-bridge-module --disable rerun-web-socket-server --mcpserver.port <9991..9996> …`
- The pre-existing cockpit sim stack was not touched (same PID throughout; its odom stayed at (3.781, −2.898, 154.4°)).
- Policy servers :8003/:5801 reused read-only; no real robot; V2 default configuration unchanged (CLI overrides only).

## Reproduction

```bash
cd dimos
.venv/bin/python artifacts/vln_m2_02/sim_validation/tools/gateb_run.py activevln
.venv/bin/python artifacts/vln_m2_02/sim_validation/tools/gateb_run.py streamvln
.venv/bin/python artifacts/vln_m2_02/sim_validation/tools/gateb_analyze.py
.venv/bin/python artifacts/vln_m2_02/sim_validation/tools/gateb_metric_clarifications.py
```

## Immutability

This branch is an evidence record. Do not amend, rebase, force-push or merge it into `main`; future calibration/confirmation runs (`VLN-M2-02-GATEB-Q5-CAL-01`) must add NEW bundles (their own branch/commit) rather than rewriting this one. `MANIFEST.sha256` can be re-verified with `sha256sum -c MANIFEST.sha256`.
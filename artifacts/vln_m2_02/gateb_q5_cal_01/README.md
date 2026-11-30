# VLN-M2-02-GATEB-Q5-CAL-01 — Q5-v2 calibration + fresh confirmation run

- **Task**: Issue #8 · **Base branch**: `task/vln-m2-02-halt-loop-integration` · **Base SHA**: `3a384bd89874111306bd8cdaa97aa1230d8729ca`
- **Frozen criterion (committed BEFORE any confirmation run)**: `docs/engineering/GATEB_Q5_V2_CRITERION.md` + `q5_v2_criterion.json` — commit `a3c755af8d549525fc37d36e064a6a6481c59dee`
- **Confirmation runs**: 2026-11-30 09:23–09:43 UTC (fresh; none of the 20 calibration episodes reused), 12 isolated MuJoCo stacks (6 profiles × 2 skills), 20 episodes.
- **Result**: Q5-v2 **20/20 PASS**; retained Gate B checks **all PASS**; cross-stack isolation **12/12**.
- **No code change** to `3a384bd`; PR #7 untouched; no merge; Gate C NOT_RUN; V2 default OFF.

## Freeze-before-run evidence

The criterion commit `a3c755a` precedes every confirmation episode (first stack launch 09:23:22 UTC; see `runs/*/*/stack/stack_meta.json` `started`). Thresholds, windows and formulas in `q5_v2_criterion.json` were not modified during the runs.

## What this directory contains

| Path | Content |
|---|---|
| `q5_v2_criterion.json` | Machine-readable frozen Q5-v2 (same parameters as the docs file) |
| `gateb_results.json` | 12 profiles / 20 fresh episodes: terminal state/reason, metrics, isolation probes |
| `gateb_q5v2_analysis.json` | Per-episode C1a/C1b/S1/P1/E1 + retained checks, parity, verdict |
| `gateb_q5v2_report.md` | Human-readable Q5-v2 confirmation table |
| `gateb_q5cal_run.log` | Orchestrator + analyzer stdout for the whole confirmation run |
| `runs/<policy>/<profile>/stack/` | Launch argv, private zenoh bus/domain, MCP port, PID/PGID, exit codes, `stack.log` |
| `runs/<policy>/<profile>/runtime_main.jsonl` | DimOS structured runtime log of that stack |
| `runs/<policy>/<profile>/ep_<ID>/episode.json` | Full state timeline, raw `tele_cmd_vel`/`cmd_vel`/`odom` traces, final snapshot, stop timing |
| `tools/` | Harness + `gateb_q5v2_analyze.py` (criterion evaluator) |
| `regression_full_experimental.log` | `pytest dimos/navigation/experimental/` → 397 passed, 3 deselected (code unchanged) |
| `execution_report.{json,md}` | Task execution report (collaboration schema) |

## Isolation

Each stack ran with a private zenoh discovery bus (`224.0.0.230:7446`), a private namespace (`--zenoh-domain gateb_*`) and a distinct MCP port (9991–9996); the pre-existing cockpit stack was not touched (its odom stayed at (3.781, −2.898, 154.4°) throughout). Policy servers :8003/:5801 were reused read-only. No real robot.

## Reproduce

```bash
cd dimos
.venv/bin/python ../artifacts/vln_m2_02/gateb_q5_cal_01/tools/gateb_run.py activevln
.venv/bin/python ../artifacts/vln_m2_02/gateb_q5_cal_01/tools/gateb_run.py streamvln
.venv/bin/python ../artifacts/vln_m2_02/gateb_q5_cal_01/tools/gateb_q5v2_analyze.py
```

## Boundary

The formal Gate B result under the **old** frozen Q5 remains FAIL (Q5 only, review 7273556643); this bundle does not relabel it. The Gate B PASS decision belongs to the independent reviewer. PR #7 must not be merged; Gate C requires separate authorization.
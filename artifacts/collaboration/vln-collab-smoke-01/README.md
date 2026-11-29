# VLN-COLLAB-SMOKE-01 — real collaboration lifecycle (manual gate)

This directory is the task-scoped evidence for the first real
Issue → branch → implementation → tests → report → PR → review →
authorized-revision lifecycle, exercised with the **manual gate**
(Scheme A).

## The two gate modes (kept strictly distinct)

| Mode | What it is | Trust |
|---|---|---|
| **Automated independent gate** (`scripts/collaboration/revise_task.py`) | Machine-readable Gate Reviews, read from authoritative GitHub channels, with a PROTECTED reviewer allow-list (`VLN_TRUSTED_REVIEWERS`, operator-set) and a mandatory independence check (reviewer ≠ PR author) | **BLOCKED by design** under Scheme A: the only shared account is the PR author/executor, so the reader correctly refuses to call a shared-account comment "independent" |
| **Manual gate (Scheme A)** | The user relays ChatGPT's technical review as a GitHub comment; the exact comment ID/URL + reviewed Head SHA + an explicit user instruction in ChatGPT/Claude Code authorize the bounded revision | Advisory handoff — it is **never** converted into an automated ACCEPTED verdict, and it cannot merge anything |

The shared-account comment is **never** treated as independent approval.
Merges require a separate, explicit, exact-SHA user authorization.

## What the smoke task proves

1. Labels/milestone initialized additively (26 labels + milestone, verified by readback and a second dry-run with 0 missing).
2. Issue #2 carried exactly one `status:ready`, transitioned legally `ready → running` (readback verified).
3. `start_task.py 2` created `task/vln-collab-smoke-01` from the verified base `4f2a18af05a8888e5ee7325f6fb274b0ed33606b`.
4. A harmless tracked fixture (`smoke_fixture.txt` + `smoke_fixture.sha256`) and the real D4 CI fix are the task's change.
5. `submit_task.py` dry-run → `--push --pr --issue 2` links the issue, creates the PR, and transitions `running → review` with readback.
6. CI: PR-scoped strict validation of THIS task's report + bound validation of the historical COLLAB-00 report (never compared with this PR's head).

## D4 — the CI integration defect this task fixes

Before this task, `agent-check` validated EVERY `execution_report.json`
in the tree against the current PR head, so the merged COLLAB-00 report
(bound to `2fd08cb…`) failed any new PR. Reproduction log:
`rework05_ci_repro.log`. Fix: `scripts/collaboration/validate_pr_reports.py`
(strict-for-changed, bound-for-historical, explicit no-report notice,
explicit failure on deleted reports) + `validate_report.py` gains
`bound_mode` and a TASK-SCOPED report-commit exemption.

## Revision cycle (R1/R2, review 7257925644)

- **Reviewed SHA**: `aa539c0bab26d68e25782895d475d181560b37bc` (verified: local == PR #3 head at revision time).
- **R1 fix**: `validate_pr_reports.py` now fails closed on report discovery — the base commit is validated, every `git diff`/`git log`/`git ls-tree` discovery call is return-code checked, a changed-but-missing canonical report is detected BEFORE filtering, and failed discovery is never reported as `NO REPORT CHANGED`. BOUND mode's documented meaning is limited to schema/objects/ancestry/evidence presence in the current tree — it does NOT claim historical byte-level provenance.
- **R2**: harmless fixture revision (`smoke_fixture.txt` + recomputed `smoke_fixture.sha256`), legal `status:review → status:rework → status:review` with readbacks, automated reader re-run against PR #3 (BLOCKED preserved in both configurations), report updated with PR #3 linkage and revision SHAs.

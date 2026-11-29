<!-- PR template for Dimos-VLN engineering tasks (fork root; upstream's
     dimos/.github/pull_request_template.md stays untouched). -->

## Task & Issue linkage

- Task ID: <!-- e.g. VLN-M2-04-A -->
- Issue: <!-- #N or URL; "none (Issues disabled)" with reason -->
- Base branch: `main`
- Base SHA: <!-- full 40-hex of the base commit recorded in the issue -->

## Implementation

- Head SHA (implementation content): <!-- full 40-hex of the tested code commit -->
- Summary: <!-- what changed and why; key technical decisions -->
- Modified files: <!-- list -->

## Conformance

- Acceptance matrix: <!-- per-item mapping: item → status → evidence path -->
- Out-of-scope items touched: <!-- "none" or list + justification -->
- Forbidden areas touched: <!-- "none" or explicit note -->

## Tests

- Commands: <!-- the exact commands run -->
- Results: <!-- PASS/FAIL/SKIPPED/NOT_RUN/BLOCKED per suite, from real runs -->
- Logs: <!-- evidence paths -->
- Not run + why: <!-- every suite you did NOT run, with the reason -->

## Risks & known issues

<!-- known defects, follow-ups, environment limitations -->

## Authorization

- Merge authorization: <!-- NOT AUTHORIZED / AUTHORIZED by user (when/where) -->
- Gate Review: <!-- reviewer verdict + reviewed Head SHA; new commits require
      re-review -->

# ACCEPTANCE.md — acceptance levels (strictly non-interchangeable)

| Level | Meaning | Who can set it | Evidence requirement |
|---|---|---|---|
| IMPLEMENTATION_COMPLETE | code written, compiles, in the task branch | executor (Claude Code) | file list + commit SHA |
| TEST_PASS | a named test actually passed | executor | real command + exit code + log path (PASS/FAIL/SKIPPED/NOT_RUN/BLOCKED only) |
| REVIEW_READY | execution report complete, PR open, all acceptance items addressed | executor | report + PR URL + Head SHA |
| GATE_ACCEPTED | independent review passed | reviewer (ChatGPT) ONLY | Gate Review bound to the PR Head SHA |
| MERGE_AUTHORIZED | user granted merge | user ONLY | explicit authorization statement in the issue/PR |
| MERGED | code is in the target branch | anyone verifying after merge | three-way SHA equality (local HEAD == ls-remote == GitHub API) |

Rules:

1. No level implies another. TEST_PASS does not imply REVIEW_READY;
   GATE_ACCEPTED does not imply MERGE_AUTHORIZED.
2. A Gate Review conclusion binds to one PR Head SHA — any new commit on the
   branch requires re-review before merge.
3. Claude Code may never emit a GATE_ACCEPTED verdict (that belongs to the
   independent reviewer), and never merges without MERGE_AUTHORIZED.
4. Unexecuted validations are recorded as NOT_RUN or BLOCKED with reasons —
   never silently omitted, never reported as PASS.
5. Partial completion is reported as PARTIAL with the specific blocked items;
   work continues on non-blocked subtasks where possible (task spec §十六).

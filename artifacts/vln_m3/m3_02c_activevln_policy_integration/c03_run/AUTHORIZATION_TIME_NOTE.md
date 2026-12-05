# C-03 authorization time note

- Operator instruction authorizing C-03 was received before the run.
- Ledger claim: `2026-12-05T00:01:21.705653Z` = `2026-12-05T08:01:21+08:00`.
- The authorization file recorded `authorized_at=2026-12-05T08:05:00+08:00`, a metadata filling error after the file had already been consumed.
- The ledger claim is authoritative for execution timing.
- The original authorization file and ledger consumption records were not modified.

Base distinction: task base `main` was `634fb48e4807d61c56f72dc9d1b9873aa9b3b42b`; this PR's stacked base is `task/m3-02c-activevln-policy-integration` @ `84163c6739bb8ae4e9135f7adba94a695d2801bf`.

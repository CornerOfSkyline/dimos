# M3-03-C — model action history vs actual execution

This reads the saved M3-03 trials only; no rerun and no prompt change.

The current ActiveVLN adapter commits the full raw assistant action list to
conversation history before physical execution. When an action is BLOCKED or
TIMEOUT, the loop stops that turn and re-observes; later actions from the same
raw list are skipped but remain in the model history.

| Trial | Model turns | Requested actions | Attempted | Completed | BLOCKED | TIMEOUT | Skipped | Adjacent repeated actions |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| simple1 | 7 | 21 | 12 | 6 | 6 | 0 | 9 | 3 |
| simple2 | 3 | 9 | 3 | 0 | 3 | 0 | 6 | 0 |
| original1 | 9 | 27 | 15 | 6 | 8 | 1 | 12 | 3 |

Totals: requested **57**, attempted **30**, completed
**12**, skipped **27**.

The repeated turns cluster after partial/BLOCKED turns and appear in the next
raw model responses; this is consistent with history containing actions that
were never physically attempted. The original default prompt/history is
unchanged. An execution-feedback prompt/history experiment remains optional
and must be reported separately if used.

See `C_HISTORY_CONSISTENCY.json` for per-action rows and the exact next raw
response. All raw records remain intact.

# M3-04B-LIVE frozen budget (before execution)

Frozen 2026-12-06 before starting the reference instance.

| Item | Frozen limit |
|---|---|
| Real ActiveVLN single-turn requests | **12** (D1 4, D2 1, D3 1, D4 2, D5 2, D6 2) |
| Requests per case | exactly 1; no automatic retry; a failed request still counts |
| New diagnostic frames | **6 accepted** (D1 4, D5 2) |
| Extra render attempts for FOV/camera validation | up to **3**, no model calls; tracked separately |
| Reference Isaac instances | **1** independent reference-only instance |
| Reference start attempts | up to **2**, each startup wall limit **6 min**; startup time is separate from the diagnostic window |
| Diagnostic wall-clock window | **15 min** from the first diagnostic capture to the last model response |
| Per-request timeout | **120 s** |
| Sampling | temperature 0.2, top_p 0.8, max_completion_tokens 512, no seed set |
| History | fresh system+user session per case; no cross-case history |
| Services | existing cockpit PID 3360794 and ActiveVLN PID 2474857 not stopped or reloaded |
| Prior budgets | M3-04A leftovers are not used |

GPU window: GPU0 (independent reference instance), existing API service on
GPU1. No full navigation trial, no physical D/E, no target truth in model
messages, no threshold change.

# M3-01B R1–R5 rework — RED evidence and fixes

The independent review (`review_R1_R5.md`) is the RED specification. This
file records the actual failures observed while implementing the rework and
what changed. It is not a substitute for the review.

## Observed failures before the fixes

1. **Suite hang (>120 s)** on the first v0.2 run. Investigation found the
   server `_send` error path called `_close_client()` while holding a
   non-reentrant `threading.Lock`; a peer-close / backpressure send failure
   would self-deadlock. Fixed by making the send lock reentrant (`RLock`) and
   covered by `test_peer_close_disconnects_and_latches` and the flood test.

2. **`test_ttl_expiry_is_recoverable` — IndexError (`core.tick(...)` empty)**.
   The test passed an arbitrary `now=10.0` while the core's late-apply check
   used the real monotonic clock; the command was treated as an overrun and
   zeroed. Fixed by using one consistent receiver clock in the tests. This
   also documents the production rule: `now` and the core clock must be the
   same monotonic source.

3. **`test_stop_priority_and_terminal_latch` — KeyError: `status`**. A
   repeated stop after the terminal latch returned `bad_state` instead of the
   idempotent `already_stopped`. Fixed in `_stop`: stop is always honoured
   (and idempotent) when the session is ready, even after terminal/fault; it
   zeroes and reports `already_stopped`.

4. **`test_stop_latches_before_send` / armed-flow tests — `armed for an
   unexpected run`.** The client correctly rejects an unsolicited `armed`
   frame with no pending `arm`; the tests were feeding `armed` without
   arming. Fixed the tests (this is the intended R2 behavior).

5. **Socket flood test — `send_failed: timed out`**. With a peer that never
   reads, the server's bounded send fails closed and records the error; the
   test now drains the socket and asserts clean shutdown. The bounded send is
   intentional (R1 backpressure).

6. **ResourceWarning — `subprocess … is still running`**. Traced to the
   repository's pytest lifecycle watchdog
   (`dimos.core.coordination.process_lifecycle` → `watchdog_main`), not to
   the Isaac Go2 adapter; the adapter's own unclosed file in a scope-guard
   test was fixed. See the doc §6 for the honest statement.

## Tests added for the review items

- R1: ingress flood vs watchdog, malformed prefix/partial-frame overflow,
  peer-close disconnect/latch, backend exception/timeout/slow apply, stop
  during in-flight apply, bounded send, shutdown/cleanup.
- R2: arm required, deny-all authority, lease/renew/expiry, local stop latch
  before send (survives send failure), post-cancel motion blocked, no rearm
  after terminal, concurrent sends serialized.
- R3: strict observation schema (unknown/GT keys, backend, health, unit
  quaternions, RGB/calibration shape), future/stale/out-of-order rejection,
  stale readiness revocation, missing declared RGB, epoch reset, bounded
  error history.
- R4: socket command → fake advance → RGB/pose/TF/camera_info publications
  with wall timestamps and the `base_link → camera_link → camera_optical`
  chain; negotiated 64×36 RGB mode; socket mode 0600; session-state bounds.
- R5: the historical 65/102 logs are preserved; this rework has its own
  fresh 91/102 logs and hashes.

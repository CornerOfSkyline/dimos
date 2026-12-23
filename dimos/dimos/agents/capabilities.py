# Copyright 2026 Dimensional Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Capability registry for skill-level mutual exclusion.

A skill declares the capabilities it occupies via `@skill(uses=[...])`. The MCP
server consults a process-wide `CapabilityRegistry` before dispatching each
`tools/call`. When a required capability is held by another skill, the server
either waits briefly for it to clear (for short, self-completing holders) or
refuses with a plain text "Cannot start X: capability Y is held by Z" result, in
which case the LLM decides what to do (typically: call the appropriate stop tool,
then retry).

Capabilities are plain strings. Today the only declared capability is
`CAP_MOVEMENT`. New capabilities should be added as constants here so they are
discoverable from one place.
"""

from __future__ import annotations

from collections.abc import Callable
import threading
import time
from typing import NamedTuple

CAP_MOVEMENT = "movement"


class _Hold(NamedTuple):
    """Who currently holds a capability.

    `tool_name` is the human-meaningful skill name (used for conflict messages
    and the same-tool takeover decision). `token` is unique per invocation and
    scopes release, so a stale invocation can't free a live hold.
    """

    tool_name: str
    token: str


class CapabilityRegistry:
    """In-memory map of capability -> holding invocation.

    All methods are thread-safe. The registry is intentionally simple: every
    capability is exclusive (no shared/exclusive distinction yet). On conflict
    `acquire` either refuses immediately (the default try-lock) or, when given a
    `timeout`, blocks until the conflicting hold clears or the timeout expires.

    A hold is identified per-invocation by an opaque `token`, not by the tool
    name. Two invocations of the *same* tool don't conflict -- the later one
    takes over the hold -- but release is scoped to the token, so the earlier
    invocation's teardown can't release the capability out from under the later
    one. Different tools sharing a capability still conflict.
    """

    def __init__(self) -> None:
        self._holders: dict[str, _Hold] = {}
        self._committed: set[str] = set()
        self._cond = threading.Condition()

    def acquire(
        self,
        caps: list[str],
        tool_name: str,
        token: str,
        *,
        timeout: float = 0.0,
        can_wait: Callable[[str], bool] | None = None,
        allow_same_tool_takeover: bool = True,
        committed: bool = True,
    ) -> tuple[str, str] | None:
        """Atomic all-or-nothing acquire of `caps` for one invocation.

        Conflicts only with a *different* `tool_name`; a same-tool re-acquire is
        a takeover that overwrites the holder with the new `token` unless the
        caller opts out for an exclusive lifecycle (`allow_same_tool_takeover`).
        `committed=False` marks a provisional background hold until the skill
        confirms ownership via `commit`.

        With the default `timeout=0.0` this is a non-blocking try-lock: it returns
        `None` on success or, on conflict, `(cap, current_tool)` for the first
        conflicting capability (no caps are acquired in that case).

        With `timeout > 0` it blocks up to `timeout` seconds for a conflicting hold
        to clear, re-attempting the all-or-nothing acquire whenever a hold is
        released. `can_wait(holder_tool_name)` decides whether to wait on a given
        holder; if it returns `False` the conflict is returned immediately instead
        of waiting (used to refuse, rather than block on, holders that won't release
        on their own).
        """
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                conflict = self._acquire_locked(
                    caps,
                    tool_name,
                    token,
                    allow_same_tool_takeover=allow_same_tool_takeover,
                    committed=committed,
                )
                if conflict is None:
                    return None
                if can_wait is not None and not can_wait(conflict[1]):
                    return conflict
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return conflict
                self._cond.wait(remaining)

    def _acquire_locked(
        self,
        caps: list[str],
        tool_name: str,
        token: str,
        *,
        allow_same_tool_takeover: bool = True,
        committed: bool = True,
    ) -> tuple[str, str] | None:
        """Atomic check-and-set of `caps`; the caller must hold `self._cond`."""
        for cap in caps:
            current = self._holders.get(cap)
            if current is not None and (
                current.tool_name != tool_name or not allow_same_tool_takeover
            ):
                return (cap, current.tool_name)
        for cap in caps:
            self._holders[cap] = _Hold(tool_name, token)
        active_tokens = {hold.token for hold in self._holders.values()}
        self._committed.intersection_update(active_tokens)
        if committed:
            self._committed.add(token)
        else:
            self._committed.discard(token)
        return None

    def commit(self, capability: str, token: str) -> bool:
        """Confirm ownership of an exact provisional background hold.

        The skill calls this across the module boundary only after it has
        accepted the invocation and opened its tool stream. A rejected,
        failed or superseded invocation cannot commit.
        """
        if not token:
            return False
        with self._cond:
            holder = self._holders.get(capability)
            if holder is None or holder.token != token:
                return False
            self._committed.add(token)
            return True

    def is_committed(self, capability: str, token: str) -> bool:
        """Whether this exact still-held token has been positively committed."""
        if not token:
            return False
        with self._cond:
            holder = self._holders.get(capability)
            return (
                holder is not None
                and holder.token == token
                and token in self._committed
            )

    def release_by_token(self, token: str) -> list[str]:
        """Release every capability whose current holder matches `token`.

        A stale token (one already taken over by a newer invocation of the same
        tool) matches nothing and releases nothing. Wakes any callers blocked in
        `acquire` so they can re-attempt.
        """
        with self._cond:
            released = [cap for cap, h in self._holders.items() if h.token == token]
            for cap in released:
                del self._holders[cap]
            self._committed.discard(token)
            if released:
                self._cond.notify_all()
        return released

    def abort_if_uncommitted(self, capability: str, token: str) -> bool:
        """Atomically abort this exact token only if it is still provisional.

        Commit and abort are mutually exclusive under the registry lock: if the
        worker has already positively committed `token` (or the token no longer
        holds `capability`), this is a no-op returning ``False``. Otherwise all
        holds owned by this exact provisional token are removed in one critical
        section, so a concurrent/late `commit` observes the token gone and fails.
        A stale token can never remove a newer holder's capabilities.
        """
        if not token:
            return False
        with self._cond:
            holder = self._holders.get(capability)
            if holder is None or holder.token != token or token in self._committed:
                return False
            released = [cap for cap, h in self._holders.items() if h.token == token]
            for cap in released:
                del self._holders[cap]
            self._committed.discard(token)
            if released:
                self._cond.notify_all()
            return bool(released)

    def holds(self, capability: str, token: str) -> bool:
        """Whether `capability` is currently held by this exact invocation token.

        Name-only checks cannot distinguish a stale invocation from a newer
        same-tool takeover; release/stop confirmation must use the exact token.
        """
        if not token:
            return False
        with self._cond:
            holder = self._holders.get(capability)
            return holder is not None and holder.token == token

    def holder_token(self, capability: str) -> str | None:
        """Return the exact current holder token for `capability`, or None."""
        with self._cond:
            holder = self._holders.get(capability)
            return holder.token if holder is not None else None

    def snapshot(self) -> dict[str, str]:
        """Map of capability -> holding tool name (for logging/diagnostics)."""
        with self._cond:
            return {cap: h.tool_name for cap, h in self._holders.items()}

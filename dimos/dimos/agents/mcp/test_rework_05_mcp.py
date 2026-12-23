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

"""M3-05-REWORK-05 admission cancellation closure tests."""

from __future__ import annotations

from collections.abc import Callable
import threading
from typing import Any

import pytest

from dimos.agents.capabilities import CAP_MOVEMENT, CapabilityRegistry
from dimos.agents.mcp import tool_stream
from dimos.agents.mcp.mcp_server import app
from dimos.agents.mcp.test_rework_03_mcp import (
    _add_other_motion_skill,
    _BlockingWorld,
    _call,
    _json_text,
    _make_skill,
    _StateSnapshot,
    _SyncTransport,
    _text,
    _wait_idle,
    _wait_until,
    _wire_mcp,
)
from dimos.agents.mcp.test_rework_04_mcp import _async_cancel_handler


@pytest.fixture
def mcp_state():
    snapshot = _StateSnapshot()
    app.state.cap_registry = CapabilityRegistry()
    app.state.skills_by_name = {}
    app.state.rpc_calls = {}
    app.state.cap_acquire_timeout = 0.1
    app.state.event_loop = None
    if not hasattr(app.state, "sse_queues"):
        app.state.sse_queues = []
    try:
        yield app.state.cap_registry
    finally:
        snapshot.restore()


class _ObservingCondition:
    """Proxy a Condition so tests can observe deterministic wait entry."""

    def __init__(self, inner: threading.Condition) -> None:
        self._inner = inner
        self.wait_entered = threading.Event()

    def __enter__(self) -> Any:
        return self._inner.__enter__()

    def __exit__(self, *exc: Any) -> Any:
        return self._inner.__exit__(*exc)

    def wait(self, timeout: float | None = None) -> bool:
        self.wait_entered.set()
        return self._inner.wait(timeout)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class _AdmissionGateRegistry(CapabilityRegistry):
    """Actual registry with deterministic gates and cancellation observations."""

    def __init__(self) -> None:
        super().__init__()
        self._condition_observer = _ObservingCondition(self._cond)
        self._cond = self._condition_observer  # type: ignore[assignment]
        self._gate_lock = threading.Lock()
        self._obs_lock = threading.Lock()
        self._obs_cond = threading.Condition(self._obs_lock)
        self._before_armed = False
        self._before_taken = False
        self._after_armed = False
        self._after_taken = False
        self.before_entered = threading.Event()
        self.allow_before = threading.Event()
        self.after_acquired = threading.Event()
        self.allow_after = threading.Event()
        self.acquire_tokens: list[str] = []
        self.token_threads: dict[str, int] = {}
        self.abort_calls: list[tuple[int, str, str, bool]] = []
        self.acquire_returned_tokens: set[str] = set()

    def arm_before(self) -> None:
        with self._gate_lock:
            self._before_armed = True
            self._before_taken = False
        self.before_entered.clear()
        self.allow_before.clear()

    def arm_after(self) -> None:
        with self._gate_lock:
            self._after_armed = True
            self._after_taken = False
        self.after_acquired.clear()
        self.allow_after.clear()

    def reset_observations(self) -> None:
        with self._obs_cond:
            self.acquire_tokens.clear()
            self.token_threads.clear()
            self.abort_calls.clear()
            self.acquire_returned_tokens.clear()
            self._obs_cond.notify_all()

    @property
    def wait_entered(self) -> threading.Event:
        return self._condition_observer.wait_entered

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
        tid = threading.get_ident()
        with self._obs_cond:
            self.acquire_tokens.append(token)
            self.token_threads[token] = tid
            self._obs_cond.notify_all()
        try:
            block_before = False
            with self._gate_lock:
                if self._before_armed and not self._before_taken:
                    self._before_taken = True
                    block_before = True
            if block_before:
                self.before_entered.set()
                assert self.allow_before.wait(timeout=5.0)
            conflict = super().acquire(
                caps,
                tool_name,
                token,
                timeout=timeout,
                can_wait=can_wait,
                allow_same_tool_takeover=allow_same_tool_takeover,
                committed=committed,
            )
            block_after = False
            with self._gate_lock:
                if (
                    self._after_armed
                    and not self._after_taken
                    and conflict is None
                ):
                    self._after_taken = True
                    block_after = True
            if block_after:
                self.after_acquired.set()
                assert self.allow_after.wait(timeout=5.0)
            return conflict
        finally:
            with self._obs_cond:
                self.acquire_returned_tokens.add(token)
                self._obs_cond.notify_all()

    def abort_if_uncommitted(self, capability: str, token: str) -> bool:
        tid = threading.get_ident()
        result = super().abort_if_uncommitted(capability, token)
        with self._obs_cond:
            self.abort_calls.append((tid, capability, token, result))
            self._obs_cond.notify_all()
        return result

    def first_token(self) -> str:
        with self._obs_cond:
            assert self.acquire_tokens, "acquire was not observed"
            return self.acquire_tokens[0]

    def wait_executor_abort(self, token: str, timeout: float = 2.0) -> bool:
        with self._obs_cond:
            tid = self.token_threads.get(token)
            if tid is None:
                return False
            return self._obs_cond.wait_for(
                lambda: any(
                    call_tid == tid and call_token == token
                    for call_tid, _cap, call_token, _result in self.abort_calls
                ),
                timeout=timeout,
            )

    def wait_acquire_returned(self, token: str, timeout: float = 2.0) -> bool:
        with self._obs_cond:
            return self._obs_cond.wait_for(
                lambda: token in self.acquire_returned_tokens,
                timeout=timeout,
            )


def _setup_gated_skill(
    registry: _AdmissionGateRegistry,
    monkeypatch: pytest.MonkeyPatch,
    *,
    answers: list[str] | None = None,
    block_world: bool = False,
) -> tuple[_BlockingWorld, Any, list[Any], dict[str, Any]]:
    monkeypatch.setattr(
        tool_stream, "make_transport", lambda topic: _SyncTransport(topic)
    )
    app.state.cap_registry = registry
    world = _BlockingWorld()
    world.arm(block=block_world)
    skill = _make_skill(world, answers or ["move forward 25cm", "stop"])
    infos, rpc_calls = _wire_mcp(skill)
    return world, skill, infos, rpc_calls


def _navigate_request(req_id: int, instruction: str = "walk") -> dict[str, Any]:
    return {
        "method": "tools/call",
        "id": req_id,
        "params": {
            "name": "navigate_with_vln",
            "arguments": {"instruction": instruction},
        },
    }


def test_ac1_cancel_after_acquire_before_executor_returns_no_orphan(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _AdmissionGateRegistry()
    world, skill, infos, rpc_calls = _setup_gated_skill(registry, monkeypatch)
    registry.arm_after()
    token: str | None = None
    try:
        assert _async_cancel_handler(
            _navigate_request(1201), infos, rpc_calls, registry.after_acquired
        ) is True
        token = registry.first_token()
        # Handler cancellation atomically aborts the already-acquired
        # provisional token even though the executor has not returned yet.
        assert registry.snapshot() == {}
        assert registry.holds(CAP_MOVEMENT, token) is False
        assert rpc_calls["navigate_with_vln"].calls == []
        assert world.calls == []

        # The executor's late return runs its own exact cleanup (idempotent).
        registry.allow_after.set()
        assert registry.wait_executor_abort(token)
        assert registry.snapshot() == {}
        assert registry.holds(CAP_MOVEMENT, token) is False
        assert rpc_calls["navigate_with_vln"].calls == []
        assert world.calls == []
    finally:
        registry.allow_after.set()
        if token is not None:
            registry.wait_acquire_returned(token)
        world.release.set()
        skill.stop()


def test_ac2_cancel_before_late_acquire_cleans_late_token(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _AdmissionGateRegistry()
    world, skill, infos, rpc_calls = _setup_gated_skill(registry, monkeypatch)
    registry.arm_before()
    token: str | None = None
    try:
        assert _async_cancel_handler(
            _navigate_request(1211), infos, rpc_calls, registry.before_entered
        ) is True
        token = registry.first_token()
        # Cancellation occurred before the executor entered registry.acquire.
        assert registry.snapshot() == {}
        assert rpc_calls["navigate_with_vln"].calls == []
        assert world.calls == []

        # The executor now completes a late acquire; it must clean its own
        # late provisional token against the same cancellation marker.
        registry.allow_before.set()
        assert registry.wait_executor_abort(token)
        assert registry.snapshot() == {}
        assert registry.holds(CAP_MOVEMENT, token) is False
        assert rpc_calls["navigate_with_vln"].calls == []
        assert world.calls == []
    finally:
        registry.allow_before.set()
        if token is not None:
            registry.wait_acquire_returned(token)
        world.release.set()
        skill.stop()


def test_ac3_cancel_while_waiting_holder_release_no_late_orphan(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _AdmissionGateRegistry()
    world, skill, infos, rpc_calls = _setup_gated_skill(registry, monkeypatch)
    other_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, other_calls)
    app.state.cap_acquire_timeout = 5.0
    # A short-lived other holder legitimately owns CAP_MOVEMENT.
    assert registry.acquire(
        [CAP_MOVEMENT],
        tool_name="other_motion",
        token="holder-token",
        allow_same_tool_takeover=False,
    ) is None
    registry.reset_observations()
    registry.wait_entered.clear()
    token: str | None = None
    try:
        assert _async_cancel_handler(
            _navigate_request(1221), infos, rpc_calls, registry.wait_entered
        ) is True
        # Cancellation propagates promptly without waiting for the acquisition
        # thread or holder; no token is held by the canceled request yet.
        assert registry.holder_token(CAP_MOVEMENT) == "holder-token"
        assert rpc_calls["navigate_with_vln"].calls == []
        assert world.calls == []

        # Releasing the other holder lets the canceled executor acquire late;
        # it must atomically abort that late exact token.
        assert registry.release_by_token("holder-token") == [CAP_MOVEMENT]
        token = registry.first_token()
        assert registry.wait_executor_abort(token)
        assert registry.snapshot() == {}
        assert registry.holds(CAP_MOVEMENT, token) is False
        assert rpc_calls["navigate_with_vln"].calls == []
        assert world.calls == []
    finally:
        registry.allow_after.set()
        registry.release_by_token("holder-token")
        if token is not None:
            registry.wait_acquire_returned(token)
        world.release.set()
        skill.stop()


def test_ac4_cancel_then_new_movement_late_cleanup_isolated(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _AdmissionGateRegistry()
    world, skill, infos, rpc_calls = _setup_gated_skill(
        registry, monkeypatch, block_world=True
    )
    other_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, other_calls)
    registry.arm_after()
    old_token: str | None = None
    try:
        assert _async_cancel_handler(
            _navigate_request(1231, "old"), infos, rpc_calls, registry.after_acquired
        ) is True
        old_token = registry.first_token()
        assert registry.snapshot() == {}
        assert rpc_calls["navigate_with_vln"].calls == []

        # A new legitimate movement request acquires normally after the
        # canceled request's handler-side atomic abort.
        started = _call(
            infos,
            rpc_calls,
            "navigate_with_vln",
            {"instruction": "fresh"},
            req_id=1232,
        )
        assert "Started" in _text(started), _text(started)
        assert world.entered.wait(timeout=2.0)
        new_token = registry.holder_token(CAP_MOVEMENT)
        assert new_token and new_token != old_token
        assert registry.holds(CAP_MOVEMENT, new_token) is True
        assert registry.is_committed(CAP_MOVEMENT, new_token) is True
        assert len(rpc_calls["navigate_with_vln"].calls) == 1
        assert (
            rpc_calls["navigate_with_vln"].calls[0][1].get("instruction")
            == "fresh"
        )

        # Late cleanup from the old executor targets only old_token.
        registry.allow_after.set()
        assert registry.wait_executor_abort(old_token)
        assert registry.holder_token(CAP_MOVEMENT) == new_token
        assert registry.holds(CAP_MOVEMENT, new_token) is True
        assert registry.is_committed(CAP_MOVEMENT, new_token) is True

        other = _call(infos, rpc_calls, "other_motion", {}, req_id=1233)
        assert other_calls == []
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)
        assert registry.holder_token(CAP_MOVEMENT) == new_token

        stopped = _json_text(
            _call(infos, rpc_calls, "stop_vln", {}, req_id=1234)
        )
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert registry.snapshot() == {}
        _wait_idle(skill)
    finally:
        registry.allow_after.set()
        if old_token is not None:
            registry.wait_acquire_returned(old_token)
        world.release.set()
        skill.stop()


def test_ac5_normal_admission_and_committed_worker_lifecycle_unchanged(
    mcp_state: CapabilityRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    registry = _AdmissionGateRegistry()
    world, skill, infos, rpc_calls = _setup_gated_skill(
        registry, monkeypatch, block_world=True
    )
    other_calls: list[str] = []
    _add_other_motion_skill(infos, rpc_calls, other_calls)
    try:
        started = _call(
            infos,
            rpc_calls,
            "navigate_with_vln",
            {"instruction": "normal"},
            req_id=1241,
        )
        assert "Started" in _text(started), _text(started)
        assert world.entered.wait(timeout=2.0)
        token = registry.holder_token(CAP_MOVEMENT)
        assert token
        assert registry.holds(CAP_MOVEMENT, token) is True
        assert registry.is_committed(CAP_MOVEMENT, token) is True

        other = _call(infos, rpc_calls, "other_motion", {}, req_id=1242)
        assert other_calls == []
        assert "OTHER_MOTION_MOVED" not in _text(other), _text(other)
        assert registry.holder_token(CAP_MOVEMENT) == token

        stopped = _json_text(
            _call(infos, rpc_calls, "stop_vln", {}, req_id=1243)
        )
        assert stopped["status"] == "STOPPED", stopped
        assert stopped["motion_authority_released"] is True
        assert registry.snapshot() == {}
        _wait_idle(skill)

        # A fresh normal acquisition after release still follows acquire ->
        # worker commit -> terminal release without admission interference.
        world.arm(block=False)
        started_again = _call(
            infos,
            rpc_calls,
            "navigate_with_vln",
            {"instruction": "second"},
            req_id=1244,
        )
        assert "Started" in _text(started_again), _text(started_again)
        _wait_idle(skill)
        _wait_until(lambda: registry.snapshot() == {}, timeout=2.0)
        assert len(rpc_calls["navigate_with_vln"].calls) == 2
    finally:
        world.release.set()
        skill.stop()

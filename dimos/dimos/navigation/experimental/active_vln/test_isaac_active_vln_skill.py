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

"""Offline API tests for the opt-in Isaac ActiveVLN DimOS Skill."""

from __future__ import annotations

import json

from dimos.navigation.experimental.active_vln.isaac_active_vln_skill import (
    IsaacActiveVlnSkill,
    isaac_active_vln_skill,
)


def test_skill_exposes_activevln_start_cancel_and_status() -> None:
    skill = IsaacActiveVlnSkill()
    try:
        assert hasattr(skill, "active_vln")
        assert hasattr(skill, "stop_active_vln")
        assert hasattr(skill, "get_vln_task_status")
        # No run has been started; status is an explicit error, not a fake task.
        result = json.loads(skill.get_vln_task_status())
        assert "error" in result
        assert "not started" in skill.active_vln("walk forward")
        stop = json.loads(skill.stop_active_vln())
        assert stop["stop_requested"] is False
        assert stop["measured_rest"] is False
        assert stop["rest_confirmed"] is False
    finally:
        skill.stop()


def test_blueprint_entry_exists() -> None:
    assert isaac_active_vln_skill is not None


def test_second_start_is_refused_before_a_second_arm(tmp_path) -> None:
    import threading

    identity = tmp_path / "identity.json"
    identity.write_text(json.dumps({
        "repo": "r", "revision": "v", "weights_manifest_sha256": "0" * 64}))

    class _Connection:
        def __init__(self) -> None:
            self.arm_calls = 0
            self.arm_entered = threading.Event()
            self.release = threading.Event()

        def status(self):
            return {
                "ready_for_motion": True,
                "armed": False,
                "capabilities": {"combined_axis": False},
                "last_observed_rest": False,
                "ack_history": [],
            }

        def arm(self, run_id):
            self.arm_calls += 1
            self.arm_entered.set()
            self.release.wait(2.0)
            return {"request_sent": False, "armed": False}

        def cancel(self):
            return {"request_sent": True, "command_id": "stop-1"}

        def renew(self):
            return {"request_sent": True}

    skill = IsaacActiveVlnSkill(
        identity_path=str(identity), stop_rest_timeout_s=0.1)
    connection = _Connection()
    skill._connection = connection
    first: list[str] = []
    thread = threading.Thread(
        target=lambda: first.append(skill.active_vln("walk forward")))
    try:
        thread.start()
        assert connection.arm_entered.wait(1.0)
        second = skill.active_vln("walk forward again")
        assert "busy" in second
        assert connection.arm_calls == 1
        connection.release.set()
        thread.join(timeout=3.0)
        assert not thread.is_alive()
        assert "did not confirm arm" in first[0]
    finally:
        connection.release.set()
        thread.join(timeout=3.0)
        skill.stop()


def test_stop_skill_distinguishes_ack_from_measured_rest() -> None:
    class _Connection:
        def status(self):
            return {
                "last_observed_rest": True,
                "ack_history": [{
                    "command_id": "stop-1", "status": "accepted",
                    "reason": "stop", "seq": 7,
                    "receipt_monotonic_ns": 1}],
                "last_watchdog": None,
            }

        def cancel(self):
            return {"request_sent": True, "command_id": "stop-1"}

    skill = IsaacActiveVlnSkill()
    skill._connection = _Connection()
    try:
        stop = json.loads(skill.stop_active_vln())
        assert stop["stop_requested"] is True
        assert stop["explicit_stop_ack"] is True
        assert stop["watchdog_stop"] is False
        assert stop["measured_rest"] is True
        assert stop["rest_confirmed"] is True
    finally:
        skill.stop()

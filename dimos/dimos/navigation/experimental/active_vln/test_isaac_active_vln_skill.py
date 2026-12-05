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
        assert "Stopped" in skill.stop_active_vln()
    finally:
        skill.stop()


def test_blueprint_entry_exists() -> None:
    assert isaac_active_vln_skill is not None

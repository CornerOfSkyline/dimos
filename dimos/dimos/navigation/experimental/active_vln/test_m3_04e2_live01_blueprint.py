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

"""CPU-only structure tests for the native reference Agent blueprint."""

from __future__ import annotations

from dimos.agents.agent import Agent
from dimos.agents.llm_budget_proxy import AgentLlmBudgetModule
from dimos.agents.mcp.mcp_server import McpServer
from dimos.core.coordination.blueprint_config.parser import BlueprintConfigParser
from dimos.core.coordination.blueprints import Blueprint
from dimos.core.coordination.module_coordinator import resolve_module_refs
from dimos.navigation.experimental.active_vln.reference_navigation_task_supervisor_skill import (
    ReferenceNavigationTaskSupervisorSkill,
)
from dimos.navigation.experimental.active_vln.reference_active_vln_skill import (
    ReferenceActiveVlnSkill,
    ReferenceActiveVlnSkillSpec,
)
from dimos.navigation.experimental.active_vln.reference_runtime import (
    ReferenceVlnRuntime,
)
from dimos.navigation.experimental.active_vln.reference_vln_agent_prompt import (
    REFERENCE_VLN_AGENT_SYSTEM_PROMPT,
)
from dimos.robot.unitree.go2.blueprints.agentic.isaac_agent_reference_vln import (
    isaac_agent_reference_vln,
)


def _atoms(blueprint: Blueprint):
    return {atom.name: atom for atom in blueprint.blueprints}


def test_native_agent_blueprint_contains_agent_mcp_and_reference_stack() -> None:
    atoms = _atoms(isaac_agent_reference_vln)
    assert Agent in {atom.module for atom in atoms.values()}
    assert McpServer in {atom.module for atom in atoms.values()}
    assert ReferenceVlnRuntime in {atom.module for atom in atoms.values()}
    assert ReferenceActiveVlnSkill in {atom.module for atom in atoms.values()}
    assert ReferenceNavigationTaskSupervisorSkill in {
        atom.module for atom in atoms.values()}
    assert "agent" in atoms
    assert "mcpserver" in atoms
    assert AgentLlmBudgetModule in {atom.module for atom in atoms.values()}
    # No physical/Native stack may be smuggled into the reference blueprint.
    names = set(atoms)
    assert not any("isaacgo2connection" in n for n in names)
    assert not any("isaacactivevlnskill" in n for n in names)
    agent = atoms["agent"]
    assert agent.kwargs["model"].startswith("openai:")
    assert "reference" in agent.kwargs["system_prompt"].lower()
    assert agent.kwargs["system_prompt"] == REFERENCE_VLN_AGENT_SYSTEM_PROMPT


def test_blueprint_resolves_without_starting_services() -> None:
    # Configuration parsing + module-ref resolution is the CPU-only
    # "solidify" check; no module is started and no model request is made.
    parsed = BlueprintConfigParser(isaac_agent_reference_vln).parse(
        environ={}, overrides={})
    assert parsed is not None
    refs = resolve_module_refs(isaac_agent_reference_vln)
    # reference skill -> reference runtime
    assert any(
        consumer == "referenceactivevlnskill" and ref == "runtime"
        and provider == "referencevlnruntime"
        for (consumer, ref), provider in refs.items())
    # supervisor skill -> reference skill (read-only feedback bridge)
    assert any(
        consumer == "referencenavigationtasksupervisorskill"
        and ref == "reference_skill"
        and provider == "referenceactivevlnskill"
        for (consumer, ref), provider in refs.items())


def test_streams_required_by_chat_and_video_are_present() -> None:
    atoms = _atoms(isaac_agent_reference_vln)
    runtime_streams = {s.name for s in atoms["referencevlnruntime"].streams}
    assert "color_image" in runtime_streams
    agent_streams = {s.name: s.direction for s in atoms["agent"].streams}
    assert agent_streams["human_input"] == "in"
    assert agent_streams["agent"] == "out"
    assert agent_streams["agent_idle"] == "out"
    # The independent architecture has no physical cmd_vel stream.
    all_streams = {s.name for atom in atoms.values() for s in atom.streams}
    assert "tele_cmd_vel" not in all_streams
    assert "cmd_vel" not in all_streams


def test_cockpit_entry_is_native_chat_plus_reference_video() -> None:
    from dimos.robot.unitree.go2.blueprints.agentic import (
        isaac_agent_reference_vln_cockpit as cockpit_module,
    )
    from dimos.web.cockpit import Chat, Video

    blueprint = cockpit_module.isaac_agent_reference_vln_cockpit
    assert blueprint is not None
    base_names = {atom.name for atom in isaac_agent_reference_vln.blueprints}
    cockpit_names = {atom.name for atom in blueprint.blueprints}
    assert base_names <= cockpit_names
    chat = Chat(title="VLN Navigation Agent")
    assert (chat.input, chat.messages, chat.idle) == (
        "human_input", "agent", "agent_idle")
    video = Video("color_image", title="Reference RGB")
    assert video.stream == "color_image"
    # No Teleop/VoiceInput is part of the new cockpit entry.
    assert all("teleop" not in name for name in cockpit_names)
    assert all("voiceinput" not in name for name in cockpit_names)


def test_reference_skill_tool_contract_and_no_auto_loop() -> None:
    names = {
        "create_reference_navigation_task",
        "reference_vln_infer",
        "reference_vln_execute",
        "get_reference_navigation_status",
        "reference_vln_verify_goal",
        "stop_reference_vln",
    }
    for name in names:
        assert hasattr(ReferenceActiveVlnSkill, name)
        method = getattr(ReferenceActiveVlnSkill, name)
        assert getattr(method, "__skill__", False) is True
    execute = ReferenceActiveVlnSkill.reference_vln_execute
    assert tuple(getattr(execute, "__skill_uses__", ())) == ("movement",)
    assert getattr(execute, "__skill_lifecycle__", "instant") == "instant"
    # The supervisor is advice-only: no movement capability.
    for name in ("start_navigation_task", "report_navigation_event",
                 "get_navigation_task_status", "stop_navigation_task",
                 "record_navigation_goal_verification"):
        method = getattr(ReferenceNavigationTaskSupervisorSkill, name)
        assert getattr(method, "__skill__", False) is True
        assert tuple(getattr(method, "__skill_uses__", ())) == ()
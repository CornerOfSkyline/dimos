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

"""CPU-only structure tests for the native reference Agent blueprint.

Updated for M3-04E2-LIVE-02: the only public navigation tools are the
supervisor's high-level surface; the reference primitive methods are RPCs.
"""

from __future__ import annotations

from dimos.agents.agent import Agent
from dimos.agents.llm_budget_proxy import AgentLlmBudgetModule
from dimos.agents.mcp.mcp_server import McpServer
from dimos.core.coordination.blueprint_config.parser import BlueprintConfigParser
from dimos.core.coordination.blueprints import Blueprint
from dimos.core.coordination.module_coordinator import resolve_module_refs
from dimos.navigation.experimental.active_vln.reference_active_vln_skill import (
    ReferenceActiveVlnSkill,
)
from dimos.navigation.experimental.active_vln.reference_navigation_task_supervisor_skill import (
    ReferenceNavigationTaskSupervisorSkill,
)
from dimos.navigation.experimental.active_vln.reference_local_recovery_skill import (
    ReferenceLocalRecoverySkill,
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


def _public_skills(cls: type) -> set[str]:
    return {
        name for name in dir(cls)
        if getattr(getattr(cls, name), "__skill__", False)
    }


def test_native_agent_blueprint_contains_agent_mcp_and_reference_stack() -> None:
    atoms = _atoms(isaac_agent_reference_vln)
    modules = {atom.module for atom in atoms.values()}
    assert Agent in modules
    assert McpServer in modules
    assert ReferenceVlnRuntime in modules
    assert ReferenceActiveVlnSkill in modules
    assert ReferenceNavigationTaskSupervisorSkill in modules
    assert ReferenceLocalRecoverySkill in modules
    assert AgentLlmBudgetModule in modules
    assert {"agent", "mcpserver", "referencevlnruntime",
            "referenceactivevlnskill",
            "referencenavigationtasksupervisorskill",
            "referencelocalrecoveryskill",
            "agentllmbudgetmodule"} <= set(atoms)
    names = set(atoms)
    assert not any("isaacgo2connection" in n for n in names)
    assert not any("isaacactivevlnskill" in n for n in names)
    agent = atoms["agent"]
    assert agent.kwargs["model"].startswith("openai:")
    assert agent.kwargs["system_prompt"] == REFERENCE_VLN_AGENT_SYSTEM_PROMPT
    assert agent.kwargs["base_url"].startswith("http://127.0.0.1:")
    assert agent.kwargs["base_url"].endswith("/v1")
    assert agent.kwargs["api_key"] == "budget-proxy"
    assert agent.kwargs["max_retries"] == 0
    budget = atoms["agentllmbudgetmodule"]
    assert budget.kwargs["max_requests"] == 24
    assert str(budget.kwargs["listen_port"]) in agent.kwargs["base_url"]
    assert isaac_agent_reference_vln.global_config_overrides["n_workers"] == 9


def test_blueprint_resolves_without_starting_services() -> None:
    parsed = BlueprintConfigParser(isaac_agent_reference_vln).parse(
        environ={}, overrides={})
    assert parsed is not None
    refs = resolve_module_refs(isaac_agent_reference_vln)
    assert any(
        consumer == "referenceactivevlnskill" and ref == "runtime"
        and provider == "referencevlnruntime"
        for (consumer, ref), provider in refs.items())
    assert any(
        consumer == "referencenavigationtasksupervisorskill"
        and ref == "reference_skill"
        and provider == "referenceactivevlnskill"
        for (consumer, ref), provider in refs.items())
    assert any(
        consumer == "referencelocalrecoveryskill"
        and ref == "reference_skill"
        and provider == "referenceactivevlnskill"
        for (consumer, ref), provider in refs.items())
    assert any(
        consumer == "referencelocalrecoveryskill"
        and ref == "supervisor"
        and provider == "referencenavigationtasksupervisorskill"
        for (consumer, ref), provider in refs.items())


def test_streams_required_by_chat_and_video_are_present() -> None:
    atoms = _atoms(isaac_agent_reference_vln)
    runtime_streams = {s.name for s in atoms["referencevlnruntime"].streams}
    assert "color_image" in runtime_streams
    agent_streams = {s.name: s.direction for s in atoms["agent"].streams}
    assert agent_streams["human_input"] == "in"
    assert agent_streams["agent"] == "out"
    assert agent_streams["agent_idle"] == "out"
    all_streams = {s.name for atom in atoms.values() for s in atom.streams}
    assert "tele_cmd_vel" not in all_streams
    assert "cmd_vel" not in all_streams


def test_cockpit_entry_is_native_chat_plus_reference_video_and_port_7781() -> None:
    from dimos.robot.unitree.go2.blueprints.agentic import (
        isaac_agent_reference_vln_cockpit as cockpit_module,
    )
    from dimos.web.cockpit import Chat, Video

    blueprint = cockpit_module.isaac_agent_reference_vln_cockpit
    base_names = {atom.name for atom in isaac_agent_reference_vln.blueprints}
    cockpit_names = {atom.name for atom in blueprint.blueprints}
    assert base_names <= cockpit_names
    chat = Chat(title="VLN Navigation Agent")
    assert (chat.input, chat.messages, chat.idle) == (
        "human_input", "agent", "agent_idle")
    video = Video("color_image", title="Reference RGB")
    assert video.stream == "color_image"
    assert all("teleop" not in name for name in cockpit_names)
    assert all("voiceinput" not in name for name in cockpit_names)
    relay = [atom for atom in blueprint.blueprints
             if "relaybridge" in atom.name.lower()]
    assert relay
    assert relay[0].kwargs["local_port"] == 7781
    assert relay[0].kwargs["open_browser"] is False


def test_only_high_level_navigation_tools_are_public() -> None:
    expected = {
        "observe_reference_navigation",
        "start_reference_navigation",
        "advance_reference_navigation",
        "recover_reference_navigation",
        "get_reference_navigation_status",
        "verify_reference_goal",
        "stop_reference_navigation",
    }
    assert _public_skills(ReferenceNavigationTaskSupervisorSkill) == expected
    assert _public_skills(ReferenceLocalRecoverySkill) == {
        "get_local_recovery_options", "execute_local_recovery_option"}
    assert _public_skills(ReferenceActiveVlnSkill) == set()
    execute = ReferenceNavigationTaskSupervisorSkill.advance_reference_navigation
    assert list(getattr(execute, "__skill_uses__", ())) == ["movement"]
    assert getattr(execute, "__skill_lifecycle__", "instant") == "instant"

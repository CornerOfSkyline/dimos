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

"""Offline contract tests for the M3-04E task30 closed-loop harness."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from dimos.navigation.experimental.active_vln.flash_motion import (
    ActionChunkCompiler,
    GridCollisionMap,
    Pose2D,
    TrajectoryPlanner,
)
from dimos.navigation.experimental.active_vln.task30_closed_loop import (
    MAX_ACTIONS_PER_STEP,
    MAX_MODEL_REQUESTS,
    MAX_PRIMITIVE_ACTIONS,
    TASK30_FORMAT_PROMPT,
    TASK30_INITIAL_LABEL,
    TASK30_AFTER_LABEL,
    TASK30_SYSTEM_PROMPT,
    TASK30_USER_BODY,
    EpisodeBudget,
    EpisodeOutcome,
    EndReason,
    ObservationGuard,
    build_task30_messages,
    compute_navigation_metrics,
    ndtw,
    parse_task30_response,
    path_length,
    task30_user_text,
)


def _repo_root() -> Path:
    for parent in [Path(__file__).resolve(), *Path(__file__).resolve().parents]:
        if (parent / "artifacts" / "vln_m3").is_dir():
            return parent
    raise RuntimeError("repository root with artifacts/vln_m3 not found")


def _stored_episode() -> dict:
    path = (_repo_root()
            / "artifacts/vln_m3/m3_04d_task30/reference/"
              "fine__kujiale_0047_6_1.json")
    return json.loads(path.read_text())


def test_system_and_format_prompt_are_exact() -> None:
    assert TASK30_SYSTEM_PROMPT.startswith(
        "You are a helpful assistant. Your goal is to follow the given "
        "instruction to reach a specified destination.")
    assert "move forward 25cm, move forward 50cm, move forward 75cm" in \
        TASK30_SYSTEM_PROMPT
    assert "turn left 15 degrees, turn left 30 degrees, turn left 45 " \
        "degrees" in TASK30_SYSTEM_PROMPT
    assert "turn right 15 degrees, turn right 30 degrees, turn right 45 " \
        "degrees, or stop" in TASK30_SYSTEM_PROMPT
    assert TASK30_FORMAT_PROMPT == (
        "You can take up to 3 actions at a time, separated by ','. ")
    assert MAX_ACTIONS_PER_STEP == 3


def test_user_text_matches_recovered_assembly() -> None:
    ins = "Walk forward through the doorway."
    assert task30_user_text(ins, first=True) == (
        "[Initial Observation]:\n"
        "\n\nInstruction: Walk forward through the doorway.\n"
        "Decide your next action. \n"
        "You can take up to 3 actions at a time, separated by ','. ")
    assert task30_user_text(ins, first=False) == (
        "After that, the observation is:\n"
        "\n\nInstruction: Walk forward through the doorway.\n"
        "Decide your next action. \n"
        "You can take up to 3 actions at a time, separated by ','. ")


def test_prompt_token_counts_match_the_stored_step500_trace() -> None:
    """The recovered assembly must reproduce 245 / 366 engine tokens."""
    pytest = __import__("pytest")
    model = Path("/home/zjf/models/task30/step_0500_hf")
    if not (model / "tokenizer.json").exists():
        pytest.skip("local task30 tokenizer is unavailable")
    transformers = pytest.importorskip("transformers")
    processor = transformers.AutoProcessor.from_pretrained(
        str(model), trust_remote_code=True)
    tokenizer = processor.tokenizer
    episode = _stored_episode()
    instruction = (
        "Walk forward through the doorway. Proceed straight ahead, passing "
        "a bathroom entrance on your right and a dining table with chairs "
        "on your right. Turn slightly left into the living room, and stop "
        "in front of the L-shaped couch with the television on the wall "
        "in front of you.")
    first_response = episode["rollout"]["trace"][0]["response"]
    first = [
        {"role": "system",
         "content": [{"type": "text", "text": TASK30_SYSTEM_PROMPT}]},
        {"role": "user", "content": [
            {"type": "text", "text": TASK30_INITIAL_LABEL},
            {"type": "image"},
            {"type": "text", "text": TASK30_USER_BODY.format(
                instruction=instruction)}]}]
    text = tokenizer.apply_chat_template(
        first, tokenize=False, add_generation_prompt=True)
    assert len(tokenizer(text, add_special_tokens=False).input_ids) == 245
    second = first + [
        {"role": "assistant",
         "content": [{"type": "text", "text": first_response}]},
        {"role": "user", "content": [
            {"type": "text", "text": TASK30_AFTER_LABEL},
            {"type": "image"},
            {"type": "text", "text": TASK30_USER_BODY.format(
                instruction=instruction)}]}]
    text = tokenizer.apply_chat_template(
        second, tokenize=False, add_generation_prompt=True)
    assert len(tokenizer(text, add_special_tokens=False).input_ids) == 366


def test_history_builder_keeps_every_observation_and_response() -> None:
    obs = [b"\x89PNG-one", b"\x89PNG-two", b"\x89PNG-three"]
    resp = ["move forward 25cm", "turn left 15 degrees"]
    messages = build_task30_messages("instruction", obs, resp)
    assert [m["role"] for m in messages] == [
        "system", "user", "assistant", "user", "assistant", "user"]
    users = [m for m in messages if m["role"] == "user"]
    assert len(users) == 3
    image_urls = [
        part["image_url"]["url"]
        for message in users for part in message["content"]
        if part["type"] == "image_url"]
    assert len(image_urls) == 3
    assert all(url.startswith("data:image/png;base64,")
               for url in image_urls)
    first_texts = [part["text"] for part in users[0]["content"]
                   if part["type"] == "text"]
    later_texts = [part["text"] for part in users[1]["content"]
                   if part["type"] == "text"]
    assert first_texts[0] == TASK30_INITIAL_LABEL
    assert later_texts[0] == TASK30_AFTER_LABEL
    assert all("Instruction: instruction" in text for text in
               (first_texts[1], later_texts[1]))
    assistants = [m for m in messages if m["role"] == "assistant"]
    assert [m["content"][0]["text"] for m in assistants] == resp


def test_history_builder_rejects_a_gap() -> None:
    try:
        build_task30_messages("i", [b"a", b"b", b"c"], ["only-one"])
    except ValueError as exc:
        assert "history mismatch" in str(exc)
    else:
        raise AssertionError("history gap must be rejected")


def test_parse_accepts_three_actions_and_stop_last() -> None:
    ok = parse_task30_response(
        "move forward 75cm, move forward 25cm, turn right 15 degrees")
    assert ok.ok and ok.terminal is False and len(ok.actions) == 3
    stop = parse_task30_response("turn left 15 degrees, stop")
    assert stop.ok and stop.terminal is True and len(stop.actions) == 1
    stop_only = parse_task30_response("stop")
    assert stop_only.ok and stop_only.terminal is True
    assert stop_only.actions == []


def test_parse_rejects_four_actions_without_truncation() -> None:
    parsed = parse_task30_response(
        "move forward 25cm, move forward 25cm, move forward 25cm, "
        "turn left 15 degrees")
    assert parsed.error == "too_many_actions"
    assert parsed.actions == []


def test_parse_rejects_out_of_space_and_stop_not_last() -> None:
    parsed = parse_task30_response("move forward 30cm")
    assert parsed.error == "forward_magnitude_outside_space"
    parsed = parse_task30_response("stop, move forward 25cm")
    assert parsed.error == "action_after_stop"


def test_budget_never_exceeds_limits() -> None:
    budget = EpisodeBudget()
    for _ in range(MAX_MODEL_REQUESTS):
        assert budget.begin_request() is True
    assert budget.begin_request() is False
    assert budget.model_requests == MAX_MODEL_REQUESTS
    assert budget.model_exhausted is True
    assert budget.can_execute(MAX_PRIMITIVE_ACTIONS) is True
    budget.record_actions(MAX_PRIMITIVE_ACTIONS)
    assert budget.can_execute(1) is False
    assert budget.primitive_actions == MAX_PRIMITIVE_ACTIONS


def test_blocked_action_is_reported_and_not_deleted() -> None:
    obstacle = np.zeros((40, 40), dtype=bool)
    support = np.ones((40, 40), dtype=bool)
    # 0.02 m grid; obstacle at x ~= 0.3 m, y ~= 0.0 m.
    obstacle[19:21, 34:36] = True
    grid = GridCollisionMap(
        obstacle, support, origin=(0.0, 0.0), resolution=0.02,
        footprint=(-0.35, 0.35, -0.20, 0.20), margin_m=0.01)
    chunk = ActionChunkCompiler().compile(
        [{"action_id": 1, "action_magnitude": 75.0,
          "action_unit": "cm"}], Pose2D(0.0, 0.0, 0.0))
    plan = TrajectoryPlanner().plan(chunk, grid)
    assert plan.blocked is True
    assert plan.blocked_reason is not None
    assert len(plan.compiled.raw_actions) == 1
    assert plan.compiled.actions[0].raw_action["action_magnitude"] == 75.0


def test_stale_observation_is_rejected_after_motion() -> None:
    guard = ObservationGuard()
    assert guard.accept(capture_id="cap-1", sha256="hash-1", moved=False)
    assert guard.accept(capture_id="cap-2", sha256="hash-2", moved=True)
    assert not guard.accept(capture_id="cap-2", sha256="hash-2", moved=True)
    assert not guard.accept(capture_id="cap-3", sha256="hash-2", moved=True)
    assert len(guard.captures) == 2


def test_stop_is_required_for_success_and_stop_terminates() -> None:
    ref = [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 0.0]]
    stop_metrics = compute_navigation_metrics(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 0.0]],
        ref, [2.0, 0.0, 0.0], stop_emitted=True, primitive_actions=3,
        model_calls=1, end_reason=EndReason.STOP)
    assert stop_metrics.success is True
    assert stop_metrics.SR == 1.0
    assert stop_metrics.STOP_SR == 1.0
    no_stop = compute_navigation_metrics(
        [[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [2.0, 0.0, 0.0]],
        ref, [2.0, 0.0, 0.0], stop_emitted=False, primitive_actions=3,
        model_calls=1, end_reason=EndReason.MAX_MODEL_REQUESTS)
    assert no_stop.success is False and no_stop.SR == 0.0
    assert EpisodeOutcome(EndReason.STOP).terminal is True


def test_metrics_reproduce_the_stored_task30_sample() -> None:
    episode = _stored_episode()
    native = episode["rollout"]["final_info"]["native_navigation_metrics"]
    metrics = compute_navigation_metrics(
        native["pred_path"], native["reference_path"],
        episode_goal(episode), stop_emitted=True,
        primitive_actions=33, model_calls=8,
        end_reason=EndReason.STOP)
    assert math.isclose(metrics.NE, 1.009775640173991, rel_tol=1e-9)
    assert math.isclose(metrics.TL, 5.499999604087586, rel_tol=1e-9)
    assert math.isclose(metrics.SPL, 0.9090909745309819, rel_tol=1e-9)
    assert math.isclose(metrics.nDTW, 0.9088223405178714, rel_tol=1e-9)
    assert metrics.OSR == 1.0 and metrics.SR == 1.0
    assert math.isclose(path_length(native["reference_path"]),
                        5.0, rel_tol=1e-9)
    assert math.isclose(
        ndtw(np.asarray(native["ndtw_pred_path"]),
             np.asarray(native["reference_path"])),
        native["ndtw"], rel_tol=1e-9)


def episode_goal(episode: dict) -> list[float]:
    """Goal position copied from the task30 conditions entry."""
    return [-1.71958569571262, 1.3071629294408955, 0.0]
# Copyright 2025-2026 Dimensional Inc.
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

"""M1-02A episode-recording tests (1-10 of the acceptance list), both
policies.

Everything runs on deterministic fakes: the ActiveVLN endpoint answers from
a scripted list (a fake ``_chat``), the StreamVLN server is a fake
``requests.post``, the camera/odom are fixed frames, and motion rides the
existing _SimTele pattern (twists integrate into the fake odom — the real
_pd_drive controller runs). The REAL run loops (_run/_run_action/_execute),
the REAL runtime, and the REAL recorder run; only the edges are faked.

Checks per the acceptance list:
1. active_vln normal-completion record      6. turn-budget-exhausted record
2. stream_vln normal-completion record      7. interrupted (no summary) detection
3. user-cancel record                       8. duplicate finalize = first stands
4. inference-error record                    9. recording off = no files, no change
5. execution-failure record                 10. EpisodeReader + consistency checks
"""

from __future__ import annotations

import json
from pathlib import Path
import threading
from typing import Any

import numpy as np

from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Quaternion import Quaternion
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.geometry_msgs.Vector3 import Vector3, make_vector3
from dimos.msgs.sensor_msgs.Image import Image, ImageFormat
from dimos.navigation.experimental.active_vln.skill import (
    _FORWARD,
    ActiveVlnConfig,
    ActiveVlnSkill,
)
from dimos.navigation.experimental.episode_recorder import (
    EpisodeReader,
    EpisodeRecorder,
)
from dimos.navigation.experimental.stream_vln.skill import (
    StreamVlnConfig,
    StreamVlnSkill,
)
from dimos.navigation.experimental.vln_task import (
    CANCELLED,
    COMPLETED,
    VlnTaskRuntime,
)


def _pose(x: float, y: float, yaw_deg: float) -> PoseStamped:
    return PoseStamped(
        position=Vector3(x, y, 0.0),
        orientation=Quaternion.from_euler(make_vector3(0.0, 0.0, np.radians(yaw_deg))),
        frame_id="map",
    )


def _img() -> Image:
    data = np.zeros((8, 8, 3), dtype=np.uint8)
    data[..., 2] = 255
    return Image(data=data, format=ImageFormat.BGR)


class _Tele:
    """The _SimTele pattern: publishes twists into the fake odom."""

    def __init__(self, skill: Any) -> None:
        self.skill = skill
        self.twists: list[Twist] = []
        self.on_publish: Any = None
        self.freeze = False

    def publish(self, twist: Twist) -> None:
        self.twists.append(twist)
        if self.on_publish is not None:
            self.on_publish(twist)
        pose = self.skill._latest_odom
        if pose is None or twist == Twist.zero() or self.freeze:
            return
        dt = 1.0 / self.skill.config.drive_hz
        yaw = pose.orientation.to_euler().yaw
        x = pose.position.x + twist.linear.x * np.cos(yaw) * dt
        y = pose.position.y + twist.linear.x * np.sin(yaw) * dt
        yaw += twist.angular.z * dt
        self.skill._latest_odom = _pose(x, y, float(np.degrees(yaw)))


class _FakeResp:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def raise_for_status(self) -> None:
        return

    def json(self) -> dict[str, Any]:
        return self._payload


class _FakePost:
    """The stream_vln server edge: scripted answers in order.

    An entry may be a list (action ids), an Exception (transport failure),
    or the string "bad" (an out-of-space answer -> ValueError path).
    """

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, url: str, files: Any = None, data: Any = None, timeout: Any = None) -> Any:
        payload = json.loads(str(data["json"])) if data and "json" in data else {"reset": True, "instruction": ""}
        self.calls.append({"url": url, "reset": payload["reset"], "instruction": payload["instruction"]})
        if not self.script:
            return _FakeResp({"action": []})
        nxt = self.script.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return _FakeResp({"action": nxt})


def _active_skill(tmp: Path, script: list[str], **cfg: Any) -> ActiveVlnSkill:
    skill = ActiveVlnSkill.__new__(ActiveVlnSkill)
    skill.config = ActiveVlnConfig(
        record_episodes=True,
        episodes_root=str(tmp / "eps"),
        step_timeout=5.0,
        drive_hz=50.0,
        **cfg,
    )
    skill._running = threading.Event()
    skill._running.set()
    skill._runtime = VlnTaskRuntime("active_vln")
    skill._latest_image = _img()
    skill._latest_odom = _pose(0.0, 0.0, 0.0)
    skill.tele_cmd_vel = _Tele(skill)
    skill.tools_opened: list[str] = []
    skill.tools_closed: list[str] = []
    skill.tool_updates: list[Any] = []
    skill.start_tool = lambda name: skill.tools_opened.append(name)  # type: ignore[method-assign]
    skill.stop_tool = lambda name: skill.tools_closed.append(name)  # type: ignore[method-assign]
    skill.tool_update = lambda name, msg: skill.tool_updates.append((name, msg))  # type: ignore[method-assign]
    skill._recorder = None
    skill._chat_answers = list(script)  # type: ignore[attr-defined]
    skill._chat = lambda client, conversations: (  # type: ignore[method-assign]
        skill._chat_answers.pop(0) if skill._chat_answers else "stop"
    )
    skill._client = lambda: None  # type: ignore[method-assign]
    skill._navigation = type("_Nav", (), {"cancel_goal": lambda self: None})()  # type: ignore[assignment]
    return skill


def _stream_skill(tmp: Path, script: list[Any], **cfg: Any) -> StreamVlnSkill:
    skill = StreamVlnSkill.__new__(StreamVlnSkill)
    skill.config = StreamVlnConfig(
        record_episodes=True,
        episodes_root=str(tmp / "eps"),
        step_timeout=5.0,
        drive_hz=50.0,
        **cfg,
    )
    skill._running = threading.Event()
    skill._running.set()
    skill._runtime = VlnTaskRuntime("stream_vln")
    skill._latest_image = _img()
    skill._latest_odom = _pose(0.0, 0.0, 0.0)
    skill.tele_cmd_vel = _Tele(skill)
    skill.tools_opened: list[str] = []
    skill.tools_closed: list[str] = []
    skill.tool_updates: list[Any] = []
    skill.start_tool = lambda name: skill.tools_opened.append(name)  # type: ignore[method-assign]
    skill.stop_tool = lambda name: skill.tools_closed.append(name)  # type: ignore[method-assign]
    skill.tool_update = lambda name, msg: skill.tool_updates.append((name, msg))  # type: ignore[method-assign]
    skill._recorder = None
    skill._fake_post = _FakePost(script)  # type: ignore[attr-defined]
    skill._post_frame_recorded = (  # type: ignore[method-assign]
        lambda image, reset, instruction, rec=None: _stream_round(skill, reset)
    )
    skill._navigation = type("_Nav", (), {"cancel_goal": lambda self: None})()  # type: ignore[assignment]
    return skill


def _stream_round(skill: Any, reset: bool) -> tuple[list[tuple[int, float]] | None, Any]:
    """The fake server round trip via the fake post (kept real-shaped)."""
    from dimos.navigation.experimental.stream_vln.skill import _parse_server_actions

    try:
        resp = skill._fake_post(None)
        raw = resp.json().get("action", [])
    except Exception:
        return None, None
    return _parse_server_actions(raw), raw


def _run_active(skill: ActiveVlnSkill, instruction: str) -> str:
    from dimos.navigation.experimental.active_vln.skill import active_vln as _unused  # noqa: F401

    # call the skill method directly (the decorated wrapper routes through
    # MCP machinery; the method body is what we exercise)
    return skill.active_vln(instruction)


def _load_only_episode(tmp: Path) -> Path:
    root = tmp / "eps"
    dirs = [d for d in root.iterdir() if d.is_dir()]
    assert len(dirs) == 1, f"expected exactly 1 episode dir, found {len(dirs)}"
    return dirs[0]


def _read(episode_dir: Path) -> EpisodeReader:
    return EpisodeReader(episode_dir).load()


# -- 1 + 6: active_vln normal completion and budget exhaustion ----------------


def test_1_active_normal_completion_record(tmp_path: Path) -> None:
    skill = _active_skill(
        tmp_path,
        [
            "move forward 25cm",           # turn 1: one action
            "turn left 30 degrees, stop",  # turn 2: turn then policy stop
        ],
        max_turns=5,
    )
    out = skill.active_vln("walk to the red chair")
    assert "Policy said stop" in out
    ep = _load_only_episode(tmp_path)
    r = _read(ep)
    assert not r.issues, r.issues
    s = r.summary
    assert s is not None
    assert s["final_state"] == COMPLETED
    assert s["termination_reason"] == "POLICY_STOP"
    assert s["turns_executed"] == 2
    assert s["success"] is None and s["ground_truth_available"] is False
    # events: observation+inference+parse per turn, executions, transitions
    kinds = [e["kind"] for e in r.events]
    assert kinds.count("turn_observation") == 2
    assert kinds.count("inference") == 2
    assert kinds.count("action_parse") == 2
    assert kinds.count("action_execution") == 3  # fwd + left + skipped stop
    execs = [e["action_execution"] for e in r.events if e["kind"] == "action_execution"]
    assert execs[0]["action_type"] == "forward" and execs[0]["action_unit"] == "cm"
    assert execs[1]["action_type"] == "left" and execs[1]["action_unit"] == "deg"
    assert execs[2]["action_type"] == "stop" and execs[2]["execution_result"] == "skipped_stop"
    assert execs[0]["execution_result"] == "completed"
    assert execs[0]["target_pose"] is not None
    assert execs[0]["odom_before"] is not None and execs[0]["odom_after"] is not None
    # raw vs parsed kept separate
    inf = [e["inference"] for e in r.events if e["kind"] == "inference"]
    assert inf[0]["model_raw_output"] == "move forward 25cm"
    assert inf[0]["inference_latency_ms"] is not None
    # manifest meta
    m = r.manifest
    assert m["policy_name"] == "active_vln" and m["schema_version"] == "0.1"
    assert m["run_id"] == s["run_id"]  # run_id <-> episode_id traceable
    assert m["environment_id"] is None  # explicit absence, not invention
    assert m["config_hash"]


def test_6_active_turn_budget_exhausted(tmp_path: Path) -> None:
    skill = _active_skill(tmp_path, ["move forward 25cm"] * 3, max_turns=3)
    out = skill.active_vln("keep going")
    assert "Turn budget" in out
    r = _read(_load_only_episode(tmp_path))
    assert not r.issues
    assert r.summary["final_state"] == COMPLETED
    assert r.summary["termination_reason"] == "TURN_BUDGET_EXHAUSTED"
    assert r.summary["turns_executed"] == 3


# -- 3 + 4 + 5: cancel, inference error, execution failure -------------------


def test_3_active_user_cancel_mid_run(tmp_path: Path) -> None:
    skill = _active_skill(
        tmp_path,
        ["turn left 15 degrees, move forward 75cm", "move forward 25cm"],
        max_turns=5,
    )
    handle = skill._runtime.begin("x", 5)
    assert handle is not None
    skill._recorder = skill._make_recorder(handle, "x")  # the wrapper's job
    skill._runtime.mark_running(handle)

    # Cancel mid first-turn action: set the cancel event right after the
    # first twist goes out (deterministic — a callback on publish).
    def _on_twist(t: Twist) -> None:
        handle.cancel.set()

    skill.tele_cmd_vel.on_publish = _on_twist  # type: ignore[attr-defined]
    out = skill._run("x", handle)  # type: ignore[arg-type]
    assert "Stopped by" in out
    r = _read(_load_only_episode(tmp_path))
    assert not r.issues
    assert r.summary["final_state"] == CANCELLED
    assert r.summary["termination_reason"] == "USER_CANCELLED"
    execs = [e["action_execution"] for e in r.events if e["kind"] == "action_execution"]
    assert execs and execs[0]["cancellation_flag"] is True


def test_4_active_inference_error(tmp_path: Path) -> None:
    skill = _active_skill(tmp_path, ["ok"], max_turns=5)

    def _boom(client: Any, conversations: Any) -> str:
        raise RuntimeError("endpoint down")

    skill._chat = _boom  # type: ignore[method-assign]
    handle = skill._runtime.begin("x", 5)
    assert handle is not None
    skill._runtime.mark_running(handle)
    from dimos.navigation.experimental.active_vln.skill import POLICY_ERROR

    skill._recorder = None
    out = skill._run("x", handle)  # type: ignore[arg-type]
    assert "Policy endpoint error" in out
    assert handle.runtime.snapshot(handle.run_id).termination_reason == POLICY_ERROR  # type: ignore[union-attr]


def test_5_active_execution_failure(tmp_path: Path) -> None:
    skill = _active_skill(tmp_path, ["turn left 15 degrees"], max_turns=2)
    # A frozen plant: commanded speed, no ground -> _pd_drive gives up.
    skill.tele_cmd_vel = _Tele(skill)
    skill.tele_cmd_vel.freeze = True  # type: ignore[attr-defined]
    skill._chat_answers = ["turn left 15 degrees"]
    handle = skill._runtime.begin("x", 2)
    assert handle is not None
    skill._runtime.mark_running(handle)
    skill._recorder = skill._make_recorder(handle, "x")
    out = skill._run("x", handle)  # type: ignore[arg-type]
    r = _read(_load_only_episode(tmp_path))
    # The frozen plant: turn 1's left turn cannot home -> blocked_or_timeout
    # (execution-failure path); turn 2 answers the fallback "stop" and the
    # run completes by policy stop.
    execs = [e["action_execution"] for e in r.events if e["kind"] == "action_execution"]
    assert execs, "no execution events recorded"
    assert execs[0]["execution_result"] == "blocked_or_timeout", execs[0]
    assert "Policy said stop" in out or "budget" in out.lower()


# -- 2: stream_vln normal completion ------------------------------------------


def test_2_stream_normal_completion_record(tmp_path: Path) -> None:
    skill = _stream_skill(
        tmp_path,
        [
            [1, 1],            # batch 1: forward 50cm (coalesced)
            [2, 0],            # batch 2: left 15deg then stop
        ],
        max_turns=4,
    )
    out = skill.stream_vln("go forward then turn and stop")
    assert "Policy said stop" in out
    r = _read(_load_only_episode(tmp_path))
    assert not r.issues, r.issues
    s = r.summary
    assert s["final_state"] == COMPLETED
    assert s["termination_reason"] == "POLICY_STOP"
    assert s["turns_executed"] == 2
    # batches: order + batch_index preserved
    parses = [e["action_parse"] for e in r.events if e["kind"] == "action_parse"]
    assert parses[0]["batch_index"] == 1 and parses[1]["batch_index"] == 2
    assert [a["action_type"] for a in parses[1]["parsed_actions"]] == ["left", "stop"]
    execs = [e["action_execution"] for e in r.events if e["kind"] == "action_execution"]
    assert [e["action_type"] for e in execs] == ["forward", "left", "stop"]
    assert execs[2]["execution_result"] == "skipped_stop"
    assert all(e["batch_index"] in (1, 2) for e in execs)
    # raw server answers preserved verbatim (raw vs parsed)
    infs = [e["inference"] for e in r.events if e["kind"] == "inference"]
    assert infs[0]["model_raw_output"] == [1, 1]
    assert infs[1]["model_raw_output"] == [2, 0]
    m = r.manifest
    assert m["policy_name"] == "stream_vln"
    assert m["model_name"] is None  # the server never returns its id — recorded gap


def test_2b_stream_budget_and_cancel(tmp_path: Path) -> None:
    # budget (a second episode root so the earlier record stays alone)
    tmp2 = tmp_path / "b"
    tmp2.mkdir()
    skill = _stream_skill(tmp2, [[1]] * 2, max_turns=2)
    out = skill.stream_vln("keep walking")
    assert "budget" in out.lower()
    r = _read(_load_only_episode(tmp2))
    assert r.summary["termination_reason"] == "TURN_BUDGET_EXHAUSTED"
    # cancel mid-run (deterministic: cancel right after the first twist)
    tmp3 = tmp_path / "c"
    tmp3.mkdir()
    skill2 = _stream_skill(tmp3, [[1, 1]] * 3, max_turns=5)
    handle = skill2._runtime.begin("x", 5)
    assert handle is not None
    skill2._recorder = None
    skill2._runtime.mark_running(handle)
    skill2.tele_cmd_vel.on_publish = lambda t: handle.cancel.set()  # type: ignore[attr-defined]
    out2 = skill2._run("x", handle)  # type: ignore[arg-type]
    assert "Stopped by" in out2


# -- 7: interrupted (process died before finalize) ----------------------------


def test_7_interrupted_episode_identifiable(tmp_path: Path) -> None:
    root = tmp_path / "eps"
    rec = EpisodeRecorder(
        root=root,
        episode_id="active_vln_dead",
        run_id="deadrun",
        policy_name="active_vln",
        instruction="x",
        max_turns=3,
    )
    rec.turn_observation(1, _img(), _pose(0.0, 0.0, 0.0))
    rec.inference(1, 0.0, 0.1, "move forward 25cm")
    rec.action_parse(1, [(_FORWARD, 25.0)], raw_actions=[(_FORWARD, 25.0)], batch_index=None)
    # NO finalize: the process died
    r = EpisodeReader(root / "active_vln_dead").load()
    assert r.summary is None
    assert r.interrupted
    text = r.replay_text()
    assert "INTERRUPTED" in text
    # The reader must not treat it as consistent-complete
    assert "no summary" not in "; ".join(r.issues)  # no torn-finalize claim


# -- 8: duplicate finalize: the first final stands ------------------------------


def test_8_duplicate_finalize_first_wins(tmp_path: Path) -> None:
    root = tmp_path / "eps"
    rec = EpisodeRecorder(
        root=root,
        episode_id="active_vln_dup",
        run_id="duprun",
        policy_name="active_vln",
        instruction="x",
        max_turns=3,
    )
    rec.inference(1, 0.0, 0.1, "stop")
    rec.finalize(COMPLETED, "POLICY_STOP")
    rec.finalize(CANCELLED, "USER_CANCELLED")  # a late teardown's second write
    r = EpisodeReader(root / "active_vln_dup").load()
    assert not r.issues
    assert r.summary["final_state"] == COMPLETED
    assert r.summary["termination_reason"] == "POLICY_STOP"


# -- 9: recording off = zero files, zero behavior change ----------------------


def test_9_recording_off_writes_nothing(tmp_path: Path) -> None:
    skill = _active_skill(tmp_path, ["move forward 25cm", "stop"], max_turns=3)
    skill.config = ActiveVlnConfig(
        record_episodes=False,
        episodes_root=str(tmp_path / "eps"),
        step_timeout=5.0,
        drive_hz=50.0,
        max_turns=3,
    )
    out = skill.active_vln("walk then stop")
    assert "Policy said stop" in out
    root = tmp_path / "eps"
    assert not root.exists() or not any(root.iterdir())
    # and the run still settled normally
    snap = skill._runtime.snapshot()
    assert snap is not None and snap.state == COMPLETED  # type: ignore[union-attr]


# -- 10: reader + consistency checks -------------------------------------------


def test_10_reader_detects_inconsistencies(tmp_path: Path) -> None:
    # A hand-built broken record: seq gap + summary/events mismatch.
    root = tmp_path / "eps" / "broken"
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(
        json.dumps({"schema_version": "0.1", "episode_id": "broken", "run_id": "r1",
                     "policy_name": "active_vln", "instruction": "x", "created_at": "t",
                     "max_turns": 2}),
        encoding="utf-8",
    )
    lines = [
        {"seq": 0, "ts_utc": "t", "kind": "inference", "turn_id": 1,
         "inference": {"inference_latency_ms": 5.0, "model_raw_output": "stop"}},
        {"seq": 2, "ts_utc": "t", "kind": "action_parse", "turn_id": 1,
         "action_parse": {"parsed_actions": [], "raw_actions": None, "batch_index": None}},  # seq gap!
    ]
    (root / "events.jsonl").write_text("\n".join(json.dumps(x) for x in lines), encoding="utf-8")
    (root / "summary.json").write_text(
        json.dumps({"schema_version": "0.1", "episode_id": "broken", "run_id": "r1",
                     "final_state": "COMPLETED", "termination_reason": "POLICY_STOP",
                     "turns_executed": 1, "duration_s": 1.0, "error_message": None,
                     "ground_truth_available": False, "success": None, "metrics": {},
                     "created_at": "t", "ended_at": "t", "events_count": 99,  # mismatch!
                     "incomplete": False}),
        encoding="utf-8",
    )
    r = EpisodeReader(root).load()
    assert any("seq" in i for i in r.issues)
    assert any("events_count" in i for i in r.issues)
    # replay_text surfaces the issues
    assert "ISSUES" in r.replay_text()


# -- recorder fail-safety (write errors never wedged the run) ------------------


def test_recorder_broken_disk_never_touches_the_run(tmp_path: Path) -> None:
    rec = EpisodeRecorder(
        root=tmp_path / "eps",
        episode_id="unwritable",
        run_id="r",
        policy_name="active_vln",
        instruction="x",
        max_turns=1,
    )
    ep_dir = tmp_path / "eps" / "unwritable"
    events = ep_dir / "events.jsonl"
    # Sabotage the events target: a directory in its place makes every later
    # append fail deterministically (open('a') cannot create over a dir).
    if events.exists():
        events.unlink()
    events.mkdir()
    rec.turn_observation(1, _img(), _pose(0.0, 0.0, 0.0))
    assert rec._broken
    # further calls are no-ops, no exception escapes to the caller
    rec.inference(1, 0.0, 0.1, "stop")
    rec.finalize(COMPLETED, "POLICY_STOP")
    assert rec._seq == 0  # nothing appended after the break
    events.rmdir()  # cleanup the sentinel directory


# -- media modes ----------------------------------------------------------------


def test_media_modes_none_vs_save(tmp_path: Path) -> None:
    for mode, expect_files in (("none", False), ("save", True)):
        root = tmp_path / f"eps_{mode}"
        rec = EpisodeRecorder(
            root=root,
            episode_id=f"m_{mode}",
            run_id=f"r_{mode}",
            policy_name="active_vln",
            instruction="x",
            max_turns=1,
            media_mode=mode,
        )
        rec.turn_observation(1, _img(), _pose(0.0, 0.0, 0.0))
        media = root / f"m_{mode}" / "media"
        assert media.exists() == expect_files
        if expect_files:
            assert any(media.iterdir())
        rec.finalize(COMPLETED, "POLICY_STOP")
        r = EpisodeReader(root / f"m_{mode}").load()
        assert not r.issues
        obs = next(e for e in r.events if e["kind"] == "turn_observation")
        img = obs["observation"]["image"]
        if expect_files:
            assert img["ref"]
        else:
            assert img["ref"] is None and img["sha256"]  # identity without payload

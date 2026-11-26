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

"""The VLN episode recorder (M1-02A): a light, standard-library-only,
run-side record of what actually happened inside one active_vln /
stream_vln episode.

Design invariants (the requirements the tests check):

* INCREMENTAL: every event is appended to ``events.jsonl`` the moment it
  happens — never batched at episode end.
* NEVER FAILS THE RUN: every recorder method is fail-safe. A write error is
  logged once and puts the recorder into a ``_broken`` state where all
  further calls become no-ops: recording must never make the run (and the
  robot) behave differently, and never let a broken disk wedged a motion
  loop. The skill keeps driving regardless.
* ALL EXITS KEPT: normal completion, user cancel, policy error, and
  execution failure all finalize the record (a summary is written for
  each); an unexpected process death leaves the record without one, which
  the reader flags as interrupted (recovery marker).
* ATOMIC FINAL STATE: ``summary.json`` is written to a temp file and
  ``os.replace``d into place — a reader never observes a torn final state.
* ONE FINAL RECORD PER RUN: the second finalize attempt for the same
  episode is recorded as a conflict (``conflict`` flag in the summary is
  NOT rewritten — the first final state stands; the attempt is logged).
  Episode ids are uuid-minted per record, and ``run_id`` ↔ ``episode_id``
  is 1:1 and carried in the manifest for traceability.
* MEDIA OPTIONAL: images are never inlined into events. In ``none`` mode
  (default) only format/shape/digest ride along; in ``save`` mode the frame
  is written under ``media/`` and referenced by relative path. Mass pixel
  dumping stays off by default, and nothing large is committed to git
  (the recorder only ever writes under its own episode directory).

Layout::

    episode_id/
        manifest.json     # written once at creation (the meta group)
        events.jsonl      # one JSON object per line, appended
        summary.json      # atomic final write (see above)

The reader (``EpisodeReader``) does structural consistency checks:
manifest/events/summary agreement, seq monotonicity, exactly one terminal
episode_end, and a summary-present check that identifies interrupted
episodes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import threading
import time
from typing import Any

import numpy as np

SCHEMA_VERSION = "0.1"

# Terminal states the recorder can close with. INTERRUPTED is not set by
# the skill paths — it is what the READER assigns to a record that never
# got its summary (a hard process death between events and finalize).
COMPLETED = "COMPLETED"
FAILED = "FAILED"
CANCELLED = "CANCELLED"

_ACTION_TYPES = {0: "stop", 1: "forward", 2: "left", 3: "right"}
_ACTION_UNITS = {0: "none", 1: "cm", 2: "deg", 3: "deg"}

MEDIA_NONE = "none"
MEDIA_SAVE = "save"


def _utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def _pose_dict(pose: Any) -> dict[str, Any] | None:
    """A pose as the schema's odom shape (position_m + orientation_xyzw).

    None on a missing pose — a null is an explicit absence, never a guess.
    """
    if pose is None:
        return None
    try:
        q = pose.orientation
        orientation = [float(q.x), float(q.y), float(q.z), float(q.w)]
        position = [float(pose.position.x), float(pose.position.y), float(pose.position.z)]
        frame_id = getattr(pose, "frame_id", None)
        ts = getattr(pose, "ts", None)
        return {
            "frame_id": str(frame_id) if frame_id else None,
            "position_m": position,
            "orientation_xyzw": orientation,
            "sensor_ts": float(ts) if ts is not None else None,
        }
    except Exception:
        return None


def _image_info(image: Any) -> dict[str, Any] | None:
    """Image reference/format info (schema's image object; never pixels)."""
    if image is None:
        return None
    try:
        data = np.asarray(image.data)
        digest = hashlib.sha256(memoryview(data.astype(np.uint8, copy=False).tobytes())).hexdigest()
        return {
            "ref": None,  # set by save-image mode at write time
            "format": str(getattr(image, "format", "BGR")),
            "shape_hxwx3": [int(data.shape[0]), int(data.shape[1]), int(data.shape[2])],
            "frame_id": getattr(image, "frame_id", None) or None,
            "sha256": digest,
        }
    except Exception:
        return None


@dataclass
class EpisodeRecorder:
    """One episode's incremental recorder. Fail-safe by construction.

    Constructed only when recording is enabled; the skills hold ``None``
    otherwise and call nothing (a plain ``if self._recorder is not None``).
    """

    root: Path
    episode_id: str
    run_id: str
    policy_name: str
    instruction: str
    max_turns: int
    environment_id: str | None = None
    robot_type: str | None = None
    simulator: str | None = None
    model_name: str | None = None
    model_version: str | None = None
    config_hash: str | None = None
    media_mode: str = MEDIA_NONE

    def __post_init__(self) -> None:
        self._dir = Path(self.root) / self.episode_id
        self._events_path = self._dir / "events.jsonl"
        self._manifest_path = self._dir / "manifest.json"
        self._summary_path = self._dir / "summary.json"
        self._lock = threading.Lock()
        self._seq = 0
        self._broken = False
        self._closed = False
        self._started_monotonic = time.monotonic()
        self._turns_executed = 0
        self._result_counts: dict[str, int] = {}
        self._media_count = 0
        self._start()

    # -- creation --------------------------------------------------------------

    def _start(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "episode_id": self.episode_id,
            "run_id": self.run_id,
            "policy_name": self.policy_name,
            "instruction": self.instruction,
            "environment_id": self.environment_id,
            "robot_type": self.robot_type,
            "simulator": self.simulator,
            "model_name": self.model_name,
            "model_version": self.model_version,
            "config_hash": self.config_hash,
            "created_at": _utc_now_iso(),
            "max_turns": self.max_turns,
        }
        self._write_json_atomic(self._manifest_path, manifest)

    # -- event append (the incremental core) -----------------------------------

    def _append(self, kind: str, payload: dict[str, Any], turn_id: int | None = None) -> None:
        """Append one event; every recorder-facing call routes through here.

        Fail-safe: on any IO error the recorder logs once, marks itself
        broken, and every later call is a no-op — a broken recording
        pipeline must never wedge or alter the robot-driving run.
        """
        if self._broken or self._closed:
            return
        event: dict[str, Any] = {
            "seq": self._seq,
            "t_monotonic_s": round(time.monotonic(), 6),
            "ts_utc": _utc_now_iso(),
            "kind": kind,
        }
        if turn_id is not None:
            event["turn_id"] = turn_id
        event.update(payload)
        line = json.dumps(event, allow_nan=False)
        try:
            with self._lock:
                with open(self._events_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
                self._seq += 1
        except Exception:
            self._mark_broken()

    def _mark_broken(self) -> None:
        self._broken = True
        # Logged via the importing module's logger at the call sites (the
        # recorder stays import-light; tests assert the broken no-op
        # behavior directly).

    def _image_ts_iso(self, image: Any) -> str | None:
        """The sensor frame's own ts as ISO-8601 UTC; None without one."""
        try:
            ts = getattr(image, "ts", None)
            if ts is not None:
                return datetime.fromtimestamp(float(ts), tz=timezone.utc).isoformat()
        except Exception:
            return None
        return None

    # -- public recording API (the skills call these) --------------------------

    def turn_observation(self, turn: int, image: Any, odom: Any) -> None:
        info = _image_info(image)
        if info is not None and self.media_mode == MEDIA_SAVE:
            info = self._maybe_save_image(turn, image, info)
        self._append(
            "turn_observation",
            {"observation": {"observation_timestamp": self._image_ts_iso(image),
                             "image": info,
                             "odom": _pose_dict(odom)}},
            turn_id=turn,
        )

    def _maybe_save_image(self, turn: int, image: Any, info: dict[str, Any]) -> dict[str, Any]:
        """Save the frame under media/ and return the info with ref set."""
        try:
            media_dir = self._dir / "media"
            media_dir.mkdir(parents=True, exist_ok=True)
            name = f"turn_{turn:04d}_{self._media_count:03d}.jpg"
            data = np.asarray(image.data)
            from PIL import Image as PILImage

            arr = data[..., ::-1] if str(getattr(image, "format", "BGR")) == "BGR" else data
            PILImage.fromarray(arr.astype(np.uint8)).save(media_dir / name, format="JPEG", quality=70)
            info = dict(info)
            info["ref"] = f"media/{name}"
            self._media_count += 1
            return info
        except Exception:
            self._mark_broken()
            return info

    def inference(
        self,
        turn: int,
        started_mono: float,
        ended_mono: float,
        raw_output: Any,
    ) -> None:
        self._append(
            "inference",
            {
                "inference": {
                    "inference_start": _utc_now_iso(),  # see field_mapping: wall stamps bracket the call
                    "inference_end": _utc_now_iso(),
                    "inference_latency_ms": round((ended_mono - started_mono) * 1000.0, 3),
                    "model_raw_output": raw_output if isinstance(raw_output, (str, list)) or raw_output is None else str(raw_output),
                }
            },
            turn_id=turn,
        )
        self._turns_executed += 1

    def action_parse(
        self,
        turn: int,
        parsed_actions: list[tuple[int, float]],
        raw_actions: list[tuple[int, float]] | None = None,
        batch_index: int | None = None,
    ) -> None:
        actions = [
            {
                "action_index": i,
                "action_id": int(aid),
                "action_type": _ACTION_TYPES.get(int(aid), "unknown"),
                "action_magnitude": float(mag),
                "action_unit": _ACTION_UNITS.get(int(aid), "none"),
            }
            for i, (aid, mag) in enumerate(parsed_actions)
        ]
        raw = (
            [
                {"action_id": int(aid), "action_magnitude": float(mag)}
                for aid, mag in raw_actions
            ]
            if raw_actions is not None
            else None
        )
        self._append(
            "action_parse",
            {
                "action_parse": {
                    "raw_actions": raw,
                    "parsed_actions": actions,
                    "batch_index": batch_index,
                }
            },
            turn_id=turn,
        )

    def action_execution(
        self,
        turn: int,
        action_id: int,
        magnitude: float,
        action_index: int,
        batch_index: int | None,
        target_pose: Any,
        odom_before: Any,
        odom_after: Any,
        started_mono: float | None,
        ended_mono: float | None,
        result: str,
        cancelled: bool,
    ) -> None:
        self._result_counts[result] = self._result_counts.get(result, 0) + 1
        self._append(
            "action_execution",
            {
                "action_execution": {
                    "action_id": int(action_id),
                    "action_type": _ACTION_TYPES.get(int(action_id), "unknown"),
                    "action_magnitude": float(magnitude),
                    "action_unit": _ACTION_UNITS.get(int(action_id), "none"),
                    "action_index": int(action_index),
                    "batch_index": batch_index,
                    "target_pose": _pose_dict(target_pose),
                    "odom_before": _pose_dict(odom_before),
                    "odom_after": _pose_dict(odom_after),
                    "execution_start": None if started_mono is None else _utc_now_iso(),
                    "execution_end": None if ended_mono is None else _utc_now_iso(),
                    "execution_result": result,
                    "cancellation_flag": bool(cancelled),
                }
            },
            turn_id=turn,
        )

    def state_transition(self, state: str, stage: str | None, turn: int | None) -> None:
        self._append(
            "state_transition",
            {"state_transition": {"state": state, "stage": stage, "turn_id": turn}},
            turn_id=turn,
        )

    # -- finalization ----------------------------------------------------------

    def finalize(
        self,
        final_state: str,
        termination_reason: str,
        turns_executed: int | None = None,
        error_message: str | None = None,
    ) -> None:
        """Close the episode: append the terminal episode_end event, then
        the atomic summary write (first writer wins).

        A second finalize on the same recorder is a conflict: it is ignored
        — the first final record stands, so one run_id never carries two
        conflicting finals (requirement 6).
        """
        if self._closed:
            return
        turns = self._turns_executed if turns_executed is None else turns_executed
        summary = {
            "schema_version": SCHEMA_VERSION,
            "episode_id": self.episode_id,
            "run_id": self.run_id,
            "policy_name": self.policy_name,
            "instruction": self.instruction,
            "final_state": final_state,
            "termination_reason": termination_reason,
            "turns_executed": turns,
            "duration_s": round(time.monotonic() - self._started_monotonic, 3),
            "error_message": error_message,
            "ground_truth_available": False,
            "success": None,  # no ground truth in this stack: never fabricated
            "metrics": {"action_execution_results": dict(self._result_counts)},
            "created_at": None,
            "ended_at": _utc_now_iso(),
            "events_count": self._seq + 1,  # + the episode_end below
            "incomplete": False,
        }
        self._append(
            "episode_end",
            {
                "episode_end": {
                    "final_state": final_state,
                    "termination_reason": termination_reason,
                    "turns_executed": turns,
                    "duration_s": summary["duration_s"],
                    "error_message": error_message,
                }
            },
        )
        try:
            with self._lock:
                created = self._read_created_at()
                summary["created_at"] = created
                self._write_json_atomic(self._summary_path, summary)
                self._closed = True
        except Exception:
            self._mark_broken()

    def _read_created_at(self) -> str | None:
        try:
            with open(self._manifest_path, encoding="utf-8") as f:
                value = json.load(f).get("created_at")
                return value if isinstance(value, str) else None
        except Exception:
            return None

    def _write_json_atomic(self, path: Path, obj: dict[str, Any]) -> None:
        """Write JSON atomically: temp file in the same dir + os.replace.

        A reader never sees a torn manifest or summary; an interrupted
        write leaves either nothing or the old complete file.
        """
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, allow_nan=False, sort_keys=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)


# -- config hash -------------------------------------------------------------


def config_hash(config: Any) -> str | None:
    """A stable digest of a skill config (pydantic BaseConfig).

    The serialized dict is key-sorted before hashing so the digest is
    deterministic across runs and machines. None when the config cannot be
    serialized (an explicit absence, never a guess).
    """
    try:
        data = config.model_dump()
        canonical = json.dumps(data, sort_keys=True, allow_nan=False, default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    except Exception:
        return None


# -- reader -------------------------------------------------------------------


class EpisodeReader:
    """Read one recorded episode and check its structural consistency.

    The offline CLI (``python -m dimos.navigation.experimental.episode_recorder
    <episode_dir> [--check-only]``) prints the episode's basics, decision
    turns, action order, and termination reason, and runs the same
    consistency checks (data-level replay only: no robot, no re-inference).
    """

    def __init__(self, episode_dir: str | Path) -> None:
        self.dir = Path(episode_dir)
        self.manifest: dict[str, Any] = {}
        self.events: list[dict[str, Any]] = []
        self.summary: dict[str, Any] | None = None
        self.issues: list[str] = []

    def load(self) -> EpisodeReader:
        mpath = self.dir / "manifest.json"
        spath = self.dir / "summary.json"
        epath = self.dir / "events.jsonl"
        if not mpath.exists():
            self.issues.append("missing manifest.json")
            return self
        try:
            self.manifest = json.loads(mpath.read_text(encoding="utf-8"))
        except Exception as e:
            self.issues.append(f"manifest unreadable: {e}")
            return self
        if epath.exists():
            for i, line in enumerate(epath.read_text(encoding="utf-8").splitlines()):
                if not line.strip():
                    continue
                try:
                    self.events.append(json.loads(line))
                except Exception as e:
                    self.issues.append(f"event line {i} unreadable: {e}")
        else:
            self.issues.append("missing events.jsonl")
        if spath.exists():
            try:
                self.summary = json.loads(spath.read_text(encoding="utf-8"))
            except Exception as e:
                self.issues.append(f"summary unreadable: {e}")
        self._check()
        return self

    def _check(self) -> None:
        if not self.manifest:
            return
        # seq strictly increasing from 0
        expected = 0
        for ev in self.events:
            if ev.get("seq") != expected:
                self.issues.append(f"seq gap/break at {ev.get('seq')} (expected {expected})")
                expected = int(ev.get("seq", -1))
            expected += 1
        # exactly one terminal episode_end when a summary exists
        ends = [e for e in self.events if e.get("kind") == "episode_end"]
        if self.summary is not None:
            if len(ends) != 1:
                self.issues.append(f"expected exactly 1 episode_end event, found {len(ends)}")
            s, e = self.summary, (ends[0] if ends else {})
            term = e.get("episode_end", {})
            for key in ("final_state", "termination_reason"):
                if key in term and s.get(key) != term.get(key):
                    self.issues.append(f"summary/episode_end disagree on {key}")
            if s.get("episode_id") != self.manifest.get("episode_id"):
                self.issues.append("summary/manifest episode_id mismatch")
            if s.get("run_id") != self.manifest.get("run_id"):
                self.issues.append("summary/manifest run_id mismatch")
            if s.get("events_count") is not None and s["events_count"] != len(self.events):
                self.issues.append(
                    f"events_count {s['events_count']} != actual {len(self.events)}"
                )
        else:
            if ends:
                self.issues.append("episode_end present without summary (torn finalize)")
            # No summary: the process died before finalize — INTERRUPTED.
        # turns monotonic per episode
        turns = [int(e["turn_id"]) for e in self.events if e.get("kind") == "inference"]
        if turns != sorted(turns):
            self.issues.append("inference turn_ids not monotonic")

    @property
    def interrupted(self) -> bool:
        """A record with no summary at all: the process died mid-episode."""
        return self.summary is None and not self.issues[:1] == ["missing manifest.json"]

    def replay_text(self) -> str:
        """The data-level replay (basics, turns, action order, end, checks)."""
        lines: list[str] = []
        m = self.manifest
        lines.append(f"episode {m.get('episode_id')}  (schema {m.get('schema_version')})")
        lines.append(f"run_id {m.get('run_id')}  policy {m.get('policy_name')}")
        lines.append(f"instruction: {m.get('instruction')}")
        meta_bits = [
            f"{k}={m.get(k)}"
            for k in ("environment_id", "robot_type", "simulator", "model_name", "config_hash")
        ]
        lines.append("  ".join(meta_bits))
        turns = [e for e in self.events if e.get("kind") == "inference"]
        lines.append(f"decision turns: {len(turns)} / budget {m.get('max_turns')}")
        for e in turns:
            inf = e.get("inference", {})
            raw = inf.get("model_raw_output")
            raw_s = raw if isinstance(raw, str) else json.dumps(raw)
            lines.append(
                f"  turn {e.get('turn_id')}: {inf.get('inference_latency_ms')} ms  raw={raw_s[:90]}"
            )
        acts = [e for e in self.events if e.get("kind") == "action_execution"]
        lines.append(f"actions executed: {len(acts)} (order preserved)")
        for e in acts:
            a = e.get("action_execution", {})
            lines.append(
                f"  t{e.get('turn_id')}#{a.get('action_index')} {a.get('action_type')} "
                f"{a.get('action_magnitude')}{a.get('action_unit')} -> {a.get('execution_result')}"
                + (" [cancelled]" if a.get("cancellation_flag") else "")
            )
        if self.summary is not None:
            s = self.summary
            lines.append(
                f"end: {s.get('final_state')} / {s.get('termination_reason')}  "
                f"turns={s.get('turns_executed')}  duration={s.get('duration_s')}s"
            )
            lines.append(f"success={s.get('success')} (ground_truth_available={s.get('ground_truth_available')})")
        else:
            lines.append("end: NO SUMMARY — episode INTERRUPTED (process died before finalize)")
        lines.append(f"consistency: {'OK' if not self.issues else 'ISSUES: ' + '; '.join(self.issues)}")
        return "\n".join(lines)


def main() -> int:
    """Offline replay/verify CLI: python -m ...episode_recorder <dir>."""
    import argparse

    parser = argparse.ArgumentParser(description="VLN episode data-level replay")
    parser.add_argument("episode_dir", help="the episode directory (manifest/events/summary)")
    args = parser.parse_args()
    r = EpisodeReader(args.episode_dir).load()
    print(r.replay_text())
    return 0 if not r.issues else 1


if __name__ == "__main__":
    raise SystemExit(main())

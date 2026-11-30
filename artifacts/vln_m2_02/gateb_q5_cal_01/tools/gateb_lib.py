"""VLN-M2-02-SIM-VALIDATION (Gate B) — shared harness library.

Runs the REAL DimOS MuJoCo sim stack at code SHA 3a384bd (the reviewed
round-3 head), drives the REAL VLN skills through the REAL MCP server, and
records state transitions, velocity commands and odometry with timestamps.

Isolation from the already-running sim stack:
  * a private zenoh discovery bus (--zenoh-scout-addr) so the two stacks never
    discover each other (GlobalConfig documents this as the parallel-session
    mechanism),
  * a private stream namespace (--zenoh-domain),
  * a distinct MCP port.
No code in the repository is modified; this file lives under the untracked
artifacts tree.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

WS = Path("/home/zjf/workspace/dimos_ws")
REPO = WS / "dimos"
DIMOS = REPO / ".venv/bin/dimos"
EVID = WS / "artifacts/vln_m2_02/gateb_q5_cal_01"
SCOUT = "224.0.0.230:7446"  # private multicast discovery bus (NOT zenoh's default)
MCP_PORT = 9991
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}


def utc() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat()


def apply_zenoh(scout: str, domain: str) -> None:
    """Point THIS process's transports at the isolated bus/namespace."""
    from dimos.core.global_config import global_config

    global_config.update(
        zenoh_scout_addr=scout,
        zenoh_domain=domain,
        zenoh_scouting=False,
        zenoh_multicast=True,
        zenoh_gossip=False,
    )


def repo_identity() -> dict[str, Any]:
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=WS,
                          capture_output=True, text=True).stdout.strip()
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=WS,
                           capture_output=True, text=True).stdout.strip()
    return {"head_sha": head, "tracked_dirty": dirty.splitlines() if dirty else []}


@dataclass
class Stack:
    policy: str
    tokens: list[str]
    run_dir: Path
    port: int = MCP_PORT
    scout: str = SCOUT
    domain: str = field(default_factory=lambda: f"gateb_{uuid.uuid4().hex[:8]}")
    proc: subprocess.Popen | None = None
    log_path: Path | None = None

    @property
    def mcp_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    def cmd(self) -> list[str]:
        return [
            str(DIMOS), "--simulation",
            "--zenoh-scout-addr", self.scout,
            "--zenoh-domain", self.domain,
            "run", "unitree-go2-agentic-vln",
            "--vln-policy", self.policy,
            "--disable", "agent",
            "--disable", "web-input",
            "--disable", "speak-skill",
            "--disable", "rerun-bridge-module",
            "--disable", "rerun-web-socket-server",
            "--mcpserver.port", str(self.port),
            *self.tokens,
        ]

    def start(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["MUJOCO_GL"] = "egl"
        libs = str(WS / "libs")
        env["LD_LIBRARY_PATH"] = libs + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
        env["PYTHONUNBUFFERED"] = "1"
        # The running stack uses ~/.local/share/dimos (unset VIRTUAL_ENV);
        # with VIRTUAL_ENV set get_data_dir() picks an empty venv dir and
        # tries to clone the upstream repo (fails on this network).
        env.pop("VIRTUAL_ENV", None)
        self.log_path = self.run_dir / "stack.log"
        self._log_fh = open(self.log_path, "w")
        self.proc = subprocess.Popen(
            self.cmd(), cwd=REPO, env=env, stdout=self._log_fh,
            stderr=subprocess.STDOUT, start_new_session=True,
        )
        (self.run_dir / "stack_meta.json").write_text(json.dumps({
            "policy": self.policy,
            "argv": self.cmd(),
            "pid": self.proc.pid,
            "pgid": os.getpgid(self.proc.pid),
            "mcp_url": self.mcp_url,
            "scout_addr": self.scout,
            "zenoh_domain": self.domain,
            "repo": repo_identity(),
            "started": utc(),
            "stack_log": str(self.log_path),
        }, indent=2) + "\n")

    def wait_ready(self, timeout: float = 300.0) -> bool:
        from dimos.agents.mcp.mcp_adapter import McpAdapter

        return McpAdapter(self.mcp_url, timeout=15).wait_for_ready(timeout=timeout)

    def wait_alive(self, timeout: float = 300.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc is not None and self.proc.poll() is not None:
                return False
            try:
                if self.wait_ready(timeout=2.0):
                    return True
            except Exception:
                pass
            time.sleep(2.0)
        return False

    def runtime_log_dir(self, timeout: float = 30.0) -> Path | None:
        """The run registry entry for OUR mcp_url -> its structured log dir."""
        from dimos.core.run_registry import list_runs

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for entry in list_runs(alive_only=True):
                if entry.mcp_url == self.mcp_url and entry.log_dir:
                    return Path(entry.log_dir)
            time.sleep(1.0)
        return None

    def stop(self, timeout: float = 60.0) -> dict[str, Any]:
        info: dict[str, Any] = {"pid": None, "pgid": None, "signals": []}
        if self.proc is None:
            return info
        try:
            pgid = os.getpgid(self.proc.pid)
        except ProcessLookupError:
            info["exit_code"] = self.proc.returncode
            info["stopped"] = utc()
            return info
        info["pid"], info["pgid"] = self.proc.pid, pgid
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGKILL):
            if self.proc.poll() is not None:
                break
            try:
                os.killpg(pgid, sig)
                info["signals"].append(sig.name)
            except ProcessLookupError:
                break
            try:
                self.proc.wait(timeout=timeout if sig != signal.SIGKILL else 15)
            except subprocess.TimeoutExpired:
                continue
        rc = self.proc.wait(timeout=10) if self.proc.poll() is None else self.proc.returncode
        info["exit_code"] = rc
        group_alive = subprocess.run(["pgrep", "-g", str(pgid)],
                                     capture_output=True, text=True).stdout.strip()
        info["group_alive_after"] = group_alive.split() if group_alive else []
        info["stopped"] = utc()
        try:
            self._log_fh.close()
        except Exception:
            pass
        (self.run_dir / "stack_stop.json").write_text(json.dumps(info, indent=2) + "\n")
        return info


class Recorder:
    def __init__(self) -> None:
        self.tele: list[dict[str, float]] = []
        self.cmd: list[dict[str, float]] = []
        self.odom: list[dict[str, float]] = []
        self.t0 = time.time()

    def on_tele(self, twist: Any) -> None:
        self.tele.append({"t": time.time(), "v": float(twist.linear.x),
                          "w": float(twist.angular.z)})

    def on_cmd(self, twist: Any) -> None:
        self.cmd.append({"t": time.time(), "v": float(twist.linear.x),
                         "w": float(twist.angular.z)})

    def on_odom(self, pose: Any) -> None:
        yaw = math.degrees(pose.orientation.to_euler().yaw)
        self.odom.append({"t": time.time(), "x": float(pose.position.x),
                          "y": float(pose.position.y), "yaw_deg": yaw})


def _last_nonzero(trace: list[dict[str, float]], t_max: float | None = None) -> float | None:
    for rec in reversed(trace):
        if t_max is not None and rec["t"] > t_max:
            continue
        if abs(rec.get("v", 0.0)) > 1e-9 or abs(rec.get("w", 0.0)) > 1e-9:
            return rec["t"]
    return None


def _pose_at(trace: list[dict[str, float]], t: float) -> dict[str, float] | None:
    best = None
    for rec in trace:
        if rec["t"] <= t + 1e-6:
            best = rec
        else:
            break
    return best


def run_episode(
    stack: Stack,
    tool: str,
    instruction: str,
    out: Path,
    stop_tool: str | None = None,
    stop_after: float | None = None,
    poll: float = 0.2,
    settle: float = 3.0,
    tool_timeout: float = 600.0,
    hard_seconds: float = 180.0,
    status_poll: bool = True,
) -> dict[str, Any]:
    """Drive one REAL episode and record the full evidence."""
    from dimos.agents.mcp.mcp_adapter import McpAdapter
    from dimos.core.transport_factory import make_transport
    from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
    from dimos.msgs.geometry_msgs.Twist import Twist

    out.mkdir(parents=True, exist_ok=True)
    rec = Recorder()
    tele_t = make_transport("tele_cmd_vel", Twist)
    cmd_t = make_transport("cmd_vel", Twist)
    odom_t = make_transport("odom", PoseStamped)
    adapter = McpAdapter(stack.mcp_url, timeout=int(tool_timeout))
    status_adapter = McpAdapter(stack.mcp_url, timeout=10)
    timeline: list[dict[str, Any]] = []
    stop: dict[str, Any] = {}
    errors: list[str] = []

    def poll_status() -> dict[str, Any] | None:
        try:
            raw = status_adapter.call_tool_text("get_vln_task_status", {})
            return json.loads(raw)
        except Exception as exc:  # transient during start
            errors.append(f"status: {type(exc).__name__}: {exc}")
            return None

    with tele_t, cmd_t, odom_t:
        tele_t.subscribe(rec.on_tele)
        cmd_t.subscribe(rec.on_cmd)
        odom_t.subscribe(rec.on_odom)
        t_start = time.time()
        while not rec.odom and time.time() - t_start < 30.0:
            time.sleep(0.05)
        odom_ready = bool(rec.odom)
        pose_before = dict(rec.odom[-1]) if rec.odom else None

        result: dict[str, Any] = {}

        def call_tool() -> None:
            t0 = time.time()
            try:
                result["text"] = adapter.call_tool_text(tool, {"instruction": instruction})
                result["returned_at"] = time.time()
                result["ok"] = True
            except Exception as exc:
                result["text"] = f"ERROR {type(exc).__name__}: {exc}"
                result["returned_at"] = time.time()
                result["ok"] = False

        t_call = time.time()
        worker = threading.Thread(target=call_tool, daemon=True)
        worker.start()

        run_id: str | None = None
        last: dict[str, Any] | None = None
        stop_requested_at: float | None = None
        stop_returned_at: float | None = None
        stop_output: str | None = None
        next_poll = 0.0
        seen: set[tuple] = set()
        while time.time() - t_call < hard_seconds:
            now = time.time()
            if status_poll and now >= next_poll:
                next_poll = now + poll
                snap = poll_status()
                if snap and "run_id" in snap:
                    run_id = snap["run_id"]
                    key = (snap.get("state"), snap.get("current_stage"),
                           snap.get("current_turn"),
                           (snap.get("last_feedback") or {}).get("recommended_disposition"),
                           snap.get("termination_reason"))
                    if key not in seen:
                        seen.add(key)
                        timeline.append({"t": now, **{k: snap.get(k) for k in (
                            "run_id", "state", "current_stage", "current_turn",
                            "termination_reason", "error_message")},
                            "disposition": (snap.get("last_feedback") or {}).get(
                                "recommended_disposition")})
                    last = snap
            if (stop_after is not None and stop_tool and stop_requested_at is None
                    and now - t_call >= stop_after):
                stop_requested_at = time.time()
                try:
                    stop_output = status_adapter.call_tool_text(stop_tool, {})
                except Exception as exc:
                    stop_output = f"ERROR {type(exc).__name__}: {exc}"
                stop_returned_at = time.time()
            terminal = last is not None and last.get("state") in TERMINAL
            if terminal and not worker.is_alive():
                break
            if not worker.is_alive() and result.get("returned_at"):
                # tool returned; the terminal snapshot may still trail it
                if last is not None and last.get("state") in TERMINAL:
                    break
                if time.time() - result["returned_at"] > 2.0:
                    break
            time.sleep(0.02)

        settle_until = time.time() + settle
        while time.time() < settle_until:
            now = time.time()
            if status_poll and now >= next_poll:
                next_poll = now + poll
                snap = poll_status()
                if snap and "run_id" in snap:
                    last = snap
                    run_id = run_id or snap["run_id"]
            time.sleep(0.02)
        worker.join(timeout=5.0)

        if run_id:
            try:
                last = json.loads(status_adapter.call_tool_text(
                    "get_vln_task_status", {"run_id": run_id}))
            except Exception as exc:
                errors.append(f"final status: {type(exc).__name__}: {exc}")

    t_end = time.time()
    final = last or {}
    finished_at = final.get("finished_at")
    terminal_ts = float(finished_at) if finished_at else None
    pose_after = dict(rec.odom[-1]) if rec.odom else None

    # --- B7 metrics -----------------------------------------------------------------
    post_tele = [s for s in rec.tele if terminal_ts is not None and s["t"] > terminal_ts + 0.01]
    post_cmd = [s for s in rec.cmd if terminal_ts is not None and s["t"] > terminal_ts + 0.01]
    last_nonzero_tele = _last_nonzero(rec.tele)
    last_nonzero_before_terminal = _last_nonzero(rec.tele, terminal_ts) if terminal_ts else None
    zero_after = [s for s in rec.tele if terminal_ts is not None
                  and s["t"] > terminal_ts and abs(s["v"]) <= 1e-6 and abs(s["w"]) <= 1e-6]
    pose_terminal = _pose_at(rec.odom, terminal_ts) if terminal_ts else None
    settle_pose = pose_after
    post_disp = None
    post_yaw = None
    if pose_terminal and settle_pose:
        post_disp = round(math.hypot(settle_pose["x"] - pose_terminal["x"],
                                     settle_pose["y"] - pose_terminal["y"]), 4)
        post_yaw = round(abs(settle_pose["yaw_deg"] - pose_terminal["yaw_deg"]), 2)
    stop_latency = (round(last_nonzero_tele - stop_requested_at, 3)
                    if stop_requested_at and last_nonzero_tele else None)
    max_post_v = max((abs(s["v"]) for s in post_tele), default=0.0)
    max_post_w = max((abs(s["w"]) for s in post_tele), default=0.0)

    metrics = {
        "terminal_state": final.get("state"),
        "termination_reason": final.get("termination_reason"),
        "error_message": final.get("error_message"),
        "finished_at": terminal_ts,
        "odom_ready": odom_ready,
        "last_nonzero_tele_cmd_vel_t": last_nonzero_tele,
        "last_nonzero_tele_cmd_vel_before_terminal": last_nonzero_before_terminal,
        "post_terminal_tele_samples": len(post_tele),
        "post_terminal_cmd_samples": len(post_cmd),
        "post_terminal_max_v": round(max_post_v, 6),
        "post_terminal_max_w": round(max_post_w, 6),
        "zero_velocity_after_terminal": len(zero_after) > 0,
        "post_terminal_odom_displacement_m": post_disp,
        "post_terminal_yaw_change_deg": post_yaw,
        "stop_requested_at": stop_requested_at,
        "stop_returned_at": stop_returned_at,
        "stop_to_last_nonzero_tele_s": stop_latency,
        "run_id_matches_feedback": (
            (final.get("last_feedback") or {}).get("run_id") == final.get("run_id")
            if final.get("last_feedback") else None),
    }
    episode = {
        "episode_id": out.name,
        "stack": {"policy": stack.policy, "domain": stack.domain,
                  "scout_addr": stack.scout, "mcp_url": stack.mcp_url,
                  "tokens": stack.tokens},
        "tool": tool,
        "instruction": instruction,
        "run_id": final.get("run_id") or run_id,
        "tool_output": result.get("text"),
        "tool_ok": result.get("ok"),
        "tool_returned_at": result.get("returned_at"),
        "started": t_call,
        "ended": t_end,
        "timeline": timeline,
        "final_snapshot": final,
        "stop": {"requested_at": stop_requested_at, "returned_at": stop_returned_at,
                 "tool": stop_tool, "output": stop_output},
        "odom_ready": odom_ready,
        "odom_before": pose_before,
        "odom_after": pose_after,
        "distance_m": (round(math.hypot(pose_after["x"] - pose_before["x"],
                                        pose_after["y"] - pose_before["y"]), 4)
                       if pose_before and pose_after else None),
        "metrics": metrics,
        "errors": errors[-20:],
        "traces": {"tele_cmd_vel": rec.tele, "cmd_vel": rec.cmd,
                   "odom": rec.odom[:: max(1, len(rec.odom) // 2000)]},
    }
    (out / "episode.json").write_text(json.dumps(episode, indent=2) + "\n")
    return episode
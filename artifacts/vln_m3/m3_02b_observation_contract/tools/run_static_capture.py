"""M3-02B: one static Isaac observation-capture session (no motion).

Starts the accepted C02 Isaac server in a subprocess, runs the no-arm capture
client against it, shuts the server down, and joins the captured envelopes to
the server's per-step records to recover the server-side camera capture
sequence (offline annotation; never part of the wire envelope).

Exit 0 only when every required check passes.  Never sends a nonzero velocity
command and never calls arm/renew/stop.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Any

TOOLS = Path(__file__).resolve().parent
WORKTREE = TOOLS.parents[3]
C02_TOOLS = WORKTREE / "artifacts/vln_m3/m3_01c_02_dimos_isaac/tools"
DIMOS_ROOT = WORKTREE / "dimos"
MODEL = Path("/home/zjf/.local/share/dimos/models/isaac_go2/"
             "isaac_velocity_flat_unitree_go2_rsl_rl")
ISAAC_PYTHON = "/home/zjf/miniforge3/envs/vln_isaac51/bin/python"
DIMOS_PYTHON = "/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python"

sys.path.insert(0, str(TOOLS))
import static_capture  # noqa: E402


def _wait_for(predicate: Any, timeout: float,
              interval: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()
            if line.strip()]


def join_camera_seq(envelopes: list[dict[str, Any]],
                    steps: list[dict[str, Any]]) -> dict[str, Any]:
    index = {}
    for step in steps:
        key = (round(float(step["camera_capture_wall_s"]), 6),
               round(float(step["camera_capture_sim_s"]), 9),
               step["camera_sha256"])
        index[key] = step
    joined = []
    unmatched = []
    for env in envelopes:
        key = (round(float(env["capture_wall_time_s"]), 6),
               round(float(env["capture_sim_time_s"]), 9),
               env["image_sha256"])
        step = index.get(key)
        if step is None:
            unmatched.append(env["envelope_id"])
            joined.append({**env, "server_camera_seq": None,
                           "server_step_index": None,
                           "join": "unmatched"})
            continue
        joined.append({
            **env,
            "server_camera_seq": step["camera_seq"],
            "server_step_index": step["step_index"],
            "server_commit_command_id": step.get("commit_command_id"),
            "join": "exact_capture_time_and_sha256",
        })
    return {"joined": joined, "unmatched": unmatched}


def join_server_observations(envelopes: list[dict[str, Any]],
                             server_obs: list[dict[str, Any]]) -> dict[str, Any]:
    by_seq = {int(r["seq"]): r for r in server_obs}
    mismatches = []
    for env in envelopes:
        rec = by_seq.get(int(env["observation_seq"]))
        if rec is None:
            mismatches.append({"seq": env["observation_seq"],
                               "reason": "missing_server_record"})
            continue
        checks = {
            "sha256": rec["rgb_sha256"] == env["image_sha256"],
            "sim": abs(float(rec["sim_time_s"])
                       - float(env["capture_sim_time_s"])) < 1e-9,
            "wall": abs(float(rec["wall_time_s"])
                        - float(env["capture_wall_time_s"])) < 1e-6,
            "fresh": bool(rec.get("fresh")) == bool(env["health_fresh"]),
        }
        if not all(checks.values()):
            mismatches.append({"seq": env["observation_seq"],
                               "checks": checks})
    return {"matched": len(envelopes) - len(mismatches),
            "mismatches": mismatches}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="m3-02b-static")
    parser.add_argument("--max-observations", type=int, default=40)
    parser.add_argument("--timeout-s", type=float, default=120.0)
    parser.add_argument("--save-frames", type=int, default=3)
    parser.add_argument("--startup-timeout-s", type=float, default=600.0)
    args = parser.parse_args()

    out = Path(args.out).resolve()
    if (out / "session.json").exists():
        raise SystemExit("output already contains session.json; use a fresh dir")
    server_dir = out / "server"
    client_dir = out / "client"
    server_dir.mkdir(parents=True, exist_ok=True)
    client_dir.mkdir(parents=True, exist_ok=True)
    endpoint_path = Path(f"/tmp/dimos_m3_02b_{os.getpid()}.sock")
    endpoint = f"unix://{endpoint_path}"
    env = dict(os.environ)
    env.update({
        "OMNI_KIT_ACCEPT_EULA": "YES",
        "ACCEPT_EULA": "Y",
        "CUDA_VISIBLE_DEVICES": "0",
        "PYTHONPATH": str(DIMOS_ROOT),
    })
    session: dict[str, Any] = {
        "task": "M3-02B-OBSERVATION-CONTRACT",
        "started_at": time.time(),
        "started_iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "endpoint": endpoint,
        "run_id": args.run_id,
        "max_observations": args.max_observations,
    }
    server_log = open(server_dir / "server.log", "w", encoding="utf-8")
    server = None
    failures: list[str] = []
    try:
        server = subprocess.Popen(
            [ISAAC_PYTHON, str(C02_TOOLS / "isaac_server.py"),
             "--checkpoint", str(MODEL / "checkpoint.pt"),
             "--policy", str(MODEL / "exported" / "policy.pt"),
             "--endpoint", endpoint, "--out", str(server_dir),
             "--allow-run", args.run_id, "--headless", "--enable_cameras",
             "--device", "cuda:0"],
            env=env, stdout=server_log, stderr=subprocess.STDOUT)
        session["server_pid"] = server.pid
        ready = _wait_for(
            lambda: endpoint_path.exists() or server.poll() is not None,
            timeout=args.startup_timeout_s)
        session["server_ready"] = bool(ready and endpoint_path.exists())
        if not endpoint_path.exists():
            failures.append(f"server_not_ready_rc={server.poll()}")
        else:
            summary = static_capture.capture(
                endpoint, client_dir,
                max_observations=args.max_observations,
                timeout_s=args.timeout_s,
                save_frames=args.save_frames)
            session["capture"] = summary
            if summary["status"] != "PASS":
                failures.append("capture_status_not_pass")
            if summary["commands_sent"] != 0 or \
                    summary["nonzero_commands_sent"] != 0:
                failures.append("client_sent_commands")
            if summary["armed"] or summary["renewed"] or summary["stopped"]:
                failures.append("client_used_command_lifecycle")
            if summary["frame_types_sent"] != ["hello"]:
                failures.append(
                    f"unexpected_frames_sent:{summary['frame_types_sent']}")
            if summary["envelopes_accepted"] != args.max_observations:
                failures.append("requested_observation_count_not_met")
    finally:
        if server is not None and server.poll() is None:
            server.send_signal(signal.SIGINT)
            try:
                session["server_exit"] = server.wait(timeout=90.0)
            except subprocess.TimeoutExpired:
                server.terminate()
                try:
                    session["server_exit"] = server.wait(timeout=15.0)
                except subprocess.TimeoutExpired:
                    server.kill()
                    session["server_exit"] = server.wait(timeout=15.0)
                    session["server_forced"] = True
        elif server is not None:
            session["server_exit"] = server.returncode
        else:
            session["server_exit"] = None
        server_log.close()
        session["socket_removed"] = not endpoint_path.exists()
        session["ended_at"] = time.time()
        session["duration_s"] = session["ended_at"] - session["started_at"]

    capture = session.get("capture")
    if capture:
        envelopes = _load_jsonl(client_dir / "envelopes.jsonl")
        steps_path = server_dir / "server_steps.jsonl"
        obs_path = server_dir / "server_observations.jsonl"
        if steps_path.exists():
            joined = join_camera_seq(envelopes, _load_jsonl(steps_path))
            (client_dir / "camera_seq_join.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in joined["joined"]))
            session["camera_seq_join"] = {
                "total": len(joined["joined"]),
                "unmatched": len(joined["unmatched"]),
                "unmatched_ids": joined["unmatched"][:5],
            }
            if joined["unmatched"]:
                failures.append("camera_seq_join_unmatched")
        else:
            failures.append("server_steps_missing")
        if obs_path.exists():
            session["server_observation_join"] = join_server_observations(
                envelopes, _load_jsonl(obs_path))
            if session["server_observation_join"]["mismatches"]:
                failures.append("server_observation_mismatch")
        else:
            failures.append("server_observations_missing")
        for item in capture.get("color_checks", []):
            checks = item.get("checks", {})
            visible = {name: check for name, check in checks.items()
                       if check.get("visible")}
            if len(visible) < 2:
                failures.append(f"color_visibility_low:{item['observation_seq']}")
            for name, check in visible.items():
                if not check.get("dominant"):
                    failures.append(
                        f"color_order_mismatch:{item['observation_seq']}:{name}")
            negative = item.get("negative_swapped", {})
            for name in ("red", "blue"):
                check = negative.get(name, {})
                if check.get("visible") and check.get("dominant"):
                    failures.append(
                        f"negative_swap_not_detected:"
                        f"{item['observation_seq']}:{name}")
        if not capture.get("color_checks"):
            failures.append("no_color_checks")
        capture_ids = [
            env.get("capture_id") for env in envelopes
            if env.get("capture_id") is not None]
        if capture_ids and len(set(capture_ids)) != len(capture_ids):
            failures.append("duplicate_capture_identity_in_static_run")
        bad_wall = [
            env for env in envelopes
            if env["capture_wall_time_s"] > env["receipt_wall_time_s"] + 0.5]
        if bad_wall:
            failures.append("capture_time_after_receipt")
        if any(env["capture_seq"] is not None for env in envelopes):
            failures.append("fabricated_capture_seq")
        if any(env["server_publish_wall_time_s"] is not None for env in envelopes):
            failures.append("fabricated_publish_time")
    if session.get("server_exit") != 0:
        failures.append(f"server_exit_{session.get('server_exit')}")
    if not session.get("socket_removed"):
        failures.append("socket_not_removed")
    session["failures"] = failures
    session["status"] = "PASS" if not failures else "FAIL"
    (out / "session.json").write_text(json.dumps(session, indent=2) + "\n")
    print(json.dumps({k: session.get(k) for k in (
        "status", "failures", "server_ready", "server_exit",
        "socket_removed", "duration_s", "camera_seq_join",
        "server_observation_join")}, indent=2))
    return 0 if session["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())

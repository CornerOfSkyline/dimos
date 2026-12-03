"""M3-01C-02-REWORK-01 orchestrator: fresh authorized sessions per scenario.

Each scenario runs against its own Isaac server process and client process:
``campaign_a`` (motion + TTL expiry + lease expiry + cancel while moving),
``cancel_turn`` (cancel while turning) and ``disconnect`` (link loss while
moving).  The server process owns the only Kit/physics instance.  The
orchestrator never reports success when a session or the acceptance summary
fails.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import signal
import subprocess
import sys
import time

WORKTREE = pathlib.Path(__file__).resolve().parents[4]
DIMOS_ROOT = WORKTREE / "dimos"  # package root containing the dimos package
MODEL = pathlib.Path(
    "/home/zjf/.local/share/dimos/models/isaac_go2/"
    "isaac_velocity_flat_unitree_go2_rsl_rl")
ISAAC_PYTHON = "/home/zjf/miniforge3/envs/vln_isaac51/bin/python"
DIMOS_PYTHON = "/home/zjf/workspace/dimos_ws/dimos/.venv/bin/python"
TOOLS = pathlib.Path(__file__).resolve().parent
ACCEPTANCE = TOOLS.parent / "acceptance_config.json"


def wait_for(predicate, timeout: float, interval: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def run_session(mode: str, out: pathlib.Path, run_id: str,
                env: dict[str, str]) -> dict:
    session_dir = out / mode
    server_dir = session_dir / "server"
    client_dir = session_dir / "client"
    server_dir.mkdir(parents=True, exist_ok=True)
    client_dir.mkdir(parents=True, exist_ok=True)
    # Unix socket paths are capped near 108 bytes; the evidence directory is
    # deeper than that, so keep the transient endpoint in a short /tmp path.
    endpoint_path = pathlib.Path(
        f"/tmp/dimos_c02r1_{mode}_{os.getpid()}.sock")
    endpoint = f"unix://{endpoint_path}"
    session = {"mode": mode, "endpoint": endpoint,
               "started_at": time.time()}
    server_log = open(server_dir / "server.log", "w", encoding="utf-8")
    client_log = open(client_dir / "client.log", "w", encoding="utf-8")
    server = None
    client_return = None
    try:
        server = subprocess.Popen(
            [ISAAC_PYTHON, str(TOOLS / "isaac_server.py"),
             "--checkpoint", str(MODEL / "checkpoint.pt"),
             "--policy", str(MODEL / "exported" / "policy.pt"),
             "--endpoint", endpoint, "--out", str(server_dir),
             "--allow-run", run_id, "--headless", "--enable_cameras",
             "--device", "cuda:0"],
            env=env, stdout=server_log, stderr=subprocess.STDOUT)
        session["server_pid"] = server.pid
        ready = wait_for(
            lambda: endpoint_path.exists() or server.poll() is not None,
            timeout=600.0)
        session["server_ready"] = bool(ready and endpoint_path.exists())
        if not endpoint_path.exists():
            session["error"] = (
                f"Isaac server exited before the endpoint "
                f"(rc={server.poll()})")
        else:
            client = subprocess.run(
                [DIMOS_PYTHON, str(TOOLS / "dimos_client.py"),
                 "--endpoint", endpoint, "--out", str(client_dir),
                 "--run-id", run_id, "--mode", mode],
                env=env, stdout=client_log, stderr=subprocess.STDOUT,
                timeout=420)
            client_return = client.returncode
            session["client_exit"] = client.returncode
    except subprocess.TimeoutExpired:
        session["client_exit"] = None
        session["error"] = "client_timeout"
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
        client_log.close()
        session["socket_removed"] = not endpoint_path.exists()
        session["ended_at"] = time.time()
        session["duration_s"] = session["ended_at"] - session["started_at"]
        if client_return is not None:
            session["client_exit"] = client_return
    return session


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="r1")
    parser.add_argument("--modes", default="campaign_a,cancel_motion,cancel_turn,disconnect")
    args = parser.parse_args()
    out = pathlib.Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if (out / "campaign.json").exists():
        raise SystemExit(
            "output directory already contains campaign.json; use a fresh "
            "run directory so prior evidence is not overwritten")
    modes = [mode.strip() for mode in args.modes.split(",") if mode.strip()]
    env = dict(os.environ)
    env.update({
        "OMNI_KIT_ACCEPT_EULA": "YES",
        "ACCEPT_EULA": "Y",
        "CUDA_VISIBLE_DEVICES": "0",
        "PYTHONPATH": str(DIMOS_ROOT),
    })
    campaign = {"task": "M3-01C-02-REWORK-01",
                "started_at": time.time(), "modes": modes, "sessions": {}}
    for mode in modes:
        print(f"[orchestrator] session {mode}", flush=True)
        session = run_session(mode, out, f"{args.run_id}-{mode}", env)
        campaign["sessions"][mode] = session
        # Keep a live file in case a later session crashes hard.
        (out / "campaign.json").write_text(
            json.dumps(campaign, indent=2) + "\n")
    campaign["all_sessions_clean"] = all(
        session.get("client_exit") == 0
        and session.get("server_exit") == 0
        and session.get("socket_removed")
        for session in campaign["sessions"].values())
    campaign["ended_at"] = time.time()
    campaign["duration_s"] = campaign["ended_at"] - campaign["started_at"]
    (out / "campaign.json").write_text(json.dumps(campaign, indent=2) + "\n")
    summary = subprocess.run(
        [DIMOS_PYTHON, str(TOOLS / "summarize_run.py"), "--out", str(out),
         "--acceptance", str(ACCEPTANCE), "--summary", str(out / "summary.json")],
        env=env, capture_output=True, text=True, timeout=120)
    (out / "summary_stdout.log").write_text(summary.stdout + summary.stderr)
    campaign["summary_exit"] = summary.returncode
    campaign["acceptance_passed"] = (summary.returncode == 0)
    campaign["passed"] = bool(campaign["all_sessions_clean"]
                              and summary.returncode == 0)
    (out / "campaign.json").write_text(json.dumps(campaign, indent=2) + "\n")
    print(json.dumps(campaign, indent=2))
    return 0 if campaign["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())

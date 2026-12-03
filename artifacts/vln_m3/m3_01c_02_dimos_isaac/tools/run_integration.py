"""M3-01C-02 orchestrator: start the Isaac server, run the Dimos client.

Runs in the Dimos venv (no Isaac import). The Isaac-side process uses the
vln_isaac51 interpreter and owns the only Kit/physics instance.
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


def wait_for(predicate, timeout: float, interval: float = 0.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--run-id", default="r1")
    args = parser.parse_args()
    out = pathlib.Path(args.out).resolve()
    (out / "server").mkdir(parents=True, exist_ok=True)
    (out / "client").mkdir(parents=True, exist_ok=True)
    endpoint_path = out / "go2.sock"
    endpoint = f"unix://{endpoint_path}"
    env = dict(os.environ)
    env.update({
        "OMNI_KIT_ACCEPT_EULA": "YES",
        "ACCEPT_EULA": "Y",
        "CUDA_VISIBLE_DEVICES": "0",
        "PYTHONPATH": str(DIMOS_ROOT),
    })
    server_log = open(out / "server" / "server.log", "w", encoding="utf-8")
    client_log = open(out / "client" / "client.log", "w", encoding="utf-8")
    started = time.time()
    server = subprocess.Popen(
        [ISAAC_PYTHON,
         str(pathlib.Path(__file__).resolve().parent / "isaac_server.py"),
         "--checkpoint", str(MODEL / "checkpoint.pt"),
         "--policy", str(MODEL / "exported" / "policy.pt"),
         "--endpoint", endpoint, "--out", str(out / "server"),
         "--allow-run", args.run_id, "--headless", "--enable_cameras",
         "--device", "cuda:0"],
        env=env, stdout=server_log, stderr=subprocess.STDOUT)
    result = {"server_pid": server.pid, "endpoint": endpoint,
              "started_at": started}
    try:
        ready = wait_for(lambda: endpoint_path.exists() or server.poll() is not None,
                         timeout=600.0)
        result["server_ready"] = ready and endpoint_path.exists()
        if not endpoint_path.exists():
            raise SystemExit(
                f"Isaac server exited before the endpoint (rc={server.poll()})")
        client = subprocess.run(
            [DIMOS_PYTHON,
             str(pathlib.Path(__file__).resolve().parent / "dimos_client.py"),
             "--endpoint", endpoint, "--out", str(out / "client"),
             "--run-id", args.run_id],
            env=env, stdout=client_log, stderr=subprocess.STDOUT,
            timeout=300)
        result["client_exit"] = client.returncode
        if client.returncode != 0:
            raise SystemExit(f"Dimos client failed with {client.returncode}")
        server.send_signal(signal.SIGINT)
        try:
            result["server_exit"] = server.wait(timeout=30.0)
        except subprocess.TimeoutExpired:
            server.terminate()
            result["server_exit"] = server.wait(timeout=10.0)
            result["server_forced"] = True
    finally:
        if server.poll() is None:
            server.kill()
            server.wait(timeout=10.0)
        server_log.close()
        client_log.close()
        result["socket_removed"] = not endpoint_path.exists()
        result["ended_at"] = time.time()
        result["duration_s"] = result["ended_at"] - started
        (out / "orchestration.json").write_text(
            json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    return 0 if (result.get("client_exit") == 0
                 and result.get("server_exit") == 0
                 and result.get("socket_removed")) else 1


if __name__ == "__main__":
    sys.exit(main())

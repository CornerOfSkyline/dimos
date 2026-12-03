"""Summarize the C02 integration evidence for the execution report."""

from __future__ import annotations

import argparse
import json
import pathlib


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    args = parser.parse_args()
    run = pathlib.Path(args.run)
    client = json.loads((run / "client/client_record.json").read_text())
    server = json.loads((run / "server/server_record.json").read_text())
    orch = json.loads((run / "orchestration.json").read_text())
    rows = []
    for phase in client["phase_records"]:
        rows.append({
            "phase": phase["phase"],
            "command": phase["command"],
            "delta_x": round(phase["delta_pos"][0], 3),
            "delta_y": round(phase["delta_pos"][1], 3),
            "delta_yaw_wrapped": round(phase["delta_yaw_wrapped"], 3),
        })
    samples = []
    with open(run / "client/continuous.jsonl", encoding="utf-8") as handle:
        for line in handle:
            samples.append(json.loads(line))
    sim_wall = None
    if len(samples) >= 2:
        first, last = samples[0], samples[-1]
        wall = last["wall_ts"] - first["wall_ts"]
        sim = (last["sim_time_s"] or 0.0) - (first["sim_time_s"] or 0.0)
        if wall > 0:
            sim_wall = sim / wall
    summary = {
        "phases": rows,
        "stop": client["stop_metrics"],
        "camera_info": client["camera_info"],
        "continuous_samples": len(samples),
        "sim_wall_ratio": sim_wall,
        "video": client.get("video"),
        "frames": client.get("frames"),
        "server": server.get("backend"),
        "shutdown_errors": server.get("shutdown_errors"),
        "orchestration": orch,
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

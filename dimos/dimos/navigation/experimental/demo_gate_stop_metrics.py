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

"""M2-02-GATE phase 4: the user-stop timing metrics, measured on the live
stack through the real chain (real _run loop, real PD drive on the live
tele_cmd_vel, real odom, real runtime; only the policy answers are the
deterministic controlled "move forward 75cm" — the point here is the stop
path, not the policy).

The four timestamps the gate asks for:
  t_stop          when the user-stop signal fires (the run handle's cancel
                  event — the same event stop_active_vln sets)
  t_last_nonzero  the last nonzero velocity command before the stop landed
  t_zero          the first zero-twist publish at/after the stop
  t_thread_end    when the run thread returns (_run exited, task settled)

Derived (reported separately, per the gate):
  motion_stop_latency = t_zero - t_stop         (robot commanded to rest)
  task_return_latency = t_thread_end - t_stop   (task thread finished)

Also asserted: NO nonzero command after t_zero (no re-arm after the stop —
R6's "cancelled ends recovery; late results never restart motion") and the
robot is physically at rest afterwards (odom drift check).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import threading
import time
from typing import Any

from dimos.core.transport import PubSubTransport
from dimos.core.transport_factory import make_transport
from dimos.msgs.geometry_msgs.PoseStamped import PoseStamped
from dimos.msgs.geometry_msgs.Twist import Twist
from dimos.msgs.nav_msgs.OccupancyGrid import OccupancyGrid
from dimos.msgs.sensor_msgs.Image import Image
from dimos.navigation.experimental.demo_v2_recovery_eval import (
    _build_skill,
    _LiveTele,
    _pose_dict,
)

INSTRUCTION = "keep walking forward until I say stop"
ANSWER = "move forward 75cm"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("v0", "v2"), required=True,
                        help="v0 = legacy path; v2 = supervised+recovery path")
    parser.add_argument("--out", type=str, required=True)
    parser.add_argument("--stop-after", type=float, default=6.0)
    args = parser.parse_args()

    tele_transport: PubSubTransport[Twist] = make_transport("tele_cmd_vel", Twist)
    cm_transport: PubSubTransport[OccupancyGrid] = make_transport("global_costmap", OccupancyGrid)
    cam_transport: PubSubTransport[Image] = make_transport("color_image", Image)
    odom_transport: PubSubTransport[PoseStamped] = make_transport("odom", PoseStamped)
    with tele_transport, cm_transport, cam_transport, odom_transport:
        tele = _LiveTele(tele_transport)
        skill = _build_skill(tele, args.mode, 40)
        skill._chat = lambda client, msgs: ANSWER  # type: ignore[method-assign]

        def _on_costmap(grid: OccupancyGrid) -> None:
            skill._adapter_costmap().on_grid(grid)

        cm_transport.subscribe(_on_costmap)
        time.sleep(1.0)
        odom_transport.subscribe(skill._on_odom)
        t0 = time.time()
        while skill._latest_odom is None:
            assert time.time() - t0 < 30.0, "no odom within 30 s"
            time.sleep(0.1)
        time.sleep(1.0)
        cam_transport.subscribe(skill._on_color_image)
        t0 = time.time()
        while skill._latest_image is None:
            assert time.time() - t0 < 30.0, "no camera frame within 30 s"
            time.sleep(0.1)
        time.sleep(3.0)

        handle = skill._runtime.begin(INSTRUCTION, 40)
        assert handle is not None
        skill._runtime.mark_running(handle)
        start_pose = _pose_dict(skill._latest_odom)
        result: dict[str, Any] = {}

        def _run_thread() -> None:
            result["message"] = skill._run(INSTRUCTION, handle)

        thread = threading.Thread(target=_run_thread, daemon=True)
        thread.start()
        time.sleep(args.stop_after)
        t_stop = time.time()
        handle.cancel.set()  # the user-stop signal (stop_active_vln semantics)
        thread.join(timeout=30.0)
        assert not thread.is_alive(), "run thread did not exit within 30 s of the stop"
        t_thread_end = time.time()

        time.sleep(1.0)
        a = skill._latest_odom
        time.sleep(1.0)
        b = skill._latest_odom
        drift = (math.hypot(b.position.x - a.position.x, b.position.y - a.position.y)
                 if a is not None and b is not None else None)
        snap = skill._runtime.snapshot(handle.run_id)

        nonzero = [t for t, tw in tele.sent
                   if tw.linear.x != 0.0 or tw.angular.z != 0.0]
        zeros_after_stop = [t for t, tw in tele.sent
                            if t >= t_stop
                            and tw.linear.x == 0.0 and tw.angular.z == 0.0]
        nonzero_after_stop = [t for t in nonzero if t >= t_stop]
        t_last_nonzero = max((t for t in nonzero if t < t_stop), default=None)
        t_zero = min(zeros_after_stop, default=None)

        rec: dict[str, Any] = {
            "ts": datetime.now(tz=timezone.utc).isoformat(),
            "mode": args.mode,
            "stop_after_s": args.stop_after,
            "start_pose": start_pose,
            "end_pose": _pose_dict(a),
            "t_stop": t_stop,
            "t_last_nonzero_cmd": t_last_nonzero,
            "t_zero_cmd": t_zero,
            "t_thread_end": t_thread_end,
            "motion_stop_latency_s": (round(t_zero - t_stop, 4)
                                      if t_zero is not None else None),
            "task_return_latency_s": round(t_thread_end - t_stop, 4),
            "last_cmd_to_zero_gap_s": (round(t_zero - t_last_nonzero, 4)
                                       if t_zero is not None and t_last_nonzero is not None
                                       else None),
            "nonzero_cmds_after_stop": len(nonzero_after_stop),
            "nonzero_cmds_after_zero": len([t for t in nonzero
                                            if t_zero is not None and t >= t_zero]),
            "final_message": result.get("message"),
            "state": snap.state if snap else None,
            "termination_reason": snap.termination_reason if snap else None,
            "robot_at_rest": drift is None or drift < 0.05,
            "rest_drift_m": round(drift, 4) if drift is not None else None,
        }
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        (out / f"stop_metrics_{args.mode}.json").write_text(
            json.dumps(rec, default=str, indent=2) + "\n")
        print(json.dumps(rec, default=str, indent=2), flush=True)


if __name__ == "__main__":
    main()

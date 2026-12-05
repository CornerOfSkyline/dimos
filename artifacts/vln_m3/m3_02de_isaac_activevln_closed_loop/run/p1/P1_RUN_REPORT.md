# M3-02DE-P1 real Isaac + ActiveVLN closed loop
- Status: **CLOSED_LOOP_PASS / NAVIGATION_SUCCESS_NOT_ESTABLISHED**
- Run ID: `p1-closed-loop`
- Code head at run: `15b4a4873821bd1840d2b5f314dd097930f61bdd`
- Instruction: Walk forward toward the blue marker and stop.
- Model: `activevln` @ `unix:///tmp/dimos_p1_isaac.sock`; policy endpoint `http://localhost:8003/v1`
- Isaac server: PID 3182576, independent GPU0 instance, endpoint `unix:///tmp/dimos_p1_isaac.sock`
- Budget: 6 real model turns, max 6; actions 6
- Termination: **TURN_BUDGET_EXHAUSTED / TURN_BUDGET_EXHAUSTED**; model STOP emitted: **no**; navigation reached: **not established**
- Net measured displacement: **0.0806 m**; net yaw: **-2.01 deg**
- Post-run stop: armed=false, run_generation=0, last_observed_rest=true
## Per-turn model output
- turn 1: `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` → [('left', 45.0), ('left', 45.0), ('left', 15.0)]; latency 985.5 ms
- turn 2: `turn left 45 degrees, turn left 30 degrees, move forward 75cm` → [('left', 45.0), ('left', 30.0), ('forward', 75.0)]; latency 963.7 ms
- turn 3: `move forward 25cm, move forward 25cm, move forward 25cm` → [('forward', 25.0), ('forward', 25.0), ('forward', 25.0)]; latency 947.9 ms
- turn 4: `move forward 25cm, turn left 15 degrees, move forward 25cm` → [('forward', 25.0), ('left', 15.0), ('forward', 25.0)]; latency 909.1 ms
- turn 5: `turn right 15 degrees, turn right 45 degrees, turn right 15 degrees` → [('right', 15.0), ('right', 45.0), ('right', 15.0)]; latency 899.8 ms
- turn 6: `move forward 75cm, move forward 25cm, turn right 15 degrees` → [('forward', 75.0), ('forward', 25.0), ('right', 15.0)]; latency 934.2 ms

## Action outcomes
- 1: {'action_id': 2, 'action_type': 'left', 'magnitude': 45.0, 'unit': 'deg'} → **TIMEOUT** (`pd_drive: timeout`), start {'x': -0.04068145155906677, 'y': -0.022371696308255196, 'yaw_deg': 0.98817642083495}, end {'x': -0.040307026356458664, 'y': -0.022502807900309563, 'yaw_deg': 0.9773135814121641}, position_error=0.0004 m, heading_error=45.01 deg
- 2: {'action_id': 2, 'action_type': 'left', 'magnitude': 45.0, 'unit': 'deg'} → **TIMEOUT** (`pd_drive: timeout`), start {'x': -0.04027281701564789, 'y': -0.022522401064634323, 'yaw_deg': 0.9764186148520315}, end {'x': -0.04017532616853714, 'y': -0.022606724873185158, 'yaw_deg': 0.9745854303319866}, position_error=0.0001 m, heading_error=45.0 deg
- 3: {'action_id': 1, 'action_type': 'forward', 'magnitude': 25.0, 'unit': 'cm'} → **BLOCKED** (`pd_drive: stuck; consecutive blocked/timeout streak 3 >= 3 — recovery budget exceeded, report to brain`), start {'x': -0.040173206478357315, 'y': -0.02261330373585224, 'yaw_deg': 0.9746284739265596}, end {'x': -0.00493265688419342, 'y': -0.021009694784879684, 'yaw_deg': 0.8859147501572684}, position_error=0.2147 m, heading_error=None deg
- 4: {'action_id': 1, 'action_type': 'forward', 'magnitude': 25.0, 'unit': 'cm'} → **BLOCKED** (`pd_drive: stuck; consecutive blocked/timeout streak 4 >= 3 — recovery budget exceeded, report to brain`), start {'x': -0.002122679725289345, 'y': -0.023528682067990303, 'yaw_deg': 0.7161138346259889}, end {'x': 0.034097809344530106, 'y': -0.020939873531460762, 'yaw_deg': 0.2877428409336169}, position_error=0.2137 m, heading_error=None deg
- 5: {'action_id': 3, 'action_type': 'right', 'magnitude': 15.0, 'unit': 'deg'} → **TIMEOUT** (`pd_drive: timeout; consecutive blocked/timeout streak 5 >= 3 — recovery budget exceeded, report to brain`), start {'x': 0.03136689215898514, 'y': -0.018533624708652496, 'yaw_deg': 0.38080509430582027}, end {'x': 0.023714948445558548, 'y': -0.020205402746796608, 'yaw_deg': 0.4119748454655483}, position_error=0.0078 m, heading_error=-15.03 deg
- 6: {'action_id': 1, 'action_type': 'forward', 'magnitude': 75.0, 'unit': 'cm'} → **BLOCKED** (`pd_drive: stuck; consecutive blocked/timeout streak 6 >= 3 — recovery budget exceeded, report to brain`), start {'x': 0.02364998869597912, 'y': -0.02076384425163269, 'yaw_deg': 0.3870785694818968}, end {'x': 0.03973504155874252, 'y': -0.016292329877614975, 'yaw_deg': -1.0175311853558844}, position_error=0.7339 m, heading_error=None deg

All commands used the existing `tele_cmd_vel`/`cmd_vel` -> Isaac connection path. All six motion commands were accepted by the server, but no action reached `COMPLETED`; the measured motion is reported separately and not claimed as successful action completion.

## Evidence
- `demo1/run_record.json` (216 observations, 6 policy results, action feedback, stop status)
- `selected_frames.json` and `turn_frames/` (the six raw RGB/JPEG model inputs)
- `server_launch.log`, `demo1.log`, `post_run_status.json`

# task30_step500_greedy color probe

| case | baseline raw | task30 raw | same | actions | fwd | STOP | net rot | overshoot |
|---|---|---|---|---|---|---|---|---|
| t30_center_blue | `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees` | `move forward 25cm, turn left 45 degrees, turn left 15 degrees` | False | 3 | 25.0 | False | 60.0 | True |
| t30_left_blue | `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees` | `move forward 25cm, turn left 15 degrees, move forward 25cm` | False | 3 | 50.0 | False | 15.0 | False |
| t30_right_blue | `turn right 45 degrees, turn right 15 degrees, turn right 15 degrees` | `move forward 25cm, turn left 45 degrees, turn left 15 degrees` | False | 3 | 25.0 | False | 60.0 | False |
| t30_left_orange | `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` | `move forward 25cm, turn left 45 degrees, turn left 15 degrees` | False | 3 | 25.0 | False | 60.0 | True |

{
 "cases": 4,
 "forward_responses": 4,
 "stop_responses": 0,
 "pure_turn_responses": 0,
 "identical_to_baseline": 0,
 "net_rotation_changed": 4
}

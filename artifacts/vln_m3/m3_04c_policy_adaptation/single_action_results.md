# M3-04C single-action comparison

| case | target | baseline raw | single-action raw | count | compliant | fwd | STOP | net rot | overshoot |
|---|---|---|---|---|---|---|---|---|---|
| c_center_blue | blue | `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees` | `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees` | 3 | False | 0.0 | False | 75.0 | True |
| c_left_blue | blue | `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees` | `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees` | 3 | False | 0.0 | False | 75.0 | True |
| c_right_blue | blue | `turn right 45 degrees, turn right 15 degrees, turn right 15 degrees` | `turn right 45 degrees, turn right 15 degrees, turn right 15 degrees` | 3 | False | 0.0 | False | -75.0 | True |
| c_left_orange | orange | `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` | `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` | 3 | False | 0.0 | False | 105.0 | True |

New requests: 4 / 4; elapsed 4.0 s; deadline False.

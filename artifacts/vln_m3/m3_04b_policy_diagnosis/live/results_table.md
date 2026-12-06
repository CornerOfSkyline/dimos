# M3-04B-LIVE results

| case | frame h/FOV/yaw | target visible | raw response | net rot | fwd cm | STOP | ideal distance delta | overshoot |
|---|---|---|---|---|---|---|---|---|
| d1_v1_low_narrow | 0.49105/60.406/0 | True | `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees` | +75 | 0 | False | 0.0 | True |
| d1_v2_low_wide | 0.49105/90.000/0 | True | `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` | +105 | 0 | False | 0.0 | True |
| d1_v3_high_narrow | 1.25000/60.406/0 | True | `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` | +105 | 0 | False | 0.0 | True |
| d1_v4_high_wide | 1.25000/90.000/0 | True | `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` | +105 | 0 | False | 0.0 | True |
| d2_v1_dimos_preproc | 0.49105/60.406/0 | True | `turn left 15 degrees, turn left 45 degrees, turn left 15 degrees` | +75 | 0 | False | 0.0 | True |
| d3_v1_official_prompt | 0.49105/60.406/0 | True | `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees` | +75 | 0 | False | 0.0 | True |
| d4_v1_orange | 0.49105/60.406/0 | True | `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` | +105 | 0 | False | 0.0 | True |
| d4_v1_red | 0.49105/60.406/0 | True | `turn right 45 degrees, turn right 15 degrees, turn right 15 degrees` | -75 | 0 | False | 0.0 | True |
| d5_left | 0.49105/60.406/-20 | True | `turn left 45 degrees, turn left 15 degrees, turn left 15 degrees` | +75 | 0 | False | 0.0 | True |
| d5_right | 0.49105/60.406/20 | True | `turn right 45 degrees, turn right 15 degrees, turn right 15 degrees` | -75 | 0 | False | 0.0 | True |
| d6_v1_repeat | 0.49105/60.406/0 | True | `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` | +105 | 0 | False | 0.0 | True |
| d6_v4_repeat | 1.25000/90.000/0 | True | `turn left 45 degrees, turn left 45 degrees, turn left 15 degrees` | +105 | 0 | False | 0.0 | True |

All requests used fresh history, temperature 0.2, top_p 0.8, max_completion_tokens 512, no seed, no retries.

Requests: 12/12; elapsed 11.3 s; deadline hit False.

#!/usr/bin/env python3
"""Offline feasibility at the LIVE-02 blocked pose (real map, reference frame)."""
from __future__ import annotations
import json, math
from pathlib import Path
import numpy as np
import sys

ROOT = Path('/home/zjf/workspace/dimos_ws-m3-04e2-live')
sys.path.insert(0, str(ROOT / 'dimos'))
from dimos.navigation.experimental.active_vln.flash_motion import GridCollisionMap

MAP = ROOT / 'artifacts/vln_m3/m3_04e2_live02/isaac_service/map/collision_map_1.npz'
OUT = ROOT / 'artifacts/vln_m3/m3_04e2_live03/analysis'
POSE = {'x': 0.4256755896693508, 'y': 2.014565174843766,
        'yaw': -2.959035646330605}

with np.load(MAP) as data:
    grid = GridCollisionMap(data['obstacle'], data['support'],
                            tuple(float(v) for v in data['origin']),
                            float(data['resolution']),
                            tuple(float(v) for v in data['footprint']),
                            margin_m=0.01)

def pose(x, y, yaw):
    return {'x': round(x, 6), 'y': round(y, 6),
            'yaw_rad': round(yaw, 6),
            'yaw_deg': round(math.degrees(yaw), 4)}

def reason(start, end, yaw0, yaw1):
    return grid.swept_reason((start['x'], start['y']),
                             (end['x'], end['y']), yaw0, yaw1,
                             step_m=0.01)

start = pose(POSE['x'], POSE['y'], POSE['yaw'])
actions = []
for mag in (25.0, 50.0, 75.0):
    end = pose(POSE['x'] + mag / 100.0 * math.cos(POSE['yaw']),
               POSE['y'] + mag / 100.0 * math.sin(POSE['yaw']),
               POSE['yaw'])
    actions.append({'name': f'forward_{int(mag)}cm', 'kind': 'forward',
                    'magnitude': mag, 'unit': 'cm',
                    'start': start, 'end': end,
                    'reason': reason(start, end, POSE['yaw'], POSE['yaw'])})
for direction, sign in (('left', 1), ('right', -1)):
    for deg in (15, 30, 45):
        end_yaw = POSE['yaw'] + sign * math.radians(deg)
        end = pose(POSE['x'], POSE['y'], end_yaw)
        actions.append({'name': f'turn_{direction}_{deg}deg', 'kind': 'turn',
                        'magnitude': deg, 'unit': 'deg',
                        'start': start, 'end': end,
                        'reason': reason(start, end, POSE['yaw'], end_yaw)})

combos = []
for turn in actions:
    if turn['kind'] != 'turn' or turn['reason'] is not None:
        continue
    yaw1 = turn['end']['yaw_rad']
    for mag in (25.0, 50.0, 75.0):
        end = pose(POSE['x'] + mag / 100.0 * math.cos(yaw1),
                   POSE['y'] + mag / 100.0 * math.sin(yaw1), yaw1)
        combo_reason = reason(turn['end'], end, yaw1, yaw1)
        combos.append({
            'name': f"{turn['name']}+forward_{int(mag)}cm",
            'turn': turn['name'], 'forward_cm': mag,
            'start': start, 'end': end,
            'turn_reason': turn['reason'],
            'reason': combo_reason,
            'safe': combo_reason is None,
            'actions': [
                {'action_id': 2 if 'left' in turn['name'] else 3,
                 'action_type': 'left' if 'left' in turn['name'] else 'right',
                 'magnitude': turn['magnitude'], 'unit': 'deg'},
                {'action_id': 1, 'action_type': 'forward',
                 'magnitude': mag, 'unit': 'cm'},
            ],
        })

report = {
    'source_map': str(MAP),
    'map_sha256': __import__('hashlib').sha256(MAP.read_bytes()).hexdigest(),
    'blocked_pose_live02': start,
    'frame': 'REFERENCE_MAP_ASSISTED',
    'margin_m': grid.margin_m,
    'footprint': list(grid.footprint),
    'single_actions': actions,
    'safe_single_actions': [a['name'] for a in actions if a['reason'] is None],
    'blocked_single_actions': [a['name'] for a in actions if a['reason']],
    'turn_forward_combos': combos,
    'safe_combos': [c['name'] for c in combos if c['safe']],
    'blocked_combos': [c['name'] for c in combos if not c['safe']],
    'safe_recovery_exists': any(c['safe'] for c in combos),
}
(OUT / 'local_feasibility.json').write_text(json.dumps(report, indent=1))
print(json.dumps({k: report[k] for k in
                  ('safe_single_actions', 'blocked_single_actions',
                   'safe_combos', 'safe_recovery_exists')}, indent=1))

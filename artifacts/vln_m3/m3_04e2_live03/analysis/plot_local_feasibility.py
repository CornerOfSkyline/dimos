#!/usr/bin/env python3
from __future__ import annotations
import json, math
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon, FancyArrowPatch

ROOT = Path('/home/zjf/workspace/dimos_ws-m3-04e2-live')
OUT = ROOT / 'artifacts/vln_m3/m3_04e2_live03/analysis'
R = json.loads((OUT / 'local_feasibility.json').read_text())
with np.load(R['source_map']) as d:
    obstacle = d['obstacle'].astype(bool)
    support = d['support'].astype(bool)
    origin = tuple(float(v) for v in d['origin'])
    res = float(d['resolution'])
    footprint = tuple(float(v) for v in d['footprint'])

x0, y0 = origin
h, w = obstacle.shape
extent = [x0, x0 + w * res, y0, y0 + h * res]
fig, ax = plt.subplots(figsize=(12, 11), dpi=130)
ax.imshow(support, origin='lower', extent=extent, cmap='Greys',
          vmin=0, vmax=1, alpha=0.35)
masked = np.ma.masked_where(~obstacle, obstacle)
ax.imshow(masked, origin='lower', extent=extent, cmap='Reds',
          vmin=0, vmax=1, alpha=0.75)
pose = R['blocked_pose_live02']
ax.plot(pose['x'], pose['y'], 'o', color='#1565c0', ms=10, zorder=8)
# footprint
c, s = math.cos(pose['yaw_rad']), math.sin(pose['yaw_rad'])
corners = [(footprint[0], footprint[2]), (footprint[1], footprint[2]),
           (footprint[1], footprint[3]), (footprint[0], footprint[3])]
world = [(c * cx - s * cy + pose['x'], s * cx + c * cy + pose['y'])
         for cx, cy in corners]
ax.add_patch(Polygon(world, closed=True, fill=False, ec='#1565c0',
                     lw=2.0, zorder=9, label='robot footprint'))
ax.add_patch(FancyArrowPatch((pose['x'], pose['y']),
                             (pose['x'] + 0.55 * c, pose['y'] + 0.55 * s),
                             arrowstyle='-|>', mutation_scale=20,
                             color='#1565c0', lw=2.2, zorder=9,
                             label='heading (-169.54°)'))
for a in R['single_actions']:
    safe = a['reason'] is None
    color = '#2e7d32' if safe else '#c62828'
    ax.plot([a['start']['x'], a['end']['x']],
            [a['start']['y'], a['end']['y']], color=color,
            lw=2.2 if safe else 1.2, alpha=0.9, zorder=7)
    ax.scatter([a['end']['x']], [a['end']['y']], color=color, s=30, zorder=8)
    ax.text(a['end']['x'], a['end']['y'], a['name'],
            fontsize=7, color=color, zorder=10)
for combo in R['turn_forward_combos']:
    if not combo['safe']:
        continue
    ax.plot([combo['start']['x'], combo['end']['x']],
            [combo['start']['y'], combo['end']['y']], color='#6a1b9a',
            lw=2.4, ls='--', alpha=0.95, zorder=7)
    ax.scatter([combo['end']['x']], [combo['end']['y']],
               color='#6a1b9a', s=45, marker='*', zorder=8)
    ax.text(combo['end']['x'], combo['end']['y'], combo['name'],
            fontsize=7, color='#4a148c', zorder=10)
ax.set_xlim(pose['x'] - 3.0, pose['x'] + 3.0)
ax.set_ylim(pose['y'] - 2.5, pose['y'] + 2.5)
ax.set_aspect('equal')
ax.set_xlabel('world x (m)')
ax.set_ylabel('world y (m)')
ax.set_title('LIVE-02 blocked pose — REFERENCE_MAP_ASSISTED local feasibility\n'
             'red = blocked, green = safe single action, purple = safe turn+forward',
             fontsize=10)
ax.legend(loc='upper right', fontsize=7)
ax.grid(alpha=0.15)
fig.tight_layout()
fig.savefig(OUT / 'local_feasibility_overlay.png')
print(OUT / 'local_feasibility_overlay.png')

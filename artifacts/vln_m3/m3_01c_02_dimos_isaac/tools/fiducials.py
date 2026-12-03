"""Shared fiducial definitions for the M3-01C-02-REWORK-02 camera check.

The markers are small static spheres mounted on the far room wall, away from
the orange reference box.  Each position is the sphere centre in the world
frame; the rendered colour gives a stable, identifiable blob whose centroid
can be compared with the projection from Isaac's actual intrinsics and the
frozen base->optical transform.
"""

from __future__ import annotations

FIDUCIALS = [
    {
        "name": "red",
        "pos": (3.80, -0.90, 0.50),
        "radius": 0.08,
        "rgb": (0.90, 0.05, 0.05),
        # OpenCV HSV (H 0..179); red wraps around hue zero.
        "hsv_ranges": [((0, 140, 70), (8, 255, 255)),
                       ((172, 140, 70), (179, 255, 255))],
    },
    {
        "name": "blue",
        "pos": (3.80, 0.00, 1.10),
        "radius": 0.08,
        "rgb": (0.05, 0.20, 0.95),
        "hsv_ranges": [((105, 120, 70), (125, 255, 255))],
    },
    {
        "name": "magenta",
        "pos": (3.80, -0.50, 1.30),
        "radius": 0.08,
        "rgb": (0.90, 0.05, 0.90),
        "hsv_ranges": [((140, 120, 70), (160, 255, 255))],
    },
]

#: Only these phases are used for the geometry acceptance.  The other phases
#: are still recorded; they are reported as out-of-scope rather than dropped.
FIDUCIAL_VALIDATION_PHASES = ("stand", "forward")

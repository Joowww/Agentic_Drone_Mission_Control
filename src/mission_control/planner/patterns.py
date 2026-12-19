"""Coverage patterns in a local metric frame (x east, y north), the shapes most used for drone inspection.

- sweep: parallel passes joined at the ends (lawnmower or boustrophedon), the usual pattern for mapping;
- crosshatch: a sweep and a second one at 90 degrees, for more detail or 3D models;
- spiral: an expanding square from the centre, used to search an area;
- orbit: a circle around a point, for a structure;
- corridor: passes along a line, for roads, rivers, fences or power lines.

The distance between passes comes from what the camera covers on the ground at that height and the side
overlap asked. The camera is the SafeFlight virtual camera (70 degrees horizontal); a real camera needs its
own field of view. Flat ground is assumed.
"""
from __future__ import annotations

import math

CAMERA_HFOV_DEG = 70.0
MIN_SPACING_M = 1.0
MAX_PASSES = 200
ORBIT_CHORD_M = 5.0


def ground_width(alt_m: float, hfov_deg: float = CAMERA_HFOV_DEG) -> float:
    """Width of ground the camera sees looking straight down from alt_m."""
    return 2 * alt_m * math.tan(math.radians(hfov_deg) / 2)


def pass_spacing(alt_m: float, overlap: float, hfov_deg: float = CAMERA_HFOV_DEG) -> float:
    if not 0 <= overlap < 1:
        raise ValueError("overlap must be between 0 and 1")
    return max(MIN_SPACING_M, ground_width(alt_m, hfov_deg) * (1 - overlap))


def _place(points, cx, cy, rotation_deg):
    """Turn local shape points by rotation_deg (clockwise, like a bearing) and move them to (cx, cy)."""
    a = math.radians(rotation_deg)
    return [(cx + x * math.cos(a) + y * math.sin(a), cy - x * math.sin(a) + y * math.cos(a)) for x, y in points]


def _passes(width, length, spacing):
    count = max(1, math.ceil(width / spacing))
    if count > MAX_PASSES:
        raise ValueError(f"{count} passes: make the area smaller or fly higher")
    step = width / count
    return [-width / 2 + step * (i + 0.5) for i in range(count)]


def sweep(cx, cy, width, length, rotation_deg, spacing):
    """Passes along the length, one after another across the width, starting at the south-west corner."""
    points = []
    for i, x in enumerate(_passes(width, length, spacing)):
        ends = [(x, -length / 2), (x, length / 2)]
        points += ends if i % 2 == 0 else ends[::-1]
    return _place(points, cx, cy, rotation_deg)


def crosshatch(cx, cy, width, length, rotation_deg, spacing):
    first = sweep(cx, cy, width, length, rotation_deg, spacing)
    second = sweep(cx, cy, length, width, rotation_deg + 90, spacing)
    # Start the second sweep at its corner nearest to where the first one ends.
    if math.dist(first[-1], second[-1]) < math.dist(first[-1], second[0]):
        second.reverse()
    return first + second


def spiral(cx, cy, width, length, rotation_deg, spacing):
    """Expanding square from the centre until it covers the area."""
    points, x, y, leg = [(0.0, 0.0)], 0.0, 0.0, 1
    directions = ((0, 1), (1, 0), (0, -1), (-1, 0))
    while max(abs(x), abs(y)) < max(width, length) / 2:
        for turn in range(2):
            dx, dy = directions[(2 * (leg - 1) + turn) % 4]
            x, y = x + dx * leg * spacing, y + dy * leg * spacing
            points.append((max(-width / 2, min(width / 2, x)), max(-length / 2, min(length / 2, y))))
        leg += 1
        if len(points) > 2 * MAX_PASSES:
            raise ValueError("spiral too long: make the area smaller or fly higher")
    return _place(points, cx, cy, rotation_deg)


def orbit(cx, cy, radius):
    """A full circle, starting and ending north of the centre, with chords of about ORBIT_CHORD_M."""
    if radius <= 0:
        raise ValueError("orbit radius must be positive")
    count = max(8, math.ceil(2 * math.pi * radius / ORBIT_CHORD_M))
    return [(cx + radius * math.sin(2 * math.pi * i / count), cy + radius * math.cos(2 * math.pi * i / count))
            for i in range(count + 1)]


def corridor(start, end, width, spacing):
    """Passes parallel to start -> end, as many as the width needs, back and forth."""
    length = math.dist(start, end)
    if length == 0:
        raise ValueError("a corridor needs two different points")
    bearing = math.degrees(math.atan2(end[0] - start[0], end[1] - start[1]))
    middle = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
    return sweep(middle[0], middle[1], width, length, bearing, spacing)


AREA_PATTERNS = {"sweep": sweep, "crosshatch": crosshatch, "spiral": spiral}

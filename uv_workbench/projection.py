"""Maya-style UV projections computed in Blender.

The formulas were measured against Maya 2026 ``polyProjection`` / ``polyAutoProjection`` (see
tests/test_projection_parity.py, which compares them with a local Maya when one is installed):

* Planar X/Y/Z project along Maya's world axes and stretch the selection's bounding box to 0-1
  (Keep Image Ratio scales both directions by the larger side, centred).
* Cylindrical and Spherical (smart fit) use Maya's world Y axis through the selection's bounding-box
  centre: U = angle / 180° (+0.5), V = height (0-1) or latitude / 90° (+0.5). Every face is kept
  continuous and lands in the U range that starts at -0.5.
* Automatic assigns faces to Maya's plane sets (4, 5, 6, 8 or 12 directions) in object space, keeps
  the connected pieces as shells with one common scale and lays them out in the 0-1 square.
* Best Plane projects onto the plane that fits the selection best.

Maya axes are Blender's X, Z and -Y.
"""

from collections import defaultdict
from math import atan2, floor, hypot, pi, sqrt

from mathutils import Matrix, Vector

AXIS_ACTIONS = {f'PLANAR_{axis}': axis.lower() for axis in 'XYZ'}
MAYA_ACTIONS = set(AXIS_ACTIONS) | {'PLANAR', 'BEST_PLANE', 'CYLINDER', 'SPHERE', 'AUTOMATIC'}
EPSILON = 1e-9

_S3 = 1 / sqrt(3)
_A, _B = 0.8506508083520399, 0.5257311121191336
# Projection directions of polyAutoProjection, in Maya object axes.
PLANE_SETS = {
    4: ((0, 0, 1), (0.9428090415820634, 0, -1 / 3), (-0.4714045207910317, 0.816496580927726, -1 / 3),
        (-0.4714045207910317, -0.816496580927726, -1 / 3)),
    5: ((0, 0, 1), (0, 0, -1), (1, 0, 0), (-.5, 0.8660254037844386, 0), (-.5, -0.8660254037844386, 0)),
    6: ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)),
    8: tuple((x * _S3, y * _S3, z * _S3) for x in (1, -1) for y in (1, -1) for z in (1, -1)),
    12: tuple((0, y * _A, z * _B) for y in (1, -1) for z in (1, -1))
    + tuple((x * _B, 0, z * _A) for x in (1, -1) for z in (1, -1))
    + tuple((x * _A, y * _B, 0) for x in (1, -1) for y in (1, -1)),
}


def to_maya(co):
    return Vector((co.x, co.z, -co.y))


def from_maya(co):
    return Vector((co[0], -co[2], co[1]))


def viewport_faces(context, bm):
    """Faces touched by the 3D View selection (any selected vertex or edge counts)."""
    vert, edge, face = context.tool_settings.mesh_select_mode
    # With several select modes on, the finest one decides (a lone selected vertex still counts).
    if vert:
        return [f for f in bm.faces if not f.hide and any(v.select for v in f.verts)]
    if edge:
        return [f for f in bm.faces if not f.hide and any(e.select for e in f.edges)]
    return [f for f in bm.faces if not f.hide and f.select] if face else []


def _fit(rows, keep_ratio):
    """Stretch [[(u, v), ...], ...] so its bounding box becomes 0-1 (Maya's image scale 1, centre 0.5)."""
    points = [p for row in rows for p in row]
    lo = [min(p[i] for p in points) for i in (0, 1)]
    hi = [max(p[i] for p in points) for i in (0, 1)]
    extent = [hi[i] - lo[i] for i in (0, 1)]
    centre = [(hi[i] + lo[i]) / 2 for i in (0, 1)]
    if keep_ratio:
        size = max(extent)
        scale = (1 / size, 1 / size) if size > EPSILON else (0, 0)
    else:
        scale = tuple(1 / e if e > EPSILON else 0 for e in extent)
    return [[((p[0] - centre[0]) * scale[0] + .5, (p[1] - centre[1]) * scale[1] + .5) for p in row]
            for row in rows]


def planar(faces, axis, keep_ratio=False):
    """faces: [[world Vector, ...], ...] → [[(u, v), ...], ...]."""
    pick = {'x': lambda m: (-m.z, m.y), 'y': lambda m: (m.x, -m.z), 'z': lambda m: (m.x, m.y)}[axis]
    return _fit([[pick(to_maya(co)) for co in face] for face in faces], keep_ratio)


def _centre(faces):
    points = [to_maya(co) for face in faces for co in face]
    lo = Vector([min(p[i] for p in points) for i in range(3)])
    hi = Vector([max(p[i] for p in points) for i in range(3)])
    return (lo + hi) / 2, lo, hi


def _around(faces, centre):
    """Per face U (angle around Maya's Y axis / 180°), continuous inside the face."""
    rows = []
    for face in faces:
        base = []
        for co in face:
            m = to_maya(co)
            base.append(atan2(m.x - centre.x, m.z - centre.z) / pi + .5)
        row = [base[0]]
        for value in base[1:]:
            row.append(value + 2 * round((row[-1] - value) / 2))
        shift = 2 * floor((min(row) + .5) / 2)
        rows.append([value - shift for value in row])
    return rows


def cylindrical(faces):
    centre, lo, hi = _centre(faces)
    height = hi.y - lo.y
    us = _around(faces, centre)
    return [[(u, (to_maya(co).y - lo.y) / height if height > EPSILON else .5) for u, co in zip(row, face)]
            for row, face in zip(us, faces)]


def spherical(faces):
    centre, _, _ = _centre(faces)
    us = _around(faces, centre)
    rows = []
    for row, face in zip(us, faces):
        values = []
        for u, co in zip(row, face):
            m = to_maya(co) - centre
            values.append((u, atan2(m.y, hypot(m.x, m.z)) / (pi / 2) + .5))
        rows.append(values)
    return rows


def _hull(points):
    points = sorted(set((round(p[0], 9), round(p[1], 9)) for p in points))
    if len(points) < 3:
        return points

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _min_rectangle_axis(points):
    """Direction of the long side of the smallest-area rectangle around 2D points."""
    hull = _hull(points)
    best = None
    for i in range(len(hull)):
        a, b = hull[i], hull[(i + 1) % len(hull)]
        edge = Vector((b[0] - a[0], b[1] - a[1]))
        if edge.length < EPSILON:
            continue
        edge.normalize()
        side = Vector((-edge.y, edge.x))
        along = [p[0] * edge.x + p[1] * edge.y for p in hull]
        across = [p[0] * side.x + p[1] * side.y for p in hull]
        width, height = max(along) - min(along), max(across) - min(across)
        area = width * height
        if best is None or area < best[0] - EPSILON:
            best = (area, edge if width >= height else side)
    return best[1] if best else Vector((1, 0))


def best_plane(faces, normals, keep_ratio=False):
    """Project onto the least-squares plane of the selection, long side along U."""
    import numpy as np
    points = [co for face in faces for co in face]
    unique = np.unique(np.round(np.array([tuple(p) for p in points]), 9), axis=0)
    average = sum(normals, Vector((0, 0, 0)))
    if len(unique) >= 3:
        centred = unique - unique.mean(axis=0)
        _, vectors = np.linalg.eigh(centred.T @ centred)
        normal = Vector(vectors[:, 0])
    else:
        normal = average.copy()
    if normal.length < EPSILON:
        normal = Vector((0, 0, 1))
    normal.normalize()
    if normal.dot(average) < 0:
        normal.negate()
    up = Vector((0, 0, 1)) if abs(normal.z) < .99 else Vector((0, 1, 0))
    u_axis = up.cross(normal).normalized()
    v_axis = normal.cross(u_axis)
    flat = [(p.dot(u_axis), p.dot(v_axis)) for p in points]
    direction = _min_rectangle_axis(flat)
    u = (u_axis * direction.x + v_axis * direction.y).normalized()
    v = normal.cross(u)
    return _fit([[(co.dot(u), co.dot(v)) for co in face] for face in faces], keep_ratio)


def _plane_basis(direction):
    """In-plane U/V for a projection direction (Maya axes); U × V = direction, so faces stay front-facing."""
    d = Vector(direction).normalized()
    up = Vector((0, 1, 0)) if abs(d.y) < .99 else Vector((0, 0, -1 if d.y > 0 else 1))
    u = up.cross(d).normalized()
    return u, d.cross(u)


def automatic(faces, normals, adjacency, planes=6, spacing=.2):
    """faces: [[local Vector, ...]], normals: local face normals, adjacency: {face: [neighbour faces]}.
    Returns [[(u, v), ...], ...] laid out in the 0-1 square."""
    directions = [Vector(d) for d in PLANE_SETS[planes]]
    labels = []
    for normal in normals:
        n = to_maya(normal)
        dots = [n.dot(d) for d in directions]
        labels.append(max(range(len(dots)), key=lambda i: (round(dots[i], 9), -i)))
    # Fewer pieces: a face that fits two planes equally joins the plane its neighbours use.
    for index, normal in enumerate(normals):
        n = to_maya(normal)
        dots = sorted((n.dot(d) for d in directions), reverse=True)
        if len(dots) > 1 and dots[0] - dots[1] < 1e-6:
            votes = defaultdict(int)
            for other in adjacency.get(index, ()):
                if abs(n.dot(directions[labels[other]]) - dots[0]) < 1e-6:
                    votes[labels[other]] += 1
            if votes:
                labels[index] = max(votes, key=lambda k: (votes[k], -k))
    shells, seen = [], set()
    for start in range(len(faces)):
        if start in seen:
            continue
        stack, shell = [start], []
        seen.add(start)
        while stack:
            face = stack.pop()
            shell.append(face)
            for other in adjacency.get(face, ()):
                if other not in seen and labels[other] == labels[start]:
                    seen.add(other)
                    stack.append(other)
        shells.append(sorted(shell))
    projected = {}
    boxes = []
    for shell in shells:
        u, v = _plane_basis(directions[labels[shell[0]]])
        for face in shell:
            projected[face] = [(to_maya(co).dot(u), to_maya(co).dot(v)) for co in faces[face]]
        points = [p for face in shell for p in projected[face]]
        lo = (min(p[0] for p in points), min(p[1] for p in points))
        hi = (max(p[0] for p in points), max(p[1] for p in points))
        boxes.append((lo, hi))
    placements, scale = pack([(hi[0] - lo[0], hi[1] - lo[1]) for lo, hi in boxes], spacing / 100)
    rows = [None] * len(faces)
    for shell, (lo, hi), (x, y, turned) in zip(shells, boxes, placements):
        for face in shell:
            row = []
            for pu, pv in projected[face]:
                a, b = (pu - lo[0]) * scale, (pv - lo[1]) * scale
                if turned:  # 90° so a tall shell lies flat
                    a, b = (hi[1] - pv) * scale, (pu - lo[0]) * scale
                row.append((x + a, y + b))
            rows[face] = row
    return rows


def _shelves(sizes, scale, gap, border, width):
    """Place (w, h) boxes in rows left to right; returns placements and the used height or None."""
    order = sorted(range(len(sizes)), key=lambda i: -max(sizes[i]) * scale)
    placements = [None] * len(sizes)
    x, y, row = border, border, 0.0
    for i in order:
        w, h = sizes[i]
        turned = h > w
        if turned:
            w, h = h, w
        w, h = w * scale, h * scale
        if w > width - 2 * border + 1e-12:
            return None, None
        if x + w > width - border + 1e-12:
            x, y, row = border, y + row + gap, 0.0
        placements[i] = (x, y, turned)
        x += w + gap
        row = max(row, h)
    return placements, y + row + border


def pack(sizes, margin):
    """Uniform scale and positions so all boxes fit the 0-1 square (Maya: layout into square, uniform).
    When the spacing leaves no room for that many shells it is reduced until they fit."""
    if not sizes:
        return [], 1.0
    largest = max(max(w, h) for w, h in sizes) or 1.0
    while True:
        border, gap = margin, 2 * margin
        lo, hi, best = 0.0, (1 - 2 * border) / largest, None
        for _ in range(50):
            middle = (lo + hi) / 2
            placements, height = _shelves(sizes, middle, gap, border, 1.0)
            if placements is not None and height <= 1 + 1e-12:
                lo, best = middle, placements
            else:
                hi = middle
        if best is not None and lo * largest > 1e-4 or margin < 1e-7:
            break
        margin /= 2
    if best is None:
        best, _ = _shelves(sizes, lo, gap, border, 1.0)
    return best, lo

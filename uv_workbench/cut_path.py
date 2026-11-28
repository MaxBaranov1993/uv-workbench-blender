"""Local-space, context-free Multi-Cut on a BMesh."""

from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import chain, count, pairwise
from math import hypot, inf, isclose

import bmesh
from bmesh.types import BMEdge, BMFace, BMVert
from mathutils import Vector, geometry


@dataclass
class CutPoint:
    """A picked VERT, EDGE or FACE and its final local-space position."""

    kind: str
    elem: object
    co: Vector


_EPS = 1e-7  # Relative precision for the local 2D frame and angular tests.
_FLOAT_EPS = 2.0**-23
_EDGE_SNAP = 32 * _FLOAT_EPS  # Allow accumulated rounding in mesh creation and picking.
_NO_ROUTE = "Cannot join these points across visible faces."


@dataclass(eq=False)
class _Site:
    elem: object
    co: Vector
    vert: object = None

    def faces(self):
        faces = (self.elem,) if isinstance(self.elem, BMFace) else self.elem.link_faces
        return [face for face in faces if not face.hide]


class _Polygon:
    """A local 2D frame, also for new BMeshes whose face normals are still zero."""

    def __init__(self, face):
        self.origin = face.verts[0].co.copy()
        offsets = [v.co - self.origin for v in face.verts]
        self.normal = geometry.normal(offsets)
        if not 0 < self.normal.length_squared < inf:
            raise ValueError("Cannot cut a degenerate face.")
        self.u = self.normal.orthogonal().normalized()
        self.v = self.normal.cross(self.u)
        self.coords = [self.project(v.co) for v in face.verts]
        self.tol = max(p.length for p in self.coords) * _EPS

    def project(self, co):
        delta = co - self.origin
        return Vector((delta.dot(self.u), delta.dot(self.v)))

    def axis_projection(self, points):
        # A folded face can overlap itself in its normal plane yet have a
        # simple outline in a coordinate plane. Preserve the original winding.
        axis = max(range(3), key=lambda i: abs(self.normal[i]))
        u, v = (axis + 1) % 3, (axis + 2) % 3
        if self.normal[axis] < 0:
            u, v = v, u
        return [Vector((co[u] - self.origin[u], co[v] - self.origin[v])) for co in points]

    def contains(self, co):
        x, y = self.project(co)
        inside = False
        a = self.coords[-1]
        for b in self.coords:
            dx, dy = b.x - a.x, b.y - a.y
            cross = dx * (y - a.y) - dy * (x - a.x)
            if (abs(cross) <= self.tol * (abs(dx) + abs(dy))
                    and min(a.x, b.x) - self.tol <= x <= max(a.x, b.x) + self.tol
                    and min(a.y, b.y) - self.tol <= y <= max(a.y, b.y) + self.tol):
                return True
            if (a.y > y) != (b.y > y) and (cross > 0) == (dy > 0):
                inside = not inside
            a = b
        return inside


def _factor(co, start, end):
    x, y, z = (b - a for a, b in zip(start, end))
    length_sq = x * x + y * y + z * z
    if not length_sq:
        return 0.0
    return ((co.x - start.x) * x + (co.y - start.y) * y + (co.z - start.z) * z) / length_sq


def _near(a, b, local_tol):
    # A large translation along one axis only costs precision on that axis.
    return all(isclose(x, y, rel_tol=_FLOAT_EPS, abs_tol=local_tol) for x, y in zip(a, b))


class _Sites:
    """Canonical positions keyed by original topology, never by world position alone."""

    def __init__(self):
        self.by_element = defaultdict(list)
        self.polygons = {}

    def polygon(self, face):
        if face not in self.polygons:
            self.polygons[face] = _Polygon(face)
        return self.polygons[face]

    def at(self, elem, co, tol):
        sites = self.by_element[elem]
        for site in sites:
            if (co - site.co).length <= tol:
                return site
        site = _Site(elem, co.copy(), elem if isinstance(elem, BMVert) else None)
        sites.append(site)
        return site

    def vertex(self, vert):
        return self.at(vert, vert.co, 0.0)

    def on_edge(self, edge, t, near=None):
        a, b = edge.verts
        t = min(1.0, max(0.0, t))
        co = Vector(tuple(x + (y - x) * t for x, y in zip(a.co, b.co)))
        length = edge.calc_length()
        tol = length * _EDGE_SNAP
        if near is not None and not _near(near, co, tol):
            return None
        endpoint = a if t <= 0.5 else b
        if _near(co, endpoint.co, tol):
            return self.vertex(endpoint)
        return self.at(edge, co, length * _EPS)

    def pick(self, point):
        elem, co = point.elem, Vector(point.co)
        kind = {'VERT': BMVert, 'EDGE': BMEdge, 'FACE': BMFace}.get(point.kind)
        if not kind or not isinstance(elem, kind) or not elem.is_valid:
            raise ValueError("Pick a valid mesh element.")
        if elem.hide:
            raise ValueError(_NO_ROUTE)
        if isinstance(elem, BMVert):
            return self.vertex(elem)
        if isinstance(elem, BMEdge):
            a, b = elem.verts
            return self.on_edge(elem, _factor(co, a.co, b.co))

        polygon = self.polygon(elem)
        for edge in elem.edges:
            a, b = edge.verts
            site = self.on_edge(edge, _factor(co, a.co, b.co), near=co)
            if site is not None:
                return site
        if not polygon.contains(co):
            raise ValueError("Pick a point inside the face.")
        return self.at(elem, co, polygon.tol)


class _Plane:
    """Use double precision for side tests, even many faces away from the click."""

    def __init__(self, start, end, direction):
        self.origin = start
        x, y, z = (b - a for a, b in zip(start, end))
        u, v, w = direction
        cross = (y * w - z * v, z * u - x * w, x * v - y * u)
        length = hypot(*cross)
        if length <= _EPS * hypot(x, y, z):
            raise ValueError("This cut has no unique view plane.")
        self.normal = tuple(c / length for c in cross)
        self.pick_tol = max(self.storage_error(start), self.storage_error(end))

    def storage_error(self, co):
        # Only coordinate error along the plane normal affects a side test.
        return _FLOAT_EPS * sum(abs(n * c) for n, c in zip(self.normal, co))

    def side(self, co, local_tol):
        x, y, z = self.normal
        a = self.origin
        distance = x * (co.x - a.x) + y * (co.y - a.y) + z * (co.z - a.z)
        tol = max(self.pick_tol, self.storage_error(co), local_tol)
        return 0.0 if abs(distance) <= tol else distance


def _edge_hit(sites, edge, plane, picked):
    """Return zero, one or both endpoints of the edge's intersection with a plane."""
    a, b = edge.verts
    tol = _EDGE_SNAP * edge.calc_length()
    da, db = plane.side(a.co, tol), plane.side(b.co, tol)
    ends = []
    if da == 0:
        ends.append(sites.vertex(a))
    if db == 0:
        ends.append(sites.vertex(b))
    if not picked and not ends and (da < 0) != (db < 0):
        ends.append(sites.on_edge(edge, da / (da - db)))
    return ends


def _intervals(sites, face, plane, extra):
    """Sort every boundary crossing before testing intervals (including concave n-gons)."""
    polygon = sites.polygon(face)
    hits = set(extra)
    for edge in face.edges:
        # A picked point on this edge is the intersection. Solving for it again
        # on a grazing edge can amplify the rounding of its stored coordinates.
        picked = any(p.elem is edge or p.vert in edge.verts[:] for p in extra)
        hits.update(_edge_hit(sites, edge, plane, picked))
    tangent = polygon.normal.cross(Vector(plane.normal))
    ordered = sorted(hits, key=lambda p: tangent.dot(p.co - plane.origin))
    return [(a, b) for a, b in pairwise(ordered) if polygon.contains(a.co.lerp(b.co, 0.5))]


def _walk(sites, start, end, plane, include, flat_routes=None):
    """Dijkstra on the section. Expand only faces reached from a settled site."""
    start_faces, end_faces = start.faces(), end.faces()
    neighbors = defaultdict(list)
    expanded = set()
    costs = {start: 0.0}
    previous = {}
    serial = count()
    queue = [(0.0, next(serial), start)]
    while queue:
        cost, _, site = heappop(queue)
        if site is end:
            backwards = []
            while site is not start:
                site, steps = previous[site]
                backwards.append(steps)
            return list(chain.from_iterable(reversed(backwards)))
        if cost != costs[site]:
            continue
        for face in site.faces():
            if face in expanded or not include(face):
                continue
            expanded.add(face)
            extra = []
            if face in start_faces:
                extra.append(start)
            if face in end_faces:
                extra.append(end)
            for a, b in _intervals(sites, face, plane, extra):
                weight = (b.co - a.co).length
                neighbors[a].append((b, weight, [(face, a, b)]))
                neighbors[b].append((a, weight, [(face, b, a)]))
        routes = neighbors[site]
        if flat_routes:
            routes = chain(routes, flat_routes(site))
        for other, weight, steps in routes:
            distance = cost + weight
            if distance < costs.get(other, inf):
                costs[other] = distance
                previous[other] = (site, steps)
                heappush(queue, (distance, next(serial), other))
    return []


def _route(sites, start, end, view):
    if start.co[:] == end.co[:]:
        raise ValueError(_NO_ROUTE)
    start_faces, end_faces = start.faces(), end.faces()
    for face in start_faces:
        if face in end_faces:
            section = _Plane(start.co, end.co, sites.polygon(face).normal)
            path = _walk(sites, start, end, section, lambda f: f is face)
            if path:
                return path

    plane = _Plane(start.co, end.co, view)
    normal = Vector(plane.normal)
    flat = {}

    def coplanar(face):
        if face not in flat:
            polygon = sites.polygon(face)
            flat[face] = (polygon.normal.cross(normal).length <= _EPS
                          and plane.side(polygon.origin, polygon.tol) == 0)
        return flat[face]

    # In an edge-on planar patch, the intersection has area. The shortest
    # crossing is straight until it reaches a boundary corner or leaves the patch.
    if any(map(coplanar, start_faces)) and any(map(coplanar, end_faces)):
        path = _walk(sites, start, end, _Plane(start.co, end.co, normal), coplanar)
        if path:
            return path

    patches = {}

    def patch_at(face):
        if face not in patches:
            members, corners = {face}, set()
            todo = [face]
            while todo:
                for edge in todo.pop().edges:
                    adjacent = [f for f in edge.link_faces if not f.hide and coplanar(f)]
                    if len(adjacent) != 2 or len(edge.link_faces) != 2:
                        corners.update(sites.vertex(v) for v in edge.verts)
                    for f in adjacent:
                        if f not in members:
                            members.add(f)
                            todo.append(f)
            # A patch can also meet another sheet at a vertex alone.
            for f in members:
                for v in f.verts:
                    if any(n not in members and not n.hide for n in v.link_faces):
                        corners.add(sites.vertex(v))
            corners.update(p for p in (start, end) if members.intersection(p.faces()))
            for f in members:
                patches[f] = members, corners
        return patches[face]

    def flat_routes(site):
        seen = set()
        for face in site.faces():
            if not coplanar(face) or face in seen:
                continue
            members, corners = patch_at(face)
            seen.update(members)
            for other in corners:
                if other is site or other.co[:] == site.co[:]:
                    continue
                section = _Plane(site.co, other.co, normal)
                path = _walk(sites, site, other, section, members.__contains__)
                if path:
                    yield other, sum((b.co - a.co).length for _, a, b in path), path

    path = _walk(sites, start, end, plane, lambda f: not coplanar(f), flat_routes)
    if not path:
        raise ValueError(_NO_ROUTE)
    return path


def _boundary_edge(face, a, b):
    """The segment already lies on an original edge of this face."""
    if isinstance(a.elem, BMFace) or isinstance(b.elem, BMFace):
        return False
    edges = (a.elem,) if isinstance(a.elem, BMEdge) else a.elem.link_edges
    for edge in edges:
        if (b.elem is edge or b.elem in edge.verts[:]) and edge in face.edges[:]:
            return True
    return False


def _expanded_boundary(sites, face, splits):
    boundary = []
    for loop in face.loops:
        boundary.append(sites.vertex(loop.vert))
        incoming = splits.get(loop.edge, ())
        boundary.extend(incoming if loop.vert is loop.edge.verts[0] else reversed(incoming))
    return boundary


def _face_splits(sites, face, boundary, cuts):
    """Plan a simple polygon subdivision, including support for dangling tips/holes.

    A constrained triangulation supplies all stroke intersections. Merge triangles
    wherever their union is a disk and the shared edge is not part of the stroke.
    Only the surviving edges will ever be introduced into the BMesh.
    """
    polygon = sites.polygon(face)
    inputs = list(dict.fromkeys([*boundary, *(p for cut in cuts for p in cut)]))
    ids = {p: i for i, p in enumerate(inputs)}
    constraints = [(ids[a], ids[b]) for a, b in cuts]
    perimeter = list(range(len(boundary)))

    def key(a, b):
        return (a, b) if a < b else (b, a)

    for axis_aligned in (False, True):
        if axis_aligned:
            projected = polygon.axis_projection(p.co for p in inputs)
        else:
            projected = [polygon.project(p.co) for p in inputs]
        coords, edges, tris, sources, edge_ids, face_ids = geometry.delaunay_2d_cdt(
            projected, constraints, [perimeter], 1, polygon.tol * 0.1)
        indices = {src[0]: i for i, src in enumerate(sources) if src}
        if len(indices) != len(inputs) or any(len(src) > 1 for src in sources):
            raise ValueError("Cut points are too close together.")

        # Only triangles inside the polygon can supply a cell boundary.
        adjacent = defaultdict(list)
        triangles = [tri for tri, source in zip(tris, face_ids) if source]
        for i, tri in enumerate(triangles):
            for a, b in zip(tri, (*tri[1:], tri[0])):
                adjacent[key(a, b)].append(i)
        rim = [indices[i] for i in perimeter]
        outer = {edge for edge, sides in adjacent.items() if len(sides) == 1}
        if outer == {key(rim[i - 1], b) for i, b in enumerate(rim)}:
            break
    else:
        raise ValueError("Cannot project this face to a simple boundary.")

    if axis_aligned and not all(sources):
        raise ValueError("Cannot locate a new 3D intersection on this folded face.")
    output = []
    for xy, src in zip(coords, sources):
        if src:
            output.append(inputs[src[0]])
        else:
            co = polygon.origin + polygon.u * xy.x + polygon.v * xy.y
            output.append(sites.at(face, co, polygon.tol * 0.1))
    if len({p.co[:] for p in output}) != len(output):
        raise ValueError("Cut intersections are too close together.")

    regions = [set(tri) for tri in triangles]
    stroke = {key(a, b) for (a, b), src in zip(edges, edge_ids) if any(i < len(cuts) for i in src)}
    internal = {edge for edge, sides in adjacent.items() if len(sides) == 2}
    parents = list(range(len(regions)))

    def root(i):
        while i != parents[i]:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    # Prefer short support edges when BMesh needs them to represent an open tip.
    def longest_first(edge):
        a, b = edge
        return -(coords[a] - coords[b]).length_squared, edge

    for a, b in sorted(internal - stroke, key=longest_first):
        left, right = map(root, adjacent[a, b])
        if left != right and len(regions[left] & regions[right]) == 2:
            regions[left].update(regions[right])
            parents[right] = left
            internal.remove((a, b))
    if not stroke or not stroke <= internal:
        raise ValueError("Cannot place this cut inside the face.")
    # Each directed boundary edge knows the next vertex of its final cell.
    # Trace those boundaries to split the parent into simple polygons. Supplying
    # explicit paths to face_split avoids guessing radial order at close crossings.
    cells = defaultdict(dict)
    for i, tri in enumerate(triangles):
        cell = cells[root(i)]
        for a, b in zip(tri, (*tri[1:], tri[0])):
            edge = key(a, b)
            if len(adjacent[edge]) == 1 or edge in internal:
                if a in cell:
                    raise ValueError("Cannot trace a simple cut cell on this face.")
                cell[a] = b
    if any(cell.keys() != set(cell.values()) for cell in cells.values()):
        raise ValueError("Cannot trace a closed cut cell on this face.")
    turn = {(a, b): cell[b] for cell in cells.values() for a, b in cell.items()}
    if (any((rim[i - 1], b) not in turn for i, b in enumerate(rim))
            or any((a, b) not in turn or (b, a) not in turn for a, b in internal)):
        raise ValueError("Cannot trace the cut along this face boundary.")
    pending = [rim]
    steps = []
    while pending:
        rim = pending.pop()
        rim_set = set(rim)
        for i, b in enumerate(rim):
            a = rim[i - 1]
            d = turn[a, b]
            if d == rim[(i + 1) % len(rim)]:
                continue
            path = [b, d]
            while path[-1] not in rim_set:
                path.append(turn[path[-2], path[-1]])
            steps.append(((output[a], output[b]), [output[j] for j in path]))
            rim = rim[i:] + rim[:i]
            end = rim.index(path[-1])
            pending.append(rim[:end + 1] + path[-2:0:-1])
            pending.append(path + rim[end + 1:])
            break
    cut_edges = {frozenset((output[a], output[b])) for a, b in stroke}
    return steps, cut_edges


def cut_path(bm, points, view_dir, closed=False):
    """Cut a local-space polyline and return (new stroke edges, new vertices).

    Original edge fragments and support edges at interior tips are excluded from
    the stroke. Original elements in the picks must belong to bm. The caller owns
    edit-mesh updates, undo, snapping and picking. A failed route changes nothing.
    """
    sites = _Sites()
    picks = []
    for point in points:
        site = sites.pick(point)
        if not picks or site is not picks[-1]:
            picks.append(site)
    if len(picks) < 2:
        return [], []
    if closed and picks[-1] is not picks[0]:
        picks.append(picks[0])

    cuts = defaultdict(dict)
    used = set()
    view = Vector(view_dir).normalized()
    routed = set()
    for start, end in pairwise(picks):
        segment = frozenset((start, end))
        if segment in routed:
            continue
        routed.add(segment)
        for face, a, b in _route(sites, start, end, view):
            used.update((a, b))
            if not _boundary_edge(face, a, b):
                cuts[face][frozenset((a, b))] = (a, b)

    splits = defaultdict(list)
    for site in used:
        if isinstance(site.elem, BMEdge):
            splits[site.elem].append(site)
    for edge, on_edge in splits.items():
        a, b = edge.verts
        on_edge.sort(key=lambda p: _factor(p.co, a.co, b.co))

    plans = {}
    for face, segments in cuts.items():
        chords = list(segments.values())
        if len(chords) == 1 and all(p.elem is not face for p in chords[0]):
            plans[face] = ([(None, chords[0])], set(segments))
        else:
            boundary = _expanded_boundary(sites, face, splits)
            plans[face] = _face_splits(sites, face, boundary, chords)

    # Interpolate interior sites against the uncut face, even when earlier splits
    # change its boundary or isolate the point in a smaller descendant polygon.
    sources = {}
    for face, (steps, _) in plans.items():
        face.normal_update()
        if any(len(chain) > 2 for _, chain in steps):
            sources[face] = face.copy()

    # Split each original edge in order, measuring from the remaining endpoint.
    new_edges, new_verts = [], []
    try:
        for edge, on_edge in splits.items():
            start, end = edge.verts
            for p in on_edge:
                t = _factor(p.co, start.co, end.co)
                _, p.vert = bmesh.utils.edge_split(edge, start, t)
                p.vert.co = p.co
                new_verts.append(p.vert)
                start = p.vert

        for original, (steps, stroke) in plans.items():
            descendants = {original}
            for anchor, chain in steps:
                face = original
                if anchor:
                    a, b = anchor
                    face = next(l.face for l in a.vert.link_loops
                                if l.link_loop_next.vert is b.vert and l.face in descendants)
                a, b = chain[0].vert, chain[-1].vert
                middle = [p.co for p in chain[1:-1]]
                existing = None if middle else bm.edges.get((a, b))
                child, loop = bmesh.utils.face_split(face, a, b, coords=middle)
                descendants.add(child)
                for first, second in pairwise(chain):
                    if existing is None and frozenset((first, second)) in stroke:
                        new_edges.append(loop.edge)
                    loop = loop.link_loop_next
                    if second.vert is None:
                        vert = second.vert = loop.vert
                        source = sources[original]
                        vert.copy_from_face_interp(source)
                        for corner in vert.link_loops:
                            corner.copy_from_face_interp(source, False)
                        new_verts.append(vert)
    finally:
        for source in sources.values():
            for vert in list(source.verts):
                bm.verts.remove(vert)
    return new_edges, new_verts

"""Maya Multi-Cut edge loops: the edge ring through a hovered edge, its preview and the loop insertion.

Pure bmesh (no bpy.ops, no context), so it works on bmesh.new() meshes and on bmesh.from_edit_mesh().
Ctrl+LMB "Insert edge loop" → insert_loops(bm, edge, t); Ctrl+MMB "Insert centered edge loop" → t=0.5;
the "number of loops" of Insert Edge Loop → count (evenly at i/(count+1), t ignored).

The parameter t is measured from the hovered edge's verts[0] and carried across every quad to the end on
the same side, whatever the vertex order of the other ring edges. A ring stops at a non-quad, hidden or
non-manifold face, at a border and at a face it already crossed (a ring that comes back across itself);
it is closed when it returns to the hovered edge. A ring that closes with the sides swapped (a Mobius
strip) is cut at t and at 1 - t, which is one loop going around twice.
"""

import bmesh
from mathutils import Vector

_EPS = 1e-9


# --------------------------------------------------------------------------- ring

def _walk(loop, start, first, seen_faces, seen_edges):
    """Cross quads from `loop` (a loop of the current edge in the face to cross). Returns the entries
    [(edge, start, face crossed to reach it)], and when the walk came back to `first` the closing face and
    whether the sides came back swapped."""
    entries = []
    while True:
        face = loop.face
        if face.hide or len(face.loops) != 4 or face in seen_faces:
            return entries, None, False
        opposite = loop.link_loop_next.link_loop_next
        edge = opposite.edge
        # The loop's vert is where it starts in face order; the opposite loop runs the other way, so the
        # end of the opposite edge next to `start` is the opposite loop's next vertex when start is loop.vert.
        start = opposite.link_loop_next.vert if start == loop.vert else opposite.vert
        seen_faces.add(face)
        if edge == first[0]:
            return entries, face, start != first[1]
        if edge in seen_edges:
            return entries, None, False
        entries.append((edge, start, face))
        seen_edges.add(edge)
        radial = opposite.link_loop_radial_next
        if radial == opposite or radial.link_loop_radial_next != opposite:
            return entries, None, False      # border or non-manifold edge
        loop = radial


def _ring(edge):
    """Spatially ordered ring: (chain, faces, closed, flipped, hovered index). chain[i] = (edge, start);
    faces[i] lies between chain[i] and chain[i + 1] (faces[-1] between chain[-1] and chain[0] when closed)."""
    first = (edge, edge.verts[0])
    loops = list(edge.link_loops)
    seen_faces, seen_edges = set(), {edge}
    forward, back = [], []
    closing, flipped = None, False
    if loops:
        forward, closing, flipped = _walk(loops[0], first[1], first, seen_faces, seen_edges)
        if closing is None and len(loops) == 2:
            back, _, _ = _walk(loops[1], first[1], first, seen_faces, seen_edges)
    chain = [(e, s) for e, s, _ in reversed(back)] + [first] + [(e, s) for e, s, _ in forward]
    faces = [f for _, _, f in reversed(back)] + [f for _, _, f in forward]
    if closing is not None:
        faces.append(closing)
    return chain, faces, closing is not None, flipped, len(back)


def edge_ring(bm, edge):
    """Edges of the ring through `edge`, crossing quads to the opposite edge.

    Returns (ring, closed): ring is a list of (BMEdge, BMVert start), `start` being the end of that edge on the
    same side as edge.verts[0] of the hovered edge, so a parameter t from `start` lines up across the ring.
    The hovered edge is first, followed by the edges of one direction in walking order, then the edges of the
    other direction in walking order (for a closed ring that is simply the ring order). The walk stops at a
    triangle / n-gon, a hidden or non-manifold face, a border, a face it already crossed, or when it closes;
    closed=True for a ring that returns to the hovered edge."""
    chain, _, closed, _, h = _ring(edge)
    return chain[h:] + chain[:h][::-1], closed


# --------------------------------------------------------------------------- parameters and positions

def _params(t, count):
    if count is None or int(count) != count or count < 1:
        raise ValueError("Number of loops must be at least 1")
    count = int(count)
    if count == 1:
        if not 0.0 < t < 1.0:
            raise ValueError("Cut position must be inside the edge (between 0 and 1)")
        return [float(t)]
    return [i / (count + 1) for i in range(1, count + 1)]


def _symmetric(params):
    """Parameters plus their mirrors (for a ring that closes with swapped sides)."""
    out = []
    for p in sorted(list(params) + [1.0 - p for p in params]):
        if not out or p - out[-1] > _EPS:
            out.append(p)
    return out


def _straight_on(edge, vert):
    """The edge leaving `vert` opposite `edge` (shares no face with it); None at poles and borders."""
    if len(vert.link_edges) != 4:
        return None
    faces = set(edge.link_faces)
    others = [e for e in vert.link_edges if e != edge and not faces & set(e.link_faces)]
    return others[0] if len(others) == 1 else None


def _beyond(edge, vert):
    further = _straight_on(edge, vert)
    return further.other_vert(vert) if further else None


def _flow(a, b, a2, b2, t):
    """Catmull-Rom segment a → b with tangents from a2 (beyond a) and b2 (beyond b), as Maya Edge Flow."""
    if a2 is None:
        a2 = a * 2 - b
    if b2 is None:
        b2 = b * 2 - a
    ta, tb = (b - a2) * .5, (b2 - a) * .5
    t2, t3 = t * t, t * t * t
    point = a * (2 * t3 - 3 * t2 + 1) + ta * (t3 - 2 * t2 + t) + b * (3 * t2 - 2 * t3) + tb * (t3 - t2)
    # Uneven neighbouring loops make the curve overshoot past a or b and fold faces: stay between them.
    span = b - a
    if span.length_squared > 0:
        along = (point - a).dot(span) / span.length_squared
        if not .02 < along < .98:
            return a.lerp(b, t)
    return point


class _Positioner:
    """Positions along each ring edge in the vertex coordinates and in every shape-key layer, computed from
    the mesh as it is before any cut."""

    def __init__(self, bm, chain, edge_flow):
        self.layers = list(bm.verts.layers.shape.values())
        self.edge_flow = edge_flow
        self.spans = []
        for e, start in chain:
            end = e.other_vert(start)
            far = (_beyond(e, start), _beyond(e, end)) if edge_flow else (None, None)
            self.spans.append((start, end) + far)

    @staticmethod
    def _get(vert, layer):
        return vert.co.copy() if layer is None else Vector(vert[layer])

    def point(self, i, p, layer=None):
        start, end, a2, b2 = self.spans[i]
        a, b = self._get(start, layer), self._get(end, layer)
        if not self.edge_flow:
            return a.lerp(b, p)
        return _flow(a, b, a2 and self._get(a2, layer), b2 and self._get(b2, layer), p)

    def apply(self, vert, i, p):
        vert.co = self.point(i, p)
        for layer in self.layers:
            vert[layer] = self.point(i, p, layer)


def _loop_chains(n_edges, params, closed, flipped):
    """Each loop as a list of (ring index, parameter index) in ring order, closed loops repeating the first."""
    n = len(params)
    chains, done = [], set()
    for j in range(n):
        if j in done:
            continue
        if flipped:
            mates = [j] if n - 1 - j == j else [j, n - 1 - j]
            done.update(mates)
            pts = [(i, m) for m in mates for i in range(n_edges)]
        else:
            pts = [(i, j) for i in range(n_edges)]
        if closed:
            pts.append(pts[0])
        chains.append(pts)
    return chains


# --------------------------------------------------------------------------- public API

def loop_points(bm, edge, t, count=1, edge_flow=False):
    """Preview: for each loop, the list of local positions (Vector) where it would cross the ring edges, in ring
    order (count=1 → at t from the hovered edge's verts[0] side; count>1 → evenly at i/(count+1), t ignored).
    Returns a list of polylines; closed rings repeat the first point at the end. A ring that closes with swapped
    sides gives one polyline going around twice (cuts at t and 1 - t). edge_flow=True previews the Edge Flow
    positions."""
    params = _params(t, count)
    chain, _, closed, flipped, _ = _ring(edge)
    if flipped:
        params = _symmetric(params)
    pos = _Positioner(bm, chain, edge_flow)
    return [[pos.point(i, params[j]) for i, j in pts] for pts in _loop_chains(len(chain), params, closed, flipped)]


def _reset_vertex_weights(bm, verts):
    """New loop vertices start without vertex crease / bevel weight (an endpoint's crease of 1 would otherwise
    give the midpoint 0.5 and pinch subdivision), like Blender's Loop Cut."""
    for name in ("crease_vert", "bevel_weight_vert"):
        layer = bm.verts.layers.float.get(name)
        if layer is not None:
            for v in verts:
                v[layer] = 0.0


def _finish(faces, cut_verts, new_edges):
    """Normals of the pieces, and selection: cuts through selected faces stay selected (Face Select moves them)."""
    pieces = {f for verts in cut_verts for v in verts for f in v.link_faces}
    for f in pieces:
        f.normal_update()
    for verts in cut_verts:
        for v in verts:
            v.normal_update()
    for row in new_edges:
        for e in row:
            if e is not None and e.link_faces and all(f.select for f in e.link_faces):
                e.select_set(True)
    for verts in cut_verts:
        for v in verts:
            if v.link_faces and all(f.select for f in v.link_faces):
                v.select_set(True)


def insert_loops(bm, edge, t, count=1, edge_flow=False):
    """Insert the loop(s) across the ring through `edge` and return the new BMEdges across the faces (loop by
    loop, in ring order).

    Every ring edge is split at the parameter(s) (from the side of the hovered edge's verts[0]) and the new
    vertices are connected across each quad of the ring. Where the ring ends at a non-quad face the new vertex
    stays on that face's boundary. New faces keep the material, smooth flag and face attributes of the face
    they come from; UVs and all other corner / vertex data are interpolated, and so is every shape-key layer.
    edge_flow=True puts the new vertices on the smooth curve through the neighbouring loops (Maya Edge Flow).
    Raises ValueError with a short message for invalid input."""
    if edge is None or not edge.is_valid:
        raise ValueError("Pick an edge")
    if not edge.link_faces:
        raise ValueError("The edge has no faces to cut across")
    if len(edge.link_faces) > 2:
        raise ValueError("The edge is shared by more than two faces: no single loop runs through it")
    params = _params(t, count)
    chain, faces, closed, flipped, _ = _ring(edge)
    if not faces:
        raise ValueError("No quads to cut across this edge")
    if flipped:
        params = _symmetric(params)
    n = len(params)
    # Cuts closer than this to a ring vertex would collapse onto it and leave zero-area faces.
    shortest = min(e.calc_length() for e, _ in chain)
    if shortest * min(min(params), 1 - max(params), min((b - a for a, b in zip(params, params[1:])), default=1)) < 1e-6:
        raise ValueError("The cut is too close to a vertex: move it along the edge or use fewer loops")
    pos = _Positioner(bm, chain, edge_flow)

    # Split every ring edge at the parameters, from its start towards its end.
    cut_verts = []
    for i, (e, start) in enumerate(chain):
        end = e.other_vert(start)
        verts, rest, rest_start, done = [], e, start, 0.0
        for p in params:
            _, vert = bmesh.utils.edge_split(rest, rest_start, (p - done) / (1.0 - done))
            pos.apply(vert, i, p)
            verts.append(vert)
            rest = next(x for x in vert.link_edges if x.other_vert(vert) == end)
            rest_start, done = vert, p
        cut_verts.append(verts)
    _reset_vertex_weights(bm, [v for verts in cut_verts for v in verts])

    # Connect them across each ring face, in parameter order so each cut splits the remaining piece.
    new_edges = [[None] * len(faces) for _ in range(n)]
    for k, face in enumerate(faces):
        a_verts = cut_verts[k]
        b_verts = cut_verts[(k + 1) % len(chain)]
        swap = closed and flipped and k == len(faces) - 1
        piece = face
        for j in range(n):
            a, b = a_verts[j], b_verts[n - 1 - j if swap else j]
            selected = piece.select
            new_face, loop = bmesh.utils.face_split(piece, a, b)
            if selected:
                new_face.select_set(True)  # both pieces of a selected face stay selected
            new_edges[j][k] = loop.edge
            if j + 1 < n:
                piece = new_face if new_face in a_verts[j + 1].link_faces else piece
    _finish(faces, cut_verts, new_edges)
    if flipped:
        # A loop around a swapped closure is the pair (j, n-1-j) of cuts, in the order it runs.
        out = []
        for j in range(n):
            mate = n - 1 - j
            if mate < j:
                continue
            out.extend(new_edges[j])
            if mate != j:
                out.extend(new_edges[mate])
        return out
    return [e for row in new_edges for e in row]


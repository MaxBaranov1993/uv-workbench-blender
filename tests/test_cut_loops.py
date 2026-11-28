"""Multi-Cut edge loops (uv_workbench/cut_loops.py): ring walk, preview points and loop insertion.

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_cut_loops.py
"""

from math import cos, sin, sqrt, tau
from pathlib import Path
import sys
import time

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uv_workbench import cut_loops
from uv_workbench.cut_loops import edge_ring, insert_loops, loop_points

ctx = bpy.context
passed = 0


def ok(message):
    global passed
    passed += 1
    print('PASS', message, flush=True)


def close(a, b, eps=1e-5):
    return (Vector(a) - Vector(b)).length < eps


def grid(nx, ny, mixed=False):
    """nx × ny quads on z=0, vertex (i, j) at (i, j, 0). mixed=True creates the edges first with a vertex
    order that changes from edge to edge."""
    bm = bmesh.new()
    V = {(i, j): bm.verts.new((i, j, 0)) for i in range(nx + 1) for j in range(ny + 1)}
    if mixed:
        for i in range(nx + 1):
            for j in range(ny + 1):
                for di, dj in ((1, 0), (0, 1)):
                    if (i + di, j + dj) in V:
                        a, b = V[i, j], V[i + di, j + dj]
                        bm.edges.new((a, b) if (i * 7 + j * 5 + di) % 3 else (b, a))
    for i in range(nx):
        for j in range(ny):
            bm.faces.new((V[i, j], V[i + 1, j], V[i + 1, j + 1], V[i, j + 1]))
    return bm, V


def edge(bm, V, a, b, first=None):
    e = bm.edges.get((V[a], V[b]))
    assert e is not None, (a, b)
    return e


def counts(bm):
    return len(bm.verts), len(bm.edges), len(bm.faces)


def check_manifold(bm):
    for e in bm.edges:
        assert len(e.link_faces) <= 2, e
    for f in bm.faces:
        assert len(set(f.verts)) == len(f.verts) >= 3, f


def tube(sides, zs, radii=None):
    bm = bmesh.new()
    radii = radii or [1.0] * len(zs)
    rings = [[bm.verts.new((r * cos(tau * i / sides), r * sin(tau * i / sides), z)) for i in range(sides)]
             for z, r in zip(zs, radii)]
    for a, b in zip(rings, rings[1:]):
        for i in range(sides):
            bm.faces.new((a[i], a[(i + 1) % sides], b[(i + 1) % sides], b[i]))
    return bm, rings


# --- Grid loop at t=0.25: exact positions, counts, preview == result
bm, V = grid(3, 3)
hover = edge(bm, V, (1, 1), (2, 1))
v0, v1 = hover.verts
ring, closed = edge_ring(bm, hover)
assert not closed and len(ring) == 4 and ring[0][0] == hover and ring[0][1] == v0, ring
assert all(s.co.x == v0.co.x for _, s in ring), [tuple(s.co) for _, s in ring]
points = loop_points(bm, hover, .25)
x = v0.co.x + .25 * (v1.co.x - v0.co.x)
assert len(points) == 1 and len(points[0]) == 4, points
assert sorted(round(p.y, 6) for p in points[0]) == [0, 1, 2, 3] and all(close(p, (x, p.y, 0)) for p in points[0]), points
ys = [p.y for p in points[0]]
assert ys == sorted(ys) or ys == sorted(ys, reverse=True), ys      # ring order along the polyline
before = counts(bm)
new = insert_loops(bm, hover, .25)
assert len(new) == 3 and counts(bm) == (before[0] + 4, before[1] + 4 + 3, before[2] + 3), (counts(bm), before)
for e in new:
    assert all(close(v.co, (x, v.co.y, 0)) for v in e.verts), [tuple(v.co) for v in e.verts]
    assert len(e.link_faces) == 2 and all(len(f.verts) == 4 for f in e.link_faces)
assert sorted(round(v.co.y, 6) for v in {v for e in new for v in e.verts}) == [0, 1, 2, 3]
assert all(len(f.verts) == 4 for f in bm.faces)
check_manifold(bm)
bm.free()
ok('grid loop at t=0.25 from verts[0] lands exactly, preview matches, 3 quads split into 6')

# --- Centred (Ctrl+MMB) and t measured from verts[0]
for t in (.5, .8):
    bm, V = grid(3, 3)
    hover = edge(bm, V, (1, 1), (2, 1))
    v0, v1 = hover.verts
    x = v0.co.x + t * (v1.co.x - v0.co.x)
    new = insert_loops(bm, hover, t)
    assert all(close(v.co, (x, v.co.y, 0)) for e in new for v in e.verts)
    bm.free()
ok('centred loop at exactly 50%, t=0.8 measured from the hovered verts[0]')

# --- count=3: even spacing, t ignored
bm, V = grid(3, 3)
hover = edge(bm, V, (1, 1), (2, 1))
before = counts(bm)
polys = loop_points(bm, hover, .9, count=3)
assert len(polys) == 3 and all(len(p) == 4 for p in polys)
assert [round(p[0].x, 6) for p in polys] == [1.25, 1.5, 1.75] or [round(p[0].x, 6) for p in polys] == [1.75, 1.5, 1.25]
new = insert_loops(bm, hover, .9, count=3)
assert len(new) == 9 and counts(bm) == (before[0] + 12, before[1] + 12 + 9, before[2] + 9), counts(bm)
xs = sorted({round(v.co.x, 6) for e in new for v in e.verts})
assert xs == [1.25, 1.5, 1.75], xs
assert all(len(f.verts) == 4 for f in bm.faces)
check_manifold(bm)
bm.free()
ok('count=3 puts loops at 1/4, 1/2, 3/4 of every ring edge, ignoring t')

# --- Invalid input
bm, V = grid(1, 1)
loose = bm.edges.new((bm.verts.new((5, 5, 5)), bm.verts.new((6, 5, 5))))
e = edge(bm, V, (0, 0), (1, 0))
for args, kw in (((loose, .5), {}), ((e, 0.0), {}), ((e, 1.0), {}), ((e, -.2), {}), ((e, .5), {'count': 0})):
    try:
        insert_loops(bm, *args, **kw)
    except ValueError as exc:
        assert str(exc), exc
    else:
        raise AssertionError(('no ValueError', args, kw))
insert_loops(bm, e, 1.5, count=2)       # t is ignored for count > 1
bm.free()
ok('ValueError for a loose edge, t outside (0, 1) and count < 1')

# --- Border edge with a single quad
bm, V = grid(1, 1)
e = edge(bm, V, (0, 0), (1, 0))
ring, closed = edge_ring(bm, e)
assert not closed and len(ring) == 2
new = insert_loops(bm, e, .3)
assert len(new) == 1 and counts(bm) == (6, 7, 2), counts(bm)
check_manifold(bm)
bm.free()
ok('a border edge of a single quad cuts that quad in two')

# --- Hidden faces stop the ring
bm, V = grid(1, 4)
hidden = next(f for f in bm.faces if abs(f.calc_center_median().y - 2.5) < 1e-6)
hidden.hide = True
hover = edge(bm, V, (0, 1), (1, 1))
ring, closed = edge_ring(bm, hover)
assert not closed and sorted(round(e.verts[0].co.y) for e, _ in ring) == [0, 1, 2], ring
new = insert_loops(bm, hover, .5)
assert len(new) == 2 and len(hidden.verts) == 5
bm.free()
ok('a hidden face stops the ring (its boundary gets the vertex, it is not cut across)')

# --- Ring of length 1: edge between two triangles
bm = bmesh.new()
a, b, c, d = (bm.verts.new(p) for p in ((0, 0, 0), (1, 0, 0), (.5, 1, 0), (.5, -1, 0)))
bm.faces.new((a, b, c))
bm.faces.new((b, a, d))
e = bm.edges.get((a, b))
ring, closed = edge_ring(bm, e)
assert ring == [(e, e.verts[0])] and not closed
pts = loop_points(bm, e, .5)
assert len(pts) == 1 and len(pts[0]) == 1 and close(pts[0][0], (.5, 0, 0))
try:
    insert_loops(bm, e, .5)
except ValueError:
    pass
else:
    raise AssertionError('ring without quads must raise')
assert counts(bm) == (4, 5, 2)
bm.free()
ok('a ring of length 1 (no quads) previews one point and refuses to cut without touching the mesh')

# --- Closed ring around a cylinder: exact counts, no duplicate cut where it closes
bm, rings = tube(12, (0, 1, 2))
hover = bm.edges.get((rings[0][3], rings[1][3]))
ring, closed = edge_ring(bm, hover)
assert closed and len(ring) == 12 and len({e for e, _ in ring}) == 12 and ring[0][0] == hover
assert all(s.co.z == hover.verts[0].co.z for _, s in ring)
pts = loop_points(bm, hover, .25)
assert len(pts) == 1 and len(pts[0]) == 13 and close(pts[0][0], pts[0][-1]) and all(abs(p.z - .25) < 1e-6 for p in pts[0])
assert counts(bm) == (36, 60, 24)
new = insert_loops(bm, hover, .25)
assert len(new) == 12 and counts(bm) == (48, 84, 36), counts(bm)
assert all(abs(v.co.z - .25) < 1e-6 for e in new for v in e.verts)
assert all(len(v.link_edges) == 4 for e in new for v in e.verts)
check_manifold(bm)
new = insert_loops(bm, hover, .5, count=2)
assert len(new) == 24 and counts(bm) == (72, 132, 60), counts(bm)
check_manifold(bm)
bm.free()
ok('closed ring around a cylinder: 12 new verts / 12 new faces per loop, closes without a double cut')

# --- Ring stopping at triangles on both sides
bm = bmesh.new()
P = {k: bm.verts.new((k[0], k[1], 0)) for k in ((0, 0), (1, 0), (0, 1), (1, 1), (0, 2), (1, 2))}
low, high = bm.verts.new((.5, -1, 0)), bm.verts.new((.5, 3, 0))
for j in (0, 1):
    bm.faces.new((P[0, j], P[1, j], P[1, j + 1], P[0, j + 1]))
tri_low = bm.faces.new((P[1, 0], P[0, 0], low))
tri_high = bm.faces.new((P[0, 2], P[1, 2], high))
hover = bm.edges.get((P[0, 1], P[1, 1]))
ring, closed = edge_ring(bm, hover)
assert not closed and len(ring) == 3 and {round(e.verts[0].co.y) for e, _ in ring} == {0, 1, 2}
new = insert_loops(bm, hover, .5)
assert len(new) == 2 and counts(bm) == (11, 16, 6), counts(bm)
assert len(tri_low.verts) == 4 and len(tri_high.verts) == 4
assert any(close(v.co, (.5, 0, 0)) for v in tri_low.verts) and any(close(v.co, (.5, 2, 0)) for v in tri_high.verts)
check_manifold(bm)
bm.free()
ok('ring stops at a triangle on both ends; the split vertex stays on each triangle (now 4-sided)')

# --- Ring stopping at n-gons, in Edit Mode, with materials, smooth and face attributes preserved
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
bpy.ops.mesh.primitive_cylinder_add(vertices=8, end_fill_type='NGON')
obj = ctx.object
for name in ('Caps', 'Sides'):
    obj.data.materials.append(bpy.data.materials.new(name))
attr = obj.data.attributes.new('tag', 'INT', 'FACE')
for poly in obj.data.polygons:
    poly.material_index = 1 if len(poly.vertices) == 4 else 0
    poly.use_smooth = len(poly.vertices) == 4
    attr.data[poly.index].value = 100 + poly.index
bpy.ops.object.mode_set(mode='EDIT')
bm = bmesh.from_edit_mesh(obj.data)
tag = bm.faces.layers.int['tag']
caps = [f for f in bm.faces if len(f.verts) == 8]
side = next(f for f in bm.faces if len(f.verts) == 4)
side_tag = side[tag]
cap_edge = next(e for e in side.edges if all(f in caps or f == side for f in e.link_faces) and
                any(f in caps for f in e.link_faces))
ring, closed = edge_ring(bm, cap_edge)
assert not closed and len(ring) == 2, ring
assert counts(bm) == (16, 24, 10)
new = insert_loops(bm, cap_edge, .4)
assert len(new) == 1 and counts(bm) == (18, 27, 11), counts(bm)
assert sorted(len(f.verts) for f in caps) == [9, 9]
pieces = new[0].link_faces
assert len(pieces) == 2 and all(f.material_index == 1 and f.smooth and f[tag] == side_tag for f in pieces), \
    [(f.material_index, f.smooth, f[tag]) for f in pieces]
vertical = next(e for e in side.edges if not any(f in caps for f in e.link_faces) and e != new[0])
before = counts(bm)
new = insert_loops(bm, vertical, .5, count=4)
assert len(new) == 4 * 9 and counts(bm) == (before[0] + 4 * 9, before[1] + 4 * 9 + 4 * 9, before[2] + 4 * 9), \
    (counts(bm), before)
assert all(f.material_index == 1 and f.smooth for e in new for f in e.link_faces)
tags = {f[tag] for e in new for f in e.link_faces}
assert tags == {100 + i for i in range(10)} - {f[tag] for f in caps}, tags
bmesh.update_edit_mesh(obj.data)
bpy.ops.object.mode_set(mode='OBJECT')
assert len(obj.data.polygons) == before[2] + 36
ok('ring ends at the cylinder caps (n-gons gain the vertex); material, smooth and face attributes kept')

# --- Mixed edge orientation: t stays on the same side along the ring
bm, V = grid(4, 6, mixed=True)
hover = edge(bm, V, (2, 3), (3, 3))
orders = {e.verts[0].co.x for e, _ in edge_ring(bm, hover)[0]}
assert orders == {2.0, 3.0}, orders     # the ring really has both vertex orders
for t in (.2, .7):
    bm2 = bm.copy()
    h2 = next(e for e in bm2.edges if {tuple(v.co) for v in e.verts} == {tuple(v.co) for v in hover.verts})
    v0, v1 = h2.verts
    x = v0.co.x + t * (v1.co.x - v0.co.x)
    ring, _ = edge_ring(bm2, h2)
    assert len(ring) == 7 and all(s.co.x == v0.co.x for _, s in ring)
    new = insert_loops(bm2, h2, t)
    assert len(new) == 6 and all(close(v.co, (x, v.co.y, 0)) for e in new for v in e.verts), \
        sorted(tuple(v.co) for e in new for v in e.verts)
    bm2.free()
bm.free()
ok('mixed edge vertex order along the ring: every cut at t from the hovered verts[0] side')

# --- UV interpolation on every UV layer (and corner colors), per face, even with split UVs
bm, V = grid(3, 3)
uv_a, uv_b = bm.loops.layers.uv.new('UVMap'), bm.loops.layers.uv.new('Second')
col = bm.loops.layers.float_color.new('Col')
fid = bm.faces.layers.int.new('fid')
corner = {}
for f in bm.faces:
    f[fid] = f.index
    for l in f.loops:
        x, y = l.vert.co.x, l.vert.co.y
        l[uv_a].uv = (x * .3 + f.index * .01, y * .25 - f.index * .02)      # every face its own island
        l[uv_b].uv = (y * y * .1, x * .5 + .3)
        l[col] = (x / 3, y / 3, f.index / 9, 1)
        corner[f.index, tuple(l.vert.co)] = (l[uv_a].uv.copy(), l[uv_b].uv.copy(), Vector(l[col]))
hover = edge(bm, V, (1, 1), (2, 1))
spans = [(tuple(s.co), tuple(e.other_vert(s).co)) for e, s in edge_ring(bm, hover)[0]]
old = set(bm.verts)
t = .3
new = insert_loops(bm, hover, t)
checked = 0
for v in set(bm.verts) - old:
    s, e = next((s, e) for s, e in spans if close(v.co, Vector(s).lerp(Vector(e), t)))
    for l in v.link_loops:
        f = l.face[fid]
        (ua0, ub0, c0), (ua1, ub1, c1) = corner[f, s], corner[f, e]
        assert close(l[uv_a].uv, ua0.lerp(ua1, t)), (l[uv_a].uv, ua0.lerp(ua1, t))
        assert close(l[uv_b].uv, ub0.lerp(ub1, t)), (l[uv_b].uv, ub0.lerp(ub1, t))
        assert close(l[col], c0.lerp(c1, t))
        checked += 1
assert checked == 4 + 4 + 2 + 2, checked      # inner new verts: 4 corners, border ones: 2
for f in bm.faces:                       # untouched corners keep their UVs
    for l in f.loops:
        key = (f[fid], tuple(l.vert.co))
        if key in corner:
            assert close(l[uv_a].uv, corner[key][0])
bm.free()
ok('new corners get the linear interpolation of their own face\'s UVs on both UV layers and corner colors')

# --- Shape keys: real mesh object in Edit Mode, interpolated in every key
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o, do_unlink=True)
bm, V = grid(3, 2)
mesh = bpy.data.meshes.new('Keys')
bm.to_mesh(mesh)
bm.free()
obj = bpy.data.objects.new('Keys', mesh)
ctx.collection.objects.link(obj)
ctx.view_layer.objects.active = obj
obj.shape_key_add(name='Basis')
for name, fn in (('Lift', lambda c: (c.x, c.y, c.x * c.x)), ('Twist', lambda c: (c.x + c.y * c.y, c.y, 1.0))):
    key = obj.shape_key_add(name=name)
    for d in key.data:
        d.co = fn(d.co)
obj.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
bm = bmesh.from_edit_mesh(obj.data)
layers = {name: bm.verts.layers.shape[name] for name in ('Lift', 'Twist')}
hover = next(e for e in bm.edges if {tuple(v.co) for v in e.verts} == {(1, 1, 0), (2, 1, 0)})
spans = [(s, e.other_vert(s)) for e, s in edge_ring(bm, hover)[0]]
expect = []
t = .25
for s, e in spans:
    expect.append((s.co.lerp(e.co, t), {n: Vector(s[l]).lerp(Vector(e[l]), t) for n, l in layers.items()}))
old = set(bm.verts)
insert_loops(bm, hover, t)
fresh = set(bm.verts) - old
assert len(fresh) == 3
for v in fresh:
    co, keys = next(x for x in expect if close(x[0], v.co))
    for n, l in layers.items():
        assert close(v[l], keys[n]), (n, v[l], keys[n])
bmesh.update_edit_mesh(obj.data)
bpy.ops.object.mode_set(mode='OBJECT')
blocks = obj.data.shape_keys.key_blocks
for co, keys in expect:
    i = next(i for i, d in enumerate(blocks['Basis'].data) if close(d.co, co))
    for n in ('Lift', 'Twist'):
        assert close(blocks[n].data[i].co, keys[n]), (n, blocks[n].data[i].co, keys[n])
ok('new vertices are interpolated in every shape key (and survive leaving Edit Mode)')

# --- Edge flow on a curved tube: new vertices follow the curvature, preview matches
zs = (-1.5, -.5, .5, 1.5)
bm, rings = tube(16, zs, [sqrt(4 - z * z) for z in zs])
hover = bm.edges.get((rings[1][0], rings[2][0]))
linear = sqrt(4 - .25)
preview = loop_points(bm, hover, .5, edge_flow=True)[0]
plain = loop_points(bm, hover, .5)[0]
new = insert_loops(bm, hover, .5, edge_flow=True)
radii = [Vector((v.co.x, v.co.y)).length for e in new for v in e.verts]
assert all(abs(Vector((p.x, p.y)).length - linear) < 1e-5 for p in plain)
assert all(abs(r - 2) < abs(linear - 2) * .25 for r in radii), (radii, linear)
assert all(abs(v.co.z) < 1e-5 for e in new for v in e.verts)
assert all(any(close(p, v.co) for p in preview) for e in new for v in e.verts)
bm.free()
# A dented tube (middle ring pushed in): the loop next to the dent bends into it, as Maya Edge Flow.
zs = (-1, -.5, 0, .5, 1)
bm, rings = tube(16, zs, [1, 1, .7, 1, 1])
hover = bm.edges.get((rings[2][0], rings[3][0]))
a, b, a2, b2 = Vector((.7, 0)), Vector((1, .5)), Vector((1, -.5)), Vector((1, 1))
expected = cut_loops._flow(a, b, a2, b2, .5)
new = insert_loops(bm, hover, .5, edge_flow=True)
for v in {v for e in new for v in e.verts}:
    r = Vector((v.co.x, v.co.y)).length
    assert abs(r - expected.x) < 1e-5 and abs(v.co.z - expected.y) < 1e-5 and r < .85 - .01, (r, v.co.z, expected)
check_manifold(bm)
bm.free()
ok('edge_flow puts the new loop on the curve through the neighbouring loops (curved and dented tubes)')

# --- Mobius strip: the ring closes with the sides swapped -> cut at t and 1-t, one loop around twice
n = 12


def mobius():
    bm = bmesh.new()
    rungs = []
    for i in range(n):
        ang, twist = tau * i / n, tau * i / n / 2
        c = Vector((cos(ang) * 3, sin(ang) * 3, 0))
        w = Vector((cos(ang) * cos(twist), sin(ang) * cos(twist), sin(twist)))
        rungs.append((bm.verts.new(c - w * .5), bm.verts.new(c + w * .5)))
    for i in range(n):
        (a0, a1), (b0, b1) = rungs[i], rungs[(i + 1) % n]
        if i == n - 1:
            b0, b1 = b1, b0
        bm.faces.new((a0, a1, b1, b0))
    return bm, rungs


bm, rungs = mobius()
hover = bm.edges.get(rungs[0])
ring, closed = edge_ring(bm, hover)
assert closed and len(ring) == n
pts = loop_points(bm, hover, .25)
assert len(pts) == 1 and len(pts[0]) == 2 * n + 1 and close(pts[0][0], pts[0][-1])
new = insert_loops(bm, hover, .25)
assert len(new) == 2 * n and counts(bm) == (4 * n, 2 * n + 2 * n + 3 * n, 3 * n), counts(bm)
check_manifold(bm)
bm.free()
bm, rungs = mobius()
hover = bm.edges.get(rungs[0])
new = insert_loops(bm, hover, .5)
assert len(new) == n and counts(bm) == (3 * n, 2 * n + n + 2 * n, 2 * n), counts(bm)
check_manifold(bm)
bm.free()
ok('Mobius strip: ring closes swapped, t=0.25 cuts each rung twice (one loop going around twice), 0.5 once')

# --- A ring that comes back across a face it already crossed: stops there, no double split, no crash
W = H = 5
bm = bmesh.new()
G = {}
for i in range(W + 1):
    for j in range(H + 1):
        key = (j, H) if i == W and j <= 2 else (i, j)
        if key not in G:
            G[key] = bm.verts.new((i, j, 0) if key == (i, j) else (j, H, 0))
        G[i, j] = G[key]
for i in range(W):
    for j in range(H):
        bm.faces.new((G[i, j], G[i + 1, j], G[i + 1, j + 1], G[i, j + 1]))
check_manifold(bm)
hover = bm.edges.get((G[2, 0], G[2, 1]))
ring, closed = edge_ring(bm, hover)
edges = [e for e, _ in ring]
assert not closed and len(edges) == len(set(edges)), ring
before = counts(bm)
new = insert_loops(bm, hover, .5)
assert counts(bm)[0] == before[0] + len(ring) and len(new) == counts(bm)[2] - before[2], (counts(bm), before, len(ring))
check_manifold(bm)
bm.free()
ok(f'self-crossing ring ({len(ring)} edges) stops at the face it already crossed; every edge split once')

# --- Performance: 200 x 200 grid, ring of 201 edges, 10 loops; and a 5000-edge closed ring with 20 loops
bm, V = grid(200, 200)
hover = edge(bm, V, (100, 50), (101, 50))
start = time.perf_counter()
pts = loop_points(bm, hover, .5, count=10)
new = insert_loops(bm, hover, .5, count=10)
took = time.perf_counter() - start
assert len(pts) == 10 and len(new) == 10 * 200 and took < 1.0, (len(new), took)
bm.free()
bm, rings = tube(5000, (0, 1))
hover = bm.edges.get((rings[0][0], rings[1][0]))
start = time.perf_counter()
new = insert_loops(bm, hover, .5, count=20)
took2 = time.perf_counter() - start
assert len(new) == 20 * 5000 and counts(bm)[0] == 10000 + 20 * 5000 and took2 < 6.0, took2
bm.free()
ok(f'performance: 200x200 grid ring x10 loops in {took:.3f} s; 5000-edge ring x20 loops in {took2:.2f} s')

print(f'RESULT cut_loops {passed} passed', flush=True)


# ---- review regressions (GPT): crease, non-manifold edge, cuts at a vertex, selection, edge-flow overshoot
import bmesh as _bm
from mathutils import Vector as _V
from uv_workbench import cut_loops as _cl


def _grid(xs, ys):
    bm = _bm.new()
    verts = [[bm.verts.new((x, y, 0)) for x in xs] for y in ys]
    for j in range(len(ys) - 1):
        for i in range(len(xs) - 1):
            bm.faces.new((verts[j][i], verts[j][i + 1], verts[j + 1][i + 1], verts[j + 1][i]))
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    return bm


bm = _grid((0, 1), (0, 1))
crease = bm.verts.layers.float.new("crease_vert")
for v in bm.verts:
    v[crease] = 1.0
edge = next(e for e in bm.edges if all(abs(v.co.y) < 1e-6 for v in e.verts))
_cl.insert_loops(bm, edge, .5)
assert all(v[crease] == 0.0 for v in bm.verts if abs(v.co.x - .5) < 1e-6)
print("PASS new loop vertices start without vertex crease", flush=True)

bm = _grid((0, 1, 2), (0, 1))
edge = next(e for e in bm.edges if all(abs(v.co.x - 1) < 1e-6 for v in e.verts))
extra = bm.verts.new((1, .5, 1))
bm.faces.new((edge.verts[0], edge.verts[1], extra))
try:
    _cl.insert_loops(bm, edge, .5)
    raise AssertionError("non-manifold edge accepted")
except ValueError:
    pass
print("PASS an edge shared by three faces is refused", flush=True)

bm = _grid((100, 100.001), (0, 1))
edge = next(e for e in bm.edges if all(abs(v.co.y) < 1e-6 for v in e.verts))
faces = len(bm.faces)
try:
    _cl.insert_loops(bm, edge, .001)
    raise AssertionError("cut on top of a vertex accepted")
except ValueError:
    pass
assert len(bm.faces) == faces
print("PASS a cut that would land on a vertex is refused without changes", flush=True)

bm = _grid((0, 1), (0, 1))
for f in bm.faces:
    f.select_set(True)
edge = next(e for e in bm.edges if all(abs(v.co.y) < 1e-6 for v in e.verts))
_cl.insert_loops(bm, edge, .5)
assert all(v.select for v in bm.verts), [v.select for v in bm.verts]
print("PASS cutting a selected face keeps the new vertices selected", flush=True)

bm = _grid((0, 2, 2.1, 2.2), (0, 1))
edge = next(e for e in bm.edges if all(abs(v.co.y) < 1e-6 for v in e.verts) and
            {round(v.co.x, 3) for v in e.verts} == {2.0, 2.1})
_cl.insert_loops(bm, edge, .5, edge_flow=True)
bm.normal_update()
new = [v for v in bm.verts if 2.001 < v.co.x < 2.099]
assert len(new) == 2 and all(abs(v.co.x - 2.05) < .01 for v in new) and all(f.normal.z > 0 for f in bm.faces), [v.co.x for v in new]
print("PASS edge flow stays between the neighbouring loops on uneven spacing", flush=True)
print("RESULT cut_loops review regressions passed", flush=True)

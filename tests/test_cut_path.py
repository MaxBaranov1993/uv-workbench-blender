"""Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_cut_path.py"""

from itertools import pairwise
from pathlib import Path
from time import perf_counter
import sys

import bmesh
import bpy
from mathutils import Vector

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uv_workbench.cut_path import CutPoint, cut_path


DOWN = (0, 0, -1)


def grid(nx, ny, height=None):
    bm = bmesh.new()
    vs = [[bm.verts.new((x, y, height(x, y) if height else 0)) for x in range(nx + 1)] for y in range(ny + 1)]
    faces = [[bm.faces.new((vs[y][x], vs[y][x + 1], vs[y + 1][x + 1], vs[y + 1][x]))
              for x in range(nx)] for y in range(ny)]
    return bm, vs, faces


def counts(bm, verts, edges, faces):
    actual = len(bm.verts), len(bm.edges), len(bm.faces)
    assert actual == (verts, edges, faces), (actual, (verts, edges, faces))


def xyz(v):
    return tuple(round(c, 5) for c in v.co)


def positions(vs, expected):
    assert sorted(map(xyz, vs)) == sorted(expected), (list(map(xyz, vs)), expected)


def stroke(edges, *polylines):
    expected = {frozenset(pair) for line in polylines for pair in pairwise(line)}
    actual = [frozenset(xyz(v) for v in edge.verts) for edge in edges]
    assert len(actual) == len(expected) and set(actual) == expected, (actual, expected)
    assert all(edge.is_manifold for edge in edges)


def edge_point(bm, a, b, t):
    return CutPoint('EDGE', bm.edges.get((a, b)), a.co.lerp(b.co, t))


def vert_point(v):
    return CutPoint('VERT', v, v.co.copy())


def face_point(f, xyz):
    return CutPoint('FACE', f, Vector(xyz))


def unchanged_on_error(bm, points, view=DOWN):
    def snapshot():
        shapes = list(bm.verts.layers.shape.values())
        uvs = list(bm.loops.layers.uv.values())
        return ([(v, v.co[:], v.normal[:], v.select, v.hide, v.index, tuple(v[key][:] for key in shapes))
                 for v in bm.verts],
                [(e, tuple(e.verts), e.select, e.hide, e.index) for e in bm.edges],
                [(f, tuple(f.verts), f.normal[:], f.material_index, f.smooth, f.select, f.hide, f.index)
                 for f in bm.faces],
                [(l, tuple(l[uv].uv[:] for uv in uvs)) for f in bm.faces for l in f.loops])

    before = snapshot()
    try:
        cut_path(bm, points, view)
    except ValueError as error:
        assert str(error) and len(str(error)) < 100, str(error)
    else:
        raise AssertionError("Expected a ValueError")
    assert snapshot() == before, "A failed path changed the original BMesh"


def valid_faces(bm, area):
    assert all(f.calc_area() > 0 and len(set(f.verts)) == len(f.verts) for f in bm.faces)
    assert abs(sum(f.calc_area() for f in bm.faces) - area) < 1e-5
    assert all(e.calc_length() > 0 and e.link_faces for e in bm.edges)


def test_corner_to_corner():
    bm, vs, faces = grid(1, 1)
    a, b = vs[0][0], vs[1][1]
    # Duplicate clicks from three different hit modes, including an exact edge endpoint.
    picks = [vert_point(a), edge_point(bm, vs[0][1], a, 1), face_point(faces[0][0], a.co),
             edge_point(bm, b, vs[1][0], 0), vert_point(b)]
    edges, verts = cut_path(bm, picks, DOWN)
    counts(bm, 4, 5, 2)
    positions(verts, [])
    stroke(edges, [(0, 0, 0), (1, 1, 0)])
    assert all(len(f.verts) == 3 for f in bm.faces)
    assert cut_path(bm, [vert_point(a), vert_point(a)], DOWN) == ([], [])
    assert cut_path(bm, [vert_point(a), vert_point(b)], DOWN) == ([], [])
    counts(bm, 4, 5, 2)
    bm.free()


def test_folded_view_plane():
    bm, vs, _ = grid(2, 1, lambda x, y: max(x - 1, 0))
    a = edge_point(bm, vs[0][0], vs[1][0], .2)
    b = edge_point(bm, vs[1][2], vs[0][2], .2)
    edges, verts = cut_path(bm, [a, b], (.5, 0, 1))
    path = [(0, .2, 0), (1, .6, 0), (2, .8, 1)]
    counts(bm, 9, 12, 4)
    positions(verts, path)
    stroke(edges, path)
    bm.free()


def test_existing_vertex():
    bm, vs, _ = grid(2, 2)
    center = vs[1][1]
    a = edge_point(bm, vs[0][0], vs[1][0], .25)
    b = edge_point(bm, vs[1][2], vs[2][2], .75)
    edges, verts = cut_path(bm, [a, b], DOWN)
    counts(bm, 11, 16, 6)
    positions(verts, [(0, .25, 0), (2, 1.75, 0)])
    stroke(edges, [(0, .25, 0), (1, 1, 0), (2, 1.75, 0)])
    assert all(center in e.verts[:] for e in edges) and len(center.link_edges) == 6
    bm.free()


def test_sphere_meridian():
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16)
    obj = bpy.context.object
    mesh = obj.data
    bm = bmesh.new()
    bm.from_mesh(mesh)
    picks = [vert_point(min(bm.verts, key=lambda v: (v.co - Vector((0, -.38268, z))).length))
             for z in (-.92388, .92388)]
    before = tuple(map(set, (bm.verts, bm.edges, bm.faces)))
    assert cut_path(bm, picks, (0, 1, 0)) == ([], [])
    assert tuple(map(set, (bm.verts, bm.edges, bm.faces))) == before
    bm.free()
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def test_diagonal_through_grid_vertices():
    for n, size in ((10, 1), (200, 10)):
        bm = bmesh.new()
        bmesh.ops.create_grid(bm, x_segments=n, y_segments=n, size=size)
        # Map the stored float32 coordinates back to integer grid indices.
        step = 2 * size / n
        lattice = {(round((v.co.x + size) / step), round((v.co.y + size) / step)): v for v in bm.verts}
        picks = [vert_point(lattice[0, 0]), vert_point(lattice[n, n // 2])]
        edges, verts = cut_path(bm, picks, DOWN)
        counts(bm, (n + 1)**2 + n // 2, 2*n*(n + 1) + n + n // 2, n*n + n)
        assert len(edges) == n and len(verts) == n // 2
        existing = {v for edge in edges for v in edge.verts} - set(verts)
        assert existing == {lattice[2*i, i] for i in range(n // 2 + 1)}
        assert min(e.calc_length() for e in bm.edges) > .49 * step
        bm.free()


def test_near_boundary_picks():
    bm, vs, faces = grid(1, 1)
    for v in bm.verts:
        v.co *= 1.5
    face = faces[0][0]
    pick = face_point(face, (.75, 3e-6, 0))
    tip = edge_point(bm, vs[1][1], vs[0][1], 2e-6)
    edges, verts = cut_path(bm, [pick, tip], DOWN)
    counts(bm, 5, 6, 2)
    assert len(verts) == 1 and verts[0].co[:] == (.75, 0, 0) and verts[0].is_boundary
    assert len(edges) == 1 and set(edges[0].verts) == {verts[0], vs[1][1]}
    bm.free()


def test_distinct_millimeter_mesh_cuts():
    # At 1000, one float32 step is 2**-14. Translation on an unrelated axis
    # must also preserve the much finer spacing available near y=0.
    for offset, gap in (((0, 0, 0), 5e-8), ((1000, 0, 1000), 5e-8),
                        ((1000, 1000, 1000), 2 * 2**-14)):
        bm, vs, faces = grid(1, 1)
        for v in bm.verts:
            v.co = Vector(offset) + v.co * .001
        face = faces[0][0]
        coords = [(vs[0][i].co.x, offset[1] + y, offset[2])
                  for i, y in ((0, gap), (1, gap), (1, 2*gap), (0, 2*gap))]
        picks = [face_point(face, co) for co in coords]
        edges, verts = cut_path(bm, picks, DOWN)
        counts(bm, 8, 10, 3)
        expected = [p.co[:] for p in picks]
        assert {v.co[:] for v in verts} == set(expected)
        assert {frozenset(v.co[:] for v in e.verts) for e in edges} == {
            frozenset(expected[:2]), frozenset(expected[2:])}
        bm.free()


def test_translated_grid_vertices():
    bm, vs, _ = grid(3, 3)
    for v in bm.verts:
        v.co = Vector((1000, 0, 0)) + v.co * (.001 / 3)
    # One third of a millimeter rounds differently along x and y.
    diagonal = [vs[i][i] for i in range(4)]
    edges, verts = cut_path(bm, [vert_point(diagonal[0]), vert_point(diagonal[-1])], DOWN)
    assert not verts
    assert {frozenset(e.verts) for e in edges} == set(map(frozenset, pairwise(diagonal)))
    counts(bm, 16, 27, 12)
    bm.free()


def test_warped_ngon():
    bm = bmesh.new()
    coords = [(1, 3, -.9521), (2, 3, -1.7358), (3, 3, .0235), (3, 4, .0233),
              (2, 4, -1.7218), (2, 5, -.4047), (1, 5, -.222), (0, 5, .286),
              (0, 4, 1.2165), (0, 3, 1.2264)]
    vs = [bm.verts.new(co) for co in coords]
    face = bm.faces.new(vs)
    picks = [edge_point(bm, vs[5], vs[6], .7248), face_point(face, (1.79416, 4.54853, -.96174)),
             edge_point(bm, vs[4], vs[5], .5)]
    edges, verts = cut_path(bm, picks, (-.6725, .0596, -1))
    counts(bm, 13, 14, 2)
    points = [tuple(round(c, 5) for c in p.co) for p in picks]
    positions(verts, points)
    stroke(edges, points)
    bm.free()


def test_self_crossing_boundary():
    bm = bmesh.new()
    vs = [bm.verts.new((x, y, 0)) for x, y in ((0, 0), (3, 0), (0, 2), (2, 2))]
    face = bm.faces.new(vs)
    # Both segments are inside one lobe, but neither projection can turn the
    # crossed rim into a simple BMesh face subdivision.
    picks = [edge_point(bm, vs[0], vs[1], .25), face_point(face, (1.2, .2, 0)),
             edge_point(bm, vs[1], vs[2], .1)]
    unchanged_on_error(bm, picks)
    bm.free()


def test_repeated_edge():
    bm, vs, _ = grid(1, 1)
    left = [edge_point(bm, vs[0][0], vs[1][0], t) for t in (.75, .25, .5)]
    right = [edge_point(bm, vs[0][1], vs[1][1], t) for t in (.75, .25, .5)]
    edges, verts = cut_path(bm, [left[0], right[0], right[1], left[1], left[2], right[2]], DOWN)
    rows = [[(0, y, 0), (1, y, 0)] for y in (.25, .5, .75)]
    counts(bm, 10, 13, 4)
    positions(verts, [p for row in rows for p in row])
    stroke(edges, *rows)
    valid_faces(bm, 1)
    bm.free()


def test_face_tips_and_crossing():
    bm, _, faces = grid(1, 1)
    points = [(.2, .3, 0), (.7, .7, 0)]
    edges, verts = cut_path(bm, [face_point(faces[0][0], p) for p in points], DOWN)
    counts(bm, 6, 7, 2)
    positions(verts, points)
    stroke(edges, points)
    valid_faces(bm, 1)
    bm.free()

    bm, _, faces = grid(1, 1)
    points = [(0, .2, 0), (1, .8, 0), (1, .2, 0), (0, .8, 0)]
    mid = (.5, .5, 0)
    edges, verts = cut_path(bm, [face_point(faces[0][0], p) for p in points], DOWN)
    counts(bm, 9, 12, 4)
    positions(verts, [*points, mid])
    stroke(edges, [points[0], mid, points[1]], [points[2], mid, points[3]])
    valid_faces(bm, 1)
    bm.free()


def test_nearby_crossings():
    # Several intersections at acute angles used to leave unattached stroke edges.
    bm, _, faces = grid(1, 1)
    points = [(.408, .483), (.439, .199), (.187, .385), (.711, .388), (.884, .894),
              (.719, .275), (.479, .652), (.853, .347), (.857, .852), (.906, .719)]
    picks = [face_point(faces[0][0], (*xy, 0)) for xy in points]
    edges, verts = cut_path(bm, picks, DOWN)
    counts(bm, 22, 34, 13)
    assert len(verts) == 18 and len(edges) == 25 and all(e.is_manifold for e in edges)
    assert set((*xy, 0) for xy in points) <= {xyz(v) for v in verts}
    for a, b in pairwise(picks):
        delta = b.co - a.co
        direction = delta.normalized()
        pieces = [e for e in edges if all((v.co - a.co).cross(direction).length < 1e-6
                                          and -1e-6 <= (v.co - a.co).dot(direction) <= delta.length + 1e-6
                                          for v in e.verts)]
        assert abs(sum(e.calc_length() for e in pieces) - delta.length) < 2e-6
    valid_faces(bm, 1)
    bm.free()


def test_triangle_and_concave_ngon():
    bm = bmesh.new()
    coords = [(0, 0), (3, 0), (3, 2), (2, 2), (2, 1), (1, 1), (1, 2), (0, 2)]
    vs = [bm.verts.new((x, y, 0)) for x, y in coords]
    face = bm.faces.new(vs)
    # Two intervals of the same U-shaped face are separated by empty space.
    unchanged_on_error(bm, [face_point(face, (.5, 1.5, 0)), face_point(face, (2.5, 1.5, 0))])
    triangle_tip = bm.verts.new((4, 1, 0))
    bm.faces.new((vs[2], vs[1], triangle_tip))
    a = edge_point(bm, vs[0], vs[-1], .25)
    b = edge_point(bm, vs[1], triangle_tip, .5)
    edges, verts = cut_path(bm, [a, b], DOWN)
    points = [(0, .5, 0), (3, .5, 0), (3.5, .5, 0)]
    counts(bm, 12, 15, 4)
    positions(verts, points)
    stroke(edges, points)
    valid_faces(bm, 6)
    bm.free()


def test_cube_ring():
    for explicit_close in (False, True):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=2)
        coords = [(0, -1, 0), (1, 0, 0), (0, 1, 0), (-1, 0, 0)]
        points = [face_point(next(f for f in bm.faces if (f.calc_center_median() - Vector(co)).length < 1e-6), co)
                  for co in coords]
        if explicit_close:
            points.append(points[0])
        edges, verts = cut_path(bm, points, (1, 0, 0), closed=not explicit_close)
        ring = [coords[0], (1, -1, 0), coords[1], (1, 1, 0),
                coords[2], (-1, 1, 0), coords[3], (-1, -1, 0)]
        counts(bm, 16, 24, 10)
        positions(verts, ring)
        stroke(edges, ring + ring[:1])
        assert all(sum(e in edges for e in v.link_edges) == 2 for v in verts)
        assert all(e.is_manifold for e in bm.edges)
        valid_faces(bm, 24)
        bm.free()


def test_hidden_and_disconnected():
    bm, vs, faces = grid(3, 1)
    first = edge_point(bm, vs[0][0], vs[1][0], .5)
    tip = face_point(faces[0][0], (.5, .5, 0))
    last = edge_point(bm, vs[0][3], vs[1][3], .5)
    faces[0][1].hide_set(True)
    unchanged_on_error(bm, [first, tip, last])
    unchanged_on_error(bm, [first, face_point(faces[0][1], (1.5, .5, 0))])
    counts(bm, 8, 10, 3)
    faces[0][1].hide_set(False)
    # A coincident but disconnected triangle must never be reached by a spatial weld.
    island = bm.faces.new([bm.verts.new(xyz(v)) for v in (vs[0][0], vs[0][1], vs[1][0])])
    unchanged_on_error(bm, [last, tip, vert_point(vs[0][0]), vert_point(island.verts[0])])
    counts(bm, 11, 13, 4)
    bm.free()


def test_shortest_visible_route():
    # Three short faces compete with a two-face detour around a tall prism.
    outline = [(0, 0), (1, 0), (2, 0), (3, 0), (1.5, 4)]
    for hidden in (False, True):
        bm = bmesh.new()
        low, high = [[bm.verts.new((x, y, z)) for x, y in outline] for z in (0, 1)]
        faces = [bm.faces.new((low[i - 1], low[i], high[i], high[i - 1])) for i in range(len(low))]
        faces[2].hide_set(hidden)
        picks = [edge_point(bm, low[i], high[i], .25) for i in (0, 3)]
        edges, verts = cut_path(bm, picks, (0, 1, 0))
        if hidden:
            line = [(0, 0, .25), (1.5, 4, .25), (3, 0, .25)]
            counts(bm, 13, 20, 7)
            assert faces[2].hide and len(faces[2].verts) == 4
        else:
            line = [(x, 0, .25) for x in range(4)]
            counts(bm, 14, 22, 8)
        positions(verts, line)
        stroke(edges, line)
        bm.free()


def test_edge_on_patch():
    # The knife plane contains the whole grid. A hidden cell forces two turns.
    bm, vs, faces = grid(4, 2)
    faces[0][2].hide_set(True)
    picks = [edge_point(bm, vs[0][x], vs[1][x], .5) for x in (0, 4)]
    edges, verts = cut_path(bm, picks, (0, 1, 0))
    counts(bm, 18, 28, 11)
    positions(verts, [(0, .5, 0), (1, .75, 0), (4, .5, 0)])
    stroke(edges, [(0, .5, 0), (1, .75, 0), (2, 1, 0)], [(3, 1, 0), (4, .5, 0)])
    assert faces[0][2].hide and len(faces[0][2].verts) == 4
    bm.free()


def test_retraced_segment():
    bm, vs, _ = grid(3, 4)
    t = .76289153
    picks = [vert_point(vs[4][1]), edge_point(bm, vs[1][2], vs[2][2], t)]
    edges, verts = cut_path(bm, picks, DOWN, closed=True)
    counts(bm, 23, 37, 15)
    line = [(1, 4, 0), (round(1 + 1 / (3 - t), 5), 3, 0),
            (round(1 + 2 / (3 - t), 5), 2, 0), (2, round(1 + t, 5), 0)]
    positions(verts, line[1:])
    stroke(edges, line)
    valid_faces(bm, 12)
    bm.free()


def test_enclosed_loop():
    bm, _, faces = grid(1, 1)
    points = [(.2, .2, 0), (.8, .2, 0), (.75, .8, 0)]
    edges, verts = cut_path(bm, [face_point(faces[0][0], p) for p in points], DOWN, closed=True)
    counts(bm, 7, 9, 3)
    positions(verts, points)
    stroke(edges, points + points[:1])
    valid_faces(bm, 1)
    assert any(set(f.verts) == set(verts) for f in bm.faces)
    bm.free()


def test_custom_data():
    bm = bmesh.new()
    uv1, uv2 = [bm.loops.layers.uv.new(name) for name in ('Detail', 'Paint')]
    heat = bm.loops.layers.float.new('Heat')
    tint = bm.loops.layers.float_color.new('Tint')
    tag = bm.faces.layers.int.new('Group')
    keys = [bm.verts.layers.shape.new(name) for name in ('Basis', 'Deform')]
    vs = [[bm.verts.new((x, y, 0)) for x in range(3)] for y in range(2)]
    faces = [bm.faces.new((vs[0][i], vs[0][i+1], vs[1][i+1], vs[1][i])) for i in range(2)]

    def key_pos(v):
        x, y, _ = v.co
        return Vector((2 * x + y, 4 - x, 1 + y * 3 + x * y))

    def corner_data(co, group):
        x, y, _ = co
        return ((x + group, .25 * y), (2 * y, 3 * x - group),
                x + 2 * y + group + x * y, (.1 * x, .2 * y, .25 * group, 1))

    for v in bm.verts:
        v[keys[0]] = v.co
        v[keys[1]] = key_pos(v)
    for i, face in enumerate(faces):
        face[tag], face.material_index, face.smooth = i + 1, 2 + i, bool(i)
        for l in face.loops:
            u, w, scalar, rgba = corner_data(l.vert.co, i + 1)
            l[uv1].uv, l[uv2].uv, l[heat], l[tint] = u, w, scalar, rgba

    points = [(0, .25, 0), (.5, .25, 0), (2, .75, 0)]
    picks = [edge_point(bm, vs[0][0], vs[1][0], .25), face_point(faces[0], points[1]),
             edge_point(bm, vs[0][2], vs[1][2], .75)]
    faces[1].hide = True
    unchanged_on_error(bm, picks)
    faces[1].hide = False
    edges, verts = cut_path(bm, picks, DOWN)
    line = [points[0], points[1], (1, round(5 / 12, 5), 0), points[2]]
    counts(bm, 10, 13, 4)
    positions(verts, line)
    stroke(edges, line)
    for v in bm.verts:
        assert (v[keys[0]] - v.co).length < 2e-6
        assert (v[keys[1]] - key_pos(v)).length < 2e-6
    for face in bm.faces:
        group = 1 if face.calc_center_median().x < 1 else 2
        assert (face[tag], face.material_index, face.smooth) == (group, group + 1, group == 2)
        for l in face.loops:
            u, w, scalar, rgba = corner_data(l.vert.co, group)
            assert (l[uv1].uv - Vector(u)).length < 2e-6
            assert (l[uv2].uv - Vector(w)).length < 2e-6
            assert abs(l[heat] - scalar) < 2e-6
            assert (Vector(l[tint]) - Vector(rgba)).length < 2e-6
    bm.free()


def test_edit_mesh():
    mesh = bpy.data.meshes.new('Multi-Cut test')
    mesh.from_pydata([(0, 0, 0), (2, 0, 0), (2, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    obj = bpy.data.objects.new(mesh.name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    obj.shape_key_add(name='Basis')
    key = obj.shape_key_add(name='Bend')
    for pt in key.data:
        pt.co.z = pt.co.x + 2 * pt.co.y
    bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(mesh)
    face = next(iter(bm.faces))
    points = [(.5, 0, 0), (.75, .5, 0), (1, 1, 0)]
    edges, verts = cut_path(bm, [face_point(face, p) for p in points], DOWN)
    counts(bm, 7, 8, 2)
    positions(verts, points)
    stroke(edges, points)
    bmesh.update_edit_mesh(mesh, destructive=True)
    bpy.ops.object.mode_set(mode='OBJECT')
    assert (len(mesh.vertices), len(mesh.edges), len(mesh.polygons)) == (7, 8, 2)
    for v, k in zip(mesh.vertices, key.data, strict=True):
        x, y, _ = v.co
        assert (k.co - Vector((x, y, x + 2 * y))).length < 2e-6, (v.co[:], k.co[:])
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def test_dense_grid():
    n = 200
    bm, vs, _ = grid(n, n)
    a = edge_point(bm, vs[99][0], vs[100][0], .375)
    b = edge_point(bm, vs[99][n], vs[100][n], .375)
    start = perf_counter()
    edges, verts = cut_path(bm, [a, b], DOWN)
    elapsed = perf_counter() - start
    counts(bm, (n + 1)**2 + n + 1, 2*n*(n + 1) + 2*n + 1, n*n + n)
    points = [(x, 99.375, 0) for x in range(n + 1)]
    positions(verts, points)
    stroke(edges, points)
    assert elapsed < 1.0, f"Cut took {elapsed:.3f} s"
    print(f'200 crossed faces on a 40,000-face grid in {elapsed:.3f} s', flush=True)
    bm.free()


tests = [test_corner_to_corner, test_folded_view_plane, test_existing_vertex, test_sphere_meridian,
         test_diagonal_through_grid_vertices, test_near_boundary_picks, test_distinct_millimeter_mesh_cuts,
         test_translated_grid_vertices, test_warped_ngon, test_self_crossing_boundary, test_repeated_edge,
         test_face_tips_and_crossing, test_nearby_crossings, test_triangle_and_concave_ngon, test_cube_ring,
         test_hidden_and_disconnected,
         test_shortest_visible_route, test_edge_on_patch, test_retraced_segment, test_enclosed_loop,
         test_custom_data, test_edit_mesh, test_dense_grid]
for test in tests:
    test()
    print('PASS', test.__name__.removeprefix('test_').replace('_', ' '), flush=True)
print(f'RESULT {len(tests)} cut path tests passed', flush=True)

"""Merge Shells (uv_workbench.merge_shells): overlapping / touching pieces become one clean, welded shell.

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_merge_shells_impl.py
"""

from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import intersect_point_line

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import merge_shells as ms
from uv_workbench import topology

uv_workbench.register()
ctx = bpy.context
view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')


def clear():
    if ctx.object and ctx.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh)
    for material in list(bpy.data.materials):
        bpy.data.materials.remove(material)


def datablocks():
    return (len(bpy.data.objects), len(bpy.data.meshes), len(bpy.data.collections), len(bpy.data.node_groups),
            len(bpy.data.materials))


def box(bm, lo, hi, material=0, cuts=0):
    lo, hi = Vector(lo), Vector(hi)
    matrix = Matrix.Translation((lo + hi) / 2) @ Matrix.Diagonal((*(hi - lo), 1))
    made = bmesh.ops.create_cube(bm, size=1.0, matrix=matrix)
    verts = made['verts']
    if cuts:
        edges = list({e for v in verts for e in v.link_edges})
        bmesh.ops.subdivide_edges(bm, edges=edges, cuts=cuts, use_grid_fill=True)
    faces = {f for v in bm.verts if v in set(verts) for f in v.link_faces}
    for f in faces:
        f.material_index = material
    return faces


def quad(bm, corners, material=0):
    face = bm.faces.new([bm.verts.new(c) for c in corners])
    face.material_index = material
    return face


def make(name, build, materials=0, select=True):
    """Object from `build(bm)`; UVMap = (x, z) and Second = (y, x) so interpolated UVs can be checked exactly."""
    bm = bmesh.new()
    build(bm)
    uv = bm.loops.layers.uv.new("UVMap")
    uv2 = bm.loops.layers.uv.new("Second")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv].uv = (loop.vert.co.x, loop.vert.co.z)
            loop[uv2].uv = (loop.vert.co.y, loop.vert.co.x)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    for i in range(materials):
        mesh.materials.append(bpy.data.materials.new(f"{name}_mat{i}"))
    obj = bpy.data.objects.new(name, mesh)
    ctx.collection.objects.link(obj)
    if select:
        for other in ctx.selected_objects:
            other.select_set(False)
        obj.select_set(True)
        ctx.view_layer.objects.active = obj
    return obj


def stats_of(mesh):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    closed = all(e.is_contiguous for e in bm.edges) and all(v.is_manifold for v in bm.verts)
    result = {"faces": len(bm.faces), "verts": len(bm.verts), "edges": len(bm.edges), "closed": closed,
              "volume": bm.calc_volume(signed=True), "pieces": len(ms.components(bm)),
              "euler": len(bm.verts) - len(bm.edges) + len(bm.faces),
              "area": sum(f.calc_area() for f in bm.faces)}
    bm.free()
    return result


def inside(point, lo, hi, margin=1e-5):
    return all(l + margin < c < h - margin for c, l, h in zip(point, lo, hi))


def tri_centres(mesh):
    """A point inside every face (centres of its triangles; a concave face's vertex average may lie outside it)."""
    mesh.calc_loop_triangles()
    return [sum((mesh.vertices[i].co for i in t.vertices), Vector()) / 3 for t in mesh.loop_triangles]


def on_box_surface(point, lo, hi, tol=1e-5):
    within = all(l - tol <= c <= h + tol for c, l, h in zip(point, lo, hi))
    return within and any(abs(c - l) <= tol or abs(c - h) <= tol for c, l, h in zip(point, lo, hi))


def box_edges(lo, hi):
    corners = [Vector((x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    return [(a, b) for i, a in enumerate(corners) for b in corners[i + 1:]
            if sum(abs(p - q) > 1e-9 for p, q in zip(a, b)) == 1]


def on_segment(point, a, b, tol=1e-5):
    closest, t = intersect_point_line(point, a, b)
    return -1e-6 <= t <= 1 + 1e-6 and (closest - point).length <= tol


def edge_on(edge_cos, segments):
    p, q = edge_cos
    return any(on_segment(p, a, b) and on_segment(q, a, b) for a, b in segments)


def check_uvs(mesh):
    uv, uv2 = mesh.uv_layers["UVMap"].data, mesh.uv_layers["Second"].data
    for loop in mesh.loops:
        co = mesh.vertices[loop.vertex_index].co
        assert (Vector(uv[loop.index].uv) - Vector((co.x, co.z))).length < 1e-4, (co, tuple(uv[loop.index].uv))
        assert (Vector(uv2[loop.index].uv) - Vector((co.y, co.x))).length < 1e-4, (co, tuple(uv2[loop.index].uv))


def run(**kwargs):
    before = datablocks()
    result = ms.merge_shells(ctx, **kwargs)
    assert set(result) == {"pieces_before", "pieces_after", "faces_removed", "verts_welded"}, result
    assert all(isinstance(v, int) for v in result.values()), result
    return result, before


def no_leftovers(before, objects_removed=0, meshes_removed=0):
    after = datablocks()
    expected = (before[0] - objects_removed, before[1] - meshes_removed, *before[2:])
    assert after == expected, (before, after)


def expect_error(fn):
    try:
        fn()
    except ValueError as error:
        assert str(error), "the message must not be empty"
        return str(error)
    raise AssertionError("ValueError expected")


def in_view(fn):
    with ctx.temp_override(area=view, region=topology.window_region(view)):
        return fn()


# The motivating case: a window frame of four boxes; the side pieces stick into the top and bottom pieces.
TOP, BOTTOM = ((-1, -.1, 1.8), (1, .1, 2)), ((-1, -.1, 0), (1, .1, .2))
LEFT, RIGHT = ((-1, -.1, .1), (-.8, .1, 1.9)), ((.8, -.1, .1), (1, .1, 1.9))
FRAME = (TOP, BOTTOM, LEFT, RIGHT)
FRAME_VOLUME = 2 * (2 * .2 * .2) + 2 * (.2 * .2 * 1.6)


def build_frame(bm):
    for material, (lo, hi) in enumerate(FRAME):
        box(bm, lo, hi, material)


def frame_object(name="Frame"):
    obj = make(name, build_frame, materials=4)
    mesh = obj.data
    # Smooth top and bottom, a face attribute per piece, seams on the top piece, sharp edges on the bottom piece,
    # an edge attribute on the left piece.
    mesh.attributes.new("piece_id", 'FLOAT', 'FACE').data.foreach_set(
        "value", [10.0 * p.material_index for p in mesh.polygons])
    for p in mesh.polygons:
        p.use_smooth = p.material_index in (0, 1)
    seam = mesh.attributes.get("uv_seam") or mesh.attributes.new("uv_seam", 'BOOLEAN', 'EDGE')
    sharp = mesh.attributes.get("sharp_edge") or mesh.attributes.new("sharp_edge", 'BOOLEAN', 'EDGE')
    weight = mesh.attributes.new("edge_weight", 'FLOAT', 'EDGE')
    owner = [mesh.polygons[next(p.index for p in mesh.polygons if e.key in p.edge_keys)].material_index
             for e in mesh.edges]
    seam.data.foreach_set("value", [o == 0 for o in owner])
    sharp.data.foreach_set("value", [o == 1 for o in owner])
    weight.data.foreach_set("value", [2.5 if o == 2 else 0.0 for o in owner])
    mesh.attributes.new("height", 'FLOAT', 'POINT').data.foreach_set("value", [v.co.z for v in mesh.vertices])
    colour = mesh.color_attributes.new("Paint", 'FLOAT_COLOR', 'CORNER')
    for loop in mesh.loops:
        colour.data[loop.index].color = (*(mesh.vertices[loop.vertex_index].co + Vector((2, 2, 2))), 1)
    return obj


def segments_of(index):
    return box_edges(*FRAME[index])


# --- window frame: inner faces gone, one closed genus-1 shell, nothing outside lost
clear()
frame = frame_object()
result, before = run()
assert result == {"pieces_before": 4, "pieces_after": 1, "faces_removed": 4, "verts_welded": 0}, result
no_leftovers(before)
s = stats_of(frame.data)
assert s["closed"] and s["pieces"] == 1 and s["euler"] == 0, s     # one watertight ring (a torus)
assert abs(s["volume"] - FRAME_VOLUME) < 1e-5, s
for c in tri_centres(frame.data):
    assert not any(inside(c, lo, hi) for lo, hi in FRAME), ("face inside another piece", tuple(c))
print('PASS window frame: caps inside the top and bottom pieces removed, one closed welded ring', flush=True)

# --- window frame keeps UVs, materials, smooth flags, face and edge attributes; cut edges stay clean
mesh = frame.data
check_uvs(mesh)
assert len(mesh.materials) == 4 and {p.material_index for p in mesh.polygons} == {0, 1, 2, 3}
piece_id = mesh.attributes["piece_id"].data
for p in mesh.polygons:
    lo, hi = FRAME[p.material_index]
    assert on_box_surface(p.center, lo, hi), (p.material_index, tuple(p.center))
    assert p.use_smooth == (p.material_index in (0, 1)), p.index
    assert piece_id[p.index].value == 10.0 * p.material_index
seams, sharps, weights = (mesh.attributes[n].data for n in ("uv_seam", "sharp_edge", "edge_weight"))
all_segments = [seg for i in range(4) for seg in segments_of(i)]
for e in mesh.edges:
    cos = (mesh.vertices[e.vertices[0]].co, mesh.vertices[e.vertices[1]].co)
    if not edge_on(cos, all_segments):     # a new edge made by the cut: no flags
        assert not seams[e.index].value and not sharps[e.index].value and weights[e.index].value == 0, cos
    if seams[e.index].value:
        assert edge_on(cos, segments_of(0)), cos
    if sharps[e.index].value:
        assert edge_on(cos, segments_of(1)), cos
    if weights[e.index].value:
        assert edge_on(cos, segments_of(2)) and weights[e.index].value == 2.5, cos
    only = [i for i in range(4) if edge_on(cos, segments_of(i))]
    if only == [0]:
        assert seams[e.index].value, cos
    if only == [1]:
        assert sharps[e.index].value, cos
assert any(v.value for v in seams) and any(v.value for v in sharps) and any(v.value for v in weights)
height, colour = mesh.attributes["height"].data, mesh.color_attributes["Paint"].data
assert all(abs(height[v.index].value - v.co.z) < 1e-4 for v in mesh.vertices)
assert all((Vector(colour[l.index].color[:3]) - mesh.vertices[l.vertex_index].co - Vector((2, 2, 2))).length < 1e-4
           for l in mesh.loops)
print('PASS window frame keeps UV maps, colours, materials, smooth flags, point/face/edge attributes; cut edges unflagged',
      flush=True)

# --- frame built flush (sides full height, bars between them): touching ends removed, corners welded
clear()
make("Flush", lambda bm: [box(bm, (-.8, -.1, 1.8), (.8, .1, 2)), box(bm, (-.8, -.1, 0), (.8, .1, .2)),
                          box(bm, (-1, -.1, 0), (-.8, .1, 2)), box(bm, (.8, -.1, 0), (1, .1, 2))])
result, before = run()
assert result["pieces_before"] == 4 and result["pieces_after"] == 1, result
assert result["faces_removed"] == 4 and result["verts_welded"] == 8, result
s = stats_of(ctx.object.data)
assert s["closed"] and s["euler"] == 0 and abs(s["volume"] - .288) < 1e-5, s
print('PASS flush frame: back-to-back end faces removed, the 8 shared corners welded', flush=True)

# --- side pieces running straight through the top and bottom: cut along the intersection lines
clear()
make("Through", lambda bm: [box(bm, *TOP), box(bm, *BOTTOM), box(bm, (-.9, -.08, -.1), (-.7, .08, 2.1)),
                            box(bm, (.7, -.08, -.1), (.9, .08, 2.1))])
result, before = run()
s = stats_of(ctx.object.data)
assert result["pieces_after"] == 1 and s["closed"] and s["euler"] == 0, (result, s)
assert abs(s["volume"] - (2 * .08 + 2 * .2 * .16 * 1.8)) < 1e-5, s
check_uvs(ctx.object.data)
for c in tri_centres(ctx.object.data):
    assert not inside(c, (-.9, -.08, -.1), (-.7, .08, 2.1)) and not inside(c, *TOP), tuple(c)
print('PASS posts through the frame bars: bars get holes, posts are cut, one closed shell', flush=True)

# --- dissolve: a straight wall from two overlapping boxes stays a box
clear()
make("Wall", lambda bm: [box(bm, (0, 0, 0), (2, .2, 3)), box(bm, (1.5, 0, 0), (4, .2, 3))])
result, before = run(dissolve=True)
s = stats_of(ctx.object.data)
assert s["faces"] == 6 and s["verts"] == 8 and s["closed"] and abs(s["volume"] - 2.4) < 1e-5, s
check_uvs(ctx.object.data)
clear()
make("Wall", lambda bm: [box(bm, (0, 0, 0), (2, .2, 3)), box(bm, (1.5, 0, 0), (4, .2, 3))])
run(dissolve=False)
s_plain = stats_of(ctx.object.data)
assert s_plain["faces"] > 6 and s_plain["closed"], s_plain
clear()
make("Frame one material", lambda bm: [box(bm, lo, hi) for lo, hi in FRAME])
run(dissolve=True)
s = stats_of(ctx.object.data)
assert s["closed"] and s["euler"] == 0 and s["faces"] == 12 and abs(s["volume"] - FRAME_VOLUME) < 1e-5, s
# Faces of different materials are never dissolved together.
clear()
frame_object()
run(dissolve=True)
mesh = ctx.object.data
assert stats_of(mesh)["closed"] and {p.material_index for p in mesh.polygons} == {0, 1, 2, 3}
for p in mesh.polygons:
    assert on_box_surface(p.center, *FRAME[p.material_index]), p.index
print(f'PASS dissolve: straight wall back to 6 faces (plain {s_plain["faces"]}), one-material frame 12 faces, '
      'material borders kept', flush=True)

# --- back-to-back boxes, partial contact, exact duplicates
clear()
make("B2B", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (1, 0, 0), (2, 1, 1))])
result, _ = run()
s = stats_of(ctx.object.data)
assert result == {"pieces_before": 2, "pieces_after": 1, "faces_removed": 2, "verts_welded": 4}, result
assert s["faces"] == 10 and s["verts"] == 12 and s["closed"] and abs(s["volume"] - 2) < 1e-6, s
clear()
make("Partial", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (1, .25, .25), (1.5, .75, .75))])
result, _ = run()
s = stats_of(ctx.object.data)
assert result["pieces_after"] == 1 and result["faces_removed"] == 1 and s["closed"], (result, s)
assert abs(s["volume"] - 1.125) < 1e-6 and s["euler"] == 2, s
clear()
make("Dup", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (0, 0, 0), (1, 1, 1))])
result, _ = run()
s = stats_of(ctx.object.data)
assert result == {"pieces_before": 2, "pieces_after": 1, "faces_removed": 6, "verts_welded": 8}, result
assert s["faces"] == 6 and s["closed"] and abs(s["volume"] - 1) < 1e-6, s
clear()
make("Inside", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (.25, .25, .25), (.75, .75, .75))])
result, _ = run()
s = stats_of(ctx.object.data)
assert result["faces_removed"] == 6 and s["faces"] == 6 and abs(s["volume"] - 1) < 1e-6, (result, s)
print('PASS back-to-back, partial contact, duplicate and fully enclosed boxes', flush=True)

# --- two separate quads sharing an edge position: welded only
clear()
make("Quads", lambda bm: [quad(bm, ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))),
                          quad(bm, ((1, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0)))])
result, _ = run()
s = stats_of(ctx.object.data)
assert result == {"pieces_before": 2, "pieces_after": 1, "faces_removed": 0, "verts_welded": 2}, result
assert s["faces"] == 2 and s["verts"] == 6, s
# A box exported with every face split apart is welded back into one closed box.
clear()


def split_box(bm):
    faces = box(bm, (0, 0, 0), (1, 1, 1))
    bmesh.ops.split_edges(bm, edges=list({e for f in faces for e in f.edges}))


make("Split", lambda bm: [split_box(bm), box(bm, (.5, .5, .5), (1.5, 1.5, 1.5))])
result, _ = run()
s = stats_of(ctx.object.data)
assert result["pieces_before"] == 7 and result["pieces_after"] == 1, result
assert s["closed"] and abs(s["volume"] - (2 - .125)) < 1e-6, s
# The weld distance is the caller's: a 0.01 gap is left alone by default and closed with distance=0.02.
clear()
make("Gap", lambda bm: [quad(bm, ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))),
                        quad(bm, ((1.01, 0, 0), (2, 0, 0), (2, 1, 0), (1.01, 1, 0)))])
expect_error(lambda: ms.merge_shells(ctx))
result, _ = run(distance=.02)
assert result["verts_welded"] == 2 and result["pieces_after"] == 1, result
print('PASS weld only (separate quads), split-vertex box welded and merged, weld distance', flush=True)

# --- open pieces
clear()
make("Plane", lambda bm: [box(bm, (0, 0, -.5), (1, 1, .5)),
                          quad(bm, ((-2, -2, 0), (2, -2, 0), (2, 2, 0), (-2, 2, 0)))])
result, _ = run()
mesh = ctx.object.data
s = stats_of(mesh)
assert result["pieces_after"] == 1, result      # the plane is welded to the box where it cuts it
box_area = sum(p.area for p in mesh.polygons if on_box_surface(p.center, (0, 0, -.5), (1, 1, .5))
               and abs(p.normal.z) < .5 or abs(abs(p.center.z) - .5) < 1e-6)
plane_area = sum(p.area for p in mesh.polygons if abs(p.center.z) < 1e-6 and abs(p.normal.z) > .5)
assert abs(box_area - 6) < 1e-5 and abs(plane_area - 15) < 1e-5, (box_area, plane_area)
assert not any(inside(c, (0, 0, -.5), (1, 1, .5)) for c in tri_centres(mesh))
check_uvs(mesh)
clear()
make("Lid", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), quad(bm, ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)))])
result, _ = run()
s = stats_of(ctx.object.data)
assert s["faces"] == 6 and s["closed"] and result["faces_removed"] == 1, (result, s)
clear()
make("Lid down", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), quad(bm, ((0, 0, 1), (0, 1, 1), (1, 1, 1), (1, 0, 1)))])
result, _ = run()
s = stats_of(ctx.object.data)
assert s["faces"] == 6 and s["closed"] and abs(s["volume"] - 1) < 1e-6, (result, s)
clear()
make("Buried", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), quad(bm, ((.2, .2, .5), (.8, .2, .5), (.8, .8, .5), (.2, .8, .5)))])
result, _ = run()
s = stats_of(ctx.object.data)
assert s["faces"] == 6 and s["closed"] and result["faces_removed"] == 1, (result, s)
# A sheet through a box (ends outside on both sides): the box faces get slits, the sheet ends are joined by edges.
clear()
make("Sheet", lambda bm: [box(bm, (0, 0, 0), (2, 2, 2)),
                          quad(bm, ((-1, .5, 1), (3, .5, 1), (3, 1.5, 1), (-1, 1.5, 1)))])
result, _ = run()
mesh = ctx.object.data
bm = bmesh.new()
bm.from_mesh(mesh)
bm.faces.ensure_lookup_table()
faces, todo = set(bm.faces[1:]), [bm.faces[0]]
while todo:
    for e in todo.pop().edges:
        for f in e.link_faces:
            if f in faces:
                faces.discard(f)
                todo.append(f)
assert not faces, f"{len(faces)} faces not joined by edges"
assert abs(sum(f.calc_area() for f in bm.faces) - 26) < 1e-5     # 24 of box + the 2 of sheet outside it
bm.free()
# Two open planes crossing each other: cut along the crossing line and welded, nothing removed.
clear()
make("Cross", lambda bm: [quad(bm, ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))),
                          quad(bm, ((.5, -1, -1), (.5, 2, -1), (.5, 2, 1), (.5, -1, 1)))])
result, _ = run()
s = stats_of(ctx.object.data)
assert result["pieces_after"] == 1 and result["faces_removed"] == 0 and s["faces"] == 4, (result, s)
assert abs(s["area"] - 7) < 1e-5, s
check_uvs(ctx.object.data)
print('PASS open plane: cut and welded through a box, removed on top of it (either facing) or inside it; sheet through a box joined by edges; crossing planes cut', flush=True)

# An open box (no top) pushed half into a closed box: the closed box is never eaten by the open one.
clear()


def open_box(bm):
    faces = box(bm, (.5, .2, .2), (1.5, .8, .8))
    top = next(f for f in faces if f.normal.z > .5)
    bmesh.ops.delete(bm, geom=[top], context='FACES_ONLY')


make("Open box", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), open_box(bm)])
result, _ = run()
mesh = ctx.object.data
closed_area = sum(p.area for p in mesh.polygons if on_box_surface(p.center, (0, 0, 0), (1, 1, 1))
                  and not on_box_surface(p.center, (.5, .2, .2), (1.5, .8, .8)))
assert abs(closed_area - 6) < 1e-5, closed_area
assert not any(inside(c, (0, 0, 0), (1, 1, 1)) for c in tri_centres(mesh))
assert result["pieces_after"] == 1, result
print('PASS open box: only its part inside the closed box is removed', flush=True)

# Cutting two non-solid pieces must not flip an inward-wound piece into a Boolean cutter.
clear()


def inward_crossing(bm):
    faces = box(bm, (0, 0, 0), (2, 2, 2))
    bmesh.ops.reverse_faces(bm, faces=list(faces))
    faces = box(bm, (1, 1, 1), (3, 3, 3))
    top = next(f for f in faces if f.normal.z > .5)
    bmesh.ops.delete(bm, geom=[top], context='FACES_ONLY')


make("Inward crossing", inward_crossing)
result, _ = run()
s = stats_of(ctx.object.data)
assert result["pieces_after"] == 1 and abs(s["area"] - 44) < 1e-5, (result, s)
print('PASS splitting open pieces preserves winding and all 44 square units of surface', flush=True)

# --- several objects with negative and non-uniform scale are combined into the active one
clear()
a = make("A", lambda bm: box(bm, (-.5, -.5, -.5), (.5, .5, .5)), materials=1, select=False)
b = make("B", lambda bm: box(bm, (-.5, -.5, -.5), (.5, .5, .5)), materials=1, select=False)
a.location, a.scale = (0, 0, 0), (2, 1, 1)                # world box x -1..1
b.location, b.scale = (1, 0, 0), (-1, .5, 2)              # world box x .5..1.5, y -.25..25, z -1..1
for obj in (a, b):
    obj.select_set(True)
ctx.view_layer.objects.active = a
ctx.view_layer.update()
b_material = b.data.materials[0]
expected = 2 * 1 * 1 + (1 * .5 * 2) - (.5 * .5 * 1)
result, before = run()
assert result["pieces_before"] == 2 and result["pieces_after"] == 1, result
no_leftovers(before, objects_removed=1, meshes_removed=1)
assert "B" not in bpy.data.objects and a.name in bpy.data.objects
world = a.data.copy()
world.transform(a.matrix_world)
s = stats_of(world)
bpy.data.meshes.remove(world)
assert s["closed"] and abs(s["volume"] - expected) < 1e-5, (s, expected)
assert list(a.data.materials) == [a.data.materials[0], b_material]
assert {p.material_index for p in a.data.polygons} == {0, 1}
# explicit objects argument
clear()
a = make("A", lambda bm: box(bm, (0, 0, 0), (1, 1, 1)), select=False)
b = make("B", lambda bm: box(bm, (.5, 0, 0), (1.5, 1, 1)), select=False)
result = ms.merge_shells(ctx, [a, b])
assert result["pieces_after"] == 1 and len(bpy.data.objects) == 1, result
print('PASS selected objects (mirrored, non-uniformly scaled) combined into the active one and merged', flush=True)

# A join keeps independent data on other instances and remaps weights and missing material slots.
clear()
a = make("A", lambda bm: box(bm, (0, 0, 0), (1, 1, 1)))
linked = bpy.data.objects.new("Linked", a.data)
ctx.collection.objects.link(linked)
b = make("B", lambda bm: box(bm, (.5, 0, 0), (1.5, 1, 1)), materials=1)
for obj in (a, b):
    obj.select_set(True)
    group = obj.vertex_groups.new(name=obj.name)
    group.add(range(8), .75, 'REPLACE')
ctx.view_layer.objects.active = a
ctx.view_layer.update()
run()
assert linked.data != a.data and len(linked.data.polygons) == 6
for x, name in ((0.0, 'A'), (1.5, 'B')):
    caps = [f for f in a.data.polygons if abs(f.center.x - x) < 1e-5]
    assert caps and all((a.data.materials[f.material_index] is None) == (name == 'A') for f in caps)
    vertices = [v for v in a.data.vertices if abs(v.co.x - x) < 1e-5]
    assert vertices and all(abs(a.vertex_groups[name].weight(v.index) - .75) < 1e-5 for v in vertices)
print('PASS linked copy unchanged, assigned and empty materials and both vertex groups kept', flush=True)

# --- Edit Mode: whole mesh processed, stays in Edit Mode
clear()
frame = frame_object()
bpy.ops.object.mode_set(mode='EDIT')
bm = bmesh.from_edit_mesh(frame.data)
for f in bm.faces:
    f.select_set(False)
bmesh.update_edit_mesh(frame.data)
result, _ = run()
assert ctx.mode == 'EDIT_MESH' and frame.mode == 'EDIT', ctx.mode
assert result["pieces_after"] == 1 and result["faces_removed"] == 4, result
assert len(bmesh.from_edit_mesh(frame.data).faces) == 20
bpy.ops.object.mode_set(mode='OBJECT')
s = stats_of(frame.data)
assert s["closed"] and abs(s["volume"] - FRAME_VOLUME) < 1e-5, s
# Two objects in Edit Mode (only one face selected): both whole meshes combined into the active one
clear()
a = make("A", lambda bm: box(bm, (0, 0, 0), (1, 1, 1)), select=False)
b = make("B", lambda bm: box(bm, (.5, 0, 0), (1.5, 1, 1)), select=False)
for obj in (a, b):
    obj.select_set(True)
ctx.view_layer.objects.active = a
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='DESELECT')
before = datablocks()
result, _ = run()
assert ctx.mode == 'EDIT_MESH' and list(ctx.objects_in_mode) == [a] and ctx.view_layer.objects.active == a
assert result["pieces_before"] == 2 and result["pieces_after"] == 1, result
no_leftovers(before, objects_removed=1, meshes_removed=1)
bpy.ops.object.mode_set(mode='OBJECT')
s = stats_of(a.data)
assert s["closed"] and abs(s["volume"] - 1.5) < 1e-6, s
print('PASS Edit Mode: whole mesh, several edited objects combined, stays in Edit Mode', flush=True)

# --- nothing to do / cannot process: ValueError and unchanged meshes
clear()
make("Single", lambda bm: box(bm, (0, 0, 0), (1, 1, 1)))
before_cos = [v.co.copy() for v in ctx.object.data.vertices]
before = datablocks()
expect_error(lambda: ms.merge_shells(ctx))
assert [v.co for v in ctx.object.data.vertices] == before_cos and datablocks() == before
clear()
a = make("A", lambda bm: box(bm, (0, 0, 0), (1, 1, 1)), select=False)
b = make("B", lambda bm: box(bm, (3, 0, 0), (4, 1, 1)), select=False)
before = datablocks()
expect_error(lambda: ms.merge_shells(ctx, [a, b]))
assert datablocks() == before and len(a.data.polygons) == 6
clear()
expect_error(lambda: ms.merge_shells(ctx))                     # nothing selected
empty = make("Empty mesh", lambda bm: None)
expect_error(lambda: ms.merge_shells(ctx))                     # a mesh without faces
clear()
keyed = make("Keyed", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (.5, 0, 0), (1.5, 1, 1))])
keyed.shape_key_add(name="Basis")
expect_error(lambda: ms.merge_shells(ctx))
assert len(keyed.data.polygons) == 12
print('PASS ValueError and unchanged mesh: single box, apart objects, empty selection, no faces, shape keys',
      flush=True)

# --- modifiers are ignored (the base mesh is merged, the modifier stays)
clear()
obj = make("Bevelled", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (.5, 0, 0), (1.5, 1, 1))])
obj.modifiers.new("Bevel", 'BEVEL')
result, _ = run()
assert len(obj.modifiers) == 1 and stats_of(obj.data)["faces"] == 10 and stats_of(obj.data)["closed"]
print('PASS modifiers are ignored and kept', flush=True)

# --- the Exact solver fallback gives the same frame when the Manifold result is unusable
clear()
frame_object()
original = ms.boolean


def broken_manifold(host, operands, operation, solver, temp, use_self=False):
    if solver == 'MANIFOLD':
        return original(host, [], 'DIFFERENCE', 'EXACT', temp)   # just the first operand: union missing
    return original(host, operands, operation, solver, temp, use_self=use_self)


ms.boolean = broken_manifold
try:
    result, before = run()
finally:
    ms.boolean = original
no_leftovers(before)
s = stats_of(ctx.object.data)
assert result["pieces_after"] == 1 and s["closed"] and abs(s["volume"] - FRAME_VOLUME) < 1e-5, (result, s)
check_uvs(ctx.object.data)
assert {p.material_index for p in ctx.object.data.polygons} == {0, 1, 2, 3}
print('PASS Exact solver fallback', flush=True)

# --- performance: 50 overlapping wall boxes of about 300 faces each
clear()


def walls(bm):
    for i in range(50):
        if i % 2:
            box(bm, (i * .9 - 1, -.1, -1.5), (i * .9 + 1, .1, 1.5), i % 3, cuts=6)
        else:
            box(bm, (i * .9 - .15, -.5, -.95), (i * .9 + .15, .5, 1.05), i % 3, cuts=6)


make("Walls", walls, materials=3)
faces_in = len(ctx.object.data.polygons)
start = time.perf_counter()
result, before = run()
elapsed = time.perf_counter() - start
s = stats_of(ctx.object.data)
assert faces_in == 50 * 294 and result["pieces_before"] == 50 and result["pieces_after"] == 1, result
assert s["closed"] and elapsed < 2.0, (s, elapsed)
no_leftovers(before)
print(f'PASS 50 overlapping wall boxes ({faces_in} faces) merged in {elapsed:.2f} s', flush=True)

# Volumes already touching through a welded vertex or a non-manifold edge.
for height, common, expected_area in ((1, 1, 28), (2, 2, 30)):
    clear()

    def welded_boxes(bm):
        box(bm, (0, 0, 0), (2, 2, 2))
        box(bm, (0, 0, 0), (3, height, 1))
        bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0)

    obj = make("Welded boxes", welded_boxes)
    assert len(obj.data.vertices) == 16 - common
    result, _ = run()
    s = stats_of(obj.data)
    assert result["pieces_before"] == 2 and s["pieces"] == 1 and s["closed"], (result, s)
    assert abs(s["volume"] - (8 + height)) < 1e-5 and abs(s["area"] - expected_area) < 1e-5, s
print('PASS penetrating volumes at a welded corner and edge', flush=True)


def subdivided_wall(bm, spacing, *, count=50, cuts=6, hole=False, flipped=False):
    for i in range(count):
        x = i * spacing
        corners = box(bm, (x, 0, 0), (x + 1, 1, 1))
        edges = list({e for f in corners for e in f.edges})
        grid = bmesh.ops.subdivide_edges(bm, edges=edges, cuts=cuts, use_grid_fill=True)
        faces = [f for f in grid['geom'] if isinstance(f, bmesh.types.BMFace)]
        if hole:
            centre = Vector((x + .5, .5, 0))
            bottom = min(faces, key=lambda f: (f.calc_center_median() - centre).length)
            bmesh.ops.delete(bm, geom=[bottom], context='FACES')
        if flipped:
            triangles = bmesh.ops.triangulate(bm, faces=faces)['faces']
            if i == 25:
                triangles[0].normal_flip()



clear()
obj = make("Boxes missing one quad", lambda bm: subdivided_wall(bm, .75, hole=True))
assert len(obj.data.polygons) == 50 * 293
start = time.perf_counter()
result, _ = run()
elapsed = time.perf_counter() - start
s = stats_of(obj.data)
length = 1 + 49 * .75
assert result["pieces_before"] == 50 and s["pieces"] == 1 and elapsed < 2, (result, elapsed)
assert not s["closed"] and abs(s["area"] - (4 * length + 2 - 50 / 49)) < 1e-4, s
assert all(abs(p.normal.x) < .5 or min(abs(p.center.x), abs(p.center.x - length)) < 1e-5
           for p in obj.data.polygons)
print(f'PASS 50 overlapping boxes missing one quad merged in {elapsed:.2f} s', flush=True)

# A temporary bottom or top cap can overlap a real coplanar face from the other
# wall. Only the uncovered part of the opening should survive as a hole.
clear()


def opposite_holes(bm):
    for x, z in ((0, -1), (.75, 1)):
        faces = box(bm, (x, 0, 0), (x + 1, 1, 1))
        bmesh.ops.delete(bm, geom=[next(f for f in faces if f.normal.z == z)], context='FACES')


obj = make("Open walls", opposite_holes)
run()
s = stats_of(obj.data)
assert s["pieces"] == 1 and abs(s["area"] - 7.5) < 1e-5, s
for z in (-1, 1):
    assert abs(sum(p.area for p in obj.data.polygons if p.normal.z * z > .99) - 1) < 1e-5
check_uvs(obj.data)
print('PASS real exterior survives where it overlaps a temporary cap', flush=True)

clear()
obj = make("Inconsistent winding", lambda bm: subdivided_wall(bm, .75, count=84, cuts=9, flipped=True))
assert len(obj.data.polygons) == 100800
length = 1 + 83 * .75
run()
s = stats_of(obj.data)
assert s["closed"] and s["pieces"] == 1 and abs(s["area"] - (4 * length + 2)) < 1e-4, s
assert abs(s["volume"] - length) < 1e-4, s
print('PASS one flipped triangle in a 100800-triangle wall, closed exterior area 255', flush=True)

clear()
obj = make("Narrow Boolean faces", lambda bm: subdivided_wall(bm, 1 / 64))
run()
s = stats_of(obj.data)
length = 1 + 49 / 64
assert s["closed"] and s["pieces"] == 1 and abs(s["volume"] - length) < 1e-5, s
assert abs(s["area"] - (4 * length + 2)) < 1e-5, s
print('PASS dense 1/64-spaced union keeps its closed surface and area', flush=True)


# --- shelf button
clear()
frame_object()
assert in_view(lambda: bpy.ops.uv_workbench.shelf_action(action='MERGE_SHELLS')) == {'FINISHED'}
assert stats_of(ctx.object.data)["pieces"] == 1
make("Single", lambda bm: box(bm, (5, 0, 0), (6, 1, 1)))
assert in_view(lambda: bpy.ops.uv_workbench.shelf_action(action='MERGE_SHELLS')) == {'CANCELLED'}
print('PASS shelf button Merge Shells', flush=True)

# Either side of a flush joint can carry either edge flag.
for marked_left in (False, True):
    clear()
    a = make("Left", lambda bm: box(bm, (0, 0, 0), (1, 1, 1)))
    b = make("Right", lambda bm: box(bm, (1, 0, 0), (2, 1, 1)), select=False)
    marked = a if marked_left else b
    for e in marked.data.edges:
        if all(marked.data.vertices[i].co.x == 1 for i in e.vertices):
            e.use_seam = e.use_edge_sharp = True
    ms.merge_shells(ctx, [a, b])
    joint = [e for e in a.data.edges if all(a.data.vertices[i].co.x == 1 for i in e.vertices)]
    assert len(joint) == 4 and all(e.use_seam and e.use_edge_sharp for e in joint)
print('PASS seam and sharp markings from either side of a joint', flush=True)


def box_pair():
    a = make("A", lambda bm: box(bm, (0, 0, 0), (1, 1, 1)))
    b = make("B", lambda bm: box(bm, (.5, 0, 0), (1.5, 1, 1)), select=False)
    return a, b


clear()
a, b = box_pair()
for obj in (a, b):
    obj.data.uv_layers[0].name = obj.name + ' Albedo'
    obj.data.uv_layers[1].name = obj.name + ' Lightmap'
# Give each UV map a distinct offset on its object's untouched cap.
caps = {}
for obj, x in ((a, 0), (b, 1.5)):
    cap = next(f for f in obj.data.polygons if abs(f.center.x - x) < 1e-6)
    for layer in obj.data.uv_layers:
        offset = len(caps) * 3
        for i in cap.loop_indices:
            layer.data[i].uv.x += offset
        caps[layer.name] = {tuple(obj.data.vertices[v].co): tuple(layer.data[i].uv)
                            for v, i in zip(cap.vertices, cap.loop_indices)}
ms.merge_shells(ctx, [a, b])
assert set(a.data.uv_layers.keys()) == set(caps)
for name, expected in caps.items():
    layer = a.data.uv_layers[name]
    cap = next(f for f in a.data.polygons if {tuple(a.data.vertices[v].co) for v in f.vertices} == expected.keys())
    for v, i in zip(cap.vertices, cap.loop_indices):
        assert tuple(layer.data[i].uv) == expected[tuple(a.data.vertices[v].co)]
print('PASS four independent UV maps retain names and corner values', flush=True)

clear()
a, b = box_pair()
b.scale = (2, 1, 1)
b.location.x = -.5
a.rotation_euler.z = .1
child = make("Child", lambda bm: box(bm, (0, 0, 0), (1, 1, 1)), select=False)
child.parent = b
child.location = (1, .5, .2)
child.rotation_euler = (.4, .1, .75)
ctx.view_layer.update()
world = child.matrix_world.copy()
ms.merge_shells(ctx, [a, b])
ctx.view_layer.update()
assert child.parent == a and not child.select_get()
assert max(abs(v) for row in (child.matrix_world - world) for v in row) < 1e-5
print('PASS rotated child keeps its full world matrix under the merged object', flush=True)

for shared_collection in (False, True):
    clear()
    a, b = box_pair()
    other = bpy.data.scenes.new('Other scene')
    if shared_collection:
        common = bpy.data.collections.new('Shared collection')
        ctx.scene.collection.children.link(common)
        other.collection.children.link(common)
        common.objects.link(b)
    else:
        other.collection.objects.link(b)
    original_data = b.data
    ms.merge_shells(ctx, [a, b])
    assert 'B' not in ctx.scene.objects and other.objects['B'] == b
    assert b.data == original_data and len(b.data.polygons) == 6
    if shared_collection:
        assert common.objects['B'] == b
    bpy.data.scenes.remove(other)
print('PASS absorbed object survives in another scene, including a shared collection', flush=True)

clear()
# Both endpoints round into the same Cartesian bins, but their Euclidean gap exceeds the radius.
u, v = Vector((1, -1, 0)), Vector((1, 1, -2))
corners = [Vector(p) for p in (Vector(), u, u + v, v)]
offset = Vector((.00004,) * 3)
a = make("Diagonal A", lambda bm: quad(bm, [p - offset for p in corners]))
b = make("Diagonal B", lambda bm: quad(bm, [p + offset for p in corners]), select=False)
before = datablocks()
expect_error(lambda: ms.merge_shells(ctx, [a, b], distance=1e-4))
assert datablocks() == before and len(a.data.polygons) == len(b.data.polygons) == 1
print('PASS diagonal quads beyond the Euclidean weld radius both survive', flush=True)

clear()
a = make("Gap A", lambda bm: quad(bm, ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))))
gap = 2 ** -21
b = make("Gap B", lambda bm: quad(bm, ((1 + gap, 0, 0), (2, 0, 0), (2, 1, 0), (1 + gap, 1, 0))), select=False)
before = datablocks()
coordinates = [[tuple(v.co) for v in o.data.vertices] for o in (a, b)]
expect_error(lambda: ms.merge_shells(ctx, [a, b], distance=0))
assert datablocks() == before and [[tuple(v.co) for v in o.data.vertices] for o in (a, b)] == coordinates
print('PASS zero weld distance refuses a sub-micron gap without consuming either object', flush=True)

clear()
corners = ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))
obj = make("Contact sheets", lambda bm: [quad(bm, corners), quad(bm, reversed(corners))])
result, _ = run()
assert result['faces_removed'] == 2 and not obj.data.polygons and not obj.data.vertices, result
print('PASS both opposite coincident open quads removed', flush=True)

# Check each dissolve delimiter independently. In particular, the UV boundary
# can live on the second map alone.
for boundary in ('UV', 'smooth', 'face ID'):
    clear()
    a, b = box_pair()
    for obj, rhs in ((a, False), (b, True)):
        if boundary == 'UV' and rhs:
            for loop in obj.data.uv_layers['Second'].data:
                loop.uv.x += 10
        if boundary == 'smooth':
            for f in obj.data.polygons:
                f.use_smooth = rhs
        if boundary == 'face ID':
            attr = obj.data.attributes.new('panel_id', 'INT', 'FACE')
            attr.data.foreach_set('value', [10 + rhs] * len(attr.data))
    ms.merge_shells(ctx, [a, b], dissolve=True)
    top = [f for f in a.data.polygons if f.normal.z > .99]
    assert len(top) >= 2 and abs(sum(f.area for f in top) - 1.5) < 1e-5, boundary
    if boundary == 'smooth':
        assert {f.use_smooth for f in top} == {False, True}
    if boundary == 'face ID':
        assert {a.data.attributes['panel_id'].data[f.index].value for f in top} == {10, 11}
    if boundary == 'UV':
        values = [[a.data.uv_layers['Second'].data[i].uv.x for i in f.loop_indices] for f in top]
        assert all(max(row) - min(row) <= 1.00001 for row in values) and max(map(max, values)) > 10
print('PASS dissolve keeps secondary UV islands, smooth boundaries and face IDs', flush=True)

clear()
obj = frame_object()
for name, domain in (('_uvw_merge_src', 'FACE'), ('_uvw_merge_edge', 'EDGE')):
    attr = obj.data.attributes.new(name, 'INT', domain)
    attr.data.foreach_set("value", [1] * len(attr.data))
run(dissolve=True)
assert {p.material_index for p in obj.data.polygons} == {0, 1, 2, 3}
assert all(v.value == 1 for v in obj.data.attributes['_uvw_merge_src'].data)
assert any(v.value == 1 for v in obj.data.attributes['_uvw_merge_edge'].data)
print('PASS internal provenance and dissolve tags coexist with authored attributes', flush=True)

clear()
a, b = box_pair()
a.data.attributes.new('id', 'FLOAT', 'POINT')
attr = b.data.attributes.new('id', 'INT', 'FACE')
attr.data.foreach_set('value', [7] * len(attr.data))
before = datablocks()
assert 'id' in expect_error(lambda: ms.merge_shells(ctx, [a, b]))
assert datablocks() == before and len(a.data.polygons) == len(b.data.polygons) == 6
assert all(v.value == 7 for v in b.data.attributes['id'].data)
print('PASS conflicting attribute schemas refused before either mesh changes', flush=True)

clear()
a, b = box_pair()
labels = {}
for obj in (a, b):
    for domain in ('POINT', 'EDGE', 'FACE'):
        labels_attr = obj.data.attributes.new(domain + '_label', 'STRING', domain)
        for item in labels_attr.data:
            item.value = obj.name.encode()
    attr = obj.data.attributes.new('part_label', 'STRING', 'CORNER')
    for f in obj.data.polygons:
        for v, i in zip(f.vertices, f.loop_indices):
            label = f'{obj.name}-{f.index}-{i}'.encode()
            attr.data[i].value = label
            if (f.normal.x < -.9 and obj == a) or (f.normal.x > .9 and obj == b):
                labels[tuple(obj.data.vertices[v].co)] = label
ms.merge_shells(ctx, [a, b])
strings = a.data.attributes['part_label'].data
assert all(item.value for item in strings)
for f in a.data.polygons:
    owner = a.data.attributes['FACE_label'].data[f.index].value
    assert all(strings[i].value.startswith(owner + b'-') for i in f.loop_indices)
    if abs(f.normal.x) > .9:
        expected = b'A' if f.normal.x < 0 else b'B'
        assert owner == expected
        for v, i in zip(f.vertices, f.loop_indices):
            assert strings[i].value == labels[tuple(a.data.vertices[v].co)]
            assert a.data.attributes['POINT_label'].data[v].value == expected
            edge = a.data.loops[i].edge_index
            assert a.data.attributes['EDGE_label'].data[edge].value == expected
print('PASS string attributes on all four domains, including corners of original and cut faces', flush=True)

clear()
a, b = box_pair()
b.select_set(True)
with ctx.temp_override(area=view, region=topology.window_region(view)):
    # Background Blender has no UI event loop recording the preceding edit.
    bpy.ops.ed.undo_push(message='Original objects')
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bm = bmesh.from_edit_mesh(a.data)
    cap = next(f for f in bm.faces if f.normal.x < -.9)
    bm.faces.active = cap
    bm.select_history.clear()
    bm.select_history.add(cap.verts[0])
    bm.select_history.add(cap.edges[0])
    bm.select_history.add(cap)
    bmesh.update_edit_mesh(a.data)
    bpy.ops.ed.undo_push(message='Before move')
    bpy.ops.transform.translate(value=(0, 0, 2))
    bpy.ops.ed.undo_push(message='Vertex move')
    bm = bmesh.from_edit_mesh(a.data)
    def selected_geometry(element):
        if isinstance(element, bmesh.types.BMVert):
            return tuple(element.co)
        return frozenset(tuple(v.co) for v in element.verts)

    history = [selected_geometry(e) for e in bm.select_history]
    assert len(history) == 3
    assert bpy.ops.uv_workbench.shelf_action('EXEC_DEFAULT', True, action='MERGE_SHELLS') == {'FINISHED'}
    bm = bmesh.from_edit_mesh(ctx.object.data)
    assert bm.faces.active and selected_geometry(bm.faces.active) == history[-1]
    assert [selected_geometry(e) for e in bm.select_history] == history
    assert len(ctx.objects_in_mode) == 1
    for height in (2, 0):
        assert bpy.ops.ed.undo() == {'FINISHED'}
        assert {o.name for o in ctx.objects_in_mode} == {'A', 'B'}
        for obj in ctx.objects_in_mode:
            bm = bmesh.from_edit_mesh(obj.data)
            assert len(bm.faces) == 6 and min(v.co.z for v in bm.verts) == height
print('PASS shelf preserves active cap and selection history. First undo restores both meshes, second undoes the move',
      flush=True)



# Hairline gaps: exports often leave about 0.1 mm between parts that were meant to touch. The user's trim
# (`output0.1122`, object scale 0.01, local coordinates near 5000) had a top block 0.0098 above two lower blocks
# that are 0.00027 apart; the merge used to report "nothing to merge".
clear()
OFFSET = Vector((5211.65381, -63.15146, 1285.28418))
GAP_TOP, GAP_SIDE = 0.0098876953125, 0.000270843505859375
TRIM = (((0, 0, 20.27432 + GAP_TOP), (10.8623, 42.7773, 40.5587)),
        ((0, 0, 0), (10.8623, 21.3886, 20.27432)),
        ((0, 21.3886 + GAP_SIDE, 0), (10.8623, 42.7773, 20.27432)))


def build_trim(bm):
    for lo, hi in TRIM:
        box(bm, OFFSET + Vector(lo), OFFSET + Vector(hi))


trim = make("Trim", build_trim)
trim.scale = (0.01, 0.01, 0.01)
result, before = run()
s = stats_of(trim.data)
assert result["pieces_before"] == 3 and result["pieces_after"] == 1, result
assert result["faces_removed"] > 0, result
assert s["closed"] and s["pieces"] == 1, s
whole = 10.8623 * 42.7773 * 40.5587
assert abs(s["volume"] - whole) < whole * 1e-4, (s["volume"], whole)
lo, hi = OFFSET, OFFSET + Vector((10.8623, 42.7773, 40.5587))
for centre in tri_centres(trim.data):
    assert on_box_surface(centre, lo, hi, tol=0.02), centre - OFFSET    # no contact face left inside
no_leftovers(before)
print('PASS hairline gaps between parts (0.1 mm at object scale 0.01, coordinates near 5000) are closed and merged',
      flush=True)

# The contact tolerance is 0.5 mm in the world: gaps within it are closed, wider ones are deliberate and stay
# open, whatever the size of the parts (10 m boxes at scale 1, 10 cm boxes at scale 0.01).
for gap, scale, merges in ((0.0004, 1, True), (0.0008, 1, False), (0.5, 1, False),
                           (0.04, 0.01, True), (0.08, 0.01, False)):
    clear()
    pair = make("Gap", lambda bm: (box(bm, (0, 0, 0), (10, 10, 10)), box(bm, (0, 0, 10 + gap), (10, 10, 20))))
    pair.scale = (scale,) * 3
    faces = len(pair.data.polygons)
    if merges:
        result, _ = run()
        s = stats_of(pair.data)
        assert result["pieces_after"] == 1 and s["closed"] and abs(s["volume"] - 2000) < 0.5, (gap, result, s)
    else:
        expect_error(lambda: ms.merge_shells(ctx))
        assert len(pair.data.polygons) == faces
print('PASS world tolerance: 0.4 mm gaps closed at scale 1 and 0.01, 0.8 mm and wider gaps left open', flush=True)

# A thin plate next to a big block: one rule whatever the thickness. A 0.8 mm plate 0.3 mm above the block
# touches it (partly: it covers a quarter of the top); 1 mm above, it stays apart.
clear()
plate = make("Plate", lambda bm: (box(bm, (0, 0, 0), (100, 100, 100)), box(bm, (0, 0, 100.0003), (50, 50, 100.0011))))
result, _ = run()
s = stats_of(plate.data)
assert result["pieces_after"] == 1 and s["closed"] and s["pieces"] == 1, (result, s)
assert abs(s["area"] - (60000 + 4 * 50 * 0.0011)) < 1e-3, s
tree = BVHTree.FromPolygons([v.co for v in plate.data.vertices], [p.vertices for p in plate.data.polygons])
for xy in ((25, 25), (1, 49), (49, 1), (75, 75)):
    start, hits = Vector((*xy, 99)), []
    while (hit := tree.ray_cast(start, Vector((0, 0, 1)), 2)[0]) is not None:
        hits.append(round(hit.z, 4))
        start = hit + Vector((0, 0, 1e-5))
    assert hits == ([100.0011] if max(xy) < 50 else [100.0]), (xy, hits)     # no contact face left inside
clear()
plate = make("Plate", lambda bm: (box(bm, (0, 0, 0), (100, 100, 100)), box(bm, (0, 0, 100.001), (50, 50, 100.0018))))
faces = len(plate.data.polygons)
expect_error(lambda: ms.merge_shells(ctx))
assert len(plate.data.polygons) == faces
print('PASS a thin plate within the tolerance is merged (partial contact), 1 mm above it is left alone', flush=True)


# GPT review of the gap closing: each failing input from the review.
def merged_volume(build, expect_merge=True):
    clear()
    obj = make("Review", build)
    faces = len(obj.data.polygons)
    if not expect_merge:
        expect_error(lambda: ms.merge_shells(ctx))
        assert len(obj.data.polygons) == faces
        return None, stats_of(obj.data)
    result, _ = run()
    return result, stats_of(obj.data)


# Overlapping solids keep their exterior (no snap inside an overlap).
_, s = merged_volume(lambda bm: (box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (1 / 1024, 0, 0), (1 + 1 / 1024, 1, 1))))
assert s["closed"] and abs(s["volume"] - (1 + 1 / 1024)) < 1e-6, s

# A thin rotated plate above a block: both its faces must not collapse onto the block.
def rotated_plate(bm):
    box(bm, (-10, -10, -10), (10, 10, 0))
    box(bm, (-5, -5, 0.005), (5, 5, 0.006))
    bmesh.ops.rotate(bm, verts=bm.verts, cent=(0, 0, 0), matrix=Matrix.Rotation(0.785398, 3, 'Y'))
_, s = merged_volume(rotated_plate, expect_merge=False)
assert s["pieces"] == 2

# A cap over two touching cubes: no wedge, regardless of input order.
for flip in (False, True):
    def cap(bm, flip=flip):
        lows = [((0, 0, 0), (1, 1, 1)), ((1, 0, 0), (2, 1, 1))]
        for lo, hi in (lows[::-1] if flip else lows):
            box(bm, lo, hi)
        box(bm, (0, 0, 1.0004), (2, 1, 2))
    _, s = merged_volume(cap)
    assert s["closed"] and s["pieces"] == 1 and abs(s["volume"] - 4.0) < 0.003, (flip, s)
    for centre in tri_centres(bpy.data.objects["Review"].data):
        assert not (0.01 < centre.z < 1.99 and 0.01 < centre.x < 1.99 and 0.01 < centre.y < 0.99), centre

# Lower tops at 0.9995 and 0.998 under a cap at 1: no vertex moves farther than the limit.
def uneven(bm):
    box(bm, (0, 0, 0), (1, 1, 0.9995))
    box(bm, (1, 0, 0), (2, 1, 0.998))
    box(bm, (0, 0, 1), (2, 1, 2))
before_cos = None
clear()
obj = make("Uneven", uneven)
before_cos = sorted(tuple(v.co) for v in obj.data.vertices)
try:
    ms.merge_shells(ctx)
except ValueError:
    pass
for v in obj.data.vertices:
    nearest = min((Vector(c) - v.co).length for c in before_cos)
    assert nearest <= 0.0021, (tuple(v.co), nearest)

# A gap below the weld distance closes too.
_, s = merged_volume(lambda bm: (box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (0, 0, 1.00005), (1, 1, 2))))
assert s["closed"] and s["pieces"] == 1, s

# Partial face contact stays face contact: the whole bottom comes down flat, not just the corners over the block.
# (Exactly touching solids with only partial face overlap are not merged by the Boolean solvers yet.)
bm = bmesh.new()
box(bm, (0, 0, 0), (1, 1, 1))
box(bm, (0.5, 0, 1.001), (1.5, 1, 2))
assert ms.close_gaps([(p, ms.is_closed(p)) for p in ms.separate_shells(bm)], 0.002) == 4
assert sorted({round(v.co.z, 6) for v in bm.verts}) == [0, 1, 2]
bm.free()

# The tolerance follows the object's scale: the same 0.3 mm world gap merges in local units of 1 m and 1 cm.
for k in (1, 100):
    clear()
    obj = make("Units", lambda bm, k=k: (box(bm, (0, 0, 0), (10 * k, 10 * k, 2 * k)),
                                         box(bm, (3 * k, 3 * k, (2 + 0.0003) * k), (7 * k, 7 * k, 14 * k))))
    obj.scale = (1 / k,) * 3
    run()
    s = stats_of(obj.data)
    assert s["closed"] and s["pieces"] == 1, (k, s)

# Corner-only proximity is not contact: nothing moves.
merged_volume(lambda bm: (box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (1.0009,) * 3, (2.0009,) * 3)), expect_merge=False)
print('PASS gap closing: overlap kept, thin plate safe, no wedge in either order, no double move, tiny gap, '
      'partial contact, unit independent, corner proximity ignored', flush=True)


# Selection history survives the gap closing (keys follow the moved vertices); string corners use moved positions.
clear()
obj = make("History", lambda bm: (box(bm, (0, 0, 0), (4, 4, 1)), box(bm, (0, 0, 1.0004), (1, 1, 2))))
labels = obj.data.attributes.new("label", 'STRING', 'CORNER')
for loop in obj.data.loops:
    co = obj.data.vertices[loop.vertex_index].co
    labels.data[loop.index].value = f"{co.x:.0f},{co.y:.0f},{co.z:.4f}".encode()
with ctx.temp_override(area=view, region=topology.window_region(view)):
    bpy.ops.object.mode_set(mode='EDIT')
    bm = bmesh.from_edit_mesh(obj.data)
    corner = next(v for v in bm.verts if (v.co - Vector((1, 1, 1.0004))).length < 1e-6)
    edge = next(e for e in corner.link_edges if all(abs(w.co.z - 1.0004) > 1e-6 or w is corner for w in e.verts))
    bm.select_history.clear()
    bm.select_history.add(corner)
    bm.select_history.add(edge)
    bmesh.update_edit_mesh(obj.data)
    ms.merge_shells(ctx)
    bm = bmesh.from_edit_mesh(obj.data)
    history = list(bm.select_history)
    assert len(history) == 2, history
    assert (history[0].co - Vector((1, 1, 1))).length < 1e-6, history[0].co
    bpy.ops.object.mode_set(mode='OBJECT')
for loop in obj.data.loops:
    co = obj.data.vertices[loop.vertex_index].co
    value = obj.data.attributes["label"].data[loop.index].value.decode()
    if value.endswith(",1.0004"):       # a corner of the moved block keeps its own label
        assert value == f"{co.x:.0f},{co.y:.0f},1.0004", (tuple(co), value)
print('PASS selection history and string corners follow vertices moved to close a gap', flush=True)


# Second GPT review of the gap closing.
def solids_of(build):
    bm = bmesh.new()
    build(bm)
    return bm, [(p, ms.is_closed(p)) for p in ms.separate_shells(bm)]


def interior_hits(mesh, xy, lo_z, hi_z):
    """Surfaces crossed by a vertical ray strictly between lo_z and hi_z."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    tree = BVHTree.FromBMesh(bm)
    hits, start = [], Vector((*xy, lo_z))
    while True:
        hit, _, _, gap = tree.ray_cast(start, Vector((0, 0, 1)), hi_z - start.z)
        if hit is None:
            break
        hits.append(hit.z)
        start = hit + Vector((0, 0, 1e-4))
    bm.free()
    return hits


# An uneven underside (one corner 0.0003 higher, as in exported trims) leaves no hairline inside.
clear()
def noisy_trim(bm):
    build_trim(bm)
    for v in bm.verts:
        if (v.co - (OFFSET + Vector((10.8623, 42.7773, 20.27432 + GAP_TOP)))).length < 1e-3:
            v.co.z += 0.0003
noisy = make("Noisy", noisy_trim)
noisy.scale = (0.01, 0.01, 0.01)       # like the real trim: the 0.0099 gap is 0.1 mm in the world
result, _ = run()
assert result["pieces_after"] == 1 and stats_of(noisy.data)["closed"], result
hits = interior_hits(noisy.data, (OFFSET.x + 7.1, OFFSET.y + 23.3), OFFSET.z + 1, OFFSET.z + 40)
assert hits == [], [h - OFFSET.z for h in hits]

# A concave solid does not fold through itself: its floor (z=1) runs under an overhang 0.0005 above it, and a
# larger solid sits 0.001 above the exposed end of the floor.
c_bm = bmesh.new()
profile = c_bm.faces.new([c_bm.verts.new((x, 0, z)) for x, z in
                          ((0, 0), (3, 0), (3, 1), (0.5, 1), (0.5, 1.0005), (2, 1.0005), (2, 2), (0, 2))])
extruded = bmesh.ops.extrude_face_region(c_bm, geom=[profile])
bmesh.ops.translate(c_bm, verts=[g for g in extruded['geom'] if isinstance(g, bmesh.types.BMVert)], vec=(0, 1, 0))
bmesh.ops.recalc_face_normals(c_bm, faces=c_bm.faces)
box(c_bm, (2, 0, 1.001), (3, 1, 10))
pieces = [(p, ms.is_closed(p)) for p in ms.separate_shells(c_bm)]
assert all(closed for _, closed in pieces)
floor = [v for v in c_bm.verts if abs(v.co.z - 1) < 1e-9]
assert len(floor) == 4
ms.close_gaps(pieces, 0.002)
assert all(abs(v.co.z - 1) < 1e-9 for v in floor), [tuple(v.co) for v in floor]
c_bm.free()

# Already penetrating contact is left to the Boolean: no vertex moves inward.
for sign in (1, -1):
    bm, pieces = solids_of(lambda bm: (box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (0, 0, 1), (1, 1, 2))))
    for v in bm.verts:
        if abs(v.co.z - 1) < 1e-9 and v.co.z < 1.5 and any(f.normal.z > .9 for f in v.link_faces):
            v.co.z = 1 + sign * (0.0005 if v.co.x < .5 else -0.0005)
    pieces = [(p, ms.is_closed(p)) for p in ms.separate_shells(bm)]
    assert ms.close_gaps(pieces, 0.002) == 0
    bm.free()

# Supports of different heights under one cap: the same outcome in either input order.
outcomes = set()
for flip in (False, True):
    def spans(bm, flip=flip):
        lows = [((0, 0, 0), (1, 1, 1)), ((2, 0, 0), (3, 1, 1.00024414))]
        for lo, hi in (lows[::-1] if flip else lows):
            box(bm, lo, hi)
        box(bm, (0, 0, 1.00036621), (3, 1, 1.25))
    bm, pieces = solids_of(spans)
    ms.close_gaps(pieces, 0.002)
    outcomes.add(tuple(sorted(round(v.co.z, 7) for v in bm.verts)))
    bm.free()
assert len(outcomes) == 1, outcomes

# A tiny bevel keeps both of its corners.
def bevelled(bm):
    box(bm, (5120 - 1, -1, -1), (5120 + 2, 2, 0))
    box(bm, (5120, 0, 0.001), (5121, 1, 1))
    corner = [e for e in bm.edges if all(abs(v.co.x - 5121) < 1e-6 and abs(v.co.y - 1) < 1e-6 for v in e.verts)]
    bmesh.ops.bevel(bm, geom=corner, offset=0.001, segments=1, affect='EDGES')
bm, pieces = solids_of(bevelled)
ms.close_gaps(pieces, 0.002)
assert all(len({tuple(v.co) for v in f.verts}) == len(f.verts) for f in bm.faces)
bm.free()

# The weld distance and float slack do not override a thin plate's limit; unrelated far solids change nothing.
bm, pieces = solids_of(lambda bm: (box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (0, 0, 1.00015), (1, 1, 1.01015))))
assert ms.close_gaps(pieces, 1e-4) == 0
bm.free()
for far in (False, True):
    bm, pieces = solids_of(lambda bm, far=far: (box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (0, 0, 1.003), (1, 1, 2)),
                                                far and box(bm, (10000, 0, 0), (10001, 1, 1))))
    assert ms.close_gaps(pieces, 1e-4) == 0, far
    bm.free()

# Thickness of a thin rotated disc comes from its caps, not from a sample of its 512 sides.
bm = bmesh.new()
bmesh.ops.create_cone(bm, cap_ends=True, segments=512, radius1=1, radius2=1, depth=0.02,
                      matrix=Matrix.Rotation(0.4, 4, 'Y'))
assert abs(ms.solid_thickness(list(bm.faces)) - 0.02) < 1e-4, ms.solid_thickness(list(bm.faces))
bm.free()

# Splitting the follower face into many strips does not change the decision, and dense contacts stay fast.
for cuts in (0, 63):
    bm, pieces = solids_of(lambda bm, cuts=cuts: (box(bm, (5120, 0, 0), (5121, 1, 1), cuts=cuts),
                                                  box(bm, (5120, 0, 1.001), (5121, 1, 2), cuts=cuts)))
    if cuts:
        bmesh.ops.triangulate(bm, faces=bm.faces)
        pieces = [(p, ms.is_closed(p)) for p in ms.separate_shells(bm)]
    start = time.perf_counter()
    moved = ms.close_gaps(pieces, 1e-4)
    took = time.perf_counter() - start
    assert moved == (cuts + 2) ** 2 and took < 3, (cuts, moved, took)
    bm.free()
print('PASS gap closing, second review: uneven underside, concave fold, penetration, support order, bevel, '
      'thin plate, far solid, disc thickness, tessellation, dense contact', flush=True)



# --- scale-aware tolerance: 0.5 mm in the world, through the largest scale, never below float32 resolution
mesh = bpy.data.meshes.new("Tolerance")
mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
rotation = Matrix.Rotation(1.2, 4, 'X')
for scale, expected in (((1, 1, 1), 0.0005), ((0.01,) * 3, 0.05), ((0.01, 0.02, 0.01), 0.025), ((-0.01, 0.01, 0.01), 0.05)):
    matrix = rotation @ Matrix.Diagonal((*scale, 1))
    assert abs(ms.local_tolerance(matrix, mesh) - expected) < expected * 1e-6, (scale, ms.local_tolerance(matrix, mesh))
far = bpy.data.meshes.new("Far")
far.from_pydata([(6107.5, 0, 0), (6108.5, 0, 0), (6107.5, 1, 0)], [], [(0, 1, 2)])
step = float(np.spacing(np.float32(6108.5)))                       # 2**-11: one float32 step near 6000
assert ms.local_tolerance(Matrix.Identity(4), far, 1e-6) == 4 * step       # float floor: 4 steps, no more
assert ms.local_tolerance(Matrix.Identity(4), far) == 4 * step             # 0.0005 is below the floor out there
bpy.data.meshes.remove(mesh)
bpy.data.meshes.remove(far)
print('PASS local tolerance: world 0.5 mm through the largest (also negative) scale, 4 float32 steps far out', flush=True)


# --- the user's beam (output0.1122): open pieces resting on and beside each other, 0.1 mm gaps at scale 0.01,
# coordinates near 5000. The top and right pieces are exports with a missing end cap.
W, D, H = 10.8623, 42.7773, 20.27432
SEAM, MID, END = OFFSET.z + H, OFFSET.y + D / 2, OFFSET.x + W


def build_open_beam(bm, top_gap=GAP_TOP, side_gap=GAP_SIDE, shift=0.0):
    pieces = (((0, 0, H + top_gap), (W, D, 2 * H + top_gap), True),
              ((shift, 0, 0), (W + shift, D / 2, H), False),
              ((shift, D / 2 + side_gap, 0), (W + shift, D, H), True))
    for lo, hi, missing_cap in pieces:
        faces = box(bm, OFFSET + Vector(lo), OFFSET + Vector(hi))
        if missing_cap:
            bm.faces.remove(next(f for f in faces if f.normal.x > .5))


def beam_object(name, **kwargs):
    obj = make(name, lambda bm: build_open_beam(bm, **kwargs))
    obj.scale = (0.01,) * 3
    obj.rotation_euler.x = 1.5707963
    return obj


def contact_leftovers(mesh, lo_x=OFFSET.x, hi_x=END, margin=0.05):
    """Triangle centres on the two contact planes, away from the outside."""
    left = []
    for centre in tri_centres(mesh):
        inner_x = lo_x + margin < centre.x < hi_x - margin
        if inner_x and abs(centre.z - SEAM) < margin and OFFSET.y + margin < centre.y < OFFSET.y + D - margin:
            left.append(centre)
        if inner_x and abs(centre.y - MID) < margin and OFFSET.z + margin < centre.z < SEAM - margin:
            left.append(centre)
    return left


def world_bounds(obj):
    points = [obj.matrix_world @ v.co for v in obj.data.vertices]
    return [min(p[i] for p in points) for i in range(3)] + [max(p[i] for p in points) for i in range(3)]


clear()
beam = beam_object("Open beam")
ctx.view_layer.update()
bounds_before = world_bounds(beam)
result, before = run()
s = stats_of(beam.data)
assert result["pieces_before"] == 3 and result["pieces_after"] == 1 and s["pieces"] == 1, (result, s)
assert not contact_leftovers(beam.data), contact_leftovers(beam.data)[:3]
bm = bmesh.new()
bm.from_mesh(beam.data)
assert not [e for e in bm.edges if len(e.link_faces) > 2], "non-manifold edges"
border = [e for e in bm.edges if e.is_boundary]
assert border and all(abs(v.co.x - END) < 0.01 for e in border for v in e.verts), "a border away from the missing caps"
bm.free()
whole = 2 * (W * D + D * 2 * H + W * 2 * H)
missing = D * H + D / 2 * H         # the end caps the export lacks: they stay open
band = 2 * (W + D) * GAP_TOP        # the 0.0099 gap may stay on the outer walls where the weld picks the top
assert whole - missing - 0.01 < s["area"] < whole - missing + band + 0.01, (s["area"], whole - missing)
assert max(abs(a - b) for a, b in zip(bounds_before, world_bounds(beam))) < 1e-6
no_leftovers(before)
print('PASS open beam pieces (missing end caps) at scale 0.01: contact faces removed, one shell, only the missing '
      'caps open, world bounds unchanged', flush=True)

# The same beam with every piece closed and the lower pair shifted half a width: partial contact, two exposed
# wings, which the solvers alone leave in place.
clear()


def closed_wings(bm):
    for lo, hi in (((0, 0, H + GAP_TOP), (W, D, 2 * H + GAP_TOP)), ((W / 2, 0, 0), (1.5 * W, D / 2, H)),
                   ((W / 2, D / 2 + GAP_SIDE, 0), (1.5 * W, D, H))):
        box(bm, OFFSET + Vector(lo), OFFSET + Vector(hi))


wings = make("Wings", closed_wings)
wings.scale = (0.01,) * 3
result, _ = run()
s = stats_of(wings.data)
assert result["pieces_after"] == 1 and s["closed"] and s["pieces"] == 1, (result, s)
assert not contact_leftovers(wings.data, OFFSET.x + W / 2, END), contact_leftovers(wings.data, OFFSET.x + W / 2, END)[:3]
for x in (OFFSET.x + W / 4, OFFSET.x + W * 1.25):     # each wing keeps its exposed face
    for y in (OFFSET.y + D / 4, OFFSET.y + 3 * D / 4):
        hits = interior_hits(wings.data, (x, y), OFFSET.z - 1, OFFSET.z + 2 * H + 1)
        assert len(hits) == 2 and any(abs(h - SEAM) < 0.05 for h in hits), (x, y, [h - SEAM for h in hits])
print('PASS closed pieces in partial contact (two exposed wings) become one closed shell', flush=True)

# Pieces genuinely apart (2 mm in the world, 0.2 local) are left alone, open or closed.
for name in ("Apart open", "Apart closed"):
    clear()
    obj = make(name, lambda bm: build_open_beam(bm, top_gap=0.2, side_gap=0.2) if "open" in name else
               [box(bm, OFFSET + Vector(lo), OFFSET + Vector(hi)) for lo, hi in
                (((0, 0, H + 0.2), (W, D, 2 * H)), ((0, 0, 0), (W, D / 2, H)), ((0, D / 2 + 0.2, 0), (W, D, H)))])
    obj.scale = (0.01,) * 3
    coordinates = [tuple(v.co) for v in obj.data.vertices]
    expect_error(lambda: ms.merge_shells(ctx))
    assert [tuple(v.co) for v in obj.data.vertices] == coordinates
print('PASS pieces 2 mm apart are left unchanged (open and closed)', flush=True)

# A sheet lying face down on a solid is not a contact (it has no inside): the solid keeps its face.
clear()
make("Decal down", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)),
                               quad(bm, ((.2, .2, 1.0002), (.2, .8, 1.0002), (.8, .8, 1.0002), (.8, .2, 1.0002)))])
try:
    ms.merge_shells(ctx)
except ValueError:
    pass
hits = interior_hits(ctx.object.data, (.5, .5), -1, 2)
assert any(abs(h - 1) < 1e-6 for h in hits), hits
print('PASS a face-down sheet on a solid does not open the solid', flush=True)

# Closed pieces that both touch and cross each other are left to the Boolean (crossing detected).
bm = bmesh.new()
box(bm, (0, 0, 0), (2, 2, 1))
box(bm, (0, 0, 1), (1, 1, 2))
box(bm, (1.5, 1.5, 0.5), (3, 3, 1.5))
pieces = [(p, ms.is_closed(p)) for p in ms.separate_shells(bm)]
trees = [(ms.surface_tree(p)[0], p) for p, _ in pieces]
assert not ms.crosses(trees[0], trees[1], 1e-4) and ms.crosses(trees[0], trees[2], 1e-4)
bm.free()
print('PASS touching solids are not crossing, penetrating ones are', flush=True)


# --- the real asset, when available (not part of the repository)
REAL = Path('/Users/max/.bb/thread-storage/thr_ngqcv2hgeq/work/model/beam_fixture.blend')
if not REAL.exists():
    print(f'SKIP real beam fixture: {REAL} is missing', flush=True)
else:
    clear()
    with bpy.data.libraries.load(str(REAL), link=False) as (source, loaded):
        loaded.objects = ["output0.1122"]
    real = loaded.objects[0]
    ctx.collection.objects.link(real)
    for other in ctx.selected_objects:
        other.select_set(False)
    real.select_set(True)
    ctx.view_layer.objects.active = real
    ctx.view_layer.update()
    bounds_before = world_bounds(real)
    faces_before = len(real.data.polygons)
    result = ms.merge_shells(ctx)
    assert result["pieces_before"] == 6 and result["pieces_after"] == 2, result
    bm = bmesh.new()
    bm.from_mesh(real.data)
    assert not [e for e in bm.edges if len(e.link_faces) > 2], "non-manifold edges"
    for piece in ms.components(bm):
        lo, hi = ms.bounds(piece)
        for f in piece:     # no face left on either contact plane inside the assembly
            c = f.calc_center_median()
            assert not (abs(c.z - 1305.563) < 0.05 and lo.y + 0.05 < c.y < hi.y - 0.05), tuple(c)
            assert not (abs(c.y + 41.763) < 0.05 and lo.z + 0.05 < c.z < hi.z - 0.05), tuple(c)
        if lo.x > 6000:     # the assembly built from closed pieces is one closed shell
            assert ms.is_closed(piece), "closed assembly not closed"
        else:               # the other one lacks an end cap in the input: only that stays open
            border = {e for f in piece for e in f.edges if e.is_boundary}
            assert border and all(abs(v.co.x - hi.x) < 0.01 for e in border for v in e.verts)
    bm.free()
    assert max(abs(a - b) for a, b in zip(bounds_before, world_bounds(real))) < 1e-6
    print(f'PASS real beam output0.1122: {faces_before} faces in 6 pieces -> {len(real.data.polygons)} faces in 2 '
          f'shells, contact faces gone, closed assembly closed, world bounds unchanged', flush=True)



# --- independent review (Fable): only faces facing EACH OTHER are contact
def two_materials(obj):
    for i in range(2):
        obj.data.materials.append(bpy.data.materials.new(f"{obj.name}_m{i}"))
    return obj


def faces_of_material(mesh, index):
    return [p for p in mesh.polygons if p.material_index == index]


def unchanged_or_kept(build, check):
    """Run the merge; a refusal must leave the mesh as it was, a result must pass `check`."""
    clear()
    obj = two_materials(make("Review", build))
    coordinates = sorted(tuple(v.co) for v in obj.data.vertices)
    try:
        ms.merge_shells(ctx)
    except ValueError:
        assert sorted(tuple(v.co) for v in obj.data.vertices) == coordinates
    check(obj.data)
    return obj


def wall(bm):
    for f in box(bm, (0, 0, 0), (4, 0.2, 3)):
        f.material_index = 0


# 1. A decal: same facing as the wall face it covers (whole face), another material, 0.2 mm and 0.0 mm in front.
for gap in (0.0002, 0.0):
    def decal_on_wall(bm, gap=gap):
        wall(bm)
        quad(bm, [(0, -gap, 0), (4, -gap, 0), (4, -gap, 3), (0, -gap, 3)], material=1)

    def decal_kept(mesh, gap=gap):
        decal = faces_of_material(mesh, 1)
        assert decal and abs(sum(p.area for p in decal) - 12) < 1e-6, (gap, [p.area for p in decal])
        assert all(p.normal.y < -.99 for p in decal)
        assert abs(sum(p.area for p in faces_of_material(mesh, 0)) - 2 * (0.8 + 12 + 0.6)) < 1e-6
    unchanged_or_kept(decal_on_wall, decal_kept)
print('PASS a same-facing decal of another material is kept on a wall (0.2 mm and 0.0 mm in front)', flush=True)


# 2. A 0.3 mm deep 1 x 1 m tray open towards the wall, touching it or 0.2 mm off it: all five faces stay.
for gap in (0.0, 0.0002):
    def tray(bm, gap=gap):
        wall(bm)
        faces = box(bm, (1, -0.0003 - gap, 1), (2, -gap, 2), material=1)
        bm.faces.remove(next(f for f in faces if f.normal.y > .5))

    def tray_kept(mesh, gap=gap):
        parts = faces_of_material(mesh, 1)
        assert abs(sum(p.area for p in parts) - (1 + 4 * 0.0003)) < 1e-6, (gap, [p.area for p in parts])
        assert any(p.normal.y < -.99 and abs(p.area - 1) < 1e-6 for p in parts), gap
        assert not [e for e in mesh.edges if not any(e.key[0] in p.vertices and e.key[1] in p.vertices
                                                     for p in mesh.polygons)], "wire edges"
    unchanged_or_kept(tray, tray_kept)
print('PASS a thin tray open towards a wall keeps all its faces (touching and 0.2 mm off)', flush=True)


# 3. Two single-sided planes 0.3 mm apart, facing away from each other (a double-sided card): unchanged.
for materials in ((0, 1), (0, 0)):
    clear()
    card = two_materials(make("Card", lambda bm: [
        quad(bm, [(0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1)], material=materials[0]),
        quad(bm, [(0, 0.0003, 0), (0, 0.0003, 1), (1, 0.0003, 1), (1, 0.0003, 0)], material=materials[1])]))
    assert card.data.polygons[0].normal.y < -.99 and card.data.polygons[1].normal.y > .99
    expect_error(lambda: ms.merge_shells(ctx))
    assert len(card.data.polygons) == 2
print('PASS two planes facing away from each other 0.3 mm apart are left alone', flush=True)


# 4. A 0.3 mm panel between two walls, sticking out 0.5 m: each wall touches the panel, not the other wall.
for width in (1, 0.4):
    clear()
    panel = two_materials(make("Sandwich", lambda bm: [
        box(bm, (0, -1, 0), (2, 0, 2)), box(bm, (1 - width / 2, 0, 0.5), (1 + width / 2, 0.0003, 2.5), material=1),
        box(bm, (0, 0.0003, 0), (2, 1.0003, 2))]))
    result, _ = run()
    s = stats_of(panel.data)
    assert s["closed"] and s["pieces"] == 1 and s["volume"] > 0, (width, s)
    assert abs(s["volume"] - (8 + width * 0.0003 * 2)) < 1e-6, (width, s["volume"])
    assert not [e for e in panel.data.edges if not any(e.key[0] in p.vertices and e.key[1] in p.vertices
                                                       for p in panel.data.polygons)], "wire edges"
    flange = sum(p.area for p in faces_of_material(panel.data, 1) if p.center.z > 2 and abs(p.normal.y) > .99)
    assert abs(flange - 2 * width * 0.5) < 1e-6, (width, flange)    # the part sticking out keeps both sides
    for y in (-0.5, 0.5):        # the walls keep their own outside, nothing inside
        hits = interior_hits(panel.data, (1, y), -1, 3)
        assert len(hits) == 2 and abs(hits[0]) < 1e-6 and abs(hits[1] - 2) < 1e-6, (y, hits)
print('PASS a thin panel between two walls: one closed shell, outward, the protruding flange kept', flush=True)


# 5. Open pieces whose caps cannot be filled (freed slots) next to two capped open boxes: the faces added by the
#    union are found by identity, not position (the review crashed with "BMFace has been removed" on the real
#    scene); with the real scene: 60 objects selected around the beam.
clear()


def perforated(bm):
    # Faces deleted by the contact step first leave free slots that the union's new faces can take.
    for z in (0, 1):
        box(bm, (-10, -10, z), (-8, -8, z + 1), cuts=2)
    for lo, hi in (((0, 0, 0), (2, 2, 2)), ((1, 1, 0), (3, 3, 2))):
        faces = box(bm, lo, hi)
        bm.faces.remove(next(f for f in faces if f.normal.z > .5))
    for x in (10, 11):      # two open boxes missing two faces: a bent hole that cannot be capped
        faces = box(bm, (x, 0, 0), (x + 2, 2, 2))
        for f in [f for f in faces if f.normal.z > .5 or f.normal.x > .5]:
            bm.faces.remove(f)


make("Perforated", perforated)
result, _ = run()
assert result["pieces_before"] == 6, result
lo, hi = (0, 0, 0), (3, 3, 2)
for centre in tri_centres(ctx.object.data):      # no cap of the union left over the openings
    assert not (abs(centre.z - 2) < 1e-6 and inside(Vector((centre.x, centre.y, 1)), lo, hi)), centre
SCENE = Path('/Users/max/.bb/thread-storage/thr_ngqcv2hgeq/work/model/bigtrim_copy.blend')
if not SCENE.exists():
    print(f'SKIP 60 real objects: {SCENE} is missing', flush=True)
else:
    clear()
    with bpy.data.libraries.load(str(SCENE), link=False) as (source, loaded):
        loaded.objects = list(source.objects)
    meshes = [o for o in loaded.objects if o is not None and o.type == 'MESH']
    for o in meshes:
        ctx.collection.objects.link(o)
    ctx.view_layer.update()
    anchor = next(o for o in meshes if o.name == "output0.1122")

    def centre(o):
        return sum((o.matrix_world @ Vector(c) for c in o.bound_box), Vector()) / 8

    chosen = sorted(meshes, key=lambda o: (centre(o) - centre(anchor)).length)[:60]
    for o in ctx.selected_objects:
        o.select_set(False)
    for o in chosen:
        o.select_set(True)
    ctx.view_layer.objects.active = anchor
    start = time.perf_counter()
    result = ms.merge_shells(ctx)
    took = time.perf_counter() - start
    assert result["pieces_before"] >= 60 and anchor.data.validate() is False and took < 5, (result, took)
    print(f'PASS 60 real objects around the beam combined and merged in {took:.2f} s: {result}', flush=True)
print('PASS faces added by the open-volume union are found by identity', flush=True)


# 6. Far from the origin the float floor only covers float noise: walls 0.7 mm apart at 500 m, 1.5 mm at
#    2000 m, 3 mm at 5000 m stay apart; 0.4 mm at 500 m is still closed.
for far, gap, merges in ((500, 0.0007, False), (2000, 0.0015, False), (5000, 0.003, False), (500, 0.0004, True)):
    clear()
    obj = make("Far", lambda bm: (box(bm, (far, 0, 0), (far + 1, 1, 1)), box(bm, (far, 0, 1 + gap), (far + 1, 1, 2))))
    if merges:
        result, _ = run()
        assert result["pieces_after"] == 1, (far, gap, result)
    else:
        expect_error(lambda: ms.merge_shells(ctx))
        assert len(obj.data.polygons) == 12, (far, gap)
print('PASS far from the origin: 0.7 / 1.5 / 3 mm gaps at 500 / 2000 / 5000 m stay, 0.4 mm closes', flush=True)


# 7. A two-sided card folded along a shared edge (coincident opposite quads, the free corners 0.1 mm apart, as
#    in output0.899 / output0.907): both sides stay; next to stacked boxes too (output0.748).
def folded_card(bm, at=Vector()):
    a, b = bm.verts.new(at + Vector((0, 0, 0))), bm.verts.new(at + Vector((1, 0, 0)))
    c, d = bm.verts.new(at + Vector((1, 0, 1))), bm.verts.new(at + Vector((0, 0, 1)))
    e, f = bm.verts.new(at + Vector((1, 0.0001, 1))), bm.verts.new(at + Vector((0, 0.0001, 1)))
    bm.faces.new((a, b, c, d))
    bm.faces.new((b, a, f, e))


clear()
card = make("Folded card", folded_card)
expect_error(lambda: ms.merge_shells(ctx))
assert len(card.data.polygons) == 2
clear()
stack = make("Card and stack", lambda bm: [box(bm, (0, 0, 0), (1, 1, 1)), box(bm, (0, 0, 1), (1, 1, 2)),
                                           folded_card(bm, Vector((3, 0, 0)))])
result, _ = run()
s = stats_of(stack.data)
assert result["faces_removed"] == 2 and s["faces"] == 12 and s["pieces"] == 2, (result, s)
print('PASS a folded two-sided card keeps both sides, alone and next to merged boxes', flush=True)


# --- final verification (GPT)
# 1. A thin tray open towards a wall, rim touching it, the wall's material: its back is 0.3 mm in front of the
#    wall (a surface of its own, not a duplicate of the wall): all five faces stay.
clear()
tray_obj = make("Shared tray", lambda bm: [wall(bm), bm.faces.remove(next(
    f for f in box(bm, (1, -0.0003, 1), (2, 0, 2)) if f.normal.y > .5))])
before = sorted(tuple(v.co) for v in tray_obj.data.vertices)
try:
    ms.merge_shells(ctx)
except ValueError:
    assert sorted(tuple(v.co) for v in tray_obj.data.vertices) == before
assert any(abs(p.area - 1) < 1e-6 and p.normal.y < -.99 and p.center.y < -0.0002 for p in tray_obj.data.polygons)
assert abs(sum(p.area for p in tray_obj.data.polygons) - (2 * (0.8 + 12 + 0.6) + 1 + 4 * 0.0003)) < 1e-6
print('PASS a tray of the wall material touching the wall keeps its back and sides', flush=True)

# 2. Decals touching a wall (exactly coplanar, another material) in one mesh: nothing to merge, every time, and
#    no weld is counted for coincident vertices that stay separate.
for corners in (((0, 0), (4, 3)), ((1, 1), (2, 2))):
    clear()
    (x0, z0), (x1, z1) = corners
    decal_obj = two_materials(make("Touching decal", lambda bm: [
        wall(bm), quad(bm, [(x0, 0, z0), (x1, 0, z0), (x1, 0, z1), (x0, 0, z1)], material=1)]))
    state = lambda: (sorted(tuple(v.co) for v in decal_obj.data.vertices), len(decal_obj.data.edges),
                     len(decal_obj.data.polygons))
    first = state()
    for call in range(3):
        expect_error(lambda: ms.merge_shells(ctx))
        assert state() == first, (corners, call)
bm = bmesh.new()
box(bm, (0, 0, 0), (1, 1, 1))
quad(bm, ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)))
probe = bpy.data.meshes.new("Coincident")
bm.to_mesh(probe)
assert ms.count_welded(probe, bm, {}, 1e-4) == 0          # 4 coincident corners, all still separate
bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4)
assert ms.count_welded(probe, bm, {}, 1e-4) == 4          # now really merged
bm.free()
bpy.data.meshes.remove(probe)
print('PASS touching decals: nothing to merge on every call, mesh unchanged, welds counted only when real',
      flush=True)
print('ALL MERGE SHELLS IMPL TESTS PASSED', flush=True)

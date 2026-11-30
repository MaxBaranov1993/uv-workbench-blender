"""Merge Shells (uv_workbench.merge_shells): overlapping / touching pieces become one clean, welded shell.

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_merge_shells_impl.py
"""

from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True

import bmesh
import bpy
from mathutils import Matrix, Vector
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
expect_error(lambda: ms.merge_shells(ctx, [a, b]))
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


print('ALL MERGE SHELLS IMPL TESTS PASSED', flush=True)

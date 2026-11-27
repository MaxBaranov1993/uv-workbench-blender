"""Results of the Maya commands added in Blender (mesh_extras and the new UV actions).

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_maya_extras.py
"""

from math import radians
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import topology

uv_workbench.register()
ctx = bpy.context
view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
uv_area = next(a for a in ctx.screen.areas if a.type == 'DOPESHEET_EDITOR')
uv_area.ui_type = 'UV'


def in_view(fn, area=None):
    area = area or view
    with ctx.temp_override(area=area, region=topology.window_region(area)):
        return fn()


def clear():
    if ctx.object and ctx.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)


def extra(action):
    return in_view(lambda: bpy.ops.uv_workbench.mesh_extra(action=action))


def bm_of(obj):
    return bmesh.from_edit_mesh(obj.data)


# --- Edit Edge Flow: a pushed-in middle loop of a curved strip goes back onto the curve
clear()
from math import cos, sin, tau
tube = bmesh.new()
rings = [[tube.verts.new((cos(tau * i / 16), sin(tau * i / 16), z)) for i in range(16)] for z in (-1, -.5, 0, .5, 1)]
for a, b in zip(rings, rings[1:]):
    for i in range(16):
        tube.faces.new((a[i], a[(i + 1) % 16], b[(i + 1) % 16], b[i]))
mesh = bpy.data.meshes.new('Tube')
tube.to_mesh(mesh)
tube.free()
obj = bpy.data.objects.new('Tube', mesh)
ctx.collection.objects.link(obj)
ctx.view_layer.objects.active = obj
obj.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
bm = bm_of(obj)
middle = [v for v in bm.verts if abs(v.co.z) < 1e-4]
assert len(middle) == 16, len(middle)
for v in middle:
    v.co.x *= .7
    v.co.y *= .7
ctx.tool_settings.mesh_select_mode = (False, True, False)
for elem in (*bm.verts, *bm.edges, *bm.faces):
    elem.select_set(False)
for e in bm.edges:
    if all(abs(v.co.z) < 1e-4 for v in e.verts):
        e.select_set(True)
bmesh.update_edit_mesh(obj.data)
assert extra('EDGE_FLOW') == {'FINISHED'}
radii = [Vector((v.co.x, v.co.y)).length for v in middle]
assert all(abs(r - 1) < .02 for r in radii), radii
print('PASS Edit Edge Flow puts a dented loop back on the surrounding curvature', flush=True)

# --- Merge Edge Tool: two border edges of separate quads become one
clear()
mesh = bpy.data.meshes.new('Two quads')
mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (1.1, 0, 0), (2, 0, 0), (2, 1, 0), (1.1, 1, 0)], [],
                 [(0, 1, 2, 3), (4, 5, 6, 7)])
obj = bpy.data.objects.new('Two quads', mesh)
ctx.collection.objects.link(obj)
ctx.view_layer.objects.active = obj
obj.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (False, True, False)
bm = bm_of(obj)
in_view(lambda: bpy.ops.mesh.select_all(action='DESELECT'))
bm.verts.ensure_lookup_table()
for e in bm.edges:
    e.select_set({v.index for v in e.verts} in ({1, 2}, {4, 7}))
bmesh.update_edit_mesh(obj.data)
assert extra('MERGE_EDGES') == {'FINISHED'}
bm = bm_of(obj)
assert len(bm.verts) == 6 and sum(not e.is_boundary for e in bm.edges) == 1, (len(bm.verts),)
print('PASS Merge Edge Tool joins two border edges', flush=True)

# --- Reorder Vertices and Transfer Vertex Order
clear()
in_view(lambda: bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=3))
grid = ctx.object
copy = grid.copy()
copy.data = grid.data.copy()
ctx.collection.objects.link(copy)
copy.location.x += 3
bm = bmesh.new()
bm.from_mesh(copy.data)
bm.verts.shuffle() if hasattr(bm.verts, 'shuffle') else bm.verts.sort(key=lambda v: (v.index * 7) % len(bm.verts))
bm.verts.index_update()
bm.to_mesh(copy.data)
bm.free()
shuffled = [tuple(v.co) for v in copy.data.vertices]
assert shuffled != [tuple(v.co) for v in grid.data.vertices]


def pick(obj, cos):
    bm = bm_of(obj)
    for v in bm.verts:
        v.select_set(False)
    bm.select_history.clear()
    for co in cos:
        v = min(bm.verts, key=lambda v: (v.co - Vector(co)).length)
        v.select_set(True)
        bm.select_history.add(v)
    bmesh.update_edit_mesh(obj.data)


corner = sorted((tuple(v.co) for v in grid.data.vertices), key=lambda c: (c[1], c[0]))[:2]
third = min((tuple(v.co) for v in grid.data.vertices if abs(v.co.x - corner[1][0]) < 1e-6 and v.co.y > corner[1][1] + 1e-6),
            key=lambda c: c[1])
triple = [corner[0], corner[1], third]
for o in (grid, copy):
    o.select_set(True)
ctx.view_layer.objects.active = grid
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (True, False, False)
pick(grid, triple)
pick(copy, triple)
assert extra('TRANSFER_ORDER') == {'FINISHED'}
bpy.ops.object.mode_set(mode='OBJECT')
assert [tuple(v.co) for v in copy.data.vertices] == [tuple(v.co) for v in grid.data.vertices]
print('PASS Transfer Vertex Order gives the shuffled copy the original vertex order', flush=True)

ctx.view_layer.objects.active = copy
for o in (grid, copy):
    o.select_set(o is copy)
bpy.ops.object.mode_set(mode='EDIT')
pick(copy, triple)
assert extra('REORDER') == {'FINISHED'}
bm = bm_of(copy)
bm.verts.ensure_lookup_table()
assert [tuple(bm.verts[i].co) for i in range(3)] == [tuple(Vector(c)) for c in triple]
print('PASS Reorder Vertices numbers the picked vertices 0, 1, 2', flush=True)

# --- Booleans that leave open meshes
for kind, check in (('HOLE_PUNCH', 'hole'), ('CUT_OUT', 'inside'), ('SLICE', 'both')):
    clear()
    in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=4))
    plane = ctx.object
    in_view(lambda: bpy.ops.mesh.primitive_cube_add(size=1))
    cutter = ctx.object
    plane.select_set(True)
    cutter.select_set(True)
    ctx.view_layer.objects.active = plane
    assert extra(kind) == {'FINISHED'}, kind
    area = sum(p.area for p in plane.data.polygons)
    zs = {round(v.co.z, 5) for v in plane.data.vertices}
    assert zs == {0.0}, (kind, zs)  # no cap faces from the cube
    expected = {'HOLE_PUNCH': 15, 'CUT_OUT': 1, 'SLICE': 16}[kind]
    assert abs(area - expected) < 1e-3, (kind, area)
    assert cutter.hide_get()
    if kind == 'SLICE':
        bm = bmesh.new()
        bm.from_mesh(plane.data)
        pieces, seen = 0, set()
        for f in bm.faces:
            if f in seen:
                continue
            pieces += 1
            stack = [f]
            while stack:
                g = stack.pop()
                if g in seen:
                    continue
                seen.add(g)
                stack += [o for e in g.edges for o in e.link_faces]
        bm.free()
        assert pieces == 2, pieces
    print(f'PASS {kind.title().replace("_", " ")} keeps only the plane faces ({area:.2f})', flush=True)

# --- Project Curve on Mesh
clear()
in_view(lambda: bpy.ops.mesh.primitive_uv_sphere_add(radius=2))
sphere = ctx.object
in_view(lambda: bpy.ops.curve.primitive_bezier_circle_add(radius=1, location=(0, 0, 5)))
curve = ctx.object
sphere.select_set(True)
ctx.view_layer.objects.active = sphere
assert extra('PROJECT_CURVE') == {'FINISHED'}
projected = ctx.object
assert projected is not curve and projected.type == 'CURVE'
for point in projected.data.splines[0].bezier_points:
    world = projected.matrix_world @ point.co
    assert abs(world.length - 2) < .05, world.length
print('PASS Project Curve on Mesh places a copy of the curve on the sphere', flush=True)

# --- Assign Invisible Faces, Apply Color
clear()
in_view(lambda: bpy.ops.mesh.primitive_cube_add())
cube = ctx.object
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (False, False, True)
bm = bm_of(cube)
for f in bm.faces:
    f.select_set(f.index == 0)
bmesh.update_edit_mesh(cube.data)
assert extra('INVISIBLE') == {'FINISHED'}


def visible_faces(o):
    graph = ctx.evaluated_depsgraph_get()
    return len(o.evaluated_get(graph).data.polygons)


bpy.ops.object.mode_set(mode='OBJECT')
assert visible_faces(cube) == 5 and len(cube.data.polygons) == 6
bpy.ops.object.mode_set(mode='EDIT')
assert extra('INVISIBLE') == {'FINISHED'}  # the same faces again: visible
bpy.ops.object.mode_set(mode='OBJECT')
assert visible_faces(cube) == 6
bpy.ops.object.mode_set(mode='EDIT')
print('PASS Assign Invisible Faces removes faces outside Edit Mode and toggles back', flush=True)
bm = bm_of(cube)
for f in bm.faces:
    f.select_set(f.index == 2)
bmesh.update_edit_mesh(cube.data)
assert bpy.ops.uv_workbench.apply_color(color=(1, 0, 0, 1)) == {'FINISHED'}
bpy.ops.object.mode_set(mode='OBJECT')
colors = cube.data.color_attributes.active_color
red = [i for i, c in enumerate(colors.data) if c.color[0] > .99 and c.color[1] < .01]
assert sorted(red) == sorted(cube.data.polygons[2].loop_indices), red
print('PASS Apply Color paints the selected face corners', flush=True)

# --- Primitives
clear()
for kind, minimum in (('PIPE', 60), ('HELIX', 500), ('GEAR', 40), ('SOCCER', 32), ('SUPER_ELLIPSE', 300), ('TYPE', 4)):
    assert in_view(lambda: bpy.ops.uv_workbench.primitive(kind=kind)) == {'FINISHED'}, kind
    obj = ctx.object
    assert obj.type == 'MESH' and len(obj.data.polygons) >= minimum, (kind, len(obj.data.polygons))
    if kind == 'SOCCER':
        sides = sorted(len(p.vertices) for p in obj.data.polygons)
        assert sides.count(5) == 12 and sides.count(6) == 20, sides
print('PASS Pipe, Helix, Gear, Soccer Ball (12 pentagons, 20 hexagons), Super Ellipse and Type', flush=True)

# --- Delete UVs and Map UV Border
clear()
in_view(lambda: bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4))
grid = ctx.object
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.use_uv_select_sync = False
in_view(lambda: bpy.ops.mesh.select_all(action='SELECT'))
bm = bm_of(grid)
layer = bm.loops.layers.uv.active
for f in bm.faces:
    for l in f.loops:
        l[layer].uv = (l.vert.co.x * .2 + .3, l.vert.co.y * .1 + .2)
bmesh.update_edit_mesh(grid.data)


def uv_cmd(action):
    return in_view(lambda: bpy.ops.uv_workbench.command(action=action), uv_area)


in_view(lambda: bpy.ops.uv_workbench.mode(mode='ISLAND'), uv_area)
uv_cmd('ALL')
assert uv_cmd('MAP_BORDER') == {'FINISHED'}
bm = bm_of(grid)
layer = bm.loops.layers.uv.active
values = [l[layer].uv.copy() for f in bm.faces for l in f.loops]
lo = Vector((min(v.x for v in values), min(v.y for v in values)))
hi = Vector((max(v.x for v in values), max(v.y for v in values)))
assert (lo - Vector((0, 0))).length < 1e-4 and (hi - Vector((1, 1))).length < 1e-4, (lo, hi)
border = [l[layer].uv for f in bm.faces for l in f.loops if l.vert.is_boundary]
assert all(min(v.x, v.y, 1 - v.x, 1 - v.y) < 1e-4 for v in border)
print('PASS Map UV Border moves the shell border onto the edges of 0-1', flush=True)
in_view(lambda: bpy.ops.uv_workbench.mode(mode='FACE'), uv_area)
uv_cmd('ALL')
assert uv_cmd('DELETE_UVS') == {'FINISHED'}
uv_cmd('CLEAR')
assert uv_cmd('UNMAPPED') == {'FINISHED'}
bm = bm_of(grid)
layer = bm.loops.layers.uv.active
assert all(l[layer].uv.length < 1e-9 for f in bm.faces for l in f.loops)
print('PASS Delete UVs leaves faces that Select Unmapped Faces finds', flush=True)

image = bpy.data.images.new("tex", 8, 8)
uv_area.spaces.active.image = image
assert uv_cmd('DISPLAY_IMAGE') == {'FINISHED'} and uv_area.spaces.active.image is None
assert uv_cmd('DISPLAY_IMAGE') == {'FINISHED'} and uv_area.spaces.active.image == image
print('PASS Display Image hides and restores the texture', flush=True)


# ----------------------------------------------------------------- regressions found in review
from uv_workbench import mesh_extras, projection


def grid_object(name, xs=4, ys=4):
    clear()
    in_view(lambda: bpy.ops.mesh.primitive_grid_add(x_subdivisions=xs, y_subdivisions=ys))
    ctx.object.name = name
    return ctx.object


# Edge flow keeps a straight row on a flat, evenly spaced grid where it is.
obj = grid_object('Flat', 5, 5)
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (False, True, False)
bm = bm_of(obj)
for elem in (*bm.verts, *bm.edges, *bm.faces):
    elem.select_set(False)
row_y = sorted({round(v.co.y, 5) for v in bm.verts})[2]
for e in bm.edges:
    if all(abs(v.co.y - row_y) < 1e-5 for v in e.verts):
        e.select_set(True)
bmesh.update_edit_mesh(obj.data)
before = {v.index: v.co.copy() for v in bm.verts}
assert extra('EDGE_FLOW') == {'FINISHED'}
assert all((v.co - before[v.index]).length < 1e-5 for v in bm_of(obj).verts)
print('PASS Edit Edge Flow leaves a straight row of a flat grid in place', flush=True)

# Merge Edge Tool changes nothing when one of the edited meshes is invalid.
clear()
objs = []
for i in range(2):
    mesh = bpy.data.meshes.new(f'Quads {i}')
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (1.1, 0, 0), (2, 0, 0), (2, 1, 0), (1.1, 1, 0)], [],
                     [(0, 1, 2, 3), (4, 5, 6, 7)])
    o = bpy.data.objects.new(f'Quads {i}', mesh)
    o.location.y = 3 * i
    ctx.collection.objects.link(o)
    o.select_set(True)
    objs.append(o)
ctx.view_layer.objects.active = objs[0]
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (False, True, False)
for o, wanted in zip(objs, (({1, 2}, {4, 7}), ({1, 2},))):
    bm = bm_of(o)
    for elem in (*bm.verts, *bm.edges, *bm.faces):
        elem.select_set(False)
    for e in bm.edges:
        e.select_set({v.index for v in e.verts} in wanted)
    bmesh.update_edit_mesh(o.data)
assert extra('MERGE_EDGES') == {'CANCELLED'}
assert all(len(bm_of(o).verts) == 8 for o in objs)
print('PASS Merge Edge Tool does not weld one mesh and then cancel on another', flush=True)

# Transfer Vertex Order: other pieces keep the IDs left over; different branching is refused.
clear()
mesh = bpy.data.meshes.new('Pieces')
mesh.from_pydata([(5, 5, 5), (0, 0, 0), (1, 0, 0), (6, 6, 6), (0, 1, 0)], [], [(1, 2, 4)])
a = bpy.data.objects.new('A', mesh)
b = bpy.data.objects.new('B', mesh.copy())
b.location.x = 3
for o in (a, b):
    ctx.collection.objects.link(o)
    o.select_set(True)
ctx.view_layer.objects.active = a
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (True, False, False)
for o in (a, b):
    pick(o, [(0, 0, 0), (1, 0, 0), (0, 1, 0)])
assert extra('TRANSFER_ORDER') == {'FINISHED'}
bpy.ops.object.mode_set(mode='OBJECT')
assert list(b.data.polygons[0].vertices) == [1, 2, 4], list(b.data.polygons[0].vertices)
print('PASS Transfer Vertex Order keeps the IDs of identical meshes with loose vertices', flush=True)

clear()
chain = bpy.data.meshes.new('Chain')
chain.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (0, 2, 0), (1, 2, 0)], [],
                  [(0, 1, 2), (1, 3, 2), (2, 3, 4), (3, 5, 4)])
fan = bpy.data.meshes.new('Fan')
fan.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0), (-1, 0, 0), (2, 1, 0)], [],
                [(0, 1, 2), (1, 3, 2), (0, 2, 4), (1, 5, 3)])
a, b = bpy.data.objects.new('Chain', chain), bpy.data.objects.new('Fan', fan)
b.location.x = 4
for o in (a, b):
    ctx.collection.objects.link(o)
    o.select_set(True)
ctx.view_layer.objects.active = a
bpy.ops.object.mode_set(mode='EDIT')
for o in (a, b):
    pick(o, [(0, 0, 0), (1, 0, 0), (0, 1, 0)])
assert extra('TRANSFER_ORDER') == {'CANCELLED'}
print('PASS Transfer Vertex Order refuses meshes with different connectivity', flush=True)

# Booleans: an existing attribute with the helper name, shape keys, mirrored cutters.
clear()
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=4))
plane = ctx.object
attr = plane.data.attributes.new(mesh_extras.KEEP, 'BOOLEAN', 'FACE')
in_view(lambda: bpy.ops.mesh.primitive_cube_add(size=1))
cube = ctx.object
plane.select_set(True)
ctx.view_layer.objects.active = plane
assert extra('HOLE_PUNCH') == {'FINISHED'}
assert abs(sum(p.area for p in plane.data.polygons) - 15) < 1e-3
print('PASS Hole Punch works when the mesh already has an attribute with the helper name', flush=True)

clear()
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=4))
plane = ctx.object
plane.shape_key_add(name='Basis')
in_view(lambda: bpy.ops.mesh.primitive_cube_add(size=1))
plane.select_set(True)
ctx.view_layer.objects.active = plane
assert extra('HOLE_PUNCH') == {'CANCELLED'} and plane.data.shape_keys
print('PASS Booleans refuse a mesh with shape keys instead of dropping them', flush=True)

clear()
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=8))
plane = ctx.object
cutters = []
for x, sx in ((-2, 1), (2, -1)):
    in_view(lambda: bpy.ops.mesh.primitive_cube_add(size=2, location=(x, 0, 0)))
    ctx.object.scale.x = sx
    cutters.append(ctx.object)
for o in cutters + [plane]:
    o.select_set(True)
ctx.view_layer.objects.active = plane
assert extra('HOLE_PUNCH') == {'FINISHED'}
assert abs(sum(p.area for p in plane.data.polygons) - 56) < 1e-3, sum(p.area for p in plane.data.polygons)
print('PASS Hole Punch with several cutters, one of them mirrored', flush=True)

# Project Curve: the segment between two control points follows the surface too.
clear()
in_view(lambda: bpy.ops.mesh.primitive_uv_sphere_add(radius=1, segments=64, ring_count=32))
sphere = ctx.object
data = bpy.data.curves.new('Line', 'CURVE')
data.dimensions = '3D'
spline = data.splines.new('POLY')
spline.points.add(1)
spline.points[0].co = (-1, 0, .2, 1)
spline.points[1].co = (1, 0, .2, 1)
line = bpy.data.objects.new('Line', data)
ctx.collection.objects.link(line)
line.select_set(True)
sphere.select_set(True)
ctx.view_layer.objects.active = sphere
assert in_view(lambda: bpy.ops.uv_workbench.mesh_extra(action='PROJECT_CURVE')) == {'FINISHED'}
projected = ctx.object
points = [projected.matrix_world @ p.co.to_3d() for p in projected.data.splines[0].points]
assert len(points) > 2 and all(abs(p.length - 1) < .02 for p in points), [round(p.length, 3) for p in points]
print('PASS Project Curve on Mesh keeps the whole curve on the surface', flush=True)

# Helix faces outward; Type leaves no orphan font; Apply Color stores the picked linear value.
clear()
in_view(lambda: bpy.ops.uv_workbench.primitive(kind='HELIX'))
helix = ctx.object
bm = bmesh.new()
bm.from_mesh(helix.data)
assert bm.calc_volume(signed=True) > 0
bm.free()
fonts = len(bpy.data.curves)
in_view(lambda: bpy.ops.uv_workbench.primitive(kind='TYPE'))
assert len(bpy.data.curves) == fonts
print('PASS Helix normals point outward and Type leaves no unused font curve', flush=True)

clear()
in_view(lambda: bpy.ops.mesh.primitive_cube_add())
cube = ctx.object
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (False, False, True)
in_view(lambda: bpy.ops.mesh.select_all(action='DESELECT'))
assert bpy.ops.uv_workbench.apply_color(color=(.5, .5, .5, 1)) == {'CANCELLED'}
assert not cube.data.color_attributes
in_view(lambda: bpy.ops.mesh.select_all(action='SELECT'))
assert bpy.ops.uv_workbench.apply_color(color=(.5, .5, .5, 1)) == {'FINISHED'}
bpy.ops.object.mode_set(mode='OBJECT')
value = cube.data.color_attributes.active_color.data[0].color[0]
assert abs(value - .5) < .01, value
print('PASS Apply Color adds no attribute without a selection and keeps the picked value', flush=True)

# Automatic: many shells with the largest spacing still get room inside 0-1.
sizes = [(1.0, 1.0)] * 64
placements, scale = projection.pack(sizes, .05)
assert scale > .02 and all(0 <= x and x + scale <= 1 + 1e-9 and 0 <= y and y + scale <= 1 + 1e-9 for x, y, _ in placements)
print('PASS Automatic layout fits 64 shells even with 5% spacing', flush=True)

# Object Mode projection maps only selected meshes; Delete UVs in the 3D menu uses the 3D selection.
clear()
in_view(lambda: bpy.ops.mesh.primitive_cube_add())
cube = ctx.object
uv_before = [tuple(d.uv) for d in cube.data.uv_layers.active.data]
in_view(lambda: bpy.ops.object.select_all(action='DESELECT'))
assert in_view(lambda: bpy.ops.uv_workbench.command(action='PLANAR_X')) == {'CANCELLED'}
assert [tuple(d.uv) for d in cube.data.uv_layers.active.data] == uv_before
print('PASS Planar Map does not touch an unselected active object', flush=True)
cube.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.use_uv_select_sync = False
ctx.tool_settings.mesh_select_mode = (True, False, False)
bm = bm_of(cube)
for elem in (*bm.verts, *bm.edges, *bm.faces):
    elem.select_set(False)
bm.verts.ensure_lookup_table()
bm.verts[0].select_set(True)
bmesh.update_edit_mesh(cube.data)
assert extra('DELETE_UVS') == {'FINISHED'}
layer = bm_of(cube).loops.layers.uv.active
zero = [f for f in bm_of(cube).faces if all(l[layer].uv.length < 1e-9 for l in f.loops)]
assert len(zero) == 3, len(zero)
print('PASS Delete UVs from the 3D menu uses the 3D selection (3 faces around a vertex)', flush=True)

# Duplicate Edges copies only edges.
faces = len(bm_of(cube).faces)
ctx.tool_settings.mesh_select_mode = (False, True, False)
in_view(lambda: bpy.ops.mesh.select_all(action='SELECT'))
assert mesh_extras.duplicate_edges(ctx) == 12
assert len(bm_of(cube).faces) == faces and sum(e.select for e in bm_of(cube).edges) == 12
print('PASS Duplicate Edges copies the 12 edges without faces', flush=True)

# Display Image outside the UV Editor is refused instead of raising.
assert in_view(lambda: bpy.ops.uv_workbench.command(action='DISPLAY_IMAGE')) == {'CANCELLED'}
print('PASS Display Image in the 3D View reports instead of failing', flush=True)

# Second review: cutter attributes, NURBS curves, selected surface, loose vertices, extra pieces.
clear()
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=4))
plane = ctx.object
in_view(lambda: bpy.ops.mesh.primitive_cube_add(size=1))
cube = ctx.object
flag = cube.data.attributes.new(mesh_extras.KEEP, 'BOOLEAN', 'FACE')
flag.data.foreach_set('value', [True] * len(cube.data.polygons))
plane.select_set(True)
ctx.view_layer.objects.active = plane
assert extra('HOLE_PUNCH') == {'FINISHED'}
assert {round(v.co.z, 5) for v in plane.data.vertices} == {0.0}
print('PASS Hole Punch drops cutter faces even if the cutter has a same-named attribute', flush=True)

clear()
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=10))
floor = ctx.object
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=10, location=(0, 0, 5)))
other = ctx.object
data = bpy.data.curves.new('Arch', 'CURVE')
data.dimensions = '3D'
spline = data.splines.new('NURBS')
spline.points.add(2)
for point, co in zip(spline.points, ((-1, 0, 1), (0, 2, 1), (1, 0, 1))):
    point.co = (*co, 1)
spline.use_endpoint_u = True
spline.order_u = 3
arch = bpy.data.objects.new('Arch', data)
ctx.collection.objects.link(arch)
for o in ctx.selected_objects:
    o.select_set(False)
arch.select_set(True)
floor.select_set(True)
ctx.view_layer.objects.active = other  # active but not selected
from mathutils import Quaternion
rv = view.spaces.active.region_3d
saved_rotation = rv.view_rotation.copy()
rv.view_rotation = Quaternion()  # top view: project straight down, like Maya from the top camera
assert in_view(lambda: bpy.ops.uv_workbench.mesh_extra(action='PROJECT_CURVE')) == {'FINISHED'}
rv.view_rotation = saved_rotation
points = [ctx.object.matrix_world @ p.co.to_3d() for p in ctx.object.data.splines[0].points]
assert max(p.y for p in points) < 1.05 and all(abs(p.z) < 1e-4 for p in points), (max(p.y for p in points),)
print('PASS Project Curve follows the NURBS shape onto the selected surface, not an unselected active one', flush=True)

clear()
mesh = bpy.data.meshes.new('Loose')
mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (3, 3, 3)], [], [(0, 1, 2)])
loose = bpy.data.objects.new('Loose', mesh)
ctx.collection.objects.link(loose)
ctx.view_layer.objects.active = loose
loose.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (True, False, False)
bm = bm_of(loose)
for v in bm.verts:
    v.select_set(v.index == 3)
bmesh.update_edit_mesh(loose.data)
assert bpy.ops.uv_workbench.apply_color(color=(1, 0, 0, 1)) == {'CANCELLED'} and not loose.data.color_attributes
print('PASS Apply Color on a loose vertex adds nothing', flush=True)

clear()
two = bpy.data.meshes.new('Two')
two.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (5, 0, 0), (6, 0, 0), (5, 1, 0)], [], [(0, 1, 2), (3, 4, 5)])
one = bpy.data.meshes.new('One')
one.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0), (5, 0, 0), (6, 0, 0), (5, 1, 0)], [], [(0, 1, 2)])
a, b = bpy.data.objects.new('Two', two), bpy.data.objects.new('One', one)
for o in (a, b):
    ctx.collection.objects.link(o)
    o.select_set(True)
ctx.view_layer.objects.active = a
bpy.ops.object.mode_set(mode='EDIT')
for o in (a, b):
    pick(o, [(0, 0, 0), (1, 0, 0), (0, 1, 0)])
assert extra('TRANSFER_ORDER') == {'CANCELLED'}
print('PASS Transfer Vertex Order refuses meshes whose other pieces differ', flush=True)

clear()
in_view(lambda: bpy.ops.mesh.primitive_cube_add())
cube = ctx.object
cube.data.uv_layers.remove(cube.data.uv_layers[0])
in_view(lambda: bpy.ops.mesh.primitive_plane_add(location=(3, 0, 0)))
plane = ctx.object
in_view(lambda: bpy.ops.object.select_all(action='DESELECT'))
plane.select_set(True)
ctx.view_layer.objects.active = cube
assert in_view(lambda: bpy.ops.uv_workbench.command(action='PLANAR_Z')) == {'FINISHED'}
assert not cube.data.uv_layers
print('PASS Mapping a selected plane adds no UV map to an unselected active cube', flush=True)

grid = grid_object('Hidden', 4, 4)
bpy.ops.object.mode_set(mode='EDIT')
in_view(lambda: bpy.ops.mesh.select_all(action='DESELECT'))
bm = bm_of(grid)
bm.faces.ensure_lookup_table()
bm.faces[0].hide_set(True)
bmesh.update_edit_mesh(grid.data)
bpy.ops.object.mode_set(mode='OBJECT')
assert in_view(lambda: bpy.ops.uv_workbench.command(action='CONTOUR')) in ({'FINISHED'}, {'CANCELLED'})
print('PASS Contour Stretch on a mesh with a hidden face does not crash', flush=True)

# Claude Opus / Fable review regressions.
clear()
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=4))
plane = ctx.object
plane.data.name = 'TargetMesh'
in_view(lambda: bpy.ops.mesh.primitive_cube_add(size=1))
plane.select_set(True)
ctx.view_layer.objects.active = plane
assert extra('HOLE_PUNCH') == {'FINISHED'} and plane.data.name == 'TargetMesh', plane.data.name
print('PASS Boolean keeps the mesh name', flush=True)

clear()
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=4))
plane = ctx.object
twin = plane.copy()
ctx.collection.objects.link(twin)
in_view(lambda: bpy.ops.mesh.primitive_cube_add(size=1))
plane.select_set(True)
ctx.view_layer.objects.active = plane
assert extra('HOLE_PUNCH') == {'CANCELLED'} and plane.data is twin.data
print('PASS Boolean refuses a mesh shared with other objects', flush=True)

clear()
empty = bpy.data.objects.new('Parent', None)
ctx.collection.objects.link(empty)
empty.scale = (3, 1, 1)
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=2))
plane = ctx.object
plane.parent = empty
plane.rotation_euler.z = radians(45)
in_view(lambda: bpy.ops.mesh.primitive_cube_add(size=1, location=(1.5, 0, 0)))
cutter = ctx.object
ctx.view_layer.update()
reference = plane.copy()
reference.data = plane.data.copy()
ctx.collection.objects.link(reference)
mod = reference.modifiers.new('B', 'BOOLEAN')
mod.object, mod.operation, mod.solver = cutter, 'DIFFERENCE', 'EXACT'
graph = ctx.evaluated_depsgraph_get()
expected = {tuple(round(c, 4) for c in v.co) for v in reference.evaluated_get(graph).data.vertices if abs(v.co.z) < 1e-5}
bpy.data.objects.remove(reference, do_unlink=True)
in_view(lambda: bpy.ops.object.select_all(action='DESELECT'))
cutter.select_set(True)
plane.select_set(True)
ctx.view_layer.objects.active = plane
assert extra('HOLE_PUNCH') == {'FINISHED'}
got = {tuple(round(c, 4) for c in v.co) for v in plane.data.vertices}
assert got == expected and len(got) > 4, (sorted(got), sorted(expected))
print('PASS Hole Punch under a non-uniformly scaled parent cuts where the Boolean modifier does', flush=True)

clear()
in_view(lambda: bpy.ops.mesh.primitive_plane_add(size=1))
quad = ctx.object
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (False, True, False)
bm = bm_of(quad)
edges = sorted(bm.edges, key=lambda e: e.index)
for e in bm.edges:
    e.select_set(False)
first = edges[0]
opposite = next(e for e in edges if not set(e.verts) & set(first.verts))
first.select_set(True)
opposite.select_set(True)
bmesh.update_edit_mesh(quad.data)
assert extra('MERGE_EDGES') == {'CANCELLED'} and len(bm_of(quad).faces) == 1
print('PASS Merge Edge Tool refuses two edges of the same face', flush=True)

clear()
in_view(lambda: bpy.ops.mesh.primitive_uv_sphere_add(radius=1, segments=64, ring_count=32))
sphere = ctx.object
sphere.scale = (100, 100, 100)
sphere.data.transform(__import__('mathutils').Matrix.Scale(.01, 4))
in_view(lambda: bpy.ops.curve.primitive_bezier_circle_add(radius=.5, location=(0, 0, 3)))
circle = ctx.object
circle.data.bevel_depth = .1
circle.data.fill_mode = 'FULL'
sphere.select_set(True)
ctx.view_layer.objects.active = sphere
assert extra('PROJECT_CURVE') == {'FINISHED'}
spline = ctx.object.data.splines[0]
points = [ctx.object.matrix_world @ p.co.to_3d() for p in spline.points]
assert len(ctx.object.data.splines) == 1 and spline.use_cyclic_u and 50 < len(points) < 2000, len(points)
assert all(abs(p.length - 1) < .02 for p in points)
print(f'PASS Project Curve uses the centre line of a bevelled curve; {len(points)} samples on a scaled mesh', flush=True)

clear()
for x in (0, 3):
    in_view(lambda: bpy.ops.mesh.primitive_cube_add(location=(x, 0, 0)))
    ctx.object.data.uv_layers.remove(ctx.object.data.uv_layers[0])
a, b = [o for o in bpy.data.objects]
for o in (a, b):
    o.select_set(True)
ctx.view_layer.objects.active = a
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (False, False, True)
for o, pick_face in ((a, True), (b, False)):
    bm = bm_of(o)
    for f in bm.faces:
        f.select_set(pick_face and f.index == 0)
    bmesh.update_edit_mesh(o.data)
assert in_view(lambda: bpy.ops.uv_workbench.command(action='PLANAR_X')) == {'FINISHED'}
bpy.ops.object.mode_set(mode='OBJECT')
assert [l.name for l in a.data.uv_layers] == ['UVMap'] and not b.data.uv_layers, (a.data.uv_layers.keys(), b.data.uv_layers.keys())
print('PASS Projection names a new UV map "UVMap" and adds none to an Edit Mode mesh with nothing selected', flush=True)

clear()
in_view(lambda: bpy.ops.mesh.primitive_cube_add())
bpy.ops.object.mode_set(mode='EDIT')
ctx.tool_settings.mesh_select_mode = (False, False, True)
in_view(lambda: bpy.ops.mesh.select_all(action='DESELECT'))
bm = bm_of(ctx.object)
bm.faces.ensure_lookup_table()
bm.faces[0].select_set(True)
bmesh.update_edit_mesh(ctx.object.data)
result = in_view(lambda: bpy.ops.uv_workbench.model(action='SMART_EXTRUDE'))
print('PASS Smart Extrude starts (', result, ')', flush=True)
print('RESULT extras passed', flush=True)

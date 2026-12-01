"""Headless: the geometry of the Maya marquee (select_through) and the pivot state / origin commands (pivot).

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_maya_select_pivot.py
"""
from pathlib import Path
import sys
from types import SimpleNamespace

import bmesh
import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import pivot, select_through
from uv_workbench.select_through import Shape

uv_workbench.register()
context = bpy.context
scene = context.scene
s = scene.uv_workbench
tools = scene.tool_settings
cube = bpy.data.objects['Cube']
WIDTH, HEIGHT = 800, 800


def view(matrix):
    """A stand-in for the 3D View: selection only needs the region size and the projection."""
    return SimpleNamespace(tool_settings=tools, scene=scene, region=SimpleNamespace(width=WIDTH, height=HEIGHT),
                           region_data=SimpleNamespace(perspective_matrix=matrix), space_data=None,
                           objects_in_mode_unique_data=[o for o in context.objects_in_mode_unique_data])


# Orthographic, looking down -Z: 4 units across the region, the cube's top face towards the viewer.
TOP = Matrix(((.5, 0, 0, 0), (0, .5, 0, 0), (0, 0, -.01, 0), (0, 0, 0, 1)))


def px(x, y):
    return (x * .5 * .5 + .5) * WIDTH, (y * .5 * .5 + .5) * HEIGHT


def box(x0, y0, x1, y1):
    return Shape([px(x0, y0), px(x1, y1)], False)


def mode(kind):
    bpy.ops.mesh.select_mode(type=kind)
    bpy.ops.mesh.select_all(action='DESELECT')


def counts():
    mesh = cube.data
    return mesh.total_vert_sel, mesh.total_edge_sel, mesh.total_face_sel


def selected_faces():
    return sorted(round((cube.matrix_world @ f.calc_center_median()).z, 3)
                  for f in bmesh.from_edit_mesh(cube.data).faces if f.select)


bpy.ops.object.mode_set(mode='EDIT')

# ------------------------------------------------------------------ marquee geometry
mode('VERT')
assert select_through.select_components(view(TOP), box(-1.5, -1.5, 1.5, 1.5), 'SET')
assert counts() == (8, 12, 6), counts()
select_through.select_components(view(TOP), box(.5, .5, 1.5, 1.5), 'SET')
assert counts()[0] == 2, counts()  # the top corner and the one hidden under it
select_through.select_components(view(TOP), box(-1.5, -1.5, -.5, -.5), 'XOR')
assert counts()[0] == 4, counts()
select_through.select_components(view(TOP), box(.5, .5, 1.5, 1.5), 'XOR')
assert counts()[0] == 2, counts()
select_through.select_components(view(TOP), box(-1.5, -1.5, 1.5, 1.5), 'ADD')
select_through.select_components(view(TOP), box(.5, .5, 1.5, 1.5), 'SUB')
assert counts()[0] == 6, counts()
select_through.select_components(view(TOP), box(-1.5, -1.5, -.5, 1.5), 'AND')
assert counts()[0] == 4, counts()
print("PASS vertices: SET / XOR / ADD / SUB / AND through the mesh", flush=True)

mode('FACE')
select_through.select_components(view(TOP), box(-.2, -.2, .2, .2), 'SET')
assert selected_faces() == [-1.0, 1.0], selected_faces()  # inside the top face: it and the bottom one behind
select_through.select_components(view(TOP), box(.9, -.2, 1.5, .2), 'SET')
assert counts()[2] == 3, counts()  # top, bottom and the side seen edge-on
s.select_whole_face = False
select_through.select_components(view(TOP), box(.3, .3, .9, .9), 'SET')
assert counts()[2] == 0, counts()  # no face centre in the box
select_through.select_components(view(TOP), box(-.2, -.2, .2, .2), 'SET')
assert selected_faces() == [-1.0, 1.0], selected_faces()
s.select_whole_face = True
print("PASS faces: whole face (touch) and centre", flush=True)

mode('EDGE')
select_through.select_components(view(TOP), box(.9, -.2, 1.5, .2), 'SET')
assert counts()[1] == 2, counts()  # the top edge and the bottom edge below it; the vertical ones are away
select_through.select_components(view(TOP), box(.9, .9, 1.5, 1.5), 'SET')
assert counts()[1] == 5, counts()  # two on top, two below, the vertical one seen as a point
print("PASS edges are taken when the marquee touches them", flush=True)

# Hidden components stay out; the lasso behaves like the marquee.
mode('VERT')
bm = bmesh.from_edit_mesh(cube.data)
corner = min(bm.verts, key=lambda v: (v.co - Vector((1, 1, 1))).length)
corner.hide = True
bmesh.update_edit_mesh(cube.data)
select_through.select_components(view(TOP), box(-1.5, -1.5, 1.5, 1.5), 'SET')
assert counts()[0] == 7, counts()
bpy.ops.mesh.reveal(select=False)
bpy.ops.mesh.select_all(action='DESELECT')
triangle = Shape([px(-1.5, -1.5), px(2.5, -1.5), px(-1.5, 2.5)], True)
select_through.select_components(view(TOP), triangle, 'SET')
assert counts()[0] == 6, counts()  # the corners (1, 1, ±1) are outside the triangle
mode('FACE')
select_through.select_components(view(TOP), Shape([px(-.2, -.2), px(.2, -.2), px(0, .2)], True), 'SET')
assert selected_faces() == [-1.0, 1.0], selected_faces()
print("PASS hidden vertices are left out; lasso selects through", flush=True)

# Perspective with part of the mesh behind the camera: nothing behind it is selected, nothing raises.
mode('VERT')
near = Matrix(((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, -1.02, -.2), (0, 0, -1, 0))) @ Matrix.Translation((0, 0, -.5))
select_through.select_components(view(near), Shape([(0, 0), (WIDTH, HEIGHT)], False), 'SET')
assert counts()[0] == 4, counts()  # only the four vertices in front of the camera (z = -1)
for kind in ('EDGE', 'FACE'):
    mode(kind)
    select_through.select_components(view(near), Shape([(0, 0), (WIDTH, HEIGHT)], False), 'SET')
assert counts()[2] >= 1
print("PASS vertices behind the camera are not selected", flush=True)

# A face that runs behind the camera (a wall of the room one stands in): a marquee inside its visible part,
# touching none of its edges, takes it. The camera sits in the middle of the cube and looks down.
mode('FACE')
inside_room = Matrix(((.5, 0, 0, 0), (0, .5, 0, 0), (0, 0, -1.02, -.2), (0, 0, -1, 0)))
select_through.select_components(view(inside_room), Shape([(715, 395), (725, 405)], False), 'SET')
picked = [tuple(round(c, 3) for c in f.calc_center_median()) for f in bmesh.from_edit_mesh(cube.data).faces if f.select]
assert picked == [(1.0, 0.0, 0.0)], picked
print("PASS a face that crosses the camera plane is taken by a marquee inside it", flush=True)

# UV Sync off: the UV Editor's own selection is not rewritten by the marquee.
mode('FACE')
tools.use_uv_select_sync = False
bm = bmesh.from_edit_mesh(cube.data)
bm.faces.ensure_lookup_table()
for face in bm.faces:
    face.select_set(True)
    for loop in face.loops:
        loop.uv_select_vert = face.index == 0
        loop.uv_select_edge = face.index == 0
bmesh.update_edit_mesh(cube.data)


def uv_selected():
    return sum(loop.uv_select_vert for face in bmesh.from_edit_mesh(cube.data).faces for loop in face.loops)


assert uv_selected() == 4, uv_selected()
select_through.select_components(view(TOP), box(-1.5, -1.5, 1.5, 1.5), 'ADD')
select_through.select_components(view(TOP), box(-1.5, -1.5, 1.5, 1.5), 'SET')
assert counts()[2] == 6 and uv_selected() == 4, (counts(), uv_selected())
tools.use_uv_select_sync = True
print("PASS with UV Sync off the marquee leaves the UV selection alone", flush=True)

# A mesh without faces or edges.
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.mesh.delete(type='ONLY_FACE')
for kind in ('VERT', 'EDGE', 'FACE'):
    mode(kind)
    select_through.select_components(view(TOP), box(-1.5, -1.5, 1.5, 1.5), 'SET')
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.mesh.delete(type='EDGE_FACE')
for kind in ('VERT', 'EDGE', 'FACE'):
    mode(kind)
    select_through.select_components(view(TOP), box(-1.5, -1.5, 1.5, 1.5), 'SET')
mode('VERT')
select_through.select_components(view(TOP), box(-1.5, -1.5, 1.5, 1.5), 'SET')
assert counts()[0] == 8, counts()  # loose vertices
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.mesh.delete(type='VERT')
select_through.select_components(view(TOP), box(-1.5, -1.5, 1.5, 1.5), 'SET')
print("PASS meshes without faces, edges or vertices", flush=True)
bpy.ops.object.mode_set(mode='OBJECT')
bpy.data.objects.remove(cube)

# ------------------------------------------------------------------ pivot state
bpy.ops.mesh.primitive_cube_add(size=2, location=(1, 2, 3), rotation=(0.3, 0.2, 0.1), scale=(1, 2, .5))
cube = context.active_object
cube.shape_key_add(name="Basis")
key = cube.shape_key_add(name="Wide")
for point in key.data:
    point.co.x *= 1.5
child = bpy.data.objects.new("Child", None)
scene.collection.objects.link(child)
child.parent = cube
child.location = (0.5, 0.5, 0.5)
context.view_layer.update()


def world(obj):
    return sorted(tuple(round(c, 4) for c in obj.matrix_world @ v.co) for v in obj.data.vertices)


def key_world(obj):
    return sorted(tuple(round(c, 4) for c in obj.matrix_world @ p.co) for p in obj.data.shape_keys.key_blocks["Wide"].data)


scene.cursor.location = (9, 9, 9)
tools.transform_pivot_point = 'MEDIAN_POINT'
slot = scene.transform_orientation_slots[0]
pivot.place(context, Vector((1, 0, 0)))
assert s.pivot3d_custom and tools.transform_pivot_point == 'CURSOR' and tuple(scene.cursor.location) == (1, 0, 0)
assert slot.type == 'GLOBAL'
pivot.place(context, None, Matrix.Rotation(1.0, 3, 'Z'))
assert slot.type == 'CURSOR' and tuple(scene.cursor.location) == (1, 0, 0)
assert pivot.reset(context, position=False)
assert slot.type == 'GLOBAL' and tools.transform_pivot_point == 'CURSOR' and s.pivot3d_custom
assert tuple(scene.cursor.location) == (1, 0, 0)
assert pivot.reset(context)
assert not s.pivot3d_custom and tools.transform_pivot_point == 'MEDIAN_POINT'
assert (scene.cursor.location - Vector((9, 9, 9))).length < 1e-6 and not pivot.reset(context)
# Orientation only: the pivot mode is left alone.
pivot.place(context, None, Matrix.Rotation(1.0, 3, 'Z'))
assert tools.transform_pivot_point == 'MEDIAN_POINT' and slot.type == 'CURSOR'
saved = pivot.snapshot(scene)
pivot.place(context, Vector((2, 2, 2)))
pivot.restore(scene, saved)
assert tools.transform_pivot_point == 'MEDIAN_POINT' and slot.type == 'CURSOR' and not s.pivot3d_position
pivot.reset(context)
assert slot.type == 'GLOBAL' and (scene.cursor.location - Vector((9, 9, 9))).length < 1e-6
# A pivot left on the 3D cursor by 1.12.3 (no state of ours): reset puts it on the selection.
tools.transform_pivot_point = 'CURSOR'
assert pivot.reset(context) and tools.transform_pivot_point == 'BOUNDING_BOX_CENTER'
print("PASS pivot state: place, partial reset, reset, snapshot / restore", flush=True)

# ------------------------------------------------------------------ origins
before, keys, child_world = world(cube), key_world(cube), child.matrix_world.copy()
target = cube.matrix_world @ cube.data.vertices[0].co
assert pivot.set_origins(context, [(cube, target)]) == 1
context.view_layer.update()
assert (cube.matrix_world.translation - target).length < 1e-5
assert world(cube) == before and key_world(cube) == keys, "geometry or shape keys moved"
assert all(abs(a - b) < 1e-5 for row_a, row_b in zip(child.matrix_world, child_world) for a, b in zip(row_a, row_b)), \
    "the child moved"
assert (scene.cursor.location - Vector((9, 9, 9))).length < 1e-6, "the 3D cursor was not put back"
print("PASS origin to a point: geometry, shape keys and children stay", flush=True)

# A linked duplicate (Alt+D) shares the mesh: its geometry and its child stay where they are.
twin = bpy.data.objects.new("Twin", cube.data)
scene.collection.objects.link(twin)
twin.matrix_world = Matrix.Translation((5, 0, 0)) @ Matrix.Rotation(.7, 4, 'Y')
twin_child = bpy.data.objects.new("TwinChild", None)
scene.collection.objects.link(twin_child)
twin_child.parent = twin
twin_child.location = (1, 0, 0)
context.view_layer.update()
twin_before, twin_child_before = world(twin), twin_child.matrix_world.copy()
target = cube.matrix_world @ cube.data.vertices[3].co
assert pivot.set_origins(context, [(cube, target), (twin, target)]) == 1  # shared data moves once
context.view_layer.update()
assert world(cube) == before and world(twin) == twin_before, "a linked duplicate's geometry moved"
assert all(abs(a - b) < 1e-5 for row_a, row_b in zip(twin_child.matrix_world, twin_child_before)
           for a, b in zip(row_a, row_b)), "the child of the linked duplicate moved"
bpy.data.objects.remove(twin_child)
bpy.data.objects.remove(twin)
print("PASS objects sharing the mesh keep their geometry when one origin moves", flush=True)

# Objects without data of their own are not counted.
empty = bpy.data.objects.new("Empty", None)
scene.collection.objects.link(empty)
assert pivot.set_origins(context, [(empty, (1, 1, 1))]) == 0 and not pivot.origin_objects([empty, child])
bpy.data.objects.remove(empty)

bpy.ops.object.select_all(action='DESELECT')
cube.select_set(True)
context.view_layer.objects.active = cube
tools.transform_pivot_point = 'CURSOR'
cursor_before = scene.cursor.location.copy()
assert pivot.center_pivot(context) == 1
assert tools.transform_pivot_point == 'BOUNDING_BOX_CENTER'
assert scene.cursor.location == cursor_before
tools.transform_pivot_point = 'MEDIAN_POINT'
context.view_layer.update()
assert world(cube) == before
local = [v.co for v in cube.data.vertices]
assert pivot.box_centre(local).length < 1e-5, tuple(pivot.box_centre(local))
print("PASS Center Pivot in Object Mode: bounding-box centre", flush=True)

bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_mode(type='FACE')
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(cube.data)
bm.faces.ensure_lookup_table()
face = bm.faces[0]
face.select_set(True)
bmesh.update_edit_mesh(cube.data)
expected = cube.matrix_world @ pivot.box_centre([v.co.copy() for v in face.verts])
assert pivot.center_pivot(context) == 1
assert context.mode == 'EDIT_MESH' and cube.data.total_face_sel == 1
assert (cube.matrix_world.translation - expected).length < 1e-5
assert tools.transform_pivot_point == 'CURSOR' and (scene.cursor.location - expected).length < 1e-5
pivot.reset(context)
assert tools.transform_pivot_point == 'MEDIAN_POINT' and scene.cursor.location == cursor_before
bpy.ops.object.mode_set(mode='OBJECT')
assert world(cube) == before and key_world(cube) == keys
bpy.ops.object.mode_set(mode='EDIT')
print("PASS Center Pivot in Edit Mode: centre of the selected face, Edit Mode kept", flush=True)

# Bake Pivot needs a pivot; with one, the origin goes there.
try:
    pivot.bake_pivot(context)
    raise AssertionError("Bake Pivot without a pivot should refuse")
except ValueError:
    pass
point = Vector((4, 4, 4))
pivot.place(context, point)
assert pivot.bake_pivot(context) == 1
assert (cube.matrix_world.translation - point).length < 1e-5 and context.mode == 'EDIT_MESH'
assert tuple(round(c, 4) for c in scene.cursor.location) == (4, 4, 4) and tools.transform_pivot_point == 'CURSOR'

# Selection signature: a different selection with equal counts is seen.
first = pivot.signature(context)
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(cube.data)
bm.faces.ensure_lookup_table()
bm.faces[3].select_set(True)
bmesh.update_edit_mesh(cube.data)
assert pivot.signature(context) != first
bpy.ops.object.mode_set(mode='OBJECT')
assert world(cube) == before
assert pivot.signature(context)[0] == 'OBJECT'
pivot.reset(context)
print("PASS Bake Pivot and the selection signature", flush=True)

# "Hold D Edits" keeps the numbers files were saved with (Anchor Point 0, Origin 1).
numbers = {item.identifier: item.value for item in s.bl_rna.properties['d_point_target'].enum_items}
assert numbers == {'ANCHOR': 0, 'ORIGIN': 1, 'BOTH': 2} and s.d_point_target == 'BOTH', numbers

# Unloading gives the 3D cursor and the pivot mode back.
pivot.place(context, Vector((7, 7, 7)), Matrix.Rotation(.5, 3, 'X'))
assert tools.transform_pivot_point == 'CURSOR' and slot.type == 'CURSOR'
assert not pivot._STATE["busy"], pivot._STATE
uv_workbench.unregister()
assert pivot.on_depsgraph not in bpy.app.handlers.depsgraph_update_post
assert pivot.on_load not in bpy.app.handlers.load_post
assert tools.transform_pivot_point == 'MEDIAN_POINT' and slot.type == 'GLOBAL', (tools.transform_pivot_point, slot.type)
assert (scene.cursor.location - Vector((9, 9, 9))).length < 1e-6
print("RESULT maya select and pivot (headless) passed", flush=True)

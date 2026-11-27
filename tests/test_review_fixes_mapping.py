"""Regression tests for mapping selection, Maya axes, and the Hold-D anchor.

With Maya installed the native projections are also compared with tests/maya_reference.py."""

from pathlib import Path
import sys
from types import SimpleNamespace

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import command, edit, interaction, topology
sys.path.insert(0, str(Path(__file__).resolve().parent))
import maya_reference
MAYA = maya_reference.find_mayapy()


def run(action, area, engine='BLENDER'):
    with ctx.temp_override(area=area, region=topology.window_region(area)):
        if engine == 'MAYA' and action in maya_reference.NATIVE_ACTIONS:
            maya_reference.project(bpy.context, action, MAYA)
            return
        result = bpy.ops.uv_workbench.command(action=action)
    assert result == {'FINISHED'}, (action, result)


ENGINES = ('BLENDER', 'MAYA') if MAYA else ('BLENDER',)


def new_mesh(name, points, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(points, [], faces)
    mesh.uv_layers.new()
    obj = bpy.data.objects.new(name, mesh)
    ctx.collection.objects.link(obj)
    obj.select_set(True)
    ctx.view_layer.objects.active = obj
    return obj


def patch(name):
    points = [(x, y, y + .25 * x) for x in range(4) for y in (0, 1)]
    faces = [(i, i + 2, i + 3, i + 1) for i in range(0, 6, 2)]
    return new_mesh(name, points, faces)


def uv_rows(obj):
    if obj.mode == 'EDIT':
        bm = bmesh.from_edit_mesh(obj.data)
        layer = bm.loops.layers.uv.active
        return [tuple(tuple(loop[layer].uv) for loop in face.loops) for face in bm.faces]
    uv = obj.data.uv_layers.active.uv
    return [tuple(tuple(uv[i].vector) for i in face.loop_indices) for face in obj.data.polygons]


def reset_uv(obj):
    if obj.mode == 'EDIT':
        bm = bmesh.from_edit_mesh(obj.data)
        layer = bm.loops.layers.uv.active
        for face in bm.faces:
            for loop in face.loops:
                loop[layer].uv = (7, 9)
        bmesh.update_edit_mesh(obj.data)
    else:
        for uv in obj.data.uv_layers.active.uv:
            uv.vector = (7, 9)


def changed_faces(obj, before):
    return {i for i, (old, new) in enumerate(zip(before, uv_rows(obj))) if old != new}


def mesh_selection(verts, edges, faces):
    return tuple(tuple(element.select for element in elements) for elements in (verts, edges, faces))


def uv_selection(bm):
    return tuple((face.uv_select, tuple((loop.uv_select_vert, loop.uv_select_edge) for loop in face.loops))
                 for face in bm.faces)


def set_uv_faces(bm, selected):
    for i, face in enumerate(bm.faces):
        face.uv_select = i in selected
        for loop in face.loops:
            loop.uv_select_vert = loop.uv_select_edge = i in selected


uv_workbench.register()
ctx = bpy.context
view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
uv_editor = next(a for a in ctx.screen.areas if a.type == 'DOPESHEET_EDITOR')
uv_editor.ui_type = 'UV'
s = ctx.scene.uv_workbench
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)

# The asymmetric trapezoid distinguishes both axes, sign, and independent U/V scaling.
outline = [(-2, 1), (4, 1), (2, 3), (-1, 5)]
planes = {
    'X': [(2, u, v) for u, v in outline],
    'Y': [(u, -v, 2) for u, v in outline],
    'Z': [(u, -2, v) for u, v in outline],
}
for axis, points in planes.items():
    base = new_mesh(axis, points, [(0, 1, 2, 3)])
    transformed = new_mesh(axis + ' transformed', points, [(0, 1, 2, 3)])
    transformed.location = (1, 2, -3)
    transformed.rotation_euler = (.2, -.6, .4)
    transformed.scale = (.7, 1.6, 2)
    ctx.view_layer.update()
    objects = (base, transformed)
    rows = {}
    for engine in ENGINES:
        run('PLANAR_' + axis, view, engine)
        rows[engine] = [uv_rows(obj)[0] for obj in objects]
    for maya, blender in zip(rows.get('MAYA', rows['BLENDER']), rows['BLENDER']):
        assert all((Vector(a) - Vector(b)).length < 1e-5 for a, b in zip(maya, blender)), rows
    for obj in objects:
        bpy.data.objects.remove(obj, do_unlink=True)
    print(f'PASS Planar {axis} matches Maya 2026 at every corner with applied and unapplied transforms', flush=True)

obj = patch('Selected patch')
tools = ctx.tool_settings
tools.use_uv_select_sync = False
tools.mesh_select_mode = (False, False, True)
tools.uv_select_mode = 'FACE'
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(obj.data)
bm.faces.ensure_lookup_table()
for i in (0, 1):
    bm.faces[i].select_set(True)
selection = mesh_selection(bm.verts, bm.edges, bm.faces)
actions = ('CYLINDER', 'SPHERE', 'AUTOMATIC', 'CONTOUR')
for engine in ENGINES:
    for action in actions:
        reset_uv(obj)
        set_uv_faces(bm, {0} if action in {'SPHERE', 'CONTOUR'} else set())
        uv_flags = uv_selection(bm)
        before = uv_rows(obj)
        run(action, view, engine)
        assert changed_faces(obj, before) == {0, 1}, (engine, action, uv_rows(obj))
        assert mesh_selection(bm.verts, bm.edges, bm.faces) == selection
        assert uv_selection(bm) == uv_flags
    print(f'PASS {engine} viewport maps both 3D faces with empty or partial UV selection', flush=True)

    for action in actions:
        reset_uv(obj)
        set_uv_faces(bm, {0})
        before = uv_rows(obj)
        run(action, uv_editor, engine)
        assert changed_faces(obj, before) == {0}, (engine, action, uv_rows(obj))
    print(f'PASS {engine} UV Editor maps only its selected face', flush=True)

tools.mesh_select_mode = (True, False, False)
bpy.ops.mesh.select_all(action='DESELECT')
vert = next(iter(bm.verts))
vert.select_set(True)
bm.select_history.add(vert)
set_uv_faces(bm, {2})
selection = mesh_selection(bm.verts, bm.edges, bm.faces)
uv_flags = uv_selection(bm)
for axis in ('AUTO', 'X'):
    s.projection_axis = axis
    for action in ('CYLINDER', 'SPHERE'):
        reset_uv(obj)
        before = uv_rows(obj)
        run(action, view)
        assert changed_faces(obj, before) == {0}, (axis, action)
        assert mesh_selection(bm.verts, bm.edges, bm.faces) == selection
        assert tuple(bm.select_history) == (vert,) and uv_selection(bm) == uv_flags
        assert tuple(tools.mesh_select_mode) == (True, False, False)
print('PASS native and custom-axis viewport solvers preserve vertex mode, history and UV selection', flush=True)

tools.use_uv_select_sync = True
tools.mesh_select_mode = (False, True, False)
bpy.ops.mesh.select_all(action='DESELECT')
edge = next(edge for edge in bm.edges if len(edge.link_faces) == 2)
edge.select_set(True)
bm.select_history.add(edge)
expected = {i for i, face in enumerate(bm.faces) if face in edge.link_faces}
selection = mesh_selection(bm.verts, bm.edges, bm.faces)
sync_valid = bm.uv_select_sync_valid
reset_uv(obj)
before = uv_rows(obj)
run('AUTOMATIC', view)
assert changed_faces(obj, before) == expected
assert mesh_selection(bm.verts, bm.edges, bm.faces) == selection
assert tuple(bm.select_history) == (edge,) and bm.uv_select_sync_valid == sync_valid
assert tuple(tools.mesh_select_mode) == (False, True, False)
print('PASS automatic projection respects an edge selection with UV Sync on', flush=True)

bpy.ops.object.mode_set(mode='OBJECT')
tools.use_uv_select_sync = False
tools.mesh_select_mode = (True, False, False)
second = patch('Second patch')
second.data.vertices[4].select = True
# Stored flags can come from a different select mode. Entering Edit Mode alone can flush them.
second.data.edges[0].select = True
second.data.polygons[0].select = True
objects = (obj, second)
selections = [mesh_selection(o.data.vertices, o.data.edges, o.data.polygons) for o in objects]
for engine in ('BLENDER',):
    s.projection_axis = 'AUTO'
    for action in (*actions, 'PLANAR_Z'):
        for obj in objects:
            reset_uv(obj)
        before = [uv_rows(o) for o in objects]
        run(action, view)
        assert ctx.mode == 'OBJECT' and ctx.active_object == second
        assert set(ctx.selected_objects) == set(objects)
        assert tuple(tools.mesh_select_mode) == (True, False, False)
        for obj, rows, original in zip(objects, before, selections):
            assert changed_faces(obj, rows) == {0, 1, 2}, (engine, action, obj.name)
            assert mesh_selection(obj.data.vertices, obj.data.edges, obj.data.polygons) == original
    print(f'PASS {engine} Object Mode maps both whole meshes and preserves stored component selection', flush=True)

bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
with ctx.temp_override(area=uv_editor, region=topology.window_region(uv_editor)):
    for mesh in topology.meshes(ctx):
        mesh.write_selection('FACE', mesh.faces)
    command.place_anchor(ctx, (.2, .3))
    s.pivot_uv = (.65, .25)  # The N-panel edits the same property.
    command.run(ctx, 'PIVOT_EDIT')
    assert (edit.pivot(ctx, []) - Vector((.65, .25))).length < 1e-6
    assert interaction.point_on_selection(ctx) == tuple(s.pivot_uv)
    command.run(ctx, 'ORIGIN_ANCHOR')
    assert tuple(s.origin_uv) == tuple(s.pivot_uv)
    s.origin_uv = (.9, .8)
    command.run(ctx, 'CURSOR_TO_ORIGIN')
    assert interaction.point_on_selection(ctx) == tuple(s.origin_uv)
    command.run(ctx, 'PIVOT_EDIT')
    assert tuple(s.pivot_uv) == tuple(s.origin_uv)
    s.origin_uv = (.4, .6)
    command.run(ctx, 'ANCHOR_TO_ORIGIN')
    assert interaction.point_on_selection(ctx) == tuple(s.origin_uv)
print('PASS pivot field, origin commands, Edit Pivot and Hold-D marker use the same custom anchor', flush=True)


class UVW_OT_test_hold_release(bpy.types.Operator):
    """Drive the real modal release branch and let Blender push the operator's undo step."""

    bl_idname = 'uv_workbench.test_hold_release'
    bl_label = 'Test Hold-D Release'
    bl_options = interaction.UVW_OT_hold_point.bl_options
    u: bpy.props.FloatProperty()
    v: bpy.props.FloatProperty()

    def execute(self, context):
        hold = SimpleNamespace(window=context.window, screen=context.screen, scene=context.scene,
                               area=context.area, region=context.region, window_key=context.window.as_pointer(),
                               changed=True, target='ANCHOR', point=(self.u, self.v))
        hold.cancel = lambda _: interaction._POINT_EDITS.pop(hold.window_key, None)
        interaction._POINT_EDITS[hold.window_key] = hold
        return interaction.UVW_OT_hold_point.modal(hold, context, SimpleNamespace(type='D', value='RELEASE'))


bpy.utils.register_class(UVW_OT_test_hold_release)
bpy.ops.object.mode_set(mode='OBJECT')
s.navigation_hotkeys = True
s.custom_anchor_active = s.pivot_manual = False
s.pivot_uv = (.5, .5)
space = uv_editor.spaces.active
space.cursor_location, space.pivot_point = (.15, .25), 'MEDIAN_POINT'
original_cursor = tuple(space.cursor_location), space.pivot_point
ctx.scene.update_tag()
bpy.ops.ed.undo_push(message='Before Edit Mode')
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.ed.undo_push(message='Before Hold-D')
original_uv = uv_rows(ctx.edit_object)

for point in ((.2, .3), (.75, .8)):
    with ctx.temp_override(area=uv_editor, region=topology.window_region(uv_editor)):
        assert bpy.ops.uv_workbench.test_hold_release('EXEC_DEFAULT', True, u=point[0], v=point[1]) == {'FINISHED'}
    assert (Vector(ctx.scene.uv_workbench.pivot_uv) - Vector(point)).length < 1e-6

assert bpy.ops.ed.undo() == {'FINISHED'}
s = ctx.scene.uv_workbench
assert s.custom_anchor_active and s.pivot_manual and (Vector(s.pivot_uv) - Vector((.2, .3))).length < 1e-6
assert tuple(space.cursor_location) == tuple(s.pivot_uv) and space.pivot_point == 'CURSOR'
assert bpy.ops.ed.undo() == {'FINISHED'}
s = ctx.scene.uv_workbench
assert not s.custom_anchor_active and not s.pivot_manual and tuple(s.pivot_uv) == (.5, .5)
assert (tuple(space.cursor_location), space.pivot_point) == original_cursor
assert bpy.ops.ed.redo() == {'FINISHED'}
s = ctx.scene.uv_workbench
assert s.custom_anchor_active and s.pivot_manual and (Vector(s.pivot_uv) - Vector((.2, .3))).length < 1e-6
assert tuple(space.cursor_location) == tuple(s.pivot_uv) and space.pivot_point == 'CURSOR'
assert ctx.mode == 'EDIT_MESH' and uv_rows(ctx.edit_object) == original_uv
print('PASS native Blender undo and redo restore Hold-D anchor and UV cursor while preserving Edit Mode UVs', flush=True)

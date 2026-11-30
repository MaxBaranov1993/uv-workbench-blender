"""Run the shelf review regressions in factory-startup Blender with installed Maya."""

from contextlib import nullcontext
from itertools import permutations, product
from math import cos, radians, sin
from pathlib import Path
import sys
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import maya_keys, paint_select, shelf, topology
sys.path.insert(0, str(Path(__file__).resolve().parent))
import maya_reference
MAYA = maya_reference.find_mayapy()


def action(name):
    assert bpy.ops.uv_workbench.shelf_action(action=name) == {'FINISHED'}, name


def select(*objects):
    bpy.ops.object.select_all(action='DESELECT')
    for obj in objects:
        obj.select_set(True)
    ctx.view_layer.objects.active = objects[0] if objects else None
    ctx.view_layer.update()


def cube():
    bpy.ops.mesh.primitive_cube_add()
    return ctx.active_object


def history():
    other, first, second = cube(), cube(), cube()
    for name in ('NON_DEFORM', 'HISTORY'):
        for editing in (False, True):
            for obj in (other, first, second):
                obj.modifiers.new('Triangulate n-gons', 'TRIANGULATE')
            original = other.data
            select(first, second)
            if editing:
                bpy.ops.object.mode_set(mode='EDIT')
                other.select_set(True)  # Selected in the Outliner after entering Edit Mode.
            action(name)
            assert other.data == original and len(other.modifiers) == 1
            assert not first.modifiers and not second.modifiers
            if editing:
                assert set(ctx.objects_in_mode) == {first, second} and other.select_get()
                bpy.ops.object.mode_set(mode='OBJECT')
            other.modifiers.clear()
    print('PASS NH and Hist isolate selected objects and restore multi-object Edit Mode')

    obj = cube()
    hidden = obj.modifiers.new('Render triangulation', 'TRIANGULATE')
    hidden.show_viewport = False
    assert hidden.show_render and len(obj.data.polygons) == 6
    action('HISTORY')
    assert not obj.modifiers and len(obj.data.polygons) == 12
    print('PASS Hist bakes viewport-hidden render geometry')


def transformations():
    bpy.ops.object.empty_add(location=(1, 2, 3))
    empty = ctx.active_object
    empty.rotation_euler.x = .5
    empty.scale = (2, 3, 4)
    action('RESET')
    assert empty.location.length == empty.rotation_euler.x == 0 and tuple(empty.scale) == (1, 1, 1)
    print('PASS Reset on an Empty')

    bpy.ops.curve.primitive_bezier_curve_add()
    curve = ctx.active_object
    curve.data.dimensions = '3D'
    curve.location = (2, 3, 4)
    curve.rotation_euler.y = .3
    curve.scale = (2, 2, 2)
    bpy.ops.object.text_add()
    unsupported = ctx.active_object
    select(curve, unsupported)

    def world_curve():
        ctx.view_layer.update()
        return [curve.matrix_world @ v.co for v in curve.data.splines[0].bezier_points]

    before = world_curve()
    result = shelf.operate(ctx, 'FREEZE')
    assert unsupported.name in result and curve.location.length < 1e-5
    assert all((a - b).length < 1e-5 for a, b in zip(before, world_curve()))
    select(curve, empty)
    result = shelf.operate(ctx, 'CENTER')
    assert empty.name in result and (curve.location - Vector((2, 3, 4))).length < 1e-5
    assert all((a - b).length < 1e-5 for a, b in zip(before, world_curve()))
    print('PASS Freeze and Center process the curve and report unsupported objects')
    select(curve)
    bpy.ops.object.mode_set(mode='EDIT')
    action('FREEZE')
    assert ctx.mode == 'EDIT_CURVE' and ctx.edit_object == curve
    bpy.ops.object.mode_set(mode='OBJECT')
    assert all((a - b).length < 1e-5 for a, b in zip(before, world_curve()))
    print('PASS transform shelf actions are available in curve Edit Mode')

    camera = ctx.scene.camera
    mesh = cube()
    for parent in (curve, mesh, empty):
        bpy.ops.object.empty_add(location=(1, 3, 5))
        child = ctx.active_object
        child.parent = parent
        parent.scale = (2, 1, 3)
        child.rotation_euler.y = .5
        ctx.scene.cursor.location = (-3, 2, 5)
        ctx.scene.cursor.rotation_euler = (.4, .6, .8)
        select(parent, camera)
        points = world_curve() if parent == curve else [
            mesh.matrix_world @ v.co for v in mesh.data.vertices] if parent == mesh else []
        child_world = child.matrix_world.copy()
        result = shelf.operate(ctx, 'BAKE_PIVOT')
        assert camera.name in result
        assert (parent.matrix_world.translation - ctx.scene.cursor.location).length < 1e-5
        assert max(abs(v) for row in child.matrix_world - child_world for v in row) < 1e-5
        after = world_curve() if parent == curve else [mesh.matrix_world @ v.co for v in mesh.data.vertices]
        assert all((a - b).length < 1e-5 for a, b in zip(points, after))
    print('PASS Bake Pivot preserves mesh and curve geometry and child world matrices, including Empty parents')


def modern_geometry():
    for add in (bpy.ops.object.pointcloud_random_add, bpy.ops.object.curves_random_add):
        add()
        obj = ctx.active_object
        obj.location = (2, 4, 7)
        ctx.view_layer.update()

        def positions():
            data = obj.data
            if obj.type == 'POINTCLOUD':
                return [obj.matrix_world @ point.co for point in data.points]
            return [obj.matrix_world @ point.vector for point in data.position_data]

        before = positions()
        action('BAKE_PIVOT')
        assert before and all((a - b).length < 1e-5 for a, b in zip(before, positions()))
        assert (obj.matrix_world.translation - ctx.scene.cursor.location).length < 1e-5
    print('PASS Bake Pivot preserves point cloud and hair curve geometry')

    bpy.ops.curve.primitive_bezier_curve_add()
    curve = ctx.active_object
    curve.data.bevel_depth = .2
    obj = cube()
    select(curve, obj)
    before = curve.matrix_world.copy()
    result = shelf.operate(ctx, 'BAKE_PIVOT')
    assert curve.name in result and curve.matrix_world == before
    assert (obj.matrix_world.translation - ctx.scene.cursor.location).length < 1e-5
    print('PASS Bake Pivot skips a curve whose regenerated bevel would twist')


def legacy_preview():
    for level in (1, 2, 3):
        obj = cube()
        old = obj.modifiers.new(maya_keys.SMOOTH_MODIFIER, 'SUBSURF')
        old.levels = 2
        obj.show_wire = True  # A level-2 preview saved by 1.5.4.
        uid = old.persistent_uid
        maya_keys.smooth_preview(ctx, level)
        if level != 1:
            assert len(obj.modifiers) == 1 and obj.modifiers[0].persistent_uid == uid
            old.name = 'Renamed after migration'
            maya_keys.smooth_preview(ctx, 1)
        assert not obj.modifiers and not obj.show_wire
    obj = cube()
    other = obj.modifiers.new(maya_keys.SMOOTH_MODIFIER, 'BEVEL')
    maya_keys.smooth_preview(ctx, 3)
    maya_keys.smooth_preview(ctx, 1)
    assert list(obj.modifiers) == [other]
    print('PASS keys 1/2/3 adopt legacy SUBSURF only and track its identity after rename')


def snapping():
    tools = ctx.tool_settings
    for initial, press, release in product((False, True), permutations(('X', 'C')), permutations(('X', 'C'))):
        tools.use_snap_grid_absolute = initial
        tools.use_snap = False
        tools.snap_elements = {'FACE'}
        held = maya_keys.HeldKeys(ctx.scene)
        for key in press:
            held.press(key)
        assert tools.use_snap_grid_absolute and tools.use_snap
        assert tools.snap_elements == {maya_keys.SNAP_KEYS[press[-1]]}
        held.release(release[0])
        assert tools.use_snap_grid_absolute == (release[1] == 'X' or initial)
        assert tools.snap_elements == {maya_keys.SNAP_KEYS[release[1]]}
        held.release(release[1])
        assert tools.use_snap_grid_absolute == initial and not tools.use_snap and tools.snap_elements == {'FACE'}
    print('PASS overlapping X/C with both original settings and every press/release order')


def edge_parity(label, vertices, faces, selection_mode, picked, command):
    mesh = bpy.data.meshes.new(label)
    mesh.from_pydata(vertices, [], faces)
    obj = bpy.data.objects.new(label, mesh)
    ctx.collection.objects.link(obj)
    select(obj)
    bpy.ops.object.mode_set(mode='EDIT')
    outputs = {}
    for engine in ('AUTO', 'MAYA') if MAYA else ('AUTO',):
        ctx.tool_settings.mesh_select_mode = tuple(m == selection_mode for m in ('VERT', 'EDGE', 'FACE'))
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(mesh)
        for coll in (bm.verts, bm.edges, bm.faces):
            coll.index_update()
        if selection_mode == 'EDGE':
            for edge in bm.edges:
                if tuple(sorted(v.index for v in edge.verts)) in picked:
                    edge.select_set(True)
        else:
            for elem in bm.faces if selection_mode == 'FACE' else bm.verts:
                if elem.index in picked:
                    elem.select_set(True)
        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        if engine == 'AUTO':
            with patch.object(maya_reference.subprocess, 'run', side_effect=AssertionError('Ran Maya')):
                action(command)
        else:
            maya_reference.shelf_edges(ctx, command, MAYA)
        assert tuple(ctx.tool_settings.mesh_select_mode) == (False, True, False)
        outputs[engine] = {tuple(sorted(v.index for v in edge.verts)) for edge in bm.edges if edge.select}
    assert not MAYA or outputs['AUTO'] == outputs['MAYA'], (label, outputs)
    bpy.ops.object.mode_set(mode='OBJECT')
    print('PASS local/Maya edge parity', label, flush=True)


def edge_tools():
    verts = [(x, y, 0) for y in range(3) for x in range(3)]
    faces = [(i, i + 1, i + 4, i + 3) for i in (0, 1, 3, 4)]
    for mode, picked in [('VERT', {0, 1, 3, 4}), ('EDGE', {(0, 1), (1, 4)}), ('FACE', {0, 1}),
                         ('VERT', set(range(9)))]:
        edge_parity(f'perimeter {mode} {len(picked)}', verts, faces, mode, picked, 'PERIMETER')
    for bend in (0, 75, 100):
        strip = [(x, y, z) for y in (0, 1) for x, z in
                 [(0, 0), (1, 0), (1 + cos(radians(bend)), sin(radians(bend)))]]
        edge_parity(f'fold {bend}', strip, [(0, 1, 4, 3), (1, 2, 5, 4)], 'EDGE', {(0, 1)}, 'CONTIGUOUS')
    fan = [(0, 0, 0)] + [(cos(radians(a)), sin(radians(a)), 0) for a in (-15, 10, 90, 180, 270)]
    edge_parity('flat branch', fan, [(0, i + 1, (i + 1) % 5 + 1) for i in range(5)], 'EDGE', {(0, 4)},
                'CONTIGUOUS')
    angles = [i * 360 / 9 for i in range(9)]
    fan = [(0, 0, 0)] + [(cos(radians(a)), sin(radians(a)), 0) for a in angles]
    edge_parity('equal-angle branch', fan, [(0, i + 1, (i + 1) % 9 + 1) for i in range(9)],
                'EDGE', {(0, 8)}, 'CONTIGUOUS')
    error = SimpleNamespace(returncode=7, stdout='Unrelated stdout trailer', stderr='bad library\n\nplugin detail\n')
    with patch.object(maya_reference.subprocess, 'run', return_value=error):
        try:
            maya_reference.run_engine('mock-mayapy', {})
        except ValueError as exc:
            assert 'bad library' in str(exc) and 'plugin detail' in str(exc) and '7' in str(exc)
        else:
            raise AssertionError('Failed Maya process accepted')
    print('PASS Maya stderr diagnostics')


def paint():
    keymaps = ctx.window_manager.keyconfigs.addon.keymaps
    for keymap in ('Mesh', 'Object Mode', 'UV Editor'):
        items = [i for i in keymaps[keymap].keymap_items if i.idname == 'uv_workbench.paint_select']
        assert all(i.type == 'TAB' and not (i.any or i.alt or i.oskey) for i in items)
        assert {(bool(i.shift), bool(i.ctrl)) for i in items} == {
            (False, False), (True, False), (False, True), (True, True)}

    def tap(binding=None):
        release = SimpleNamespace(type='TAB', value='RELEASE')
        modal = SimpleNamespace(stroke=None, key='TAB', started=monotonic(), stroked=False, area=view,
                                region=topology.window_region(view), finish=lambda context: None, modified_tap=binding)
        assert paint_select.UVW_OT_paint_select.modal(modal, ctx, release) == {'FINISHED'}

    # Headless Blender may not populate its standard desktop keymaps. Supply a
    # user binding and verify the tap dispatches the matching operator and properties.
    user_map = ctx.window_manager.keyconfigs.user.keymaps['3D View']
    tools = ctx.tool_settings
    for shift, ctrl, prop in ((True, False, 'use_snap'), (False, True, 'use_snap_uv'), (True, True, 'use_snap')):
        item = user_map.keymap_items.new('wm.context_toggle', 'TAB', 'PRESS', head=True, shift=shift, ctrl=ctrl)
        item.properties.data_path = 'tool_settings.' + prop
        try:
            event = SimpleNamespace(shift=shift, ctrl=ctrl, alt=False, oskey=False, hyper=False)
            binding = paint_select.modified_tab_binding(ctx, event)
            assert binding and binding[1] == {'data_path': 'tool_settings.' + prop}
            before = getattr(tools, prop)
            tap(binding)
            assert getattr(tools, prop) != before and ctx.mode == 'OBJECT'
        finally:
            user_map.keymap_items.remove(item)
    print('PASS modified Tab taps honor the configured operators and their properties')
    for obj in (None, ctx.scene.camera, next(o for o in ctx.scene.objects if o.type == 'LIGHT')):
        select(*([obj] if obj else []))
        tap()
        assert ctx.mode == 'OBJECT'
    print('PASS exact paint bindings and plain Tab tap without editable geometry')


uv_workbench.register()
ctx = bpy.context
view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
with ctx.temp_override(area=view, region=topology.window_region(view)):
    history()
    transformations()
    modern_geometry()
    legacy_preview()
    snapping()
    paint()
    edge_tools()
uv_workbench.unregister()

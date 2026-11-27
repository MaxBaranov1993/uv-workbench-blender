"""Installed Maya integration. Run in Blender with --background and --python-exit-code 1."""

from pathlib import Path
import sys

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import maya_mapping, mm_menus, topology


uv_workbench.register()
ctx = bpy.context
view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
region = topology.window_region(view)
s = ctx.scene.uv_workbench
assert s.mapping_engine == 'AUTO'
assert maya_mapping.find_mayapy(), 'This integration suite needs Autodesk Maya'
obj = ctx.active_object
mesh = obj.data
original_topology = [list(f.vertices) for f in mesh.polygons]
before = [tuple(v.co) for v in mesh.vertices]
obj.scale = (1.1, .8, 1.2)
obj.rotation_euler[2] = .12
other_uv = mesh.uv_layers.new(name='Protected UVs')
protected = [tuple(uv.vector) for uv in other_uv.uv]

def read():
    return [tuple(uv.vector) for uv in mesh.uv_layers.active.uv]

with ctx.temp_override(area=view, region=region):
    results = {}
    for action in ('PLANAR_X', 'PLANAR_Y', 'PLANAR_Z', 'PLANAR', 'CYLINDER', 'SPHERE', 'AUTOMATIC', 'BEST_PLANE'):
        assert bpy.ops.uv_workbench.command(action=action) == {'FINISHED'}, action
        results[action] = read()
        assert ctx.mode == 'OBJECT', action
        assert len(results[action]) == len(mesh.loops) and len(set(results[action])) > 2, action
        print('PASS native', action, flush=True)
    assert results['PLANAR'] == results['PLANAR_X']
    assert len({tuple(results[key]) for key in ('PLANAR_X', 'PLANAR_Y', 'PLANAR_Z')}) == 3
    assert before == [tuple(v.co) for v in mesh.vertices]
    assert original_topology == [list(f.vertices) for f in mesh.polygons]
    assert protected == [tuple(uv.vector) for uv in mesh.uv_layers['Protected UVs'].uv]

    bpy.ops.object.mode_set(mode='EDIT')
    ctx.tool_settings.use_uv_select_sync = False
    ctx.tool_settings.mesh_select_mode = (False, False, True)
    bpy.ops.mesh.select_all(action='DESELECT')
    bm = bmesh.from_edit_mesh(mesh)
    bm.faces.ensure_lookup_table()
    target = bm.faces[0]
    target.select_set(True)
    layer = bm.loops.layers.uv.active
    partial_before = [[tuple(loop[layer].uv) for loop in face.loops] for face in bm.faces]
    assert bpy.ops.uv_workbench.command(action='PLANAR_Z') == {'FINISHED'}
    partial_after = [[tuple(loop[layer].uv) for loop in face.loops] for face in bm.faces]
    assert partial_before[0] != partial_after[0]
    assert partial_before[1:] == partial_after[1:]
    assert target.select and ctx.mode == 'EDIT_MESH'
    print('PASS only selected faces change with UV Sync off', flush=True)
    s.mapping_engine = 'MAYA'
    assert bpy.ops.uv_workbench.command(action='CAMERA') == {'CANCELLED'}
    s.mapping_engine = 'AUTO'
    assert bpy.ops.uv_workbench.command(action='CAMERA') == {'FINISHED'}
    assert bpy.ops.uv_workbench.command(action='NORMAL') == {'FINISHED'}
    print('PASS Camera and Normal fallback use 3D selection and strict Maya rejects Camera', flush=True)
    uv_editor = next(a for a in ctx.screen.areas if a.type == 'DOPESHEET_EDITOR')
    uv_editor.ui_type = 'UV'
    with ctx.temp_override(area=uv_editor, region=topology.window_region(uv_editor)):
        topo = topology.UVTopology(ctx, obj)
        topo.write_selection('FACE', {topo.faces[0]})
        topology.set_mode(ctx, 'FACE')
        assert bpy.ops.uv_workbench.command(action='PLANAR_X') == {'FINISHED'}
        assert bpy.ops.uv_workbench.command(action='AUTOMATIC') == {'FINISHED'}
    print('PASS UV Editor Face mode keeps valid BMesh faces through native projection', flush=True)
    menu = mm_menus.mapping_3d(ctx)
    assert [item.label for item in menu.linear if item][:9] == [
        'Planar Map X', 'Planar Map Y', 'Planar Map Z', 'Planar Map', 'Cylindrical Map',
        'Spherical Map', 'Automatic Map', 'Camera-Based Map', 'Normal-Based Map']
    print('PASS Mapping menu labels', flush=True)

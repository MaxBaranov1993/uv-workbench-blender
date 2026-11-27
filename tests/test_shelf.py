"""Exercise the modeling shelf through its Blender operator in a disposable scene."""

from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import maya_mapping, shelf, topology


def invoke(action):
    result = bpy.ops.uv_workbench.shelf_action(action=action)
    assert result == {'FINISHED'}, (action, result)


def world_points(obj):
    bpy.context.view_layer.update()
    return [obj.matrix_world @ vert.co for vert in obj.data.vertices]


def assert_positions(before, after):
    assert len(before) == len(after)
    assert max((a - b).length for a, b in zip(before, after)) < 1e-5


def picked_edges(obj):
    return {tuple(sorted(v.index for v in edge.verts))
            for edge in bmesh.from_edit_mesh(obj.data).edges if edge.select}


uv_workbench.register()
ctx = bpy.context
view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
icons = bpy.types.UILayout.bl_rna.functions['operator'].parameters['icon'].enum_items.keys()
assert all(icon in icons for _, _, _, icon in shelf.BUTTONS)
assert len(shelf.BUTTONS) == 10 and ctx.scene.uv_workbench.shelf_enabled

with ctx.temp_override(area=view, region=topology.window_region(view)):
    obj = ctx.active_object
    invoke('INVERT')
    assert not obj.select_get()
    invoke('INVERT')
    assert obj.select_get()
    obj.location = (1, 2, 3)
    obj.rotation_euler.z = .7
    obj.scale = (2, 3, 4)
    invoke('RESET')
    assert obj.location.length == 0 and obj.rotation_euler.z == 0 and tuple(obj.scale) == (1, 1, 1)
    obj.location = (1, 2, 3)
    obj.rotation_euler.z = .3
    obj.scale = (2, 1, 3)
    before = world_points(obj)
    invoke('FREEZE')
    assert_positions(before, world_points(obj))
    assert obj.location.length == 0 and tuple(obj.scale) == (1, 1, 1)
    invoke('CENTER')
    assert_positions(before, world_points(obj))
    assert (obj.location - Vector((1, 2, 3))).length < 1e-5
    ctx.scene.cursor.location = (2, 1, .5)
    ctx.scene.cursor.rotation_euler.y = .65
    invoke('BAKE_PIVOT')
    assert_positions(before, world_points(obj))
    assert (obj.location - ctx.scene.cursor.location).length < 1e-5
    assert abs(obj.rotation_euler.y - .65) < 1e-5
    print('PASS invert, reset, freeze, center, bake pivot')

    for face in obj.data.polygons:
        face.use_smooth = True
    unselected_normals = {i: obj.data.corner_normals[i].vector.copy()
                          for face in obj.data.polygons[1:] for i in face.loop_indices}
    bpy.ops.object.mode_set(mode='EDIT')
    ctx.tool_settings.mesh_select_mode = (False, False, True)
    bpy.ops.mesh.select_all(action='DESELECT')
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.faces[0].select_set(True)
    invoke('FACE_NORMALS')
    assert ctx.mode == 'EDIT_MESH'
    bpy.ops.object.mode_set(mode='OBJECT')
    assert obj.data.has_custom_normals
    face = obj.data.polygons[0]
    for i in face.loop_indices:
        assert (obj.data.corner_normals[i].vector - face.normal).length < .001
    for i, before_normal in unselected_normals.items():
        assert (obj.data.corner_normals[i].vector - before_normal).length < .001
    print('PASS Set to Face affects selected corners')

    obj.modifiers.new('Modeling', 'TRIANGULATE')
    obj.modifiers.new('Preserve this deformer', 'SMOOTH')
    invoke('NON_DEFORM')
    assert [m.type for m in obj.modifiers] == ['SMOOTH']
    assert len(obj.data.polygons) == 12
    invoke('HISTORY')
    assert len(obj.data.polygons) == 12 and not obj.modifiers
    print('PASS both history paths')
    bpy.ops.object.select_all(action='DESELECT')

    mesh = bpy.data.meshes.new('Two adjacent faces')
    mesh.from_pydata([(x, y, 0) for y in range(2) for x in range(3)], [],
                     [(0, 1, 4, 3), (1, 2, 5, 4)])
    mesh.uv_layers.new()
    strip = bpy.data.objects.new('Shelf fixture', mesh)
    ctx.collection.objects.link(strip)
    strip.select_set(True)
    ctx.view_layer.objects.active = strip
    s = ctx.scene.uv_workbench
    for engine in ('BLENDER', 'MAYA') if '--native-shelf' in sys.argv else ('BLENDER',):
        if engine == 'MAYA':
            assert maya_mapping.find_mayapy()
        bpy.ops.object.mode_set(mode='EDIT')
        s.mapping_engine = engine
        ctx.tool_settings.mesh_select_mode = (False, False, True)
        bpy.ops.mesh.select_all(action='SELECT')
        invoke('PERIMETER')
        assert picked_edges(strip) == {(0, 1), (0, 3), (1, 2), (2, 5), (3, 4), (4, 5)}
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(strip.data)
        next(edge for edge in bm.edges if {v.index for v in edge.verts} == {0, 1}).select_set(True)
        bmesh.update_edit_mesh(strip.data, loop_triangles=False, destructive=False)
        invoke('CONTIGUOUS')
        result = picked_edges(strip)
        assert result == {(0, 1), (1, 2)}, result
        bpy.ops.object.mode_set(mode='OBJECT')
        print(f'PASS {engine} edge tools')
uv_workbench.unregister()

"""Export QA fixtures. Run with Blender -b --factory-startup --python-exit-code 1 --python."""
from pathlib import Path
import sys

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import topology, uv_qa


def make_mesh(name, rectangles):
    verts, faces = [], []
    for i, _ in enumerate(rectangles):
        start = len(verts)
        verts.extend((i * 2 + x, y, 0) for x, y in ((0, 0), (1, 0), (1, 1), (0, 1)))
        faces.append(tuple(range(start, start + 4)))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    layer = mesh.uv_layers.new()
    for face, (u, v, w, h) in zip(mesh.polygons, rectangles):
        for index, uv in zip(face.loop_indices, ((u, v), (u + w, v), (u + w, v + h), (u, v + h))):
            layer.data[index].uv = uv
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.select_set(True)
    return obj


def selected_faces(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.index_update()
    return {face.index for face in bm.faces if face.uv_select}


uv_workbench.register()
ctx = bpy.context
settings = ctx.scene.uv_workbench
assert settings.keyboard_profile == 'HYBRID'
settings.navigation_hotkeys = False
assert settings.keyboard_profile == 'WORKBENCH'
settings.keyboard_profile = 'HYBRID'
assert uv_workbench.maya_keys.enabled(ctx)
settings.keyboard_profile = 'WORKBENCH'
assert not uv_workbench.maya_keys.enabled(ctx)
print("PASS saved profile compatibility and operator gating", flush=True)

bpy.ops.object.select_all(action='DESELECT')
obj = make_mesh('QA Islands', [
    (.1, .1, .2, .2), (.2, .2, .2, .2), (1.1, .1, .2, .2), (.9, .5, .2, .2),
    (.6, .1, .1, .1), (.4, .2, .2, .2), (.1, .1, .2, .2), (.7, .8, 0, 0),
])
other = make_mesh('QA Second Object', [(1.1, .1, .2, .2)])
ctx.view_layer.objects.active = obj
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(obj.data)
bm.faces.ensure_lookup_table()
bm.faces[6].hide_set(True)
bmesh.update_edit_mesh(obj.data)
ctx.tool_settings.use_uv_select_sync = False
settings.map_size = 512
settings.texel_density = 102.4
settings.qa_density_tolerance = 5

uv = next(a for a in ctx.screen.areas if a.type == 'DOPESHEET_EDITOR')
uv.ui_type = 'UV'
image = bpy.data.images.new('QA Tiles', width=8, height=8, tiled=True)
image.tiles.new(1002)
uv.spaces.active.image = image
with ctx.temp_override(area=uv, region=topology.window_region(uv)):
    before = (selected_faces(obj), selected_faces(other), obj.data.total_face_sel)
    assert bpy.ops.uv_workbench.qa_scan() == {'FINISHED'}
    report = ctx.window_manager.uv_workbench_qa
    assert (report.islands, report.overlap, report.tile, report.density) == (8, 4, 1, 2), (
        report.islands, report.overlap, report.tile, report.density)
    assert before == (selected_faces(obj), selected_faces(other), obj.data.total_face_sel)
    print("PASS scan with UV Sync off includes deselected faces, ignores hidden faces and touching borders", flush=True)
    assert bpy.ops.uv_workbench.qa_select(check='OVERLAP') == {'FINISHED'}
    assert selected_faces(obj) == {0, 1, 2} and selected_faces(other) == {0}
    assert not ctx.tool_settings.use_uv_select_sync
    print("PASS selects both overlapping islands across objects, leaving Sync off", flush=True)
    assert bpy.ops.uv_workbench.qa_select(check='TILE') == {'FINISHED'}
    assert selected_faces(obj) == {3} and not selected_faces(other)
    settings.qa_tile_source = 'SINGLE'
    settings.qa_tile = 1002
    assert bpy.ops.uv_workbench.qa_scan() == {'FINISHED'} and report.tile == 6
    ctx.tool_settings.use_uv_select_sync = True
    assert bpy.ops.uv_workbench.qa_select(check='DENSITY') == {'FINISHED'}
    assert selected_faces(obj) == {4, 7} and not selected_faces(other)
    print("PASS active UDIM list, manual UDIM and texel-density selection with Sync on", flush=True)
    before = selected_faces(obj)
    settings.qa_density_tolerance = 100
    assert bpy.ops.uv_workbench.qa_select(check='DENSITY') == {'FINISHED'}
    assert selected_faces(obj) == {7} and before == {4, 7}
    print("PASS adjustable tolerance and zero-area UVs", flush=True)

assert uv_qa.fits_tile([(0, 0), (1, 1)], {(0, 0)})
assert not uv_qa.fits_tile([(0.9, 0.1), (1.1, 0.2)], {(0, 0), (1, 0)})
assert not uv_qa.fits_tile([(-0.01, 0.1), (0.1, 0.2)], {(0, 0)})
print("PASS exact borders and tile crossing", flush=True)

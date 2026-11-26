"""Run with Blender --background --factory-startup --python-exit-code 1 --python this file."""

from pathlib import Path
import sys

import bmesh
import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Quaternion, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import marking, viewport_shells
from uv_workbench.interaction import hit_items, screen_cache
from uv_workbench.topology import meshes, selection_mode, window_region


def fixture():
    # Four adjacent quads with a UV split between the second and third.
    vertices = [(x, y, 0) for y in (0, 1) for x in range(5)]
    faces = [(x, x + 1, x + 6, x + 5) for x in range(4)]
    mesh = bpy.data.meshes.new("Two stacked UV shells")
    mesh.from_pydata(vertices, [], faces)
    uv = mesh.uv_layers.new()
    for face in mesh.polygons:
        for i in face.loop_indices:
            x, y, _ = mesh.vertices[mesh.loops[i].vertex_index].co
            uv.uv[i].vector = ((x - 2 * (face.index >= 2)) / 2, y)
    obj = bpy.data.objects.new(mesh.name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def selected_faces(mesh):
    mesh.bm.faces.index_update()
    return {face.index for face in mesh.bm.faces if face.select}


def run():
    uv_workbench.register()
    context = bpy.context
    obj = fixture()
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    context.view_layer.objects.active = obj
    area = next(a for a in context.screen.areas if a.type == 'VIEW_3D')
    uv_area = next(a for a in context.screen.areas if a.type == 'DOPESHEET_EDITOR')
    uv_area.ui_type = 'UV'
    region = window_region(area)
    view = area.spaces.active.region_3d
    view.view_perspective = 'ORTHO'
    view.view_rotation = Quaternion()
    view.view_location = (2, .5, 0)
    view.view_distance = 6
    region_point = lambda x, y: location_3d_to_region_2d(region, view, Vector((x, y, 0)))
    with context.temp_override(area=area, region=region):
        action = bpy.ops.uv_workbench.marking_action
        assert action(action='MODE', mode='FACE') == {'FINISHED'}
        context.tool_settings.use_uv_select_sync = False
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        bm.faces[0].select_set(True)
        assert action(action='MODE', mode='SHELL') == {'FINISHED'}
        assert context.area.type == 'VIEW_3D'
        assert context.tool_settings.use_uv_select_sync
        assert tuple(context.tool_settings.mesh_select_mode) == (False, False, True)
        assert selection_mode(context) == 'ISLAND'
        mesh, = meshes(context)
        assert len(mesh.islands) == 2
        assert selected_faces(mesh) == {0, 1}
        assert action(action='EDITOR', mode='UV') == {'FINISHED'}
        assert selection_mode(context) == 'ISLAND'
        print("PASS entry, mesh-to-UV conversion, linked editors", flush=True)

        assert viewport_shells.select_at(context, region_point(2.5, .5), 'REPLACE')
        assert selected_faces(mesh) == {2, 3}
        assert viewport_shells.select_at(context, region_point(.5, .5), 'ADD')
        assert selected_faces(mesh) == {0, 1, 2, 3}
        assert viewport_shells.select_at(context, region_point(2.5, .5), 'REMOVE')
        assert selected_faces(mesh) == {0, 1}
        assert viewport_shells.select_at(context, region_point(.5, .5), 'TOGGLE')
        assert selected_faces(mesh) == set()
        print("PASS viewport replace, add, subtract and toggle; overlapping UVs stay separate", flush=True)

        mesh.bm.faces.ensure_lookup_table()
        mesh.bm.faces[0].hide_set(True)
        assert viewport_shells.select_at(context, region_point(.5, .5), 'REPLACE')
        assert selected_faces(mesh) == set()
        assert viewport_shells.select_at(context, region_point(1.5, .5), 'REPLACE')
        assert selected_faces(mesh) == {1}
        bpy.ops.mesh.reveal(select=False)
        print("PASS viewport respects hidden faces", flush=True)

        marking._TARGETS[marking.target_key(context)] = obj.name, region_point(3.5, .5)
        assert action(action='MODE', mode='OBJECT') == {'FINISHED'}
        assert action(action='MODE', mode='SHELL') == {'FINISHED'}
        mesh, = meshes(context)
        assert selected_faces(mesh) == {2, 3}
        assert action(action='MODE', mode='VERTEX') == {'FINISHED'}
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(obj.data)
        bm.verts.ensure_lookup_table()
        bm.verts[0].select_set(True)
        assert action(action='CONVERT', mode='SHELL') == {'FINISHED'}
        mesh, = meshes(context)
        assert selected_faces(mesh) == {0, 1}
        assert action(action='MODE', mode='FACE') == {'FINISHED'}
        assert not bpy.ops.uv_workbench.viewport_shell_select.poll()
        print("PASS RMB anchor in Object Mode, conversion from vertex, native mode restoration", flush=True)

    with context.temp_override(area=uv_area, region=window_region(uv_area)):
        for sync in (True, False):
            context.tool_settings.use_uv_select_sync = sync
            bpy.ops.mesh.select_all(action='SELECT')
            assert bpy.ops.uv_workbench.mode(mode='ISLAND') == {'FINISHED'}
            mesh, = meshes(context)
            region = context.region
            point = Vector(region.view2d.view_to_region(.25, .5, clip=False))
            found = hit_items(screen_cache([mesh], region), 'ISLAND', point, 12)
            assert len(found) == 1 and found[0][2] in (0, 1), found
            assert context.tool_settings.use_uv_select_sync == sync
        print("PASS UV Editor shell hit with sync on and off", flush=True)


if __name__ == '__main__':
    run()

"""Exercise Select Same Geometry through the registered shelf operator."""

from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Euler, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench.topology import connected, window_region


VERTS = [(0, 0, 0), (2, 0, 0), (2.4, 1.5, .2), (-.25, 1, 0), (.3, .45, 1.2)]
FACES = [(0, 1, 2), (0, 2, 3), (0, 4, 1), (1, 4, 2), (2, 4, 3), (3, 4, 0)]


def new_mesh(name, verts=VERTS, faces=FACES, collection=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    (collection or bpy.context.collection).objects.link(obj)
    return obj


def select_same():
    return bpy.ops.uv_workbench.shelf_action(action='SAME_GEOMETRY')


uv_workbench.register()
context = bpy.context
view = next(area for area in context.screen.areas if area.type == 'VIEW_3D')
with context.temp_override(area=view, region=window_region(view)):
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete()
    reference = new_mesh('Sample')
    rotation = Euler((.4, -.2, 1.1)).to_matrix()
    order = (3, 0, 4, 2, 1)
    offset = Vector((240, -125, 50))
    rotated = new_mesh('Baked rotation and reindexed', [offset + rotation @ Vector(VERTS[i]) for i in order],
                       [tuple(order.index(i) for i in face[::-1]) for face in FACES[::-1]])
    object_transform = new_mesh('Object rotation and translation')
    object_transform.location = (30, 2, 1)
    object_transform.rotation_euler = (.5, 1.1, .4)
    linked = bpy.data.objects.new('Linked copy', reference.data)
    context.collection.objects.link(linked)
    linked.location.x = 60
    bigger = new_mesh('Different size')
    bigger.scale *= 1.25
    mirrored = new_mesh('Mirrored asymmetric sample')
    mirrored.scale.x = -1
    changed = new_mesh('Different triangulation', VERTS, [(0, 1, 3), (1, 2, 3), *FACES[2:]])
    changed.location.x = 10
    hidden = new_mesh('Hidden match')
    hidden.hide_set(True)
    locked_group = bpy.data.collections.new('Selection locked')
    context.scene.collection.children.link(locked_group)
    locked = new_mesh('Locked match', collection=locked_group)
    locked_group.hide_select = True

    context.view_layer.update()
    context.view_layer.objects.active = reference
    reference.select_set(True)
    changed.select_set(True)
    assert select_same() == {'FINISHED'}
    assert set(context.selected_objects) == {reference, rotated, linked, object_transform}
    assert context.active_object == reference and hidden.hide_get() and locked not in context.selected_objects
    print('PASS Object Mode matches reindexed and rotated copies; rejects size, mirrored shape, topology and hidden or locked meshes')

    bpy.ops.object.select_all(action='DESELECT')
    for obj in (reference, rotated, changed):
        obj.select_set(True)
    context.view_layer.objects.active = reference
    bpy.ops.object.join()
    object_transform.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    context.tool_settings.mesh_select_mode = (False, False, True)
    bpy.ops.mesh.select_all(action='DESELECT')
    bm = bmesh.from_edit_mesh(reference.data)
    face = next(face for face in bm.faces if face.calc_center_median().x < 3)
    face.select_set(True)
    bm.faces.active = face
    bm.select_history.add(face)
    assert select_same() == {'FINISHED'}
    assert context.mode == 'EDIT_MESH' and len(context.objects_in_mode_unique_data) == 2
    assert all(face.select == (face.calc_center_median().x < 3 or face.calc_center_median().x > 100) for face in bm.faces)
    other_bm = bmesh.from_edit_mesh(object_transform.data)
    assert all(face.select for face in other_bm.faces)
    assert bm.select_history.active == face

    # Hide the rotated component, keep the sample selected, and search again.
    rotated_piece = next(group for group in connected(bm.verts, lambda v: (e.other_vert(v) for e in v.link_edges))
                         if group[0].co.x > 100)
    for vert in rotated_piece:
        vert.hide_set(True)
    assert select_same() == {'FINISHED'}
    assert all(vert.hide and not vert.select for vert in rotated_piece)
    assert sum(face.select for face in bm.faces) == len(FACES)
    print('PASS Edit Mode finds matching connected pieces in joined and separate edit meshes; preserves mode and hidden parts')

    bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    split_verts = [(0, 0, 0), (0, 0, 0), (2, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, .2)]
    sample = new_mesh('Two triangles with coincident vertices', split_verts, [(0, 2, 3), (1, 4, 5)])
    permutation = new_mesh('Coincident vertices reordered', split_verts, [(1, 2, 3), (0, 4, 5)])
    permutation.location.x = 5
    context.view_layer.update()
    context.view_layer.objects.active = sample
    sample.select_set(True)
    assert select_same() == {'FINISHED'} and set(context.selected_objects) == {sample, permutation}
    print('PASS reindexed coincident vertices are resolved using their connections')

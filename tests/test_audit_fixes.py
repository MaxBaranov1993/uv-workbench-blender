"""Regression tests for the 1.14.0 senior audit fixes.

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_audit_fixes.py
"""
from pathlib import Path
import sys
from types import SimpleNamespace

import bmesh
import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Quaternion, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import command, edit, interaction, marking, maya_keys, mm_menus, navigation, pivot, uv_sets, viewport_shells
from uv_workbench.topology import meshes, window_region

uv_workbench.register()
context = bpy.context
scene = context.scene
s = scene.uv_workbench
tools = scene.tool_settings

view3d = next(a for a in context.screen.areas if a.type == 'VIEW_3D')
uv_area = next(a for a in context.screen.areas if a.type == 'DOPESHEET_EDITOR')
uv_area.ui_type = 'UV'


def override_3d():
    return context.temp_override(area=view3d, region=window_region(view3d))


def override_uv():
    return context.temp_override(area=uv_area, region=window_region(uv_area))


# 1. uv_sets.link_uv_set: Vector + Vector (no TypeError/AttributeError on Vector + tuple)
cube = bpy.data.objects['Cube']
mat = cube.active_material
tex = mat.node_tree.nodes.new('ShaderNodeTexImage')
tex.image = bpy.data.images.new('AuditTex', 4, 4)
mat.node_tree.nodes.active = tex
uv_sets.link_uv_set(cube, 'UVMap')
uv_node = tex.inputs['Vector'].links[0].from_node
assert uv_node.type == 'UVMAP' and uv_node.uv_map == 'UVMap'
assert abs(uv_node.location.x - (tex.location.x - 205)) < 1e-4
print("PASS 1: uv_sets.link_uv_set links ShaderNodeUVMap without Vector+tuple error", flush=True)

# 2. uv_sets TEXTURE and command CHECKER from 3D View find open UV Editor cleanly
with override_3d():
    assert bpy.ops.uv_workbench.uv_set(action='TEXTURE') == {'FINISHED'}
    assert uv_area.spaces.active.image == tex.image
    bpy.ops.object.mode_set(mode='EDIT')
    assert bpy.ops.uv_workbench.command(action='CHECKER') == {'FINISHED'}
    assert uv_area.spaces.active.image == s.display_checker
    assert bpy.ops.uv_workbench.command(action='CHECKER') == {'FINISHED'}
    assert uv_area.spaces.active.image == tex.image
    bpy.ops.object.mode_set(mode='OBJECT')
print("PASS 2: TEXTURE and CHECKER work from 3D View and restore image by session_uid", flush=True)

# 3. marking_action on non-mesh (Camera) reports WARNING cleanly instead of crashing with AttributeError
cam = bpy.data.objects['Camera']
bpy.ops.object.select_all(action='DESELECT')
cam.select_set(True)
context.view_layer.objects.active = cam
with override_3d():
    for act, mode in (('ACTIVE_UV', ''), ('MODE', 'SHELL'), ('MATERIAL_NEW', ''), ('ATTRIBUTE', ''), ('MAP', 'PLANAR')):
        assert bpy.ops.uv_workbench.marking_action(action=act, mode=mode, from_hotkey=True) == {'CANCELLED'}
print("PASS 3: marking_action guards non-mesh objects cleanly", flush=True)

# 4. Empty curve_tree does not crash soft_mapping or falloff
empty_tree = bpy.data.node_groups.new('EmptyAuditTree', 'ShaderNodeTree')
s.curve_tree = empty_tree
s.soft_curve = 'CUSTOM'
assert s.soft_mapping is None
assert 0.0 <= edit.falloff(s, 0.05) <= 1.0
command.make_curve(s)
assert s.soft_mapping is not None
s.soft_curve = 'SMOOTH'
print("PASS 4: empty curve_tree handled safely in soft_mapping/falloff/make_curve", flush=True)

# 5. pivot.after_undo handles empty old_mode gracefully
s.pivot3d_custom = False
pivot._BEFORE_UNDO[scene.session_uid] = (True, '', '', ())
pivot.after_undo(scene)
assert tools.transform_pivot_point == 'BOUNDING_BOX_CENTER'
print("PASS 5: pivot.after_undo guards empty old_mode", flush=True)

# 6. mm_menus Reset Transformations clears location, rotation AND scale
bpy.ops.object.select_all(action='DESELECT')
cube.select_set(True)
context.view_layer.objects.active = cube
cube.location = (1, 2, 3)
cube.rotation_euler = (0.4, 0.5, 0.6)
cube.scale = (2, 3, 4)
with override_3d():
    items = mm_menus.object_context_items(context, cube, 'ACTIONS')
    next(i for i in items if i.label == 'Reset Transformations').run(context)
assert tuple(round(v, 5) for v in cube.location) == (0.0, 0.0, 0.0)
assert tuple(round(v, 5) for v in cube.rotation_euler) == (0.0, 0.0, 0.0)
assert tuple(round(v, 5) for v in cube.scale) == (1.0, 1.0, 1.0)
print("PASS 6: marking menu Reset Transformations clears loc/rot/scale", flush=True)

# 7. Maya Ctrl+G preserves nested parent-child hierarchy when both are selected
parent_obj = bpy.data.objects.new('ParentObj', None)
child_obj = bpy.data.objects.new('ChildObj', None)
scene.collection.objects.link(parent_obj)
scene.collection.objects.link(child_obj)
parent_obj.location = (2, 0, 0)
child_obj.parent = parent_obj
child_obj.location = (0, 3, 0)
context.view_layer.update()
child_world_before = child_obj.matrix_world.translation.copy()
bpy.ops.object.select_all(action='DESELECT')
parent_obj.select_set(True)
child_obj.select_set(True)
context.view_layer.objects.active = parent_obj
maya_keys.group(context)
grp = context.active_object
context.view_layer.update()
assert parent_obj.parent == grp
assert child_obj.parent == parent_obj, f"hierarchy flattened: {child_obj.parent}"
assert (child_obj.matrix_world.translation - child_world_before).length < 1e-5
for o in (child_obj, parent_obj, grp):
    bpy.data.objects.remove(o)
print("PASS 7: Ctrl+G group preserves nested parent-child hierarchy", flush=True)

# 8. viewport_shells.pick_face ignores hidden faces blocking visible faces behind them
mesh = bpy.data.meshes.new('OccludedMesh')
# Two stacked quads: z=2 (front, will be hidden) and z=0 (back, visible)
mesh.from_pydata([(-1, -1, 2), (1, -1, 2), (1, 1, 2), (-1, 1, 2),
                  (-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)],
                 [], [(0, 1, 2, 3), (4, 5, 6, 7)])
mesh.uv_layers.new()
occ = bpy.data.objects.new('OccludedObj', mesh)
scene.collection.objects.link(occ)
bpy.ops.object.select_all(action='DESELECT')
occ.select_set(True)
context.view_layer.objects.active = occ
bpy.ops.object.mode_set(mode='EDIT')
bm = bmesh.from_edit_mesh(occ.data)
bm.faces.ensure_lookup_table()
bm.faces[0].hide_set(True)
bmesh.update_edit_mesh(occ.data)
rv3d = view3d.spaces.active.region_3d
rv3d.view_perspective = 'ORTHO'
rv3d.view_rotation = Quaternion()
rv3d.view_location = (0, 0, 0)
rv3d.view_distance = 10
with override_3d():
    pt = location_3d_to_region_2d(context.region, rv3d, Vector((0, 0, 0)))
    hit_obj, _hit_bm, hit_face = viewport_shells.pick_face(context, pt)
    assert hit_obj == occ and hit_face is not None and not hit_face.hide
    assert abs(hit_face.calc_center_median().z - 0.0) < 1e-4
bpy.ops.object.mode_set(mode='OBJECT')
bpy.data.objects.remove(occ)
print("PASS 8: viewport_shells.pick_face sees through hidden faces", flush=True)

# 9. UV Editor mouse selection modifiers match Maya (Ctrl+Shift=ADD, Ctrl=REMOVE, Shift=TOGGLE)
assert interaction._select_operation(SimpleNamespace(ctrl=True, shift=True)) == 'ADD'
assert interaction._select_operation(SimpleNamespace(ctrl=True, shift=False)) == 'REMOVE'
assert interaction._select_operation(SimpleNamespace(ctrl=False, shift=True)) == 'TOGGLE'
assert interaction._select_operation(SimpleNamespace(ctrl=False, shift=False)) == 'REPLACE'
print("PASS 9: UV Editor selection modifiers follow Maya (Ctrl+Shift=ADD, Ctrl=REMOVE, Shift=TOGGLE)", flush=True)

# 10. SELECT_SIMILAR and SELECT_FLAT reveal faces when UV Sync is off
bpy.ops.object.select_all(action='DESELECT')
cube.select_set(True)
context.view_layer.objects.active = cube
bpy.ops.object.mode_set(mode='EDIT')
tools.use_uv_select_sync = False
tools.uv_select_mode = 'FACE'
bpy.ops.mesh.select_mode(type='FACE')
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(cube.data)
bm.faces.ensure_lookup_table()
# Select only 1 face in 3D + UV; with wand_angle=180 SELECT_FLAT should reveal and select all 6 faces.
bm.faces[0].select_set(True)
bm.faces[0].uv_select_set(True)
for l in bm.faces[0].loops:
    l.uv_select_vert_set(True)
    l.uv_select_edge_set(True)
bmesh.update_edit_mesh(cube.data)
s.wand_angle = 180.0
with override_uv():
    assert bpy.ops.uv_workbench.command(action='SELECT_FLAT') == {'FINISHED'}
bm = bmesh.from_edit_mesh(cube.data)
assert sum(f.select for f in bm.faces) == 6
assert sum(f.uv_select for f in bm.faces) == 6
tools.use_uv_select_sync = True
print("PASS 10: SELECT_FLAT reveals newly selected faces when UV Sync is off", flush=True)

# 11. Soft Selection VOLUME (3D) vs GLOBAL (UV) differ when UV scale differs from 3D scale
bpy.ops.mesh.select_all(action='SELECT')
s.soft_enable = True
s.soft_radius = 0.5
m, = meshes(context)
seed = {0}
s.soft_space = 'VOLUME'
w_vol = edit.soft_weights(m, seed, s)
s.soft_space = 'GLOBAL'
w_glob = edit.soft_weights(m, seed, s)
assert w_vol != w_glob, (w_vol, w_glob)
s.soft_enable = False
print("PASS 11: Soft Selection VOLUME (3D) and GLOBAL (UV) are distinct", flush=True)

# 12. CLEAR_SETTINGS re-syncs runtime callbacks and unregister is idempotent with edited keymaps
s.navigation_hotkeys = False
command.run(context, 'CLEAR_SETTINGS')
assert s.navigation_hotkeys is True
bpy.ops.object.mode_set(mode='OBJECT')
uv_workbench.unregister()
uv_workbench.register()
print("PASS 12: CLEAR_SETTINGS and clean unregister/register cycle", flush=True)

print("RESULT audit regression tests passed", flush=True)

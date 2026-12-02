"""Headless: fixes from the Claude Opus and Fable reviews of UV Workbench 1.14.0–1.14.3 (UV groups, selection).

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_review_fixes_groups.py
"""
import inspect
import json
from math import atan2, degrees
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import interaction, uv_groups
from uv_workbench.topology import meshes, window_region

uv_workbench.register()
context = bpy.context
scene = context.scene
s = scene.uv_workbench
tools = scene.tool_settings
area = next(a for a in context.screen.areas if a.type == 'DOPESHEET_EDITOR')
area.ui_type = 'UV'
region = window_region(area)
bpy.data.objects.remove(bpy.data.objects['Cube'])


def override():
    return context.temp_override(area=area, region=region)


def group_op(action, **props):
    with override():
        return bpy.ops.uv_workbench.uv_group(action=action, **props)


def strip(name, columns, rows, width, height, location=(0, 0, 0)):
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=columns, y_subdivisions=rows, size=1, location=location)
    obj = context.active_object
    obj.name = name
    obj.scale = (width, height, 1)
    bpy.ops.object.transform_apply(scale=True)
    return obj


def edit(*objs):
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    for obj in objs:
        obj.select_set(True)
    context.view_layer.objects.active = objs[0]
    bpy.ops.object.mode_set(mode='EDIT')
    tools.use_uv_select_sync = True
    bpy.ops.mesh.select_mode(type='FACE')
    bpy.ops.mesh.select_all(action='SELECT')


def uvs(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    return [tuple(loop[layer].uv) for face in bm.faces for loop in face.loops]


def set_uvs(obj, fn):
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    for face in bm.faces:
        for loop in face.loops:
            loop[layer].uv = fn(loop[layer].uv.copy(), loop)
    bmesh.update_edit_mesh(obj.data)


def clear_groups():
    while len(s.uv_groups):
        s.uv_groups.remove(0)


def new_group(rect, mode='FIT', name="", orient=True):
    """Adds a group and returns its uid (collection items move in memory when the collection grows)."""
    group = uv_groups.add_group(context, rect, name)
    group.mode, group.margin, group.orient = mode, 0.0, orient
    return group.uid


def g(uid):
    return next(group for group in s.uv_groups if group.uid == uid)


def index(uid):
    return next(i for i, group in enumerate(s.uv_groups) if group.uid == uid)


# ------------------------------------------------------------------ Shift box select (1.14.1 regression)
assert "'XOR'" not in inspect.getsource(interaction.UVW_OT_mouse_select.native_select)
assert "_select_operation(event) != 'TOGGLE'" in inspect.getsource(interaction.UVW_OT_mouse_select.invoke)
print("PASS Shift box select never asks uv.select_box for the XOR mode Blender 5.3 does not have", flush=True)

# ------------------------------------------------------------------ Link Borders: corners don't link
clear_groups()
cells = {}
for row in range(3):
    for column in range(2):
        cells[row, column] = new_group((column * .5, 1 - (row + 1) / 3, (column + 1) * .5, 1 - row / 3))
links = uv_groups.linked_neighbors(s.uv_groups, index(cells[0, 0]), 'R', uv_groups.rect_of(g(cells[0, 0]), margin=False))
assert {s.uv_groups[i].uid for i, _a, _r in links} == {cells[0, 1]}, [(s.uv_groups[i].name, a) for i, a, _r in links]
print("PASS Link Borders links the region across the border, not the ones touching at a corner", flush=True)

# ------------------------------------------------------------------ Pack with Auto Orient stays axis-aligned
clear_groups()
strips = [strip(f"Plank{i}", 4, 1, 4.0, 1.0, location=(i * 3, 0, 0)) for i in range(3)]
edit(*strips)
bpy.ops.uv.unwrap(method='ANGLE_BASED', margin=.02)
pack_group = new_group((.1, .1, .9, .5), 'PACK')
assert group_op('FIT', group=index(pack_group)) == {'FINISHED'}
for obj in strips:
    points = uvs(obj)
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    for edge in bm.edges:
        loop = edge.link_loops[0]
        a, b = loop[layer].uv, loop.link_loop_next[layer].uv
        angle = degrees(atan2(b.y - a.y, b.x - a.x)) % 90
        assert min(angle, 90 - angle) < .5, (obj.name, angle)
    assert all(.1 - 1e-4 <= u <= .9 + 1e-4 and .1 - 1e-4 <= v <= .5 + 1e-4 for u, v in points)
print("PASS Pack with Auto Orient leaves the straightened shells at right angles", flush=True)

# ------------------------------------------------------------------ a refused placement changes nothing
tiny = new_group((.0, .0, .002, .002), 'PACK')
default_margin = s.layout_margin
s.layout_margin = .49  # the packer's spacing leaves the shells no room: the region refuses them
set_uvs(strips[0], lambda uv, loop: Vector((uv.x + .3 * uv.y, uv.y)))  # tilt one shell: orientation would turn it
before = [uvs(obj) for obj in strips]
assert group_op('FIT', group=index(tiny)) == {'CANCELLED'}
assert [uvs(obj) for obj in strips] == before, "a refused Fit turned or moved shells"
s.layout_margin = default_margin
print("PASS a Fit the region refuses leaves every shell exactly as it was", flush=True)

# ------------------------------------------------------------------ Stack refused: the mode stays
bpy.ops.mesh.select_all(action='DESELECT')
for obj in strips:  # members are gone: nothing selected, nothing assigned
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.faces.layers.int.get(uv_groups.LAYER)
    for face in bm.faces:
        face[layer] = 0
    bmesh.update_edit_mesh(obj.data)
assert group_op('STACK', group=index(tiny)) == {'CANCELLED'} and g(tiny).mode == 'PACK'
print("PASS a refused Stack / Layout keeps the group's mode", flush=True)

# ------------------------------------------------------------------ Lay Out All Groups checks every region first
bpy.ops.mesh.select_all(action='SELECT')
good = new_group((0, .5, 1, 1), 'FIT')
assert group_op('FIT', group=index(good)) == {'FINISHED'}
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(strips[2].data)
layer = bm.faces.layers.int.get(uv_groups.LAYER)
for face in bm.faces:
    face[layer] = tiny  # one shell in the group without room
bmesh.update_edit_mesh(strips[2].data)
for obj in strips:
    set_uvs(obj, lambda uv, loop: uv + Vector((2.0, 0.0)))
g(tiny).u_max = g(tiny).u_min  # no size at all
before = [uvs(obj) for obj in strips]
assert group_op('PACK_ALL') == {'CANCELLED'}
assert [uvs(obj) for obj in strips] == before, "Lay Out All Groups moved shells and then refused"
print("PASS Lay Out All Groups refuses before moving anything when a region has no size", flush=True)

# ------------------------------------------------------------------ place(): a flat shell is not blown up
clear_groups()
for obj in strips:
    set_uvs(obj, lambda uv, loop: Vector((uv.x, .5)))  # collapsed to a horizontal line
flat = new_group((0, 0, 1, .25), 'FIT_V')
bpy.ops.mesh.select_all(action='SELECT')
assert group_op('FIT', group=index(flat)) == {'FINISHED'}
for obj in strips:
    assert all(-1e-4 <= u <= 1 + 1e-4 for u, _v in uvs(obj)), max(abs(u) for u, _v in uvs(obj))
print("PASS Trim Height on a flat shell fits its width instead of scaling it a million times", flush=True)

# ------------------------------------------------------------------ Paste: all or nothing, ids kept
clear_groups()
count, uid = len(s.uv_groups), s.uv_group_uid
for text in (json.dumps([{'rect': [0, 0, 1, 1]}, {'rect': [0, 0, "x", 1]}]),
             '[{"rect": [0, 0, NaN, 1]}]', '[{"rect": [0, 0, Infinity, 1]}]'):
    try:
        uv_groups.groups_from_json(context, text)
        raise AssertionError(text)
    except ValueError:
        pass
    assert len(s.uv_groups) == count and s.uv_group_uid == uid, text
assert uv_groups.groups_from_json(context, json.dumps([{'uid': 41, 'name': "Trim A", 'rect': [0, 0, 1, .5]},
                                                       {'uid': 7, 'name': "Trim B", 'rect': [0, .5, 1, 1]}])) == 2
assert [group.uid for group in s.uv_groups] == [41, 7]
assert group_op('ADD') == {'FINISHED'} and s.uv_groups[-1].uid == 42
uv_groups.groups_from_json(context, json.dumps([{'uid': 41, 'rect': [0, 0, 1, 1]}]))
assert s.uv_groups[-1].uid not in {41, 7, 42}
assert json.loads(uv_groups.groups_to_json(context))[0]['uid'] == 41
print("PASS Paste adds all groups or none, rejects NaN/Infinity, and keeps the membership ids it can", flush=True)

# ------------------------------------------------------------------ Unfold to Group with pinned UVs
clear_groups()
sheet = strip("Sheet", 3, 2, 3.0, 2.0, location=(0, 8, 0))
edit(sheet)
bpy.ops.uv.unwrap(method='ANGLE_BASED', margin=.02)
bm = bmesh.from_edit_mesh(sheet.data)
layer = bm.loops.layers.uv.active
bm.faces.ensure_lookup_table()
picked = {0, 1}
for face in bm.faces:
    face.select_set(face.index in picked)
    for loop in face.loops:
        loop[layer].pin_uv = face.index in picked
bmesh.update_edit_mesh(sheet.data)
target = new_group((.5, .5, 1, 1), 'FIT')
assert group_op('UNFOLD', group=index(target)) == {'FINISHED'}
bm = bmesh.from_edit_mesh(sheet.data)
tags = bm.faces.layers.int.get(uv_groups.LAYER)
layer = bm.loops.layers.uv.active
assert {face.index for face in bm.faces if face[tags] == target} == picked
assert all(loop[layer].pin_uv == (face.index in picked) for face in bm.faces for loop in face.loops), "pins lost"
print("PASS Unfold to Group with pinned UVs unfolds the picked faces only and keeps their pins", flush=True)

# ------------------------------------------------------------------ Unfold refused by the region: nothing changes
nowhere = new_group((.0, .0, .002, .002), 'PACK')
s.layout_margin = .49
edit(*strips)  # three objects: three shells the packer has to fit
before_uvs = [uvs(obj) for obj in strips]
before_seams = [[e.seam for e in bmesh.from_edit_mesh(obj.data).edges] for obj in strips]
assert group_op('UNFOLD', group=index(nowhere)) == {'CANCELLED'}
assert [uvs(obj) for obj in strips] == before_uvs, "a refused Unfold to Group left the faces unwrapped"
assert [[e.seam for e in bmesh.from_edit_mesh(obj.data).edges] for obj in strips] == before_seams, "seams left"
s.layout_margin = default_margin
print("PASS a refused Unfold to Group puts the UVs and seams back", flush=True)

# ------------------------------------------------------------------ Edit Region: refit only what moved
rect = (0.1, 0.2, 0.3, 0.4)
assert not uv_groups.rect_changed(rect, tuple(rect))
assert uv_groups.rect_changed(rect, (0.1, 0.2, 0.3, 0.41))
print("PASS Edit Region refits only regions whose rectangle changed", flush=True)

print("ALL REVIEW FIXES PASS", flush=True)

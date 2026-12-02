"""Headless: Ctrl+Z / Ctrl+Shift+Z in Edit Mode undo and redo the UV groups together with the UVs.

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_uv_groups_undo.py
"""
from pathlib import Path
import sys

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import uv_groups
from uv_workbench.topology import window_region

uv_workbench.register()
context = bpy.context
scene = context.scene
s = scene.uv_workbench
tools = scene.tool_settings
area = next(a for a in context.screen.areas if a.type == 'DOPESHEET_EDITOR')
area.ui_type = 'UV'
region = window_region(area)


def override():
    return context.temp_override(area=area, region=region)


def step(result, name):
    """In the UI Blender pushes an undo step after each operator; from a background script it doesn't."""
    if result == {'FINISHED'}:
        bpy.ops.ed.undo_push(message=name)
    return result


def group_op(action, **props):
    with override():
        return step(bpy.ops.uv_workbench.uv_group(action=action, **props), action)


def undo():
    with override():
        assert bpy.ops.ed.undo() == {'FINISHED'}


def redo():
    with override():
        assert bpy.ops.ed.redo() == {'FINISHED'}


def layout():
    return [(g.uid, g.name, round(g.u_min, 5), round(g.v_min, 5), round(g.u_max, 5), round(g.v_max, 5), g.mode,
             g.anchor) for g in s.uv_groups]


def uvs(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    return [tuple(round(c, 5) for c in loop[layer].uv) for face in bm.faces for loop in face.loops]


cube = bpy.data.objects['Cube']
context.view_layer.objects.active = cube
cube.select_set(True)
bpy.ops.object.mode_set(mode='EDIT')
tools.use_uv_select_sync = True
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.ed.undo_push(message="start")

# ------------------------------------------------------------------ add / undo / redo
assert layout() == []
assert group_op('ADD') == {'FINISHED'}
one = layout()
assert len(one) == 1
undo()
assert layout() == [], layout()
redo()
assert layout() == one, layout()
print("PASS New UV Group: Ctrl+Z removes it, Ctrl+Shift+Z brings it back with the same id", flush=True)

# ------------------------------------------------------------------ split into grid, then remove
s.uv_groups[0].u_min, s.uv_groups[0].v_min, s.uv_groups[0].u_max, s.uv_groups[0].v_max = 0, 0, 1, 1
bpy.ops.ed.undo_push(message="typed region")
whole = layout()
with override():
    assert step(bpy.ops.uv_workbench.uv_group('EXEC_DEFAULT', action='GRID', rows=3, columns=1), "grid") == {'FINISHED'}
grid = layout()
assert len(grid) == 3
s.uv_group_index = 1
assert group_op('REMOVE') == {'FINISHED'}
assert len(layout()) == 2
undo()
assert layout() == grid, layout()
undo()
assert layout() == whole, layout()
redo()
redo()
assert len(layout()) == 2 and [g[0] for g in layout()] == [grid[0][0], grid[2][0]], layout()
print("PASS Split into Grid and Remove are undone and redone step by step", flush=True)

# ------------------------------------------------------------------ steps that do not touch the groups
before = layout()
bpy.ops.mesh.select_all(action='SELECT')
step(bpy.ops.transform.translate(value=(0.0, 0.0, 0.5)), "move")
undo()
assert layout() == before, "a mesh-only undo step changed the groups"
s.uv_group_index = 0
uv_before = uvs(cube)
assert group_op('FIT') == {'FINISHED'}
assert uvs(cube) != uv_before
undo()
assert uvs(cube) == uv_before and layout() == before, "Fit to Group: UVs or groups not restored"
print("PASS a mesh edit or a Fit leaves the groups alone on Ctrl+Z, and Fit's UVs come back", flush=True)

# ------------------------------------------------------------------ Place on (anchor) and Stack's mode
with override():
    assert step(bpy.ops.uv_workbench.uv_group_anchor(anchor=0), "anchor") == {'FINISHED'}
assert s.uv_groups[0].anchor == 0
undo()
assert layout() == before, layout()
assert group_op('STACK', group=0) == {'FINISHED'} and s.uv_groups[0].mode == 'STACK'
undo()
assert layout() == before and uvs(cube) == uv_before, "Stack: the mode or the UVs were not restored"
print("PASS Place on and Stack (mode and UVs) are undone in Edit Mode", flush=True)

# ------------------------------------------------------------------ leaving and entering Edit Mode
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.ed.undo_push(message="back in edit mode")
kept = layout()
assert group_op('ADD') == {'FINISHED'} and len(layout()) == len(kept) + 1
undo()
assert layout() == kept, layout()
attributes = {a.name for a in cube.data.attributes}
bpy.ops.object.mode_set(mode='OBJECT')
assert uv_groups.STATE_LAYER in {a.name for a in cube.data.attributes}
assert uv_groups.STATE_LAYER.startswith(".")  # hidden from the attribute list in the UI
print("PASS the stamp survives leaving Edit Mode as a hidden attribute; undo works in a new session", flush=True)

uv_workbench.unregister()
assert uv_groups.after_undo not in bpy.app.handlers.undo_post
print("ALL UV GROUP UNDO TESTS PASS", flush=True)

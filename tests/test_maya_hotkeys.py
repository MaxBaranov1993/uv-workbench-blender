"""Maya hotkeys: registered, Blender's G/R/S/E/A untouched, every action works.

Run with: Blender --background --factory-startup --python-exit-code 1 --python tests/test_maya_hotkeys.py
"""

from pathlib import Path
import json
import sys

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import maya_keys
from uv_workbench.topology import window_region


def items_for(keymap_name):
    km = bpy.context.window_manager.keyconfigs.addon.keymaps.get(keymap_name)
    return list(km.keymap_items) if km else []


def describe(item):
    mods = [m for m in ('ctrl', 'shift', 'alt', 'oskey') if getattr(item, m)]
    return f"{'+'.join(mods + [item.type])}:{item.value}"


def run():
    bpy.context.preferences.inputs.use_emulate_numpad = True
    uv_workbench.register()
    context = bpy.context
    failures = []

    # 1. Kept Blender keys are not bound by the add-on without modifiers.
    for name in ("3D View", "Object Mode", "Mesh", "UV Editor"):
        for item in items_for(name):
            plain = not (item.ctrl or item.shift or item.alt or item.oskey)
            if plain and item.type in {'G', 'R', 'S', 'E', 'A'} and item.value == 'PRESS':
                failures.append(f"{name}: {item.type} is overridden by {item.idname}")
    print("CHECKED kept keys G R S E A (L picks the whole piece)", flush=True)

    # 2. Expected Maya bindings exist.
    expected = {
        "Object Mode": ["alt+LEFTMOUSE:PRESS", "alt+MIDDLEMOUSE:PRESS", "alt+RIGHTMOUSE:PRESS", "Z:PRESS",
                        "shift+Z:PRESS", "Q:PRESS", "W:PRESS", "F8:PRESS", "F9:PRESS", "F10:PRESS", "F11:PRESS",
                        "F12:PRESS", "NUMPAD_4:PRESS", "FIVE:PRESS", "ctrl+G:PRESS", "P:PRESS", "shift+P:PRESS",
                        "ctrl+H:PRESS", "alt+H:PRESS", "X:PRESS", "V:PRESS", "D:PRESS",
                        "B:PRESS", "ctrl+D:PRESS", "SPACE:PRESS", "shift+I:PRESS", "F:PRESS", "shift+F:PRESS"],
        "Mesh": ["LEFTMOUSE:DOUBLE_CLICK", "shift+LEFTMOUSE:DOUBLE_CLICK", "L:PRESS", "shift+L:PRESS", "ctrl+L:PRESS",
                 "shift+PERIOD:PRESS", "shift+COMMA:PRESS", "ctrl+E:PRESS",
                 "DEL:PRESS", "ctrl+DEL:PRESS", "alt+LEFTMOUSE:PRESS"],
        "UV Editor": ["alt+MIDDLEMOUSE:PRESS", "alt+RIGHTMOUSE:PRESS", "ctrl+L:PRESS", "ctrl+shift+X:PRESS",
                      "HOME:PRESS", "Z:PRESS", "W:PRESS"],
    }
    for name, keys in expected.items():
        have = {describe(i) for i in items_for(name)}
        for key in keys:
            if key not in have:
                failures.append(f"{name}: missing {key}")
    print("CHECKED expected bindings", flush=True)

    # 3. Alt+LMB in edit mode must orbit (the add-on item comes before Blender's loop select).
    mesh_items = items_for("Mesh")
    first_alt_lmb = next(i for i in mesh_items if i.type == 'LEFTMOUSE' and i.alt and not i.ctrl and not i.shift)
    if json.loads(first_alt_lmb.properties.props) != {} or first_alt_lmb.properties.op != 'view3d.rotate':
        failures.append("Mesh: Alt+LMB is not orbit")

    # 4. Actions do what Maya does.
    view = next(a for a in context.screen.areas if a.type == 'VIEW_3D')
    with context.temp_override(area=view, region=window_region(view)):
        cube = context.active_object
        cube.select_set(True)

        def act(action, **kw):
            return bpy.ops.uv_workbench.maya_key('EXEC_DEFAULT', action=action, **kw)

        act('SMOOTH_3')
        preview = cube.modifiers.get(maya_keys.SMOOTH_MODIFIER)
        assert preview and not preview.show_render and not cube.show_wire
        act('SMOOTH_2')
        assert cube.show_wire
        act('SMOOTH_1')
        assert maya_keys.SMOOTH_MODIFIER not in cube.modifiers and not cube.show_wire
        existing = cube.modifiers.new(maya_keys.SMOOTH_MODIFIER, 'SUBSURF')
        cube.show_wire = True
        act('SMOOTH_3')
        generated = next(m for m in cube.modifiers if m != existing)
        generated.name = 'Renamed preview'
        act('SMOOTH_1')
        assert list(cube.modifiers) == [existing] and existing.show_render and cube.show_wire
        cube.modifiers.remove(existing)
        cube.show_wire = False
        print("PASS 1/2/3 viewport preview, modifier ownership and original wireframe", flush=True)

        shade = view.spaces.active.shading
        for action, expect in (('WIRE', ('WIREFRAME', None)), ('SHADED', ('SOLID', 'MATERIAL')),
                               ('TEXTURED', ('SOLID', 'TEXTURE')), ('LIGHTS', ('MATERIAL', None))):
            act(action)
            assert shade.type == expect[0] and (expect[1] is None or shade.color_type == expect[1]), action
        act('SHADED')
        print("PASS 4/5/6/7 display modes", flush=True)

        tools = context.tool_settings
        before = (tools.use_snap, set(tools.snap_elements), tools.use_snap_grid_absolute,
                  tools.use_snap_uv, set(tools.snap_uv_element), tools.use_transform_data_origin)
        held = maya_keys.HeldKeys(context.scene)
        held.release('D')
        held.press('X')
        assert tools.snap_elements == {'INCREMENT'} and tools.use_snap_grid_absolute
        held.press('C')
        assert tools.snap_elements == {'EDGE'}
        held.press('V', uv=True)
        assert tools.snap_uv_element == {'VERTEX'}
        held.release('C')
        assert tools.snap_elements == {'INCREMENT'}
        held.press('D')
        assert tools.use_transform_data_origin
        held.restore()
        assert (tools.use_snap, set(tools.snap_elements), tools.use_snap_grid_absolute,
                tools.use_snap_uv, set(tools.snap_uv_element), tools.use_transform_data_origin) == before
        print("PASS stacked X / C / V snapping, independent UV snapping and D restore", flush=True)

        act('SOFT')
        assert tools.use_proportional_edit_objects
        act('SOFT')
        print("PASS hold D pivot, B soft selection", flush=True)

        bpy.ops.mesh.primitive_uv_sphere_add(location=(3, 0, 0))
        sphere = context.active_object
        cube.select_set(True)
        act('GROUP')
        group = context.active_object
        assert group.type == 'EMPTY' and cube.parent == group and sphere.parent == group
        assert abs(sphere.matrix_world.translation.x - 3) < 1e-6, "grouping must keep world position"
        print("PASS Ctrl+G group keeps world transforms", flush=True)

        bpy.ops.object.select_all(action='DESELECT')
        context.view_layer.objects.active = cube
        cube.select_set(True)
        act('F8')
        assert context.mode == 'EDIT_MESH'
        act('MODE_EDGE')
        assert tuple(tools.mesh_select_mode) == (False, True, False)
        act('MODE_FACE')
        assert tuple(tools.mesh_select_mode) == (False, False, True)
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.mesh.select_all(action='SELECT')
        faces = len(cube.data.polygons)
        act('DELETE')
        bpy.ops.object.mode_set(mode='OBJECT')
        assert len(cube.data.polygons) == 0, "Delete in face mode removes faces"
        print("PASS F8 / F10 / F11 modes and Delete", flush=True)

    for failure in failures:
        print("FAIL", failure, flush=True)
    print(f"FAILURES {len(failures)}", flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    run()

"""Check hold, UV toggle and viewport shortcuts in an isolated Blender window.

Blender --factory-startup --enable-event-simulate --python tests/gui_hotkey_regressions.py
"""
import os
from pathlib import Path
import sys
import traceback

import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import marking, topology

checks = 0


def window():
    return bpy.context.window_manager.windows[0]


def area(kind):
    return next(a for a in window().screen.areas if a.type == kind)


def emit(key, value, where, point=None, **mods):
    region = topology.window_region(where)
    x, y = point if point is not None else (region.width // 2, region.height // 2)
    win = window()
    win.event_simulate('MOUSEMOVE', 'NOTHING', x=region.x + x, y=region.y + y)
    win.event_simulate(key, value, x=region.x + x, y=region.y + y, **mods)


def tap(key, where, **mods):
    emit(key, 'PRESS', where, **mods)
    emit(key, 'RELEASE', where, **mods)


def check(label, passed):
    global checks
    assert passed, label
    checks += 1
    print("PASS", label, flush=True)


def steps():
    uv_workbench.register()
    ctx = bpy.context
    scene, tools = ctx.scene, ctx.tool_settings
    settings = scene.uv_workbench
    view, properties = area('VIEW_3D'), area('PROPERTIES')
    cube = ctx.active_object
    tools.use_snap = False
    tools.snap_elements = {'FACE'}
    tools.use_snap_grid_absolute = False
    tools.use_transform_data_origin = False
    yield lambda: tap('ESC', view)  # Close the factory startup splash.
    yield lambda: emit('X', 'PRESS', view)
    yield lambda: check("X grid", tools.use_snap and tools.snap_elements == {'INCREMENT'})
    yield lambda: tap('G', view)
    yield lambda: check("G can start a native transform while X is held",
                        any(op.bl_idname == 'TRANSFORM_OT_translate' for op in window().modal_operators))
    yield lambda: emit('X', 'RELEASE', view)
    yield lambda: check("release X during G restores snap", not tools.use_snap and tools.snap_elements == {'FACE'})
    yield lambda: tap('ESC', view)
    yield lambda: emit('X', 'PRESS', view)
    yield lambda: emit('C', 'PRESS', view)
    yield lambda: check("C takes priority", tools.snap_elements == {'EDGE'})
    yield lambda: emit('C', 'RELEASE', properties)
    yield lambda: check("release in Properties restores still-held X", tools.snap_elements == {'INCREMENT'})
    yield lambda: emit('X', 'RELEASE', properties)
    yield lambda: check("release in Properties restores the original snap",
                        not tools.use_snap and tools.snap_elements == {'FACE'} and not tools.use_snap_grid_absolute)
    yield lambda: emit('D', 'PRESS', view)
    yield lambda: check("D enables origin editing", tools.use_transform_data_origin)
    yield lambda: setattr(settings, 'keyboard_profile', 'WORKBENCH')
    yield lambda: check("switching to UV Workbench Only restores held D", not tools.use_transform_data_origin)
    yield lambda: emit('D', 'RELEASE', properties)
    yield lambda: setattr(settings, 'keyboard_profile', 'HYBRID')
    yield lambda: setattr(tools, 'use_transform_data_origin', True)
    yield lambda: emit('D', 'RELEASE', view)
    yield lambda: check("unmatched D release preserves pre-existing origin editing", tools.use_transform_data_origin)
    yield lambda: setattr(tools, 'use_transform_data_origin', False)

    def set_stale_target():
        with ctx.temp_override(area=view, region=topology.window_region(view)):
            marking._TARGETS[marking.target_key(ctx)] = 'Camera', (0, 0)
    yield set_stale_target
    yield lambda: tap('A', view, ctrl=True)
    yield lambda: check("Ctrl+A uses the active object, ignoring the last menu target",
                        ctx.active_object == cube and properties.spaces.active.context == 'OBJECT')
    yield lambda: setattr(properties, 'type', 'CONSOLE')
    yield lambda: tap('A', view, ctrl=True)
    yield lambda: check("Ctrl+A leaves a view without Properties intact", view.type == 'VIEW_3D')

    def hit_object_for_shell():
        region = topology.window_region(view)
        point = location_3d_to_region_2d(region, view.spaces.active.region_3d, Vector((0, 0, 0)))
        point = tuple(map(round, point))
        emit('F12', 'PRESS', view, point, alt=True)
        emit('F12', 'RELEASE', view, point, alt=True)
    yield hit_object_for_shell
    yield lambda: check("Alt+F12 enters shell mode and selects the shell under the current cursor",
                        ctx.mode == 'EDIT_MESH' and settings.marking_component == 'SHELL'
                        and cube.data.total_face_sel > 0)

    uv = area('DOPESHEET_EDITOR')
    yield lambda: setattr(uv, 'ui_type', 'UV')

    def select_faces_without_uv_selection():
        tools.use_uv_select_island = False
        tools.use_uv_select_sync = False
        tools.mesh_select_mode = (False, False, True)
        tools.uv_select_mode = 'FACE'
        with ctx.temp_override(area=view, region=topology.window_region(view)):
            bpy.ops.mesh.select_all(action='SELECT')
            for mesh in topology.meshes(ctx):
                mesh.write_selection('VERTEX', set())
    yield select_faces_without_uv_selection
    yield lambda: tap('F12', view, ctrl=True)

    def check_uv_conversion():
        with ctx.temp_override(area=uv, region=topology.window_region(uv)):
            mesh, = topology.meshes(ctx)
            check("Ctrl+F12 converts 3D selected faces to UV corners with Sync off",
                  tools.uv_select_mode == 'VERTEX' and mesh.selected('VERTEX') == set(mesh.nodes))
    yield check_uv_conversion
    yield lambda: setattr(settings, 'keyboard_profile', 'WORKBENCH')
    yield lambda: tap('F10', uv)
    yield lambda: check("F10 is handed back in UV Workbench Only", tools.uv_select_mode == 'VERTEX')
    yield lambda: setattr(settings, 'keyboard_profile', 'HYBRID')
    yield lambda: tap('F10', uv)
    yield lambda: check("F10 switches to UV edge mode in Maya Hybrid", tools.uv_select_mode == 'EDGE')

    print(f"RESULT {checks}/{checks}", flush=True)
    bpy.ops.wm.quit_blender()


sequence = steps()


def tick():
    try:
        next(sequence)()
        return .22
    except StopIteration:
        return None
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)  # Raising inside a Blender timer does not set the process exit code.


bpy.app.timers.register(tick, first_interval=1.0)

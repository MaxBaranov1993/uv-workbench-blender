"""Exercise Maya-style D with real UV Editor keyboard and mouse events."""

from math import pi
import os
from pathlib import Path
import sys
import traceback

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import command, interaction, topology


def window():
    return bpy.context.window_manager.windows[0]


def emit(area, key, value, point=None):
    region = topology.window_region(area)
    x, y = point if point is not None else (region.width // 3, region.height // 2)
    window().event_simulate(key, value, x=region.x + x, y=region.y + y)


def close(a, b):
    return all(abs(x - y) < 1e-6 for x, y in zip(a, b))


def snapshot():
    mesh = bmesh.from_edit_mesh(bpy.context.edit_object.data)
    layer = mesh.loops.layers.uv.active
    return [(tuple(loop[layer].uv), loop.uv_select_vert) for face in mesh.faces for loop in face.loops]


def steps():
    uv_workbench.register()
    ctx = bpy.context
    settings = ctx.scene.uv_workbench
    area = next(a for a in window().screen.areas if a.type == 'VIEW_3D')
    properties = next(a for a in window().screen.areas if a.type == 'PROPERTIES')
    yield lambda: emit(area, 'ESC', 'PRESS')

    def switch_to_uv():
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        area.ui_type = 'UV'
    yield switch_to_uv
    region = topology.window_region(area)

    def select_uvs():
        with ctx.temp_override(area=area, region=region):
            ctx.tool_settings.use_uv_select_sync = False
            topology.set_mode(ctx, 'VERTEX')
            mesh, = topology.meshes(ctx)
            mesh.write_selection('VERTEX', mesh.nodes)
    yield select_uvs
    assert any(selected for _, selected in snapshot())
    start = region.width // 4, region.height // 2
    target = start[0] + 80, start[1] + 40
    other = start[0] - 60, start[1] - 55
    initial_origin = tuple(settings.origin_uv)
    initial = snapshot()
    assert settings.d_point_target == 'BOTH', "D moves the anchor and the origin together by default"
    settings.d_point_target = 'ANCHOR'

    yield lambda: emit(area, 'D', 'PRESS', start)
    assert interaction._POINT_EDITS
    yield lambda: emit(area, 'D', 'RELEASE', start)
    assert not settings.pivot_manual and not interaction._POINT_EDITS
    print("PASS D tap leaves the points and tool state intact", flush=True)

    yield lambda: emit(area, 'D', 'PRESS', start)
    yield lambda: emit(area, 'LEFTMOUSE', 'PRESS', start)
    yield lambda: emit(area, 'MOUSEMOVE', 'NOTHING', target)
    yield lambda: emit(area, 'LEFTMOUSE', 'RELEASE', target)
    assert snapshot() == initial, "D must not move or reselect UVs"
    yield lambda: emit(properties, 'D', 'RELEASE')
    expected_anchor = region.view2d.region_to_view(*target)
    assert settings.custom_anchor_active and settings.pivot_manual
    assert close(settings.pivot_uv, expected_anchor) and close(settings.custom_anchor_uv, expected_anchor)
    assert close(area.spaces.active.cursor_location, expected_anchor) and area.spaces.active.pivot_point == 'CURSOR'
    assert close(settings.origin_uv, initial_origin) and not interaction._POINT_EDITS
    print("PASS default D places Anchor Point and native cursor pivot, even when released over Properties", flush=True)

    settings.d_point_target = 'ORIGIN'
    yield lambda: emit(area, 'D', 'PRESS', start)
    yield lambda: emit(area, 'LEFTMOUSE', 'PRESS', start)
    yield lambda: emit(area, 'MOUSEMOVE', 'NOTHING', other)
    yield lambda: emit(area, 'D', 'RELEASE', other)
    yield lambda: emit(area, 'LEFTMOUSE', 'RELEASE', other)
    expected_origin = region.view2d.region_to_view(*other)
    assert close(settings.origin_uv, expected_origin) and close(settings.pivot_uv, expected_anchor)
    assert snapshot() == initial and not interaction._POINT_EDITS
    print("PASS Origin mode commits during a drag and preserves Anchor, UV coordinates and selection", flush=True)

    yield lambda: emit(area, 'D', 'PRESS', start)
    yield lambda: emit(area, 'LEFTMOUSE', 'PRESS', start)
    yield lambda: emit(area, 'MOUSEMOVE', 'NOTHING', target)
    yield lambda: emit(area, 'ESC', 'PRESS', target)
    yield lambda: emit(area, 'LEFTMOUSE', 'RELEASE', target)
    yield lambda: emit(area, 'D', 'RELEASE', target)
    assert close(settings.origin_uv, expected_origin) and not interaction._POINT_EDITS
    assert not ctx.window_manager.uv_workbench_tool_running
    print("PASS Escape discards the preview and releases the tool", flush=True)

    settings.d_point_target = 'BOTH'
    yield lambda: emit(area, 'D', 'PRESS', start)
    yield lambda: emit(area, 'LEFTMOUSE', 'PRESS', start)
    yield lambda: emit(area, 'MOUSEMOVE', 'NOTHING', other)
    yield lambda: emit(area, 'LEFTMOUSE', 'RELEASE', other)
    yield lambda: emit(area, 'D', 'RELEASE', other)
    both = region.view2d.region_to_view(*other)
    assert close(settings.origin_uv, both) and close(settings.pivot_uv, both) and settings.custom_anchor_active
    assert close(area.spaces.active.cursor_location, both) and area.spaces.active.pivot_point == 'CURSOR'
    assert snapshot() == initial and not interaction._POINT_EDITS
    print("PASS D in Anchor + Origin mode (the default) places both on the same point", flush=True)
    settings.d_point_target = 'ANCHOR'
    yield lambda: emit(area, 'D', 'PRESS', start)
    yield lambda: emit(area, 'LEFTMOUSE', 'PRESS', start)
    yield lambda: emit(area, 'MOUSEMOVE', 'NOTHING', target)
    yield lambda: emit(area, 'LEFTMOUSE', 'RELEASE', target)
    yield lambda: emit(area, 'D', 'RELEASE', target)
    settings.origin_uv = expected_origin

    def rotate_around_d_anchor():
        with ctx.temp_override(area=area, region=region):
            before = [Vector(uv) for uv, selected in snapshot() if selected]
            assert before, "The fixture must have selected UVs"
            assert bpy.ops.transform.rotate('EXEC_DEFAULT', value=pi / 2, orient_axis='Z') == {'FINISHED'}
            after = [Vector(uv) for uv, selected in snapshot() if selected]
            pivot = Vector(expected_anchor)
            assert len(after) == len(before) and any((a - b).length > 1e-4 for a, b in zip(before, after))
            assert all(abs((a - pivot).length - (b - pivot).length) < 1e-5 for a, b in zip(before, after))
    yield rotate_around_d_anchor
    print("PASS native UV rotation uses the D Anchor as its pivot", flush=True)

    def use_custom_anchor():
        with ctx.temp_override(area=area, region=region):
            command.run(ctx, 'ORIGIN_ANCHOR')
            assert close(settings.origin_uv, expected_anchor)
            command.run(ctx, 'PIVOT_RESET')
            assert not settings.custom_anchor_active and not settings.pivot_manual
    yield use_custom_anchor
    print("PASS From Anchor uses the D point, Reset clears it", flush=True)

    settings.keyboard_profile = 'WORKBENCH'
    yield lambda: emit(area, 'D', 'PRESS', start)
    assert not interaction._POINT_EDITS
    yield lambda: emit(area, 'D', 'RELEASE', start)
    print("PASS Workbench Only gives D back to Blender", flush=True)
    print("RESULT hold D passed", flush=True)
    bpy.ops.wm.quit_blender()


sequence = steps()


def tick():
    try:
        next(sequence)()
        return .28
    except StopIteration:
        return None
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=2.0)

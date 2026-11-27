"""Smoke-test every UV Toolkit command in every selection mode.

Run with: Blender --background --factory-startup --python-exit-code 1 --python tests/test_all_actions.py
"""

from pathlib import Path
import sys
import traceback

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import command
from uv_workbench.topology import meshes, window_region

# Commands that legitimately need a specific selection; a WARNING report is acceptable for them.
SELECTION_DEPENDENT = {
    'SNAP_TOGETHER', 'CONTOUR', 'SEW', 'STITCH', 'CUT', 'LINEAR', 'ORIENT_EDGE', 'TARGET', 'MATCH',
    'SNAP_STACK', 'UNMAPPED', 'STRAIGHTEN', 'DISTRIBUTE', 'MEASURE', 'BEST_PLANE', 'SHELL_GRID',
    'STRAIGHTEN_SHELL',
}
SKIP = {'CLEAR_SETTINGS', 'CHECKER', 'CURVE_RESET', 'PIVOT_EDIT', 'CAMERA'}


def fixture():
    bpy.ops.mesh.primitive_cube_add()
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.mesh.subdivide(number_cuts=1)
    bpy.ops.object.mode_set(mode='OBJECT')
    return bpy.context.active_object


def run():
    uv_workbench.register()
    bpy.context.scene.uv_workbench.mapping_engine = 'BLENDER'
    context = bpy.context
    obj = fixture()
    area = next(a for a in context.screen.areas if a.type == 'DOPESHEET_EDITOR')
    area.ui_type = 'UV'
    region = window_region(area)
    failures = []
    count = 0
    for sync in (False, True):
        for mode in ('MESH_VERTEX', 'VERTEX', 'EDGE', 'FACE', 'ISLAND'):
            for action in sorted(command.ACTION_LABELS):
                if action in SKIP:
                    continue
                for arg in ((0, 1, 2, 3, 4, 5) if action == 'ALIGN' else (0, 1, 2, 3) if action == 'DISTRIBUTE_SHELLS' else (0,)):
                    bpy.ops.object.mode_set(mode='OBJECT')
                    for layer in list(obj.data.uv_layers):
                        obj.data.uv_layers.remove(layer)
                    obj.data.uv_layers.new()
                    context.view_layer.objects.active = obj
                    bpy.ops.object.mode_set(mode='EDIT')
                    with context.temp_override(area=area, region=region):
                        context.tool_settings.use_uv_select_sync = sync
                        bpy.ops.mesh.select_all(action='SELECT')
                        bpy.ops.uv.smart_project()
                        assert bpy.ops.uv_workbench.mode(mode=mode) == {'FINISHED'}
                        data = meshes(context)
                        # Select roughly half of the components so selection-sensitive tools have input.
                        for m in data:
                            items = list(m.items(mode))
                            m.write_selection(mode, items[: max(1, len(items) // 2)])
                        try:
                            result = command.run(context, action, arg, 1.0, 1.0)
                        except ValueError as error:
                            if action not in SELECTION_DEPENDENT:
                                failures.append((sync, mode, action, arg, f"ValueError: {error}"))
                        except Exception:
                            failures.append((sync, mode, action, arg, traceback.format_exc(limit=4)))
                        count += 1
                        for m in meshes(context):
                            for f in m.faces:
                                for l in f.loops:
                                    uv = l[m.layer].uv
                                    if uv.x != uv.x or uv.y != uv.y:
                                        failures.append((sync, mode, action, arg, "NaN UV"))
                                        break
    print(f"RAN {count} command invocations", flush=True)
    for failure in failures:
        print("FAIL", *failure[:4], "\n   ", failure[4].strip().replace("\n", "\n    "), flush=True)
    print(f"FAILURES {len(failures)}", flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    run()

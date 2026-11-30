"""Live: Maya D (pivot) in Object and Edit Mode, Quad Draw keeping the component mode, UV Cut/Sew in the edge menu.

Run: Blender --factory-startup --enable-event-simulate --python tests/gui_pivot_and_modes.py
"""
import os
from pathlib import Path
import sys
import traceback

import bmesh
import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import mm_menus, topology

S = {}


def win():
    return bpy.context.window_manager.windows[0]


def screen(world):
    view = S['view']
    region = topology.window_region(view)
    p = location_3d_to_region_2d(region, view.spaces.active.region_3d, world)
    return round(region.x + p.x), round(region.y + p.y)


def ev(kind, value, world, **mods):
    x, y = screen(world)
    win().event_simulate(kind, value, x=x, y=y, **mods)


def steps():
    uv_workbench.register()
    bpy.context.scene.uv_workbench.keyboard_profile = 'HYBRID'
    yield lambda: win().event_simulate('ESC', 'PRESS', x=400, y=400)
    S['view'] = view = next(a for a in win().screen.areas if a.type == 'VIEW_3D')
    tools = bpy.context.tool_settings
    cube = bpy.data.objects['Cube']
    corner = cube.matrix_world @ Vector((1, -1, 1))
    centre = Vector((0, 0, 0))

    # Object Mode: holding D affects only origins, releasing restores.
    yield lambda: ev('MOUSEMOVE', 'NOTHING', centre)
    yield lambda: ev('D', 'PRESS', centre)
    yield lambda: None
    assert tools.use_transform_data_origin, "D held in Object Mode should affect only origins"
    yield lambda: ev('D', 'RELEASE', centre)
    yield lambda: None
    assert not tools.use_transform_data_origin
    print("PASS Object Mode: hold D affects only origins, release restores", flush=True)

    # Edit Mode: D + click near a vertex puts the pivot (3D cursor) on it and keeps it after release.
    def edit():
        with bpy.context.temp_override(area=view, region=topology.window_region(view)):
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_mode(type='FACE')
            bpy.ops.mesh.select_all(action='SELECT')
        tools.transform_pivot_point = 'MEDIAN_POINT'
        bpy.context.scene.cursor.location = (0, 0, 0)
    yield edit
    yield lambda: None
    near_corner = corner + Vector((-.06, .06, 0))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', near_corner)
    yield lambda: ev('D', 'PRESS', near_corner)
    yield lambda: ev('LEFTMOUSE', 'PRESS', near_corner)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', near_corner)
    yield lambda: ev('D', 'RELEASE', near_corner)
    yield lambda: None
    cursor = bpy.context.scene.cursor.location
    assert (cursor - corner).length < 1e-4, (tuple(cursor), tuple(corner))
    assert tools.transform_pivot_point == 'CURSOR', tools.transform_pivot_point
    print("PASS Edit Mode: D + click snaps the pivot to the vertex and keeps it", flush=True)
    # A short tap of D puts the pivot back on the selection.
    yield lambda: (ev('D', 'PRESS', centre), ev('D', 'RELEASE', centre))  # a quick tap
    yield lambda: None
    assert tools.transform_pivot_point == 'MEDIAN_POINT', tools.transform_pivot_point
    print("PASS Edit Mode: a tap of D resets the pivot to the selection", flush=True)

    # Quad Draw (Poly Build) adds Vertex mode on every action: the guard brings Face mode back.
    def quad_draw():
        with bpy.context.temp_override(area=view, region=topology.window_region(view)):
            bpy.ops.wm.tool_set_by_id(name='builtin.poly_build')
            bpy.ops.mesh.select_mode(type='FACE')
    yield quad_draw
    yield lambda: None
    yield lambda: setattr(tools, 'mesh_select_mode', (True, False, True))  # what polybuild does
    yield lambda: None
    yield lambda: None
    assert tuple(tools.mesh_select_mode) == (False, False, True), tuple(tools.mesh_select_mode)
    print("PASS Quad Draw keeps Face mode (vertex mode added by Poly Build is removed)", flush=True)

    # A real Poly Build action: Ctrl-click next to the cube adds a vertex / face and turns Vertex mode on in C.
    yield lambda: S.__setitem__('verts', len(bmesh.from_edit_mesh(cube.data).verts))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', Vector((1.6, -1, 1)), ctrl=True)
    yield lambda: ev('LEFTMOUSE', 'PRESS', Vector((1.6, -1, 1)), ctrl=True)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', Vector((1.6, -1, 1)), ctrl=True)
    yield lambda: None
    yield lambda: None
    assert len(bmesh.from_edit_mesh(cube.data).verts) > S['verts'], "Poly Build did not add geometry"
    assert tuple(tools.mesh_select_mode) == (False, False, True), tuple(tools.mesh_select_mode)
    print("PASS a real Quad Draw (Poly Build) Ctrl-click adds geometry and leaves Face mode as it was", flush=True)

    def other_tool():
        with bpy.context.temp_override(area=view, region=topology.window_region(view)):
            bpy.ops.wm.tool_set_by_id(name='builtin.select_box')
    yield other_tool
    yield lambda: setattr(tools, 'mesh_select_mode', (True, False, True))  # the user's own choice
    yield lambda: None
    yield lambda: None
    assert tuple(tools.mesh_select_mode) == (True, False, True), tuple(tools.mesh_select_mode)
    print("PASS outside Quad Draw a mixed mode chosen by the user stays", flush=True)

    # Edge marking menu offers UV Cut and Sew.
    labels = [i.label for i in mm_menus.edge_tools(bpy.context).linear if i]
    assert {"Cut UVs", "Sew UVs", "Move and Sew UVs", "3D Cut and Sew UV Tool"} <= set(labels), labels
    print("PASS the edge marking menu has Cut UVs, Sew UVs, Move and Sew, and the Cut and Sew tool", flush=True)
    print("RESULT pivot and modes passed", flush=True)
    os._exit(0)


sequence = steps()


def tick():
    try:
        next(sequence)()
        return .4
    except StopIteration:
        return None
    except Exception:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=2.0)

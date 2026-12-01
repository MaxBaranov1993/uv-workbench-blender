"""Live: L and double-click select the whole piece of a combined mesh, ignoring seams.

Run: Blender --factory-startup --enable-event-simulate --python tests/gui_pick_piece.py
event_simulate cannot send DOUBLE_CLICK, so the double-click action is invoked with the pointer over the face.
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
from uv_workbench import topology

S = {}


def win():
    return bpy.context.window_manager.windows[0]


def point_of(world):
    view = S['view']
    region = topology.window_region(view)
    p = location_3d_to_region_2d(region, view.spaces.active.region_3d, world)
    return round(region.x + p.x), round(region.y + p.y)


def move(world):
    x, y = point_of(world)
    win().event_simulate('MOUSEMOVE', 'NOTHING', x=x, y=y)


def press(key, world, **mods):
    x, y = point_of(world)
    win().event_simulate(key, 'PRESS', x=x, y=y, **mods)
    win().event_simulate(key, 'RELEASE', x=x, y=y, **mods)


def selected_faces():
    bm = bmesh.from_edit_mesh(S['obj'].data)
    return {f.index for f in bm.faces if f.select}


def piece(side):
    bm = bmesh.from_edit_mesh(S['obj'].data)
    return {f.index for f in bm.faces if (f.calc_center_median().x < 1.5) == (side == 'A')}


def deselect():
    with bpy.context.temp_override(area=S['view'], region=topology.window_region(S['view'])):
        bpy.ops.mesh.select_all(action='DESELECT')


def double_click(action):
    with bpy.context.temp_override(window=win(), area=S['view'], region=topology.window_region(S['view'])):
        bpy.ops.uv_workbench.maya_key('INVOKE_DEFAULT', action=action)


def steps():
    uv_workbench.register()
    bpy.context.scene.uv_workbench.keyboard_profile = 'HYBRID'
    yield lambda: win().event_simulate('ESC', 'PRESS', x=400, y=400)
    view = S['view'] = next(a for a in win().screen.areas if a.type == 'VIEW_3D')
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    with bpy.context.temp_override(area=view, region=topology.window_region(view)):
        bpy.ops.mesh.primitive_cube_add(location=(0, 0, 0))
        first = bpy.context.object
        bpy.ops.mesh.primitive_cube_add(location=(3, 0, 0))
        first.select_set(True)
        bpy.context.view_layer.objects.active = first
        bpy.ops.object.join()  # one combined mesh with two pieces
        S['obj'] = bpy.context.object
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.mark_seam()  # every edge a seam: Blender's default L stops after one face
        bpy.ops.mesh.select_mode(type='FACE')
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.view3d.view_axis(type='TOP')
        bpy.ops.view3d.view_all()
    yield lambda: None
    top_a, top_b = Vector((0, 0, 1)), Vector((3, 0, 1))
    yield lambda: move(top_a)
    yield lambda: press('L', top_a)
    yield lambda: None
    got = selected_faces()
    assert got == piece('A'), ("L", sorted(got))
    print("PASS L selects the whole piece under the pointer through seams", flush=True)
    yield lambda: press('L', top_a, shift=True)
    yield lambda: None
    assert not selected_faces(), "Shift+L should deselect the piece"
    print("PASS Shift+L deselects the piece", flush=True)
    yield lambda: move(top_b)
    yield lambda: double_click('DOUBLE_CLICK')
    yield lambda: None
    assert selected_faces() == piece('B'), sorted(selected_faces())
    print("PASS double-click on a face selects that piece only", flush=True)
    yield lambda: move(top_a)
    yield lambda: double_click('DOUBLE_CLICK_ADD')
    yield lambda: None
    assert selected_faces() == piece('A') | piece('B')
    print("PASS Shift+double-click adds the other piece", flush=True)
    yield lambda: double_click('DOUBLE_CLICK')
    yield lambda: None
    assert selected_faces() == piece('A')
    print("PASS a plain double-click replaces the selection", flush=True)
    deselect()
    bm = bmesh.from_edit_mesh(S['obj'].data)
    bm.faces.ensure_lookup_table()
    one = next(f for f in bm.faces if f.calc_center_median().z > .9 and f.calc_center_median().x > 1.5)
    one.select_set(True)
    bmesh.update_edit_mesh(S['obj'].data)
    yield lambda: press('L', top_a, ctrl=True)
    yield lambda: None
    assert selected_faces() == piece('B'), sorted(selected_faces())
    print("PASS Ctrl+L grows a selection to whole pieces", flush=True)
    with bpy.context.temp_override(area=view, region=topology.window_region(view)):
        bpy.ops.mesh.select_mode(type='EDGE')
    yield lambda: move(Vector((0, 1, 1)))
    yield lambda: double_click('DOUBLE_CLICK')
    yield lambda: None
    bm = bmesh.from_edit_mesh(S['obj'].data)
    loop = [e for e in bm.edges if e.select]
    assert loop and all((e.verts[0].co.x + e.verts[1].co.x) / 2 < 1.5 for e in loop), len(loop)
    print(f"PASS double-click on an edge still selects a loop ({len(loop)} edges)", flush=True)
    with bpy.context.temp_override(area=view, region=topology.window_region(view)):
        bpy.ops.object.mode_set(mode='OBJECT')
        bpy.data.objects.remove(S['obj'], do_unlink=True)
        data = bpy.data.meshes.new("Rail")
        vertices = [(x, y, 0) for y in (0, 1, 2) for x in range(9)]
        faces = [(y * 9 + x, y * 9 + x + 1, (y + 1) * 9 + x + 1, (y + 1) * 9 + x)
                 for y in range(2) for x in range(8)]
        data.from_pydata(vertices, [], faces)
        obj = S['obj'] = bpy.data.objects.new("Rail", data)
        bpy.context.collection.objects.link(obj)
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_mode(type='FACE')
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.wm.tool_set_by_id(name='builtin.select_box')
        bpy.ops.view3d.view_all()
    yield lambda: None

    first, last = Vector((1.5, .5, 0)), Vector((6.5, .5, 0))
    yield lambda: move(first)
    yield lambda: press('LEFTMOUSE', first)
    yield lambda: None
    assert selected_faces() == {1}, selected_faces()
    yield lambda: move(last)
    yield lambda: double_click('DOUBLE_CLICK_ADD')
    yield lambda: None
    assert selected_faces() == set(range(1, 7)), selected_faces()
    print("PASS Shift+double-click selects the entire interval of faces on one side of a rail", flush=True)
    yield lambda: press('Z', first)
    yield lambda: None
    S['obj'] = bpy.context.edit_object
    assert selected_faces() == {1}, selected_faces()
    print("PASS one Z undoes the path selection", flush=True)

    # The first press of a double-click can already add the destination with some keymaps.
    yield lambda: press('LEFTMOUSE', last, shift=True)
    yield lambda: None
    assert selected_faces() == {1, 6}, selected_faces()
    yield lambda: double_click('DOUBLE_CLICK_ADD')
    yield lambda: None
    assert selected_faces() == set(range(1, 7)), selected_faces()
    print("PASS path selection also works when the first click added the endpoint", flush=True)

    from uv_workbench import selection_path
    with bpy.context.temp_override(area=view, region=topology.window_region(view)):
        bpy.ops.mesh.select_mode(type='VERT')
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(S['obj'].data)
        bm.verts.ensure_lookup_table()
        for index in (1, 6):
            bm.verts[index].select_set(True)
        bmesh.update_edit_mesh(S['obj'].data)
        selection_path.between_selected(bpy.context)
        assert {v.index for v in bm.verts if v.select} == set(range(1, 7))
        bpy.ops.mesh.select_mode(type='EDGE')
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(S['obj'].data)
        rail_edges = {min(v.index for v in e.verts): e for e in bm.edges if all(v.index < 9 for v in e.verts)}
        for index in (1, 6):
            rail_edges[index].select_set(True)
        bmesh.update_edit_mesh(S['obj'].data)
        selection_path.between_selected(bpy.context)
        assert {e for e in bm.edges if e.select} == {rail_edges[i] for i in range(1, 7)}
    print("PASS Select Between fills vertex and edge intervals without a selection history", flush=True)
    print("RESULT pick piece and select between passed", flush=True)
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

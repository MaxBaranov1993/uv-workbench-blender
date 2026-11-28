"""Live Multi-Cut: Ctrl-click loops, Ctrl+wheel several loops, Ctrl+MMB centred loop, point cuts, slice.

Run: Blender --factory-startup --enable-event-simulate --python tests/gui_multi_cut.py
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


def screen(world):
    view = S['view']
    region = topology.window_region(view)
    p = location_3d_to_region_2d(region, view.spaces.active.region_3d, world)
    return round(region.x + p.x), round(region.y + p.y)


def ev(kind, value, world=None, xy=None, **mods):
    x, y = xy if xy is not None else screen(world)
    win().event_simulate(kind, value, x=x, y=y, **mods)


def click(world, button='LEFTMOUSE', **mods):
    ev('MOUSEMOVE', 'NOTHING', world, **mods)
    ev(button, 'PRESS', world, **mods)
    ev(button, 'RELEASE', world, **mods)


def mesh():
    return bmesh.from_edit_mesh(S['obj'].data)


def counts():
    bm = mesh()
    return len(bm.verts), len(bm.edges), len(bm.faces)


def xs_on(y):
    """x positions of vertices on the plane's edge at height y (z = 0 plane in the XY grid)."""
    return sorted(round(v.co.x, 3) for v in mesh().verts if abs(v.co.y - y) < 1e-4)


def near(got, want, tol=.006):
    return len(got) == len(want) and all(abs(a - b) <= tol for a, b in zip(got, want))


def make_plane():
    view = S['view']
    with bpy.context.temp_override(area=view, region=topology.window_region(view)):
        if bpy.context.object and bpy.context.object.mode == 'EDIT':
            bpy.ops.object.mode_set(mode='OBJECT')
        for obj in list(bpy.data.objects):
            bpy.data.objects.remove(obj)
        bpy.ops.mesh.primitive_plane_add(size=2)  # x, y in [-1, 1]
        S['obj'] = bpy.context.object
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.view3d.view_axis(type='TOP')
        bpy.ops.view3d.view_selected() if False else bpy.ops.view3d.view_all()


def start_tool():
    view = S['view']
    ev('MOUSEMOVE', 'NOTHING', Vector((0, 0, 0)))
    with bpy.context.temp_override(window=win(), area=view, region=topology.window_region(view)):
        assert bpy.ops.uv_workbench.multi_cut('INVOKE_DEFAULT') == {'RUNNING_MODAL'}


def steps():
    uv_workbench.register()
    bpy.context.scene.uv_workbench.keyboard_profile = 'HYBRID'
    yield lambda: win().event_simulate('ESC', 'PRESS', x=400, y=400)
    S['view'] = next(a for a in win().screen.areas if a.type == 'VIEW_3D')
    yield make_plane
    yield lambda: None
    yield start_tool
    # 1. Ctrl+LMB on the bottom edge at x = 0.5 (t = 0.75 from x=-1): one loop across the plane.
    yield lambda: click(Vector((.5, -1, 0)), ctrl=True)
    yield lambda: None
    assert counts() == (6, 7, 2), counts()
    assert near(xs_on(-1), [-1.0, .5, 1.0]), xs_on(-1)
    print("PASS Ctrl+LMB inserts an edge loop at the pointer", flush=True)
    # 2. Ctrl+wheel up twice → 3 loops, inserted evenly in the left face.
    yield lambda: ev('MOUSEMOVE', 'NOTHING', Vector((-.2, -1, 0)), ctrl=True)
    yield lambda: ev('WHEELUPMOUSE', 'PRESS', Vector((-.2, -1, 0)), ctrl=True)
    yield lambda: ev('WHEELUPMOUSE', 'PRESS', Vector((-.2, -1, 0)), ctrl=True)
    yield lambda: click(Vector((-.2, -1, 0)), ctrl=True)
    yield lambda: None
    assert near(xs_on(-1), [-1.0, -.625, -.25, .125, .5, 1.0]), xs_on(-1)
    print("PASS Ctrl+wheel sets 3 loops, spaced evenly", flush=True)
    # 3. Ctrl+wheel down twice → back to 1; Ctrl+MMB inserts a centred loop in the right face.
    yield lambda: ev('WHEELDOWNMOUSE', 'PRESS', Vector((.8, -1, 0)), ctrl=True)
    yield lambda: ev('WHEELDOWNMOUSE', 'PRESS', Vector((.8, -1, 0)), ctrl=True)
    yield lambda: click(Vector((.8, -1, 0)), 'MIDDLEMOUSE', ctrl=True)
    yield lambda: None
    assert any(abs(x - .75) < .006 for x in xs_on(-1)), xs_on(-1)
    print("PASS Ctrl+MMB inserts a centred loop", flush=True)
    # 4. Point cut: left edge midpoint (Shift snaps), then right edge midpoint, Enter.
    yield lambda: click(Vector((-1, .1, 0)), shift=True)
    yield lambda: click(Vector((1, -.07, 0)), shift=True)
    yield lambda: ev('RET', 'PRESS', Vector((1, -.07, 0)))
    yield lambda: ev('RET', 'RELEASE', Vector((1, -.07, 0)))
    yield lambda: None
    ys = sorted(round(v.co.y, 3) for v in mesh().verts if abs(abs(v.co.x) - 1) < 1e-4)
    assert ys.count(0.0) == 2, ys
    horizontal = [e for e in mesh().edges if all(abs(v.co.y) < 1e-4 for v in e.verts)]
    assert len(horizontal) == 6, len(horizontal)  # the cut crossed all 6 strips
    print("PASS Shift-snapped points and Enter cut across all faces", flush=True)
    # 5. Backspace removes a dropped point before committing.
    before = counts()
    yield lambda: click(Vector((-.9, -.5, 0)))
    yield lambda: ev('BACK_SPACE', 'PRESS', Vector((-.9, -.5, 0)))
    yield lambda: ev('RET', 'PRESS', Vector((-.9, -.5, 0)))
    yield lambda: None
    assert counts() == before, (counts(), before)
    print("PASS Backspace drops the last point", flush=True)
    # 6. Drag off the mesh: slice along a vertical line at x = -0.8.
    yield lambda: ev('MOUSEMOVE', 'NOTHING', Vector((-.8, 1.25, 0)))
    yield lambda: ev('LEFTMOUSE', 'PRESS', Vector((-.8, 1.25, 0)))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', Vector((-.8, -1.25, 0)))
    yield lambda: ev('LEFTMOUSE', 'RELEASE', Vector((-.8, -1.25, 0)))
    yield lambda: None
    assert any(abs(x + .8) < .01 for x in xs_on(-1)) and any(abs(x + .8) < .01 for x in xs_on(1)), (xs_on(-1), xs_on(1))
    print("PASS dragging off the mesh slices it", flush=True)
    # 7. Undo removes the slice only (one step per action).
    yield lambda: bpy.ops.ed.undo()
    yield lambda: None
    assert not any(abs(x + .8) < .01 for x in xs_on(-1)), xs_on(-1)
    print("PASS each cut is one undo step", flush=True)
    # 8. Clicks and drags in another editor are theirs: no cut, the tool keeps running.
    props = next(a for a in win().screen.areas if a.type == 'PROPERTIES')
    before = counts()

    def in_properties(kind, value, dx=0):
        win().event_simulate(kind, value, x=props.x + props.width // 2 + dx, y=props.y + props.height // 2)
    yield lambda: in_properties('MOUSEMOVE', 'NOTHING')
    yield lambda: in_properties('LEFTMOUSE', 'PRESS')
    yield lambda: in_properties('MOUSEMOVE', 'NOTHING', 120)
    yield lambda: in_properties('LEFTMOUSE', 'RELEASE', 120)
    yield lambda: None
    assert counts() == before, (counts(), before)
    from uv_workbench import multicut
    assert multicut._RUNNING and multicut._RUNNING[0]._alive
    print("PASS a drag in the Properties editor does not slice and the tool keeps running", flush=True)
    # 9. Starting the tool again while it runs does nothing.
    view = S['view']
    with bpy.context.temp_override(window=win(), area=view, region=topology.window_region(view)):
        assert bpy.ops.uv_workbench.multi_cut('INVOKE_DEFAULT') == {'CANCELLED'}
    print("PASS a second start is ignored", flush=True)
    # 10. Perspective, grazing view: Ctrl+LMB puts the loop where the pointer is in 3D.
    for _ in range(3):  # the first Esc may go to the property the drag left active
        if not (multicut._RUNNING and multicut._RUNNING[0]._alive):
            break
        yield lambda: ev('ESC', 'PRESS', Vector((0, 0, 0)))
        yield lambda: ev('ESC', 'RELEASE', Vector((0, 0, 0)))
    assert not multicut._RUNNING, "Esc should leave the tool"
    yield make_plane
    yield lambda: None

    def grazing():
        rv = S['view'].spaces.active.region_3d
        rv.view_perspective = 'PERSP'
        from mathutils import Euler
        rv.view_rotation = Euler((1.25, 0, .5)).to_quaternion()
        rv.view_distance = 3.5
        rv.view_location = (0, 0, 0)
    yield grazing
    yield lambda: None
    yield start_tool
    yield lambda: click(Vector((1, -.5, 0)), ctrl=True)
    yield lambda: None
    on_right = sorted(round(v.co.y, 3) for v in mesh().verts if abs(v.co.x - 1) < 1e-4)
    assert any(abs(y + .5) < .01 for y in on_right), on_right
    print("PASS in perspective the loop goes where the pointer is in 3D", flush=True)
    # 11. Slicing two objects is one undo step.
    yield lambda: ev('ESC', 'PRESS', Vector((0, 0, 0)))
    yield lambda: ev('ESC', 'RELEASE', Vector((0, 0, 0)))

    def two_planes():
        make_plane()
        view = S['view']
        with bpy.context.temp_override(area=view, region=topology.window_region(view)):
            bpy.ops.object.mode_set(mode='OBJECT')
            first = bpy.context.object
            bpy.ops.mesh.primitive_plane_add(size=2, location=(0, 2.5, 0))
            first.select_set(True)
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_all(action='DESELECT')
            bpy.ops.view3d.view_axis(type='TOP')
            bpy.ops.view3d.view_all()
        S['objs'] = list(bpy.context.objects_in_mode_unique_data)
    yield two_planes
    yield lambda: bpy.ops.ed.undo_push(message="Two planes")
    yield lambda: None
    yield start_tool
    yield lambda: ev('MOUSEMOVE', 'NOTHING', Vector((.3, -1.15, 0)))
    yield lambda: ev('LEFTMOUSE', 'PRESS', Vector((.3, -1.15, 0)))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', Vector((.3, 3.65, 0)))
    yield lambda: ev('LEFTMOUSE', 'RELEASE', Vector((.3, 3.65, 0)))
    yield lambda: None
    sliced = [len(bmesh.from_edit_mesh(o.data).faces) for o in S['objs']]
    assert sliced == [2, 2], sliced
    yield lambda: bpy.ops.ed.undo()
    yield lambda: None
    restored = [len(bmesh.from_edit_mesh(o.data).faces) for o in bpy.context.objects_in_mode_unique_data]
    assert restored == [1, 1], restored
    print("PASS slicing two objects is one undo step", flush=True)
    # 12. A cube: Ctrl, Cmd and macOS's Control-click-as-right-click all run the loop around all four faces.
    yield lambda: ev('ESC', 'PRESS', Vector((0, 0, 0)))
    yield lambda: ev('ESC', 'RELEASE', Vector((0, 0, 0)))

    def cube():
        view = S['view']
        with bpy.context.temp_override(area=view, region=topology.window_region(view)):
            bpy.ops.object.mode_set(mode='OBJECT')
            for obj in list(bpy.data.objects):
                bpy.data.objects.remove(obj)
            bpy.ops.mesh.primitive_cube_add()
            S['obj'] = bpy.context.object
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_all(action='SELECT')
            rv = view.spaces.active.region_3d
            from mathutils import Euler
            rv.view_perspective = 'PERSP'
            rv.view_rotation = Euler((1.1, 0, .8)).to_quaternion()
            rv.view_distance, rv.view_location = 8, (0, 0, 0)
    yield cube
    yield lambda: None
    yield start_tool
    expected = [(12, 20, 10), (16, 28, 14), (20, 36, 18)]
    for mods, button, want in (({'ctrl': True}, 'LEFTMOUSE', expected[0]), ({'oskey': True}, 'LEFTMOUSE', expected[1]),
                               ({'ctrl': True}, 'RIGHTMOUSE', expected[2])):
        spot = Vector((1, -.6 + .4 * expected.index(want), 1))  # along the +X / top edge
        yield lambda m=mods, p=spot: ev('MOUSEMOVE', 'NOTHING', p, **m)
        yield lambda m=mods, p=spot, b=button: ev(b, 'PRESS', p, **m)
        yield lambda m=mods, p=spot, b=button: ev(b, 'RELEASE', p, **m)
        yield lambda: None
        assert counts() == want, (mods, button, counts(), want)
    print("PASS on a cube Ctrl, Cmd and Control-click as right click insert a loop around all four faces", flush=True)
    print("RESULT multi-cut passed", flush=True)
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

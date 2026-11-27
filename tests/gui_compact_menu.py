"""Open, scroll, navigate and execute a compact menu in an actual narrow UV Editor."""

import os
from pathlib import Path
import sys
import traceback

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import mm_engine, topology

sessions = []
original_init = mm_engine.Session.__init__


def track_session(self, *args):
    original_init(self, *args)
    sessions.append(self)


mm_engine.Session.__init__ = track_session


def window():
    return bpy.context.window_manager.windows[0]


def event(kind, value, uv, point=None):
    region = topology.window_region(uv)
    x, y = point if point is not None else (region.width / 2, region.height / 2)
    window().event_simulate(kind, value, x=round(region.x + x), y=round(region.y + y))


def click(uv, point, button='LEFTMOUSE'):
    event('MOUSEMOVE', 'NOTHING', uv, point)
    event(button, 'PRESS', uv, point)
    event(button, 'RELEASE', uv, point)


def row(level, label):
    return next((box for item, box in level.rows if item is not None and item.label == label), None)


def center(box):
    return Vector((box.x + box.w / 2, box.y + box.h / 2))


def expect_layout(session):
    level = session.compact_level()
    assert level is not None, "Expected a compact list"
    x0, y0, x1, y1 = session.bounds
    for _, box in level.rows:
        assert x0 <= box.x and box.x + box.w <= x1 + .001
        assert y0 <= box.y + .001 and box.y + box.h <= y1 + .001
    return level


def steps():
    uv_workbench.register()
    ctx = bpy.context
    settings = ctx.scene.uv_workbench
    settings.keyboard_profile = 'WORKBENCH'
    settings.origin_uv = (0, 0)
    screen = window().screen
    view = next(a for a in screen.areas if a.type == 'VIEW_3D')
    yield lambda: click(view, None, 'ESC')

    def split_width():
        with ctx.temp_override(area=view, region=topology.window_region(view)):
            bpy.ops.screen.area_split(direction='VERTICAL', factor=.14)
    yield split_width
    narrow = min((a for a in screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width)

    def split_height():
        with ctx.temp_override(area=narrow, region=topology.window_region(narrow)):
            bpy.ops.screen.area_split(direction='HORIZONTAL', factor=.38)
    yield split_height
    uv = min((a for a in screen.areas if a.type == 'VIEW_3D' and a.width <= narrow.width + 4),
             key=lambda a: a.height)

    def prepare_uv():
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        uv.ui_type = 'UV'
        uv.spaces.active.show_region_ui = False
    yield prepare_uv
    yield lambda: click(uv, None, 'RIGHTMOUSE')
    session = sessions[-1]
    root = expect_layout(session)
    print("PASS profile leaves Workbench menus active", flush=True)
    print("PASS automatic compact list", uv.width, uv.height, flush=True)
    assert root.page_size < len(root.items)
    while row(root, "Origin") is None:
        offset = root.offset
        yield lambda: event('WHEELDOWNMOUSE', 'PRESS', uv, center(root.list_box))
        assert root.offset > offset, "Scrolled to the end without reaching Origin"
    print("PASS mouse wheel reaches hidden commands", flush=True)
    yield lambda: click(uv, center(row(root, "Origin")))
    child = expect_layout(session)
    assert child is not root and row(child, "Back") is not None
    yield lambda: click(uv, center(row(child, "Back")))
    assert session.compact_level() is root and row(root, "Origin") is not None
    print("PASS submenus and Back preserve the parent scroll position", flush=True)
    yield lambda: click(uv, center(row(root, "Origin")))
    child = expect_layout(session)
    while row(child, "Origin to Tile Center") is None:
        offset = child.offset
        yield lambda: event('WHEELDOWNMOUSE', 'PRESS', uv, center(child.list_box))
        assert child.offset > offset
    yield lambda: click(uv, center(row(child, "Origin to Tile Center")))
    assert tuple(settings.origin_uv) == (.5, .5), settings.origin_uv[:]
    assert not window().modal_operators
    print("PASS compact menu executes the original UV command", flush=True)
    def uv_coordinates():
        mesh = bmesh.from_edit_mesh(ctx.edit_object.data)
        layer = mesh.loops.layers.uv.active
        return sorted(tuple(loop[layer].uv) for face in mesh.faces for loop in face.loops)

    def select_uvs():
        with ctx.temp_override(area=uv, region=topology.window_region(uv)):
            bpy.ops.uv.select_all(action='SELECT')

    def find_row(level, label):
        while row(level, label) is None:
            offset = level.offset
            yield lambda: event('WHEELDOWNMOUSE', 'PRESS', uv, center(level.list_box))
            assert level.offset > offset, label
        yield lambda: click(uv, center(row(level, label)))

    yield select_uvs
    assert not uv.spaces.active.show_region_ui, "An automatic sidebar would cover the narrow UV canvas"
    before = uv_coordinates()
    previous_sessions = len(sessions)
    yield lambda: click(uv, None, 'RIGHTMOUSE')
    assert len(sessions) == previous_sessions + 1, "The second right-click must open a fresh menu"
    move_session = sessions[-1]
    yield from find_row(move_session.compact_level(), "Origin")
    yield from find_row(move_session.compact_level(), "Move to Origin")
    yield from find_row(move_session.compact_level(), "Right → Origin")
    moved = uv_coordinates()
    assert moved != before, "Move to Origin did not change the UVs"
    yield lambda: click(uv, None, 'Z')
    assert uv_coordinates() == moved, "The Workbench Only profile should hand Z back to Blender"
    ctx.scene.uv_workbench.keyboard_profile = 'HYBRID'
    yield lambda: click(uv, None, 'Z')
    assert uv_coordinates() == before, "Undo must restore the prior UV coordinates"
    print("PASS Workbench Only hands Z back and compact mesh edits undo in one step", flush=True)
    print("RESULT compact GUI passed", flush=True)
    bpy.ops.wm.quit_blender()


sequence = steps()


def tick():
    try:
        next(sequence)()
        return .35
    except StopIteration:
        return None
    except Exception:
        traceback.print_exc()
        sys.stderr.flush()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=2.0)

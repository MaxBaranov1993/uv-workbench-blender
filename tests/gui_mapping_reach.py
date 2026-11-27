"""Run: Blender --factory-startup --enable-event-simulate --python tests/gui_mapping_reach.py -- OUTDIR FACTOR

Live: Shift+RMB tool menu in a narrow 3D View, reach Mapping's cascade pixel by pixel and click."""
import os, sys, traceback
import bpy
from mathutils import Vector

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import mm_engine, topology

OUT = sys.argv[sys.argv.index("--") + 1]
FACTOR = float(sys.argv[sys.argv.index("--") + 2])
sessions = []
orig = mm_engine.Session.__init__


def track(self, *a):
    orig(self, *a)
    sessions.append(self)


mm_engine.Session.__init__ = track
ran = []
orig_exec = mm_engine.MarkingModal.execute_item


def exec_item(self, context, item, option):
    ran.append(item.label)
    return orig_exec(self, context, item, option)


mm_engine.MarkingModal.execute_item = exec_item


def win():
    return bpy.context.window_manager.windows[0]


S = {}


def ev(kind, value, p, **mods):
    r = S['region']
    win().event_simulate(kind, value, x=round(r.x + p.x), y=round(r.y + p.y), **mods)


def row(level, label):
    return next(b for i, b in level.rows if i is not None and i.label == label)


def mid(b, f=.5):
    return Vector((round(b.x + b.w * f), round(b.y + b.h / 2)))


def steps():
    uv_workbench.register()
    yield lambda: win().event_simulate('ESC', 'PRESS', x=400, y=400)
    view = next(a for a in win().screen.areas if a.type == 'VIEW_3D')
    if FACTOR < 1:
        def split():
            with bpy.context.temp_override(area=view, region=topology.window_region(view)):
                bpy.ops.screen.area_split(direction='VERTICAL', factor=FACTOR)
        yield split
        yield lambda: None
    view = min((a for a in win().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width)

    def edit():
        bpy.context.view_layer.objects.active = bpy.data.objects['Cube']
        with bpy.context.temp_override(area=view, region=topology.window_region(view)):
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_mode(type='EDGE')
            bpy.ops.mesh.select_all(action='SELECT')
    yield edit
    S['region'] = topology.window_region(view)
    r = S['region']
    c = Vector((round(r.width * .55), round(r.height * .45)))
    print("area", view.width, view.height, flush=True)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', c)
    yield lambda: ev('RIGHTMOUSE', 'PRESS', c, shift=True)
    yield lambda: ev('RIGHTMOUSE', 'RELEASE', c, shift=True)
    yield lambda: None
    s = sessions[-1]
    root = s.levels[0]
    print("menu", [i.label for i, _ in root.rows if i][-4:], "compact", root.compact, flush=True)
    a = mid(row(root, "Mapping"), .9)
    # Enter Mapping from the side, pixel by pixel
    yield lambda: ev('MOUSEMOVE', 'NOTHING', a + Vector((0, 0)))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', a + Vector((1, 0)))
    yield lambda: None
    assert len(s.levels) == 2, "Mapping cascade did not open"
    child = s.levels[1]
    print("parent list", tuple(round(v) for v in (root.list_box.x, root.list_box.y, root.list_box.w, root.list_box.h)),
          "child", tuple(round(v) for v in (child.list_box.x, child.list_box.y, child.list_box.w, child.list_box.h)), flush=True)
    yield lambda: bpy.ops.screen.screenshot(filepath=f"{OUT}/mapping_open_{FACTOR}.png")
    goal = mid(row(child, "Planar Map X"), .4)
    p = a + Vector((1, 0))
    path = []
    n = int(max(abs(goal.x - p.x), abs(goal.y - p.y)))
    for k in range(1, n + 1):
        q = p.lerp(goal, k / n)
        path.append(Vector((round(q.x), round(q.y))))
    def move_all():
        for q in path:
            ev('MOUSEMOVE', 'NOTHING', q)
    yield move_all
    yield lambda: None
    assert len(s.levels) == 2 and s.levels[1] is child, "cascade was closed on the way"
    hovered = s.hovered_item()[0]
    print("hover at goal", hovered.label if hovered else None, flush=True)
    assert hovered is not None and hovered.label == "Planar Map X"
    yield lambda: bpy.ops.screen.screenshot(filepath=f"{OUT}/mapping_reached_{FACTOR}.png")
    yield lambda: ev('LEFTMOUSE', 'PRESS', goal)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', goal)
    yield lambda: None
    print("ran", ran, flush=True)
    assert ran == ["Planar Map X"], ran
    print("PASS reach Mapping cascade and run Planar Map X", flush=True)

    # Neighbour above Mapping: rest there, the timer hands the hover over.
    yield lambda: ev('MOUSEMOVE', 'NOTHING', c)
    yield lambda: ev('RIGHTMOUSE', 'PRESS', c, shift=True)
    yield lambda: ev('RIGHTMOUSE', 'RELEASE', c, shift=True)
    yield lambda: None
    s2 = sessions[-1]
    root = s2.levels[0]
    m = row(root, "Mapping")
    above = next((i, b) for i, b in reversed(root.rows[:[b for _, b in root.rows].index(m)]) if i is not None)
    a = mid(m, .5)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', a)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', a + Vector((1, 0)))
    target = mid(above[1], .5) + Vector((1, 0))
    q = a + Vector((1, 0))
    ups = []
    while q.y < target.y:
        q = q + Vector((0, 1))
        ups.append(q)
    yield lambda: [ev('MOUSEMOVE', 'NOTHING', u) for u in ups]
    for _ in range(3):
        yield lambda: None  # ~1.2 s rest
    hovered = s2.hovered_item()[0]
    print("after rest on", above[0].label, "hover", hovered.label if hovered else None, flush=True)
    assert hovered is above[0]
    print("PASS resting on the row above Mapping selects it", flush=True)
    yield lambda: win().event_simulate('ESC', 'PRESS', x=10, y=10)
    print("RESULT ok", flush=True)
    os._exit(0)


seq = steps()


def tick():
    try:
        next(seq)()
        return .4
    except StopIteration:
        return None
    except Exception:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=2.0)

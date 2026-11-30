"""Live check: hold Tab and drag paints a selection (Maya Drag select); a Tab tap toggles Edit Mode.

Run: Blender --factory-startup --enable-event-simulate --python tests/gui_paint_select.py -- OUTPUT_DIR
"""

from pathlib import Path
import sys
import traceback

import bmesh
import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import uv_workbench  # noqa: E402

OUT = Path(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else ROOT / "tests" / "gui_out"
OUT.mkdir(parents=True, exist_ok=True)
LOG = OUT / "paint_log.txt"
LOG.write_text("")
STATE, RESULTS = {}, []


def log(*a):
    with LOG.open("a") as fh:
        fh.write(" ".join(map(str, a)) + "\n")


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    log("PASS" if ok else "FAIL", name, detail)


def win():
    return bpy.context.window_manager.windows[0]


def ev(kind, value, p, **m):
    win().event_simulate(kind, value, x=int(p.x), y=int(p.y), **m)


def selected_faces():
    obj = bpy.context.edit_object
    return sum(f.select for f in bmesh.from_edit_mesh(obj.data).faces) if obj else -1


def setup():
    uv_workbench.register()
    w = win()
    a = next(x for x in w.screen.areas if x.type == 'VIEW_3D')
    r = next(x for x in a.regions if x.type == 'WINDOW')
    STATE.update(area=a, region=r)
    with bpy.context.temp_override(window=w, area=a, region=r):
        bpy.ops.object.select_all(action='DESELECT')
        bpy.ops.mesh.primitive_grid_add(x_subdivisions=12, y_subdivisions=12, size=4)
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_mode(type='FACE')
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.ops.view3d.view_axis(type='TOP')
        bpy.ops.view3d.view_selected()
    rv = a.spaces.active.region_3d
    to = lambda x, y: Vector((r.x, r.y)) + location_3d_to_region_2d(r, rv, Vector((x, y, 0)))
    STATE.update(a0=to(-1.5, -1.5), a1=to(1.5, -1.5), b0=to(-1.5, 1.2), b1=to(1.5, 1.2))


def stroke(p0, p1, **mods):
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', p0)), .05
    yield (lambda: ev('TAB', 'PRESS', p0, **mods)), .15
    yield (lambda: ev('LEFTMOUSE', 'PRESS', p0, **mods)), .1
    for t in (.2, .4, .6, .8, 1.0):
        yield (lambda t=t: ev('MOUSEMOVE', 'NOTHING', p0.lerp(p1, t), **mods)), .05
    yield (lambda: ev('LEFTMOUSE', 'RELEASE', p1, **mods)), .1
    yield (lambda: ev('TAB', 'RELEASE', p1, **mods)), .3


def steps():
    yield setup, .6
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', Vector((300, 300)))), .1
    yield (lambda: ev('ESC', 'PRESS', Vector((300, 300)))), .4
    yield from stroke(STATE['a0'], STATE['a1']) if STATE else ()
    yield (lambda: STATE.__setitem__('row', selected_faces())), .05
    yield (lambda: check("Tab+drag paints faces along the stroke", 3 <= STATE['row'] <= 40, STATE['row'])), .05
    yield from stroke(STATE['b0'], STATE['b1'])
    yield (lambda: check("a new plain stroke replaces the selection", 0 < selected_faces() <= STATE['row'] + 6,
                         selected_faces())), .05
    yield from stroke(STATE['a0'], STATE['a1'], shift=True)
    yield (lambda: STATE.__setitem__('both', selected_faces())), .05
    yield (lambda: check("Shift adds what was not selected", STATE['both'] > STATE['row'], STATE['both'])), .05
    yield (lambda: STATE.__setitem__('only_b', STATE['both'] - STATE['row'])), .01
    yield from stroke(STATE['a0'], STATE['a1'], shift=True)
    yield (lambda: check("Shift again removes what was selected (Maya toggle)",
                         selected_faces() == STATE['both'] - STATE['row'], (selected_faces(), STATE['both'], STATE['row']))), .05
    yield from stroke(STATE['a0'], STATE['a1'], ctrl=True, shift=True)
    yield (lambda: check("Ctrl+Shift adds", selected_faces() == STATE['both'], (selected_faces(), STATE['both']))), .05
    yield from stroke(STATE['a0'], STATE['a1'], ctrl=True, shift=True)
    yield (lambda: check("Ctrl+Shift over selected faces keeps them", selected_faces() == STATE['both'],
                         selected_faces())), .05
    yield from stroke(STATE['b0'], STATE['b1'], ctrl=True)
    yield (lambda: check("Ctrl removes", 0 < selected_faces() < STATE['both'], selected_faces())), .05
    yield (lambda: STATE.__setitem__('pre_bf', selected_faces())), .01
    yield from back_and_forth()
    # Row a is selected now: a Shift stroke there and back drops it once (it does not flip back on the way back),
    # and a second stroke brings it back.
    yield (lambda: check("going back and forth in one Shift stroke flips each face once",
                         selected_faces() == 0, (selected_faces(), STATE['pre_bf']))), .05
    yield from back_and_forth()
    yield (lambda: check("the next Shift stroke flips them back", selected_faces() == STATE['pre_bf'],
                         (selected_faces(), STATE['pre_bf']))), .05
    yield (lambda: ev('TAB', 'PRESS', STATE['a0'])), .05
    yield (lambda: ev('TAB', 'RELEASE', STATE['a0'])), .4
    yield (lambda: check("Tab tap leaves Edit Mode like Blender", bpy.context.mode == 'OBJECT', bpy.context.mode)), .05
    yield (lambda: ev('TAB', 'PRESS', STATE['a0'])), .05
    yield (lambda: ev('TAB', 'RELEASE', STATE['a0'])), .4
    yield (lambda: check("Tab tap enters Edit Mode again", bpy.context.mode == 'EDIT_MESH', bpy.context.mode)), .05
    # One undo step per Tab hold.
    yield (lambda: STATE.__setitem__('before_undo', selected_faces())), .05
    yield from stroke(STATE['b0'], STATE['b1'], shift=True)
    yield (lambda: ev('Z', 'PRESS', STATE['a0'], oskey=True)), .05
    yield (lambda: ev('Z', 'RELEASE', STATE['a0'], oskey=True)), .5
    yield (lambda: check("one undo reverts the whole stroke", selected_faces() == STATE['before_undo'],
                         (selected_faces(), STATE['before_undo']))), .05
    # UV Shell mode: strokes take and drop whole islands (the grid is one island).
    yield shell_mode, .3
    yield from stroke(STATE['a0'], STATE['a1'])
    yield (lambda: check("UV Shell mode selects whole islands", selected_faces() == 144, selected_faces())), .05
    yield from stroke(STATE['b0'], STATE['b1'], ctrl=True)
    yield (lambda: check("UV Shell mode Ctrl drops whole islands", selected_faces() == 0, selected_faces())), .05
    yield from stroke(STATE['a0'], STATE['a1'], shift=True)
    yield (lambda: check("Shift adds an entire UV shell", selected_faces() == 144, selected_faces())), .05
    yield from stroke(STATE['b0'], STATE['b1'], shift=True)
    yield (lambda: check("Shift removes an entire UV shell", selected_faces() == 0, selected_faces())), .05
    # UV Editor
    yield uv_editor, .5
    yield uv_points, .4
    yield (lambda: log("uv debug before", bpy.context.mode, STATE['u0'], STATE['u1'], STATE['uv_region'].width,
                       STATE['uv_region'].height, STATE['area'].ui_type)), .05
    yield from stroke(STATE['u0'], STATE['u1'])
    yield uv_debug, .05
    yield (lambda: check("Tab+drag in the UV Editor", 0 < uv_selected() < 144, uv_selected())), .05
    yield from stroke(STATE['u0'], STATE['u1'], shift=True)
    yield (lambda: check("Shift toggles in the UV Editor too", uv_selected() == 0, uv_selected())), .05
    yield finish, .1


def back_and_forth():
    """Within one Tab hold the brush goes over the same row twice: each face flips once."""
    p0, p1 = STATE['a0'], STATE['a1']
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', p0)), .05
    yield (lambda: ev('TAB', 'PRESS', p0, shift=True)), .15
    yield (lambda: ev('LEFTMOUSE', 'PRESS', p0, shift=True)), .1
    for t in (.25, .5, .75, 1.0, .75, .5, .25, 0.0):
        yield (lambda t=t: ev('MOUSEMOVE', 'NOTHING', p0.lerp(p1, t), shift=True)), .05
    yield (lambda: ev('LEFTMOUSE', 'RELEASE', p0, shift=True)), .1
    yield (lambda: ev('TAB', 'RELEASE', p0, shift=True)), .3


def shell_mode():
    a, r = STATE['area'], STATE['region']
    with bpy.context.temp_override(window=win(), area=a, region=r):
        bpy.ops.mesh.select_all(action='DESELECT')
        bpy.context.tool_settings.use_uv_select_sync = True
        bpy.ops.uv_workbench.marking_action(action='MODE', mode='SHELL')
        bpy.ops.mesh.select_all(action='DESELECT')


def uv_editor():
    w = win()
    a = STATE['area']
    with bpy.context.temp_override(window=w, area=a, region=STATE['region']):
        bpy.ops.uv_workbench.marking_action(action='MODE', mode='FACE')
    a.ui_type = 'UV'
    r = next(x for x in a.regions if x.type == 'WINDOW')
    with bpy.context.temp_override(window=w, area=a, region=r):
        bpy.context.tool_settings.use_uv_select_sync = False
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv_workbench.mode(mode='FACE')
        bpy.ops.uv.select_all(action='DESELECT')
        bpy.ops.image.view_all()
    STATE.update(uv_region=r)


def uv_points():
    # The view2d of a freshly switched area is valid only after it has been redrawn.
    r = STATE['uv_region']
    with bpy.context.temp_override(window=win(), area=STATE['area'], region=r):
        bpy.ops.image.view_all()
    v2d = r.view2d
    to = lambda u, v: Vector((r.x, r.y)) + Vector(v2d.view_to_region(u, v, clip=False))
    STATE.update(u0=to(.05, .1), u1=to(.95, .1))


def uv_debug():
    from uv_workbench.topology import meshes
    a, r = STATE['area'], STATE['uv_region']
    with bpy.context.temp_override(window=win(), area=a, region=r):
        data = meshes(bpy.context)
        log("uv debug after", bpy.context.mode, "sync", bpy.context.tool_settings.use_uv_select_sync,
            "faces sel (topology)", [len(m.selected('FACE')) for m in data], "nodes", [len(m.nodes) for m in data])


def uv_selected():
    obj = bpy.context.edit_object
    bm = bmesh.from_edit_mesh(obj.data)
    return sum(1 for f in bm.faces if f.select and f.uv_select)


def finish():
    log(f"RESULT {sum(RESULTS)}/{len(RESULTS)}")
    bpy.ops.wm.quit_blender()


STEPS = None


def tick():
    global STEPS
    try:
        if STEPS is None:
            setup()
            STEPS = steps()
            next(STEPS)  # skip the setup step already run
        fn, delay = next(STEPS)
        fn()
        return delay
    except StopIteration:
        return None
    except Exception:
        log("ERROR", traceback.format_exc())
        bpy.ops.wm.quit_blender()
        return None


bpy.app.timers.register(tick, first_interval=1.5)

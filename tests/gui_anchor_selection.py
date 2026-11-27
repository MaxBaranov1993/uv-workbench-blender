"""Live GUI check: choosing Anchor Point / Origin items must keep the UV selection.

Run: Blender --factory-startup --enable-event-simulate --python tests/gui_anchor_selection.py -- OUTPUT_DIR
"""

import os
from pathlib import Path
import sys
import traceback

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import uv_workbench  # noqa: E402
from uv_workbench import mm_engine  # noqa: E402
from uv_workbench.topology import meshes  # noqa: E402

OUT = Path(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else ROOT / "tests" / "gui_out"
OUT.mkdir(parents=True, exist_ok=True)
LOG = OUT / "anchor_log.txt"
LOG.write_text("")
STATE = {}
_init = mm_engine.Session.__init__


def tracked_init(self, *args, **kwargs):
    _init(self, *args, **kwargs)
    STATE['session'] = self


mm_engine.Session.__init__ = tracked_init


def log(*args):
    with LOG.open("a") as fh:
        fh.write(" ".join(str(a) for a in args) + "\n")


def win():
    return bpy.context.window_manager.windows[0]


def ev(kind, value, p, **mods):
    win().event_simulate(kind, value, x=int(p[0]), y=int(p[1]), **mods)


def setup():
    uv_workbench.register()
    w = win()
    v = next(a for a in w.screen.areas if a.type == 'VIEW_3D')
    v.ui_type = 'UV'
    v.spaces.active.show_region_ui = False
    STATE['area'] = v
    STATE['region'] = next(r for r in v.regions if r.type == 'WINDOW')
    cube = bpy.data.objects['Cube']
    bpy.context.view_layer.objects.active = cube
    with bpy.context.temp_override(window=w, area=v, region=STATE['region']):
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.context.tool_settings.use_uv_select_sync = False
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv_workbench.mode(mode='ISLAND')
        bpy.ops.uv.select_all(action='SELECT')
    r = STATE['region']
    STATE['press'] = Vector((r.x + r.width * .3, r.y + r.height * .6))


def count():
    w, a, r = win(), STATE['area'], STATE['region']
    with bpy.context.temp_override(window=w, area=a, region=r):
        return sum(len(m.selected('ISLAND')) for m in meshes(bpy.context))


def row_point(label):
    s = STATE['session']
    level = s.levels[0]
    box = next(b for item, b in level.rows if item and item.label == label)
    r = STATE['region']
    return Vector((r.x + box.x + 30, r.y + box.y + box.h / 2))


def radial_point(key):
    s = STATE['session']
    level = s.levels[-1]
    box = level.boxes[key]
    r = STATE['region']
    return Vector((r.x + box.x + box.w / 2, r.y + box.y + box.h / 2))


def check_selection(label):
    selected = count()
    log(label, "selected after", selected)
    assert selected == STATE['initial_selection'], label


def check_action(mode, submenu, key):
    settings = bpy.context.scene.uv_workbench
    check_selection(f"{mode} {submenu} {key}")
    if submenu == "Anchor Point":
        assert settings.pivot_anchor == {'SW': 0, 'NE': 8}[key], (mode, key, settings.pivot_anchor)
    elif key == 'N':
        assert tuple(settings.origin_uv) != (0.0, 0.0), mode
    else:
        assert settings.pivot_manual, mode


def steps():
    yield setup, .8
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', (200, 200))), .1
    yield (lambda: ev('ESC', 'PRESS', (200, 200))), .5
    def initial_selection():
        STATE['initial_selection'] = count()
        assert STATE['initial_selection'] > 0, "The fixture must start with selected UVs"
        log("selected at start", STATE['initial_selection'])
    yield initial_selection, .1
    for mode in ('CLICK', 'DRAG'):
        for submenu, key in (("Anchor Point", 'SW'), ("Origin", 'N'), ("Origin", 'S'), ("Anchor Point", 'NE')):
            yield (lambda: ev('MOUSEMOVE', 'NOTHING', STATE['press'])), .2
            yield (lambda: ev('RIGHTMOUSE', 'PRESS', STATE['press'])), .15
            if mode == 'CLICK':
                yield (lambda: ev('RIGHTMOUSE', 'RELEASE', STATE['press'])), .3
            yield (lambda s=submenu: ev('MOUSEMOVE', 'NOTHING', row_point(s))), .4
            yield (lambda k=key: STATE.__setitem__('target', radial_point(k))), .05
            # travel to the radial item in a few steps, like a hand would
            for t in (.3, .6, 1.0):
                yield (lambda t=t, s=submenu: ev('MOUSEMOVE', 'NOTHING',
                                                 row_point(s).lerp(STATE['target'], t)) if 'target' in STATE else None), .12
            if mode == 'CLICK':
                yield (lambda: ev('LEFTMOUSE', 'PRESS', STATE['target'])), .1
                yield (lambda: ev('LEFTMOUSE', 'RELEASE', STATE['target'])), .5
            else:
                yield (lambda: ev('RIGHTMOUSE', 'RELEASE', STATE['target'])), .5
            yield (lambda m=mode, s=submenu, k=key: check_action(m, s, k)), .2
    # Click away from a posted menu: the menu closes and the UV selection must stay.
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', STATE['press'])), .2
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', STATE['press'])), .1
    yield (lambda: ev('RIGHTMOUSE', 'RELEASE', STATE['press'])), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', STATE['press'] + Vector((4, 300)))), .2
    yield (lambda: ev('LEFTMOUSE', 'PRESS', STATE['press'] + Vector((4, 300)))), .1
    yield (lambda: ev('LEFTMOUSE', 'RELEASE', STATE['press'] + Vector((4, 300)))), .4
    yield (lambda: check_selection("CLICK AWAY")), .1
    yield (lambda: bpy.ops.wm.quit_blender()), .1


STEPS = steps()


def tick():
    try:
        fn, delay = next(STEPS)
        fn()
        return delay
    except StopIteration:
        return None
    except Exception:
        log("ERROR", traceback.format_exc())
        os._exit(1)  # Blender timers do not propagate exceptions to the process exit code.


bpy.app.timers.register(tick, first_interval=1.5)

"""Live check of the Maya hotkeys with the user's preferences and simulated input.

Run (uses the installed add-on and user preferences, opens a temporary window):
  Blender --enable-event-simulate --python tests/gui_maya_keys.py -- OUTPUT_DIR
"""

import os
from pathlib import Path
import sys
import traceback

import bpy
from mathutils import Vector

OUT = Path(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else Path(__file__).with_name("gui_out")
OUT.mkdir(parents=True, exist_ok=True)
LOG = OUT / "maya_keys_log.txt"
LOG.write_text("")
STATE = {}
RESULTS = []


def log(*args):
    with LOG.open("a") as fh:
        fh.write(" ".join(str(a) for a in args) + "\n")


def win():
    return bpy.context.window_manager.windows[0]


def view_area():
    return next(a for a in win().screen.areas if a.type == 'VIEW_3D')


def rv():
    return view_area().spaces.active.region_3d


def ev(kind, value, p=None, **mods):
    p = p or STATE['c']
    win().event_simulate(kind, value, x=int(p.x), y=int(p.y), **mods)


def tap(kind, **mods):
    ev(kind, 'PRESS', **mods)
    ev(kind, 'RELEASE', **mods)


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    log("PASS" if ok else "FAIL", name, detail)


def setup():
    a = view_area()
    r = next(x for x in a.regions if x.type == 'WINDOW')
    STATE['c'] = Vector((r.x + r.width / 2, r.y + r.height / 2))
    log("addon", 'uv_workbench' in bpy.context.preferences.addons,
        "emulate_numpad", bpy.context.preferences.inputs.use_emulate_numpad, "blender", bpy.app.version_string)
    if 'Cube' not in bpy.data.objects:
        with bpy.context.temp_override(window=win(), area=a, region=r):
            bpy.ops.mesh.primitive_cube_add()
    cube = bpy.data.objects.get('Cube')
    bpy.context.view_layer.objects.active = cube
    cube.select_set(True)


def drag(button, delta, **mods):
    c = STATE['c']
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', c)), .1
    yield (lambda: ev(button, 'PRESS', c, **mods)), .1
    for t in (.25, .5, .75, 1.0):
        yield (lambda t=t: ev('MOUSEMOVE', 'NOTHING', c + delta * t, **mods)), .05
    yield (lambda: ev(button, 'RELEASE', c + delta, **mods)), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', c)), .1


def steps():
    yield setup, .5
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', STATE['c'])), .1
    yield (lambda: tap('ESC')), .4
    shade = lambda: view_area().spaces.active.shading
    tools = lambda: bpy.context.tool_settings
    numpad = bpy.context.preferences.inputs.use_emulate_numpad

    yield (lambda: STATE.__setitem__('rot', rv().view_rotation.copy())), .05
    yield from drag('LEFTMOUSE', Vector((120, 40)), alt=True)
    yield (lambda: check("Alt+LMB orbits", rv().view_rotation.rotation_difference(STATE['rot']).angle > .05)), .05
    yield (lambda: STATE.__setitem__('loc', rv().view_location.copy())), .05
    yield from drag('MIDDLEMOUSE', Vector((120, 0)), alt=True)
    yield (lambda: check("Alt+MMB pans", (rv().view_location - STATE['loc']).length > 1e-3)), .05
    yield (lambda: STATE.__setitem__('dist', rv().view_distance)), .05
    yield from drag('RIGHTMOUSE', Vector((60, 150)), alt=True)
    yield (lambda: check("Alt+RMB dollies", abs(rv().view_distance - STATE['dist']) > 1e-3)), .05

    key4 = 'NUMPAD_4' if numpad else 'FOUR'
    key5 = 'NUMPAD_5' if numpad else 'FIVE'
    yield (lambda: tap(key4)), .3
    yield (lambda: check("4 wireframe", shade().type == 'WIREFRAME', shade().type)), .05
    yield (lambda: tap(key5)), .3
    yield (lambda: check("5 shaded", shade().type == 'SOLID', shade().type)), .05

    tool = lambda: bpy.context.workspace.tools.from_space_view3d_mode(bpy.context.mode).idname
    yield (lambda: tap('W')), .3
    yield (lambda: check("W move tool", tool() == 'builtin.move', tool())), .05
    yield (lambda: tap('Q')), .3
    yield (lambda: check("Q select tool", tool() == 'builtin.select_box', tool())), .05

    yield (lambda: tap('A')), .3
    yield (lambda: check("A selects all (Blender)",
                         all(o.select_get() for o in bpy.context.view_layer.objects if o.visible_get()))), .05

    yield (lambda: tap('F9')), .6
    yield (lambda: check("F9 vertex mode", bpy.context.mode == 'EDIT_MESH'
                         and tuple(tools().mesh_select_mode) == (True, False, False), bpy.context.mode)), .05
    yield (lambda: tap('F11')), .4
    yield (lambda: check("F11 face mode", tuple(tools().mesh_select_mode) == (False, False, True))), .05
    yield (lambda: tap('E')), .4
    yield (lambda: check("E extrude (Blender) starts", any(o.bl_idname.startswith('TRANSFORM')
                                                            or 'extrude' in o.bl_idname.lower()
                                                            for o in win().modal_operators),
                         [o.bl_idname for o in win().modal_operators])), .05
    yield (lambda: tap('RIGHTMOUSE')), .4
    yield (lambda: tap('F8')), .5
    yield (lambda: check("F8 back to object mode", bpy.context.mode == 'OBJECT', bpy.context.mode)), .05

    yield (lambda: tap('G')), .4
    yield (lambda: check("G grab (Blender) starts", any(o.bl_idname.startswith('TRANSFORM')
                                                         for o in win().modal_operators),
                         [o.bl_idname for o in win().modal_operators])), .05
    yield (lambda: tap('ESC')), .3

    yield (lambda: ev('X', 'PRESS')), .3
    yield (lambda: check("hold X: grid snap on", tools().use_snap and tools().snap_elements == {'INCREMENT'})), .05
    yield (lambda: ev('X', 'RELEASE')), .3
    yield (lambda: check("release X: snap restored", not tools().use_snap)), .05

    yield (lambda: tap('I', shift=True)), .5
    yield (lambda: check("Shift+I isolate", view_area().spaces.active.local_view is not None)), .05
    yield (lambda: tap('I', shift=True)), .5
    yield (lambda: check("Shift+I again restores", view_area().spaces.active.local_view is None)), .05

    yield (lambda: STATE.__setitem__('objects', len(bpy.data.objects))), .05
    yield (lambda: tap('G', ctrl=True)), .5
    yield (lambda: check("Ctrl+G group", len(bpy.data.objects) == STATE['objects'] + 1
                         and bpy.context.active_object.type == 'EMPTY')), .05
    yield (lambda: tap('Z')), .6
    yield (lambda: check("Z undo", len(bpy.data.objects) == STATE['objects'])), .05
    yield (lambda: tap('Z', shift=True)), .6
    yield (lambda: check("Shift+Z redo", len(bpy.data.objects) == STATE['objects'] + 1)), .05
    yield (lambda: tap('Z')), .6
    yield (lambda: tap('Z')), .6
    yield (lambda: check("Z twice keeps undoing (no toggle)", len(bpy.data.objects) == STATE['objects'])), .05

    yield finish, .2


def finish():
    passed = sum(ok for _, ok in RESULTS)
    log(f"RESULT {passed}/{len(RESULTS)}")
    assert passed == len(RESULTS), "One or more Maya hotkeys failed"
    bpy.ops.wm.quit_blender()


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


bpy.app.timers.register(tick, first_interval=2.0)

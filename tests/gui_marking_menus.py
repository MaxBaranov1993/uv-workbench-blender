"""Live GUI check of the marking menus with simulated mouse events and window screenshots.

Run (opens a separate Blender window for a few seconds):
  Blender --factory-startup --enable-event-simulate --python tests/gui_marking_menus.py -- OUTPUT_DIR
"""

import os
from pathlib import Path
import sys
import traceback

import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import uv_workbench  # noqa: E402

OUT = Path(sys.argv[sys.argv.index("--") + 1]) if "--" in sys.argv else ROOT / "tests" / "gui_out"
OUT.mkdir(parents=True, exist_ok=True)
LOG = OUT / "log.txt"
LOG.write_text("")


def log(*args):
    with LOG.open("a") as fh:
        fh.write(" ".join(str(a) for a in args) + "\n")


def win():
    return bpy.context.window_manager.windows[0]


def area(kind):
    return next(a for a in win().screen.areas if a.ui_type == kind)


def region(a):
    return next(r for r in a.regions if r.type == 'WINDOW')


def ev(kind, value, x, y, **mods):
    win().event_simulate(kind, value, x=int(x), y=int(y), **mods)


def shot(name):
    if name.startswith("10_"):
        with bpy.context.temp_override(window=win()):
            bpy.ops.screen.screenshot(filepath=str(OUT / f"{name}.png"))
        log("SHOT", name)
        return
    STATE['capture'] = name
    for a in win().screen.areas:
        a.tag_redraw()


STATE = {}
DRAWS = {'session': 0, 'handler': 0}

from uv_workbench import mm_engine  # noqa: E402
_session_draw = mm_engine.Session.draw
_handler_draw = mm_engine.MarkingModal._draw


def counted_session_draw(self):
    DRAWS['session'] += 1
    name = STATE.pop('capture', None)
    if name:
        try:
            capture(self, name)
        except Exception:
            log("CAPTURE ERROR", traceback.format_exc())
    return _session_draw(self)


def capture(session, name, w=1100, h=900):
    """Render exactly what the marking menu draws into an offscreen buffer around its centre."""
    import gpu
    import numpy as np
    from mathutils import Matrix
    c = session.levels[0].center
    log("capture", name, "levels", len(session.levels), "radial", list(session.levels[0].menu.radial),
        "center", tuple(round(v) for v in c), "region", session.region.type, session.region.width, session.region.height,
        "hover", session.hover)
    ox, oy = c.x - w * .45, c.y - h * .55
    off = gpu.types.GPUOffScreen(w, h)
    with off.bind():
        fb = gpu.state.active_framebuffer_get()
        gpu.state.scissor_test_set(False)
        gpu.state.viewport_set(0, 0, w, h)
        fb.clear(color=(.19, .19, .19, 1.0))
        with gpu.matrix.push_pop():
            gpu.matrix.load_matrix(Matrix.Translation((-ox, -oy, 0)))
            gpu.matrix.load_projection_matrix(Matrix(((2 / w, 0, 0, -1), (0, 2 / h, 0, -1), (0, 0, 1, 0), (0, 0, 0, 1))))
            _session_draw(session)
        pixels = np.asarray(fb.read_color(0, 0, w, h, 4, 0, 'FLOAT'), dtype=np.float32).ravel()
        pixels[3::4] = 1.0
    off.free()
    image = bpy.data.images.new(name, w, h, alpha=True)
    image.pixels.foreach_set(pixels)
    image.filepath_raw = str(OUT / f"{name}.png")
    image.file_format = 'PNG'
    image.save()
    log("CAPTURED", name)


def counted_handler_draw(self):
    DRAWS['handler'] += 1
    if DRAWS['handler'] < 3:
        log("handler region", bpy.context.region, "own", self.region, "eq", bpy.context.region == self.region)
    return _handler_draw(self)


mm_engine.Session.draw = counted_session_draw
mm_engine.MarkingModal._draw = counted_handler_draw


def setup():
    uv_workbench.register()
    w = win()
    # Bottom timeline becomes a UV Editor so both editors are visible.
    timeline = next(a for a in w.screen.areas if a.type == 'DOPESHEET_EDITOR')
    timeline.ui_type = 'UV'
    v = area('VIEW_3D')
    r = region(v)
    rv = v.spaces.active.region_3d
    cube = bpy.data.objects['Cube']
    p = location_3d_to_region_2d(r, rv, cube.location)
    STATE['center'] = Vector((r.x + p.x, r.y + p.y))
    log("window", w.width, w.height, "view region", r.x, r.y, r.width, r.height, "cube", STATE['center'])


def step_seq():
    c = STATE.get('center')
    yield setup, .5
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', 200, 200)), .2
    yield (lambda: ev('ESC', 'PRESS', 200, 200)), .3
    yield (lambda: ev('ESC', 'RELEASE', 200, 200)), .6
    # 1. RMB on the cube in Object Mode: press, drag east toward "UV".
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *STATE['center'])), .2
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', *STATE['center'])), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['center'] + Vector((40, 3))))), .4
    yield (lambda: shot("01_rmb_object_hover_UV")), .3
    # 2. Continue east: the UV radial submenu spawns; then south to UV Shell.
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['center'] + Vector((150, 0))))), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['center'] + Vector((152, -100))))), .4
    yield (lambda: shot("02_rmb_UV_submenu_shell")), .3
    yield (lambda: ev('RIGHTMOUSE', 'RELEASE', *(STATE['center'] + Vector((152, -100))))), .6
    yield check_shell, .3
    # 3. Shift+RMB in Edit Mode (UV Shell selection active -> UV Shell tools menu).
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *STATE['center'])), .2
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', *STATE['center'], shift=True)), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['center'] + Vector((-40, 40))))), .4
    yield (lambda: shot("03_shift_rmb_shell_tools")), .3
    yield (lambda: ev('ESC', 'PRESS', *STATE['center'])), .3
    # 4. Back to faces via RMB gesture south (Face), then Shift+RMB face tools.
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', *STATE['center'])), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['center'] + Vector((0, -70))))), .3
    yield (lambda: ev('RIGHTMOUSE', 'RELEASE', *(STATE['center'] + Vector((0, -70))))), .5
    yield check_face, .2
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *STATE['center'])), .2
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', *STATE['center'], shift=True)), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['center'] + Vector((45, -45))))), .2
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['center'] + Vector((120, -120))))), .4
    yield (lambda: shot("04_shift_rmb_face_tools_normals")), .3
    yield (lambda: ev('ESC', 'PRESS', *STATE['center'])), .3
    # 5. Ctrl+RMB convert menu, hover "To Edges" -> radial sub.
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', *STATE['center'], ctrl=True)), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['center'] + Vector((2, 45))))), .2
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['center'] + Vector((2, 170))))), .4
    yield (lambda: shot("05_ctrl_rmb_convert_to_edges")), .3
    yield (lambda: ev('ESC', 'PRESS', *STATE['center'])), .3
    # 6. Click-release without dragging keeps the menu posted; hover the linear list.
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', *STATE['center'])), .1
    yield (lambda: ev('RIGHTMOUSE', 'RELEASE', *STATE['center'])), .3
    yield hover_list_row, .5
    yield (lambda: shot("06_sticky_menu_linear_cascade")), .3
    yield (lambda: ev('ESC', 'PRESS', *STATE['center'])), .3
    # 7. UV Editor: RMB, Shift+RMB, Ctrl+RMB and the toolkit sidebar.
    yield uv_center, .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *STATE['uv'])), .2
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', *STATE['uv'])), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['uv'] + Vector((-40, 40))))), .4
    yield (lambda: shot("07_uv_rmb_components")), .3
    yield (lambda: ev('ESC', 'PRESS', *STATE['uv'])), .3
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', *STATE['uv'], shift=True)), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['uv'] + Vector((-60, 0))))), .4
    yield (lambda: shot("08_uv_shift_rmb_tools")), .3
    yield (lambda: ev('ESC', 'PRESS', *STATE['uv'])), .3
    yield (lambda: ev('RIGHTMOUSE', 'PRESS', *STATE['uv'], ctrl=True)), .3
    yield (lambda: ev('MOUSEMOVE', 'NOTHING', *(STATE['uv'] + Vector((0, -50))))), .4
    yield (lambda: shot("09_uv_ctrl_rmb_convert")), .3
    yield (lambda: ev('ESC', 'PRESS', *STATE['uv'])), .3
    yield open_panels, 1.0
    yield (lambda: shot("10_uv_toolkit_panel")), .3
    for _ in range(14):
        yield scroll_panel, .05
    yield (lambda: None), .6
    yield (lambda: shot("10_uv_toolkit_transform")), .3
    yield finish, .5


def check_shell():
    ts = bpy.context.scene.tool_settings
    log("AFTER UV SHELL: mode", bpy.context.mode, "sync", ts.use_uv_select_sync, "island", ts.use_uv_select_island)
    STATE['shell_ok'] = bpy.context.mode == 'EDIT_MESH' and ts.use_uv_select_island
    assert STATE['shell_ok'], "The chained gesture did not enter UV Shell mode"


def check_face():
    ts = bpy.context.scene.tool_settings
    log("AFTER FACE: mode", bpy.context.mode, "mesh_select_mode", tuple(ts.mesh_select_mode),
        "island", ts.use_uv_select_island)
    assert tuple(ts.mesh_select_mode) == (False, False, True) and not ts.use_uv_select_island
    bpy.ops.mesh.select_all(action='SELECT')


def hover_list_row():
    from uv_workbench import marking
    # Find the live session through the running operator's draw handler state.
    for op in win().modal_operators:
        if op.bl_idname == 'UV_WORKBENCH_OT_marking':
            log("modal marking operator running (sticky)")
    c = STATE['center']
    ev('MOUSEMOVE', 'NOTHING', c.x + 10, c.y - 150)
    ev('MOUSEMOVE', 'NOTHING', c.x + 12, c.y - 152)


def uv_center():
    v = next(a for a in win().screen.areas if a.type == 'VIEW_3D')
    v.ui_type = 'UV'
    v.spaces.active.show_region_ui = True
    STATE['uv_area'] = v
    r = region(v)
    STATE['uv'] = Vector((r.x + r.width * .35, r.y + r.height * .5))


def open_panels():
    a = STATE['uv_area']
    ui = next(r for r in a.regions if r.type == 'UI')
    try:
        ui.active_panel_category = "UV Workbench"
    except Exception as error:
        log("panel category", error)
    a.tag_redraw()


def scroll_panel():
    ui = next(r for r in STATE['uv_area'].regions if r.type == 'UI')
    x, y = ui.x + ui.width / 2, ui.y + ui.height / 2
    ev('MOUSEMOVE', 'NOTHING', x, y)
    ev('WHEELDOWNMOUSE', 'PRESS', x, y)


def finish():
    log("SHELL_OK", STATE.get('shell_ok'))
    log("DONE")
    bpy.ops.wm.quit_blender()


STEPS = step_seq()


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

"""Live: UV groups in the UV Editor (regions drawn with the mouse, the overlay) and from the 3D View.

Run: Blender --factory-startup --enable-event-simulate --python tests/gui_uv_groups.py -- OUTPUT_DIR
"""
import os
from pathlib import Path
import sys
import traceback

import bmesh
import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import mm_menus, topology, uv_groups

OUT = sys.argv[sys.argv.index('--') + 1] if '--' in sys.argv and len(sys.argv) > sys.argv.index('--') + 1 else None
S = {}


def win():
    return bpy.context.window_manager.windows[0]


def ev(kind, value, xy, **mods):
    win().event_simulate(kind, value, x=round(xy[0]), y=round(xy[1]), **mods)


def uv_px(u, v):
    region = topology.window_region(S['uv'])
    x, y = region.view2d.view_to_region(u, v, clip=False)
    return region.x + x, region.y + y


def shot(name):
    if OUT:
        with bpy.context.temp_override(window=win()):
            bpy.ops.screen.screenshot(filepath=os.path.join(OUT, name))


def close(a, b, tolerance):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def steps():
    uv_workbench.register()
    scene = bpy.context.scene
    s = scene.uv_workbench
    yield lambda: ev('ESC', 'PRESS', (400, 400))
    def workspace():
        win().workspace = bpy.data.workspaces['UV Editing']  # a UV Editor beside a 3D View
    yield workspace
    yield lambda: None
    yield lambda: None
    view = next(a for a in win().screen.areas if a.type == 'VIEW_3D')
    S['uv'] = uv = next(a for a in win().screen.areas if a.ui_type == 'UV')
    region = topology.window_region(uv)
    cube = bpy.data.objects['Cube']

    def edit():
        with bpy.context.temp_override(window=win(), area=view, region=topology.window_region(view)):
            if bpy.context.mode != 'EDIT_MESH':
                bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_mode(type='FACE')
            bpy.ops.mesh.select_all(action='SELECT')
        scene.tool_settings.use_uv_select_sync = True
        with bpy.context.temp_override(window=win(), area=uv, region=region):
            bpy.ops.image.view_all()
    yield edit
    yield lambda: None
    yield lambda: None

    # Draw a region: the corners catch the borders of the tile.
    def draw(replace=False):
        with bpy.context.temp_override(window=win(), area=uv, region=region):
            bpy.ops.uv_workbench.uv_group_draw('INVOKE_DEFAULT', replace=replace)
    yield draw
    yield lambda: None
    a, b = uv_px(0.004, 0.746), uv_px(0.996, 0.998)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', a)
    yield lambda: ev('LEFTMOUSE', 'PRESS', a)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', b)
    yield lambda: shot("uv_groups_drawing.png")
    yield lambda: ev('LEFTMOUSE', 'RELEASE', b)
    yield lambda: None
    assert len(s.uv_groups) == 1, len(s.uv_groups)
    rect = uv_groups.rect_of(s.uv_groups[0])
    assert rect[0] == 0.0 and rect[2] == 1.0 and rect[3] == 1.0, rect  # snapped to the tile
    assert abs(rect[1] - .746) < .02, rect
    assert not bpy.context.window_manager.uv_workbench_tool_running
    print("PASS a region is drawn with the mouse and catches the borders of the tile", flush=True)

    # A second region under it: Ctrl snaps to the grid, its top catches the first region.
    def grid(steps_per_tile):
        s.uv_group_snap = steps_per_tile
    yield lambda: grid(4)
    yield draw
    yield lambda: None
    a, b = uv_px(0.02, rect[1] - 0.003), uv_px(0.74, 0.52)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', a)
    yield lambda: ev('LEFTMOUSE', 'PRESS', a)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', b)
    yield lambda: ev('LEFT_CTRL', 'PRESS', b, ctrl=True)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', (b[0] + 1, b[1]), ctrl=True)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', b, ctrl=True)
    yield lambda: ev('LEFT_CTRL', 'RELEASE', b)
    yield lambda: None
    assert len(s.uv_groups) == 2, len(s.uv_groups)
    second = uv_groups.rect_of(s.uv_groups[1])
    assert abs(second[3] - rect[1]) < 1e-6, (second, rect)  # the top edge sits on the first region
    assert close((second[2], second[1]), (.75, .5), 1e-6), second  # Ctrl: quarter steps
    print("PASS Ctrl snaps to the grid; a corner catches the border of another group", flush=True)

    # Esc cancels, the tool flag is released.
    yield draw
    yield lambda: ev('ESC', 'PRESS', uv_px(.5, .5))
    yield lambda: None
    assert len(s.uv_groups) == 2 and not bpy.context.window_manager.uv_workbench_tool_running
    print("PASS Esc leaves the draw tool", flush=True)

    # From the 3D View: two faces go to the first trim through the marking menu's command.
    def from_viewport():
        with bpy.context.temp_override(window=win(), area=view, region=topology.window_region(view)):
            bpy.ops.mesh.select_all(action='DESELECT')
            bm = bmesh.from_edit_mesh(cube.data)
            bm.faces.ensure_lookup_table()
            first = next(f for f in bm.faces if abs(f.normal.z) < .5)
            other = next(f for f in bm.faces if abs(f.normal.z) < .5 and f is not first
                         and len(set(f.edges) & set(first.edges)) == 1)
            first.select_set(True)
            other.select_set(True)
            S['picked'] = {first.index, other.index}
            bmesh.update_edit_mesh(cube.data)
            scene.tool_settings.use_uv_select_sync = False  # the menu command works from the viewport selection
            s.uv_groups[0].mode = 'FIT_V'
            s.uv_groups[0].anchor = 3
            menu = mm_menus.uv_groups_menu(bpy.context)
            item = next(i for i in menu.linear if i and i.label == f"→ {s.uv_groups[0].name}")
            item.run(bpy.context)
    yield from_viewport
    yield lambda: None
    bm = bmesh.from_edit_mesh(cube.data)
    layer = bm.loops.layers.uv.active
    points = [loop[layer].uv.copy() for face in bm.faces if face.index in S['picked'] for loop in face.loops]
    low, high = min(p.y for p in points), max(p.y for p in points)
    assert abs(low - rect[1]) < 1e-4 and abs(high - 1.0) < 1e-4, (low, high, rect)
    assert abs(min(p.x for p in points)) < 1e-4
    assert not scene.tool_settings.use_uv_select_sync
    yield lambda: shot("uv_groups_trim.png")
    print("PASS from the 3D View the selected faces are unfolded onto the trim", flush=True)
    # Edit Region with the arrow keys, Enter, then Ctrl+Z / Ctrl+Shift+Z in Edit Mode: regions and UVs follow.
    def groups():  # undo reallocates the scene in the live UI: read it again every time
        return bpy.context.scene.uv_workbench

    def layout():
        return [tuple(round(x, 5) for x in uv_groups.rect_of(g, margin=False)) for g in groups().uv_groups]

    def uv_coords():
        bm = bmesh.from_edit_mesh(bpy.data.objects['Cube'].data)
        layer = bm.loops.layers.uv.active
        return [tuple(round(c, 5) for c in loop[layer].uv) for face in bm.faces for loop in face.loops]

    def undo(kind='undo'):
        with bpy.context.temp_override(window=win(), area=uv, region=region):
            assert getattr(bpy.ops.ed, kind)() == {'FINISHED'}
    def checkpoint():  # the unfold above ran from a script, which pushes no undo step of its own
        with bpy.context.temp_override(window=win(), area=uv, region=region):
            bpy.ops.ed.undo_push(message="before Edit Region")
        S.update(rects=layout(), uvs=uv_coords())
    yield checkpoint
    groups().uv_group_index = 0
    groups().uv_group_auto_fit = True

    def edit_regions():
        with bpy.context.temp_override(window=win(), area=uv, region=region):
            bpy.ops.uv_workbench.uv_group_edit('INVOKE_DEFAULT')
    yield edit_regions
    yield lambda: ev('MOUSEMOVE', 'NOTHING', uv_px(.5, .3))
    yield lambda: ev('DOWN_ARROW', 'PRESS', uv_px(.5, .3))
    yield lambda: ev('DOWN_ARROW', 'RELEASE', uv_px(.5, .3))
    yield lambda: ev('RET', 'PRESS', uv_px(.5, .3))
    yield lambda: ev('RET', 'RELEASE', uv_px(.5, .3))
    yield lambda: None
    assert not uv_groups._EDITING and layout() != S['rects'], (layout(), S['rects'])
    assert uv_coords() != S['uvs'], "Auto Fit did not move the members"
    S['edited'] = (layout(), uv_coords())
    yield undo
    yield lambda: None
    assert layout() == S['rects'], (layout(), S['rects'])
    assert uv_coords() == S['uvs'], "Ctrl+Z did not bring the UVs back"
    yield lambda: undo('redo')
    yield lambda: None
    assert (layout(), uv_coords()) == S['edited']
    print("PASS Edit Region: Ctrl+Z in Edit Mode puts regions and UVs back, Ctrl+Shift+Z redoes both", flush=True)

    # A drawn region goes away with Ctrl+Z.
    count = len(groups().uv_groups)
    yield draw
    yield lambda: None
    a, b = uv_px(.1, .1), uv_px(.4, .4)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', a)
    yield lambda: ev('LEFTMOUSE', 'PRESS', a)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', b, shift=True)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', b, shift=True)
    yield lambda: None
    assert len(groups().uv_groups) == count + 1, len(groups().uv_groups)
    yield undo
    yield lambda: None
    assert len(groups().uv_groups) == count, len(groups().uv_groups)
    print("PASS Draw Region: Ctrl+Z in Edit Mode removes the drawn region", flush=True)

    labels = [i.label for i in mm_menus.uv_main(bpy.context).linear if i]
    assert "UV Groups" in labels, labels
    print("RESULT uv groups (live) passed", flush=True)
    os._exit(0)


sequence = steps()


def tick():
    try:
        next(sequence)()
        return .3
    except StopIteration:
        return None
    except Exception:
        traceback.print_exc()
        os._exit(1)


bpy.app.timers.register(tick, first_interval=2.0)

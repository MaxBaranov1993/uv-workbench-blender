"""A cascade opened from a list row must stay open while the pointer travels straight to it.

Covers straight and diagonal whole-pixel paths, neighbouring rows (after a pause) and rings opened from rows,
for every tool menu at many menu positions. Needs a window (UI scale), so it runs without --background:
    Blender --factory-startup --python tests/gui_cascade_reach.py -- [VIEW_WIDTH_FACTOR, e.g. 1 or 0.35]
"""
import sys
import bpy
from mathutils import Vector

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import mm_engine, mm_menus
from uv_workbench.topology import window_region


def main():
    uv_workbench.register()
    ctx = bpy.context
    factor = float((sys.argv[sys.argv.index("--") + 1:] or ["1"])[0])
    print("scale", ctx.preferences.system.ui_scale)
    bpy.ops.mesh.primitive_cube_add()
    bpy.ops.object.mode_set(mode='EDIT')
    view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
    if factor < 1:
        view = min((a for a in ctx.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width)
    region = window_region(view)
    print("area", view.width, view.height)
    builders = [mm_menus.object_tools, mm_menus.face_tools, mm_menus.edge_tools, mm_menus.vertex_tools]
    tried = failed = 0
    fails = []
    with ctx.temp_override(area=view, region=region):
        for build in builders:
            menu = build(ctx)
            for fx in (.1, .3, .5, .7, .85, .95):
                for fy in (.1, .3, .5, .7, .9):
                    center = Vector((region.width * fx, region.height * fy))
                    session = mm_engine.Session(ctx, menu, center)
                    root = session.levels[0]
                    if root.compact or not root.rows:
                        continue
                    for row_index, (item, box) in enumerate(root.rows):
                        if item is None or not item.sub:
                            continue
                        for fstart in (.02, .5, .98):
                            del session.levels[1:]
                            session.hover = None
                            start = Vector((box.x + box.w * fstart, box.y + box.h / 2))
                            session.mouse = start.copy()
                            session.update(ctx, start)
                            if len(session.levels) < 2 or session.levels[1].owner != (0, row_index):
                                continue  # compact fallback etc.
                            child = session.levels[1]
                            if child.radial:
                                # Moving inside any of the ring's items keeps that item hovered.
                                for key, rb in child.boxes.items():
                                    session.mouse = Vector((rb.x + rb.w * .7, rb.y + rb.h / 2))
                                    session.hover = (1, key, False)
                                    for fx2 in (.6, .4, .2):
                                        session.update(ctx, Vector((rb.x + rb.w * fx2, rb.y + rb.h / 2 + 1)))
                                    tried += 1
                                    if session.hover is None or session.hover[:2] != (1, key):
                                        failed += 1
                                        fails.append(f"ring {item.label} {key} hover={session.hover}")
                                    del session.levels[2:]
                                continue
                            # Neighbouring rows above/below in the same column stay selectable.
                            for direction in (1, -1):
                                nb = next(((i, b) for i, b in root.rows if i is not None and abs(b.x - box.x) < 1
                                           and 0 < (b.y - box.y) * direction <= box.h * 2.5), None)
                                if nb is None:
                                    continue
                                del session.levels[1:]
                                session.hover = None
                                session.mouse = Vector((round(start.x), round(start.y)))
                                session.update(ctx, session.mouse.copy())
                                goal = Vector((round(start.x), round(nb[1].y + nb[1].h / 2)))
                                p = session.mouse.copy()
                                while p.y != goal.y:
                                    p = Vector((p.x, p.y + direction))
                                    session.update(ctx, p)
                                session.moved_at -= 1.0  # the pointer rests there (timer tick)
                                session.settle(ctx)
                                tried += 1
                                if session.hovered_item()[0] is not nb[0]:
                                    failed += 1
                                    fails.append(f"neighbour {item.label} -> {nb[0].label} got "
                                                 f"{getattr(session.hovered_item()[0], 'label', None)}")
                            del session.levels[1:]
                            session.hover = None
                            session.mouse = start.copy()
                            session.update(ctx, start)
                            if len(session.levels) < 2:
                                continue
                            child = session.levels[1]
                            targets = [(i, b) for i, b in child.rows if i is not None]
                            for target_item, target in (targets[0], targets[len(targets) // 2], targets[-1]):
                                del session.levels[2:]
                                if len(session.levels) < 2 or session.levels[1] is not child:
                                    session.mouse = start.copy()
                                    session.hover = None
                                    del session.levels[1:]
                                    session.update(ctx, start)
                                    child = session.levels[1]
                                    target_item, target = next((i, b) for i, b in child.rows if i is target_item)
                                start = Vector((round(start.x), round(start.y)))
                                session.mouse = start.copy()
                                goal = Vector((target.x + target.w / 2, target.y + target.h / 2))
                                tried += 1
                                ok = True
                                steps = int(max(abs(goal.x - start.x), abs(goal.y - start.y))) + 1
                                for k in range(1, steps + 1):
                                    p = start.lerp(goal, k / steps)
                                    p = Vector((round(p.x), round(p.y)))  # real mouse events are whole pixels
                                    if p == session.mouse:
                                        continue
                                    session.update(ctx, p)
                                    if len(session.levels) < 2 or session.levels[1] is not child:
                                        ok = False
                                        break
                                hovered = session.hovered_item()[0]
                                if not ok or hovered is not target_item:
                                    failed += 1
                                    fails.append(f"{build.__name__} {item.label} c=({fx},{fy}) from={fstart} "
                                                 f"to={target_item.label} step={k} lost={not ok}")
                                    session.hover = None
                                    del session.levels[1:]
                                    session.mouse = start.copy()
                                    session.update(ctx, start)
                                    if len(session.levels) < 2:
                                        break
                                    child = session.levels[1]
    for f in fails[:15]:
        print("FAIL", f)
    print(f"RESULT tried={tried} failed={failed}", flush=True)
    import os
    os._exit(1 if failed or not tried else 0)


def tick():
    try:
        main()
    except Exception:
        import traceback, os
        traceback.print_exc()
        os._exit(1)


def split():
    factor = float((sys.argv[sys.argv.index("--") + 1:] or ["1"])[0])
    if factor < 1:
        view = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
        with bpy.context.temp_override(area=view, region=window_region(view)):
            bpy.ops.screen.area_split(direction='VERTICAL', factor=factor)
    bpy.app.timers.register(tick, first_interval=1.0)


bpy.app.timers.register(split, first_interval=1.5)

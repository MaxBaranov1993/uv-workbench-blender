"""Build every marking menu, expand every submenu, run every item and check the gesture logic.

Run with: Blender --background --factory-startup --python-exit-code 1 --python tests/test_marking_menus.py
"""

from pathlib import Path
import sys
import traceback

import bmesh
import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Matrix, Quaternion, Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import marking, mm_engine, mm_menus
from uv_workbench.topology import selection_mode, window_region

# Exceptions that mean "this command needs another selection/context", which the UI reports as a warning.
EXPECTED = ("Select", "select", "needs", "Choose", "Show", "Open", "poll() failed", "No ", "Enter", "could not",
            "unavailable", "patch", "single shell", "Point at", "two mesh", "at least", "Exit the active tool",
            "UV map", "no longer present", "eligible", "projection", "behind",
            "WorkSpaceTool.setup",  # tool switching needs a window's keymaps; works in the UI, not in --background
            "knife project", "Knife Project", "other selected")


class FakeEvent:
    def __init__(self, x, y, kind='RIGHTMOUSE'):
        self.mouse_region_x, self.mouse_region_y, self.type = x, y, kind


def walk(menu, context, path, seen, out):
    for key, item in list(menu.radial.items()) + [(i, it) for i, it in enumerate(menu.linear)]:
        if item is None:
            continue
        assert key in mm_engine.DIRS or isinstance(key, int), key
        label = f"{path} › {item.label}"
        if item.sub:
            child = item.submenu(context)
            assert child is not None and not child.empty, f"empty submenu {label}"
            walk(child, context, label, seen, out)
        if item.run or item.option:
            out.append((label, item))


def fixture():
    vertices = [(x, y, 0) for y in (0, 1) for x in range(5)]
    faces = [(x, x + 1, x + 6, x + 5) for x in range(4)]
    mesh = bpy.data.meshes.new("Strip")
    mesh.from_pydata(vertices, [], faces)
    uv = mesh.uv_layers.new()
    for face in mesh.polygons:
        for i in face.loop_indices:
            x, y, _ = mesh.vertices[mesh.loops[i].vertex_index].co
            uv.uv[i].vector = ((x - 2 * (face.index >= 2)) / 2, y)
    obj = bpy.data.objects.new("Strip", mesh)
    bpy.context.collection.objects.link(obj)
    for other in list(bpy.context.scene.objects):
        if other != obj and other.type == 'MESH':
            bpy.data.objects.remove(other)
    return obj


TEMPLATE = []


def reset(context, obj, mode='OBJECT', mesh_mode='FACE'):
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    if not TEMPLATE:
        TEMPLATE.append(obj.data.copy())
    for other in list(context.scene.objects):
        if other != obj and other.type == 'MESH':
            bpy.data.objects.remove(other)
    old = obj.data
    obj.data = TEMPLATE[0].copy()
    if old.users == 0:
        bpy.data.meshes.remove(old)
    obj.modifiers.clear()
    obj.parent = None
    obj.matrix_world = Matrix.Identity(4)
    obj.hide_select = False
    obj.display_type = 'TEXTURED'
    context.view_layer.objects.active = obj
    obj.select_set(True)
    if mode == 'EDIT':
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_mode(type=mesh_mode)
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        bm.faces[1].select_set(True)
        bm.select_flush_mode()
        bmesh.update_edit_mesh(obj.data)


MODAL_OR_POPUP = ('wm.call_menu', 'uv_workbench.tool', 'uv_workbench.target_weld', 'uv_workbench.model',
                  'transform.', 'mesh.offset_edge_loops_slide', 'mesh.duplicate_move', 'image.open',
                  'uv.export_layout', 'uv_workbench.uv_set')


def background_safe_call(idname, invoke=False, **props):
    """Background Blender has no window: popups and modal tools crash it, so run them non-interactively."""
    if idname.startswith(MODAL_OR_POPUP):
        if idname == 'uv_workbench.model' and props.get('action') not in {
                'EXTRUDE', 'BEVEL', 'SMART_EXTRUDE', 'TARGET_WELD', 'MULTI_CUT', 'QUAD_DRAW'}:
            return REAL_CALL(idname, False, **props)
        if idname == 'uv_workbench.uv_set' and props.get('action') not in {'NEW', 'DUPLICATE'}:
            return REAL_CALL(idname, False, **props)
        module, name = idname.split('.')
        getattr(getattr(bpy.ops, module), name).get_rna_type()  # the operator must exist
        return {'CANCELLED'}
    return REAL_CALL(idname, False, **props)


REAL_CALL = mm_menus.call


def run():
    mm_menus.call = background_safe_call
    uv_workbench.register()
    context = bpy.context
    obj = fixture()
    view = next(a for a in context.screen.areas if a.type == 'VIEW_3D')
    uv_editor = next(a for a in context.screen.areas if a.type == 'DOPESHEET_EDITOR')
    uv_editor.ui_type = 'UV'
    region = window_region(view)
    rv = view.spaces.active.region_3d
    rv.view_perspective, rv.view_rotation, rv.view_location, rv.view_distance = 'ORTHO', Quaternion(), (2, .5, 0), 6
    on_mesh = location_3d_to_region_2d(region, rv, Vector((1.5, .5, 0)))
    off_mesh = (5, 5)
    failures, ran, built = [], 0, 0

    scenarios = []
    for variant in ('MAIN', 'TOOLS', 'CONVERT'):
        for state, mesh_mode in (('OBJECT', 'FACE'), ('EDIT', 'VERT'), ('EDIT', 'EDGE'), ('EDIT', 'FACE')):
            scenarios.append(('VIEW_3D', variant, state, mesh_mode, on_mesh))
        scenarios.append(('VIEW_3D', 'MAIN', 'OBJECT', 'FACE', off_mesh))
    for variant in ('MAIN', 'TOOLS', 'CONVERT'):
        for uv_mode in ('MESH_VERTEX', 'VERTEX', 'EDGE', 'FACE', 'ISLAND'):
            scenarios.append(('UV', variant, 'EDIT', uv_mode, None))

    for space, variant, state, sub_mode, point in scenarios:
        area = view if space == 'VIEW_3D' else uv_editor
        name = f"{space}/{variant}/{state}/{sub_mode}"

        def prepare():
            reset(context, obj, state, sub_mode if space == 'VIEW_3D' else 'FACE')
            if space == 'UV':
                with context.temp_override(area=area, region=window_region(area)):
                    context.tool_settings.use_uv_select_sync = False
                    bpy.ops.mesh.select_all(action='SELECT')
                    bpy.ops.uv_workbench.mode(mode=sub_mode)
                    bpy.ops.uv_workbench.command(action='ALL')

        prepare()
        with context.temp_override(area=area, region=window_region(area)):
            event = FakeEvent(*(point if point is not None else (200, 200)))
            menu = mm_menus.build(context, event, variant)
            if menu is None:
                assert space == 'VIEW_3D' and variant == 'CONVERT' and state == 'OBJECT', name
                continue
            items = []
            walk(menu, context, name, set(), items)
            built += 1
        for label, item in items:
            for which in ('run', 'option'):
                fn = getattr(item, which)
                if fn is None:
                    continue
                prepare()
                with context.temp_override(area=area, region=window_region(area)):
                    if space == 'VIEW_3D':
                        marking._TARGETS[marking.target_key(context)] = obj.name, tuple(on_mesh)
                    try:
                        fn(context)
                    except Exception as error:  # noqa: BLE001 - classify below
                        text = str(error)
                        if not any(token in text for token in EXPECTED) or isinstance(
                                error, (TypeError, AttributeError, KeyError, NameError, IndexError)):
                            failures.append((label + (" □" if which == 'option' else ""),
                                             traceback.format_exc(limit=3)))
                    ran += 1
                # Restore editors a command may have switched (UV Editor opening, paint modes).
                if context.mode not in {'OBJECT', 'EDIT_MESH'}:
                    bpy.ops.object.mode_set(mode='OBJECT')
                view.ui_type, uv_editor.ui_type = 'VIEW_3D', 'UV'
    print(f"BUILT {built} menus, RAN {ran} items", flush=True)

    # Gesture logic: RMB on a mesh, flick East into "UV", then South to "UV Shell".
    reset(context, obj, 'OBJECT')
    with context.temp_override(area=view, region=region):
        menu = mm_menus.build(context, FakeEvent(*on_mesh), 'MAIN')
        session = mm_engine.Session(context, menu, Vector(on_mesh))
        c = Vector(on_mesh)
        session.update(context, c + Vector((30, 2)))
        assert session.hovered_item()[0].label == "UV", session.hovered_item()
        session.update(context, c + Vector((100, 0)))
        assert len(session.levels) == 2 and session.levels[1].radial, "UV radial submenu did not spawn"
        session.update(context, c + Vector((100, -60)))
        assert session.hovered_item()[0].label == "UV Shell", session.hovered_item()
        session.update(context, c + Vector((2, 2)))
        assert len(session.levels) == 1, "returning to the centre should close the submenu"
        for key, expected in (('N', "Edge"), ('W', "Vertex"), ('S', "Face"), ('NE', "Object Mode"),
                              ('SW', "Vertex Face"), ('SE', "Multi"), ('NW', "Navigate Graph")):
            assert menu.radial[key].label == expected, (key, menu.radial[key].label)
        list_box = session.levels[0].list_box
        row = next(box for item, box in session.levels[0].rows if item and item.label == "UV Sets")
        session.update(context, Vector((row.x + 20, row.y + row.h / 2)))
        assert session.hovered_item()[0].label == "UV Sets"
        assert len(session.levels) == 2 and not session.levels[1].radial, "linear cascade did not open"
        radial_boxes = session.levels[0].boxes.values()
        assert not any(list_box.contains(Vector((b.x + b.w / 2, b.y + b.h / 2))) for b in radial_boxes), \
            "linear list must not cover the radial items"
        print(f"region {region.width}x{region.height}, list at {list_box.x:.0f},{list_box.y:.0f}", flush=True)
    print("PASS gesture: E → UV ▸ → S UV Shell, back to centre, linear cascade", flush=True)

    for label, trace in failures:
        print("FAIL", label, "\n   ", trace.strip().replace("\n", "\n    "), flush=True)
    print(f"FAILURES {len(failures)}", flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    run()

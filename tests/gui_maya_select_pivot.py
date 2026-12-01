"""Live: Maya marquee selection through the surface and Maya pivots (hold D) in Object and Edit Mode.

Run: Blender --factory-startup --enable-event-simulate --python tests/gui_maya_select_pivot.py
"""
import os
from pathlib import Path
import sys
import traceback

import bmesh
import bpy
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector
from mathutils.geometry import intersect_line_line_2d, intersect_point_tri_2d

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import mm_menus, pivot, topology

S = {}


def win():
    return bpy.context.window_manager.windows[0]


def region():
    return topology.window_region(S['view'])


def rv3d():
    return S['view'].spaces.active.region_3d


def project(world):
    return location_3d_to_region_2d(region(), rv3d(), Vector(world))


def screen(world):
    p = project(world)
    return round(region().x + p.x), round(region().y + p.y)


def ev(kind, value, xy, **mods):
    win().event_simulate(kind, value, x=xy[0], y=xy[1], **mods)


def override():
    return bpy.context.temp_override(window=win(), area=S['view'], region=region())


def hold(mods, value, xy):
    """Press or release the modifier keys themselves: a drag takes its modifiers from the keyboard state."""
    held = {}
    for name, key in (('shift', 'LEFT_SHIFT'), ('ctrl', 'LEFT_CTRL')):
        if mods.get(name):
            if value == 'PRESS':
                held[name] = True
            ev(key, value, xy, **(held if value == 'PRESS' else {}))


def drag(a, b, **mods):
    yield lambda: ev('MOUSEMOVE', 'NOTHING', a)
    if mods:
        yield lambda: hold(mods, 'PRESS', a)
    yield lambda: ev('LEFTMOUSE', 'PRESS', a, **mods)
    for t in (.25, .5, .75, 1.0):
        p = (round(a[0] + (b[0] - a[0]) * t), round(a[1] + (b[1] - a[1]) * t))
        yield lambda p=p: ev('MOUSEMOVE', 'NOTHING', p, **mods)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', b, **mods)
    if mods:
        yield lambda: hold(mods, 'RELEASE', b)
    yield lambda: None


def click(xy, **mods):
    yield lambda: ev('MOUSEMOVE', 'NOTHING', xy, **mods)
    yield lambda: ev('LEFTMOUSE', 'PRESS', xy, **mods)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', xy, **mods)
    yield lambda: None


def bm_of(obj):
    return bmesh.from_edit_mesh(obj.data)


def counts(obj):
    return obj.data.total_vert_sel, obj.data.total_edge_sel, obj.data.total_face_sel


def faces_touching(obj, a, b):
    """Reference: faces whose projection touches the window-space rectangle a–b (brute force)."""
    r = region()
    x0, x1 = sorted((a[0] - r.x, b[0] - r.x))
    y0, y1 = sorted((a[1] - r.y, b[1] - r.y))
    corners = [Vector((x0, y0)), Vector((x1, y0)), Vector((x1, y1)), Vector((x0, y1))]
    sides = list(zip(corners, corners[1:] + corners[:1]))
    centre = Vector(((x0 + x1) / 2, (y0 + y1) / 2))
    found = set()
    for face in bm_of(obj).faces:
        pts = [project(obj.matrix_world @ v.co) for v in face.verts]
        touch = any(x0 <= p.x <= x1 and y0 <= p.y <= y1 for p in pts)
        for p, q in zip(pts, pts[1:] + pts[:1]):
            touch = touch or any(intersect_line_line_2d(p, q, s, e) for s, e in sides)
        touch = touch or any(intersect_point_tri_2d(centre, pts[0], pts[i], pts[i + 1]) for i in range(1, len(pts) - 1))
        if touch:
            found.add(face.index)
    return found


def world_verts(obj):
    if obj.mode == 'EDIT':
        return sorted(tuple(round(c, 4) for c in obj.matrix_world @ v.co) for v in bm_of(obj).verts)
    return sorted(tuple(round(c, 4) for c in obj.matrix_world @ v.co) for v in obj.data.vertices)


def steps():
    uv_workbench.register()
    scene = bpy.context.scene
    s = scene.uv_workbench
    s.keyboard_profile = 'HYBRID'
    yield lambda: ev('ESC', 'PRESS', (400, 400))
    S['view'] = view = next(a for a in win().screen.areas if a.type == 'VIEW_3D')
    tools = scene.tool_settings
    cube = bpy.data.objects['Cube']
    r = region()
    cx, cy = r.x + r.width // 2, r.y + r.height // 2
    whole = ((cx - 320, cy - 320), (cx + 320, cy + 320))

    def edit(kind):
        with override():
            if bpy.context.mode != 'EDIT_MESH':
                bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_mode(type=kind)
            bpy.ops.mesh.select_all(action='DESELECT')
            bpy.ops.wm.tool_set_by_id(name='builtin.select_box')

    # ---------------------------------------------------------------- marquee through the surface
    yield lambda: edit('VERT')
    yield lambda: None
    assert not view.spaces.active.shading.show_xray
    yield from drag(*whole)
    assert counts(cube)[0] == 8, counts(cube)
    assert not view.spaces.active.shading.show_xray
    print("PASS marquee selects all 8 vertices of a shaded cube, the hidden one too", flush=True)

    def hidden():
        return min(bm_of(cube).verts, key=lambda v: (v.co - Vector((-1, 1, -1))).length)
    spot = screen(cube.matrix_world @ hidden().co)
    small = ((spot[0] - 12, spot[1] - 12), (spot[0] + 12, spot[1] + 12))
    yield from drag(*small, ctrl=True)
    assert counts(cube)[0] == 7 and not hidden().select, counts(cube)
    print("PASS Ctrl + marquee removes the hidden vertex", flush=True)
    yield from drag(*small, shift=True)
    assert counts(cube)[0] == 8, counts(cube)
    yield from drag(*small, shift=True)
    assert counts(cube)[0] == 7, counts(cube)
    print("PASS Shift + marquee toggles (Maya)", flush=True)
    yield from drag(*small, shift=True, ctrl=True)
    yield from drag(*small, shift=True, ctrl=True)
    assert counts(cube)[0] == 8, counts(cube)
    print("PASS Ctrl+Shift + marquee adds", flush=True)

    # One undo step per marquee.
    yield from drag(*small)
    assert counts(cube)[0] == 1, counts(cube)
    yield lambda: ev('Z', 'PRESS', (cx, cy))
    yield lambda: ev('Z', 'RELEASE', (cx, cy))
    yield lambda: None
    cube = bpy.data.objects['Cube']  # undo replaces the object's Python reference
    assert counts(cube)[0] == 8, counts(cube)
    print("PASS one Z undoes a marquee", flush=True)

    # Camera-Based Selection: only what is visible.
    def camera_based(state):
        s.camera_based_selection = state
        with override():
            bpy.ops.mesh.select_all(action='DESELECT')
    yield lambda: camera_based(True)
    yield from drag(*whole)
    assert counts(cube)[0] == 7, counts(cube)
    shade = view.spaces.active.shading
    def xray_on():
        shade.show_xray = True
        with override():
            bpy.ops.mesh.select_all(action='DESELECT')
    yield xray_on
    yield from drag(*whole)
    assert counts(cube)[0] == 7 and shade.show_xray, (counts(cube), shade.show_xray)
    yield lambda: setattr(shade, 'show_xray', False)
    yield lambda: camera_based(False)
    print("PASS Camera-Based Selection leaves the hidden vertex out", flush=True)

    # Faces: every face the marquee touches, hidden ones included.
    yield lambda: edit('FACE')
    yield lambda: None
    corner = screen((1, -1, 1))
    box = ((corner[0] - 30, corner[1] - 30), (corner[0] + 30, corner[1] + 30))
    yield from drag(*box)
    expected = faces_touching(cube, *box)
    got = {f.index for f in bm_of(cube).faces if f.select}
    assert got == expected and len(got) >= 3, (got, expected)
    print(f"PASS face marquee takes every touched face ({len(got)} of 6, hidden ones too)", flush=True)
    # A marquee inside one face, touching no edge, still takes it (and the face behind it).
    top = screen((0.2, -0.2, 1))
    inner = ((top[0] - 8, top[1] - 8), (top[0] + 8, top[1] + 8))
    yield from drag(*inner)
    expected = faces_touching(cube, *inner)
    got = {f.index for f in bm_of(cube).faces if f.select}
    assert got == expected and len(got) == 2, (got, expected)
    print("PASS a marquee inside a face selects it and the face behind it", flush=True)

    def whole_faces(state):
        s.select_whole_face = state
    yield lambda: whole_faces(False)
    yield from drag(*box)
    r = region()
    inside = set()
    for face in bm_of(cube).faces:
        centre = project(cube.matrix_world @ face.calc_center_median())
        if box[0][0] - r.x <= centre.x <= box[1][0] - r.x and box[0][1] - r.y <= centre.y <= box[1][1] - r.y:
            inside.add(face.index)
    got = {f.index for f in bm_of(cube).faces if f.select}
    assert got == inside and len(got) < len(faces_touching(cube, *box)), (got, inside)
    yield lambda: whole_faces(True)
    print("PASS Select Whole Faces off: the face centre has to be inside", flush=True)

    # Edges: touched edges.
    yield lambda: edit('EDGE')
    yield lambda: None
    yield from drag(*box)
    assert counts(cube)[1] >= 3, counts(cube)
    print(f"PASS edge marquee takes touched edges ({counts(cube)[1]})", flush=True)

    # Move tool (W): the drag outside the manipulator is the same marquee.
    def old_cursor_pivot():
        edit('VERT')
        with override():
            bpy.ops.mesh.select_all(action='SELECT')
        s.pivot3d_checked = True  # Exercise the W shortcut after the one-time migration has already run.
        tools.transform_pivot_point = 'CURSOR'
        scene.cursor.location = (100, 100, 100)
        view.spaces.active.show_gizmo = False
        view.spaces.active.show_gizmo_tool = False
    yield old_cursor_pivot
    yield lambda: ev('MOUSEMOVE', 'NOTHING', (cx, cy))
    yield lambda: ev('W', 'PRESS', (cx, cy))
    yield lambda: ev('W', 'RELEASE', (cx, cy))
    assert bpy.context.workspace.tools.from_space_view3d_mode('EDIT_MESH').idname == 'builtin.move'
    assert view.spaces.active.show_gizmo and view.spaces.active.show_gizmo_tool
    assert tools.transform_pivot_point == 'BOUNDING_BOX_CENTER'
    assert tuple(scene.cursor.location) == (100, 100, 100)
    print("PASS W reveals the Move gizmo and returns a stale cursor pivot to the selection", flush=True)
    with override():
        bpy.ops.mesh.select_all(action='DESELECT')
    yield from drag(*whole)
    assert counts(cube)[0] == 8, counts(cube)
    print("PASS with the Move tool the marquee selects through as well", flush=True)

    # Lasso through.
    def lasso_tool():
        edit('VERT')
        with override():
            bpy.ops.wm.tool_set_by_id(name='builtin.select_lasso')
    yield lasso_tool
    yield lambda: None
    loop = [(cx - 320, cy - 320), (cx + 320, cy - 320), (cx + 320, cy + 320), (cx - 320, cy + 320), (cx - 300, cy - 300)]
    yield lambda: ev('MOUSEMOVE', 'NOTHING', loop[0])
    yield lambda: ev('LEFTMOUSE', 'PRESS', loop[0])
    for a, b in zip(loop, loop[1:]):
        for t in (.34, .67, 1.0):
            p = (round(a[0] + (b[0] - a[0]) * t), round(a[1] + (b[1] - a[1]) * t))
            yield lambda p=p: ev('MOUSEMOVE', 'NOTHING', p)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', loop[-1])
    yield lambda: None
    assert counts(cube)[0] == 8, counts(cube)
    print("PASS lasso selects through", flush=True)

    # ---------------------------------------------------------------- pivot in Edit Mode
    def face_mode():
        edit('FACE')
        with override():
            bpy.ops.mesh.select_all(action='SELECT')
        tools.transform_pivot_point = 'MEDIAN_POINT'
        scene.cursor.location = (3, 3, 3)
        s.pivot_snap_orientation = False
    yield face_mode
    yield lambda: None
    before = world_verts(cube)
    target = Vector((1, -1, 1))
    near = screen(target + Vector((-.06, .06, 0)))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', near)
    yield lambda: ev('D', 'PRESS', near)
    yield lambda: None
    assert pivot.editing(win())
    labels = {item.label for item in mm_menus.pivot_menu(bpy.context).radial.values()}
    assert {"Center Pivot", "Reset Pivot", "Pin Component Pivot", "Reset Pivot Position"} <= labels, labels
    yield lambda: ev('LEFTMOUSE', 'PRESS', near)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', near)
    yield lambda: ev('D', 'RELEASE', near)
    yield lambda: None
    yield lambda: None
    assert not pivot.editing(win())
    assert bpy.context.mode == 'EDIT_MESH', bpy.context.mode
    assert tools.transform_pivot_point == 'CURSOR' and s.pivot3d_custom
    assert (scene.cursor.location - target).length < 1e-4, tuple(scene.cursor.location)
    assert (cube.matrix_world.translation - target).length < 1e-4, tuple(cube.matrix_world.translation)
    assert world_verts(cube) == before, "the geometry moved"
    assert counts(cube)[2] == 6, counts(cube)
    print("PASS Edit Mode: D + click puts the manipulator pivot and the origin on the vertex, geometry stays", flush=True)
    yield lambda: ev('W', 'PRESS', near)
    yield lambda: ev('W', 'RELEASE', near)
    assert tools.transform_pivot_point == 'CURSOR' and (scene.cursor.location - target).length < 1e-4
    print("PASS W preserves the manipulator pivot set through D", flush=True)

    # A new selection drops the custom pivot: manipulator back on the selection, 3D cursor back in its place.
    side = screen((1, 0.3, 0.2))
    yield from click(side)
    yield lambda: None
    yield lambda: None
    assert counts(cube)[2] == 1, counts(cube)
    assert tools.transform_pivot_point == 'MEDIAN_POINT' and not s.pivot3d_custom, tools.transform_pivot_point
    assert (scene.cursor.location - Vector((3, 3, 3))).length < 1e-4, tuple(scene.cursor.location)
    assert (cube.matrix_world.translation - target).length < 1e-4
    print("PASS a selection change puts the manipulator back on the selection (origin stays)", flush=True)

    # The add-on's own marquee drops it as well.
    def no_origin():
        s.pivot_origin = False
    yield no_origin
    at = screen(Vector((1, 1, 1)) + Vector((-.06, -.06, 0)))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', at)
    yield lambda: ev('D', 'PRESS', at)
    yield lambda: None
    yield lambda: ev('LEFTMOUSE', 'PRESS', at)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', at)
    yield lambda: ev('D', 'RELEASE', at)
    yield lambda: None
    assert tools.transform_pivot_point == 'CURSOR' and s.pivot3d_custom
    assert (scene.cursor.location - Vector((1, 1, 1))).length < 1e-4, tuple(scene.cursor.location)
    yield from drag(*whole)
    yield lambda: None
    yield lambda: None
    assert counts(cube)[2] == 6, counts(cube)
    assert tools.transform_pivot_point == 'MEDIAN_POINT' and not s.pivot3d_custom, tools.transform_pivot_point
    print("PASS a marquee selection drops the custom pivot too", flush=True)

    # Pin Component Pivot keeps it; pivot only (no origin) when "D Also Moves the Origin" is off.
    def pin(state, origin):
        s.pivot_pin, s.pivot_origin = state, origin
    yield lambda: pin(True, False)
    edge_mid = Vector((1, 0, 1))
    at = screen(edge_mid)
    yield lambda: ev('MOUSEMOVE', 'NOTHING', at)
    yield lambda: ev('D', 'PRESS', at)
    yield lambda: None
    yield lambda: ev('LEFTMOUSE', 'PRESS', at)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', at)
    yield lambda: ev('D', 'RELEASE', at)
    yield lambda: None
    assert (scene.cursor.location - edge_mid).length < 1e-4, tuple(scene.cursor.location)
    assert (cube.matrix_world.translation - target).length < 1e-4, "the origin moved although the option is off"
    print("PASS D + click on an edge snaps to its middle; with the option off the origin stays", flush=True)
    yield from click(screen((0.3, -1, 0.2)))
    yield lambda: None
    assert tools.transform_pivot_point == 'CURSOR' and s.pivot3d_custom
    print("PASS Pin Component Pivot keeps the pivot through a selection change", flush=True)
    yield lambda: pin(False, True)  # Maya: unpinning drops the pivot
    yield lambda: None
    assert tools.transform_pivot_point == 'MEDIAN_POINT' and not s.pivot3d_custom

    # Orientation: D + click on a face aligns the axes to it; a tap of D resets everything.
    def orient_on():
        s.pivot_snap_orientation = True
    yield orient_on
    face_at = screen((1, 0.3, 0.2))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', face_at)
    yield lambda: ev('D', 'PRESS', face_at)
    yield lambda: None
    yield lambda: ev('LEFTMOUSE', 'PRESS', face_at)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', face_at)
    yield lambda: ev('D', 'RELEASE', face_at)
    yield lambda: None
    yield lambda: None
    slot = scene.transform_orientation_slots[0]
    assert (scene.cursor.location - Vector((1, 0, 0))).length < 1e-4, tuple(scene.cursor.location)
    z_axis = scene.cursor.matrix.to_3x3() @ Vector((0, 0, 1))
    assert (z_axis - Vector((1, 0, 0))).length < 1e-4 and slot.type == 'CURSOR', (tuple(z_axis), slot.type)
    assert (cube.matrix_world.translation - Vector((1, 0, 0))).length < 1e-4
    print("PASS D + click on a face: pivot on its centre, axes along its normal", flush=True)
    yield lambda: (ev('D', 'PRESS', face_at), ev('D', 'RELEASE', face_at))
    yield lambda: None
    assert tools.transform_pivot_point == 'MEDIAN_POINT' and slot.type == 'GLOBAL' and not s.pivot3d_custom
    assert (scene.cursor.location - Vector((3, 3, 3))).length < 1e-4
    print("PASS a tap of D puts the manipulator back on the selection", flush=True)

    # Center Pivot in Edit Mode: bounding-box centre of the selected components.
    def centre_edit():
        with override():
            bpy.ops.mesh.select_all(action='DESELECT')
            bm = bm_of(cube)
            top_face = max(bm.faces, key=lambda f: (cube.matrix_world @ f.calc_center_median()).z)
            top_face.select_set(True)
            bmesh.update_edit_mesh(cube.data)
            bpy.ops.uv_workbench.shelf_action(action='CENTER')
    yield centre_edit
    yield lambda: None
    assert cube.matrix_world.translation.length < 1e-4, cube.matrix_world.translation
    assert tools.transform_pivot_point == 'CURSOR' and scene.cursor.location.length < 1e-4
    assert world_verts(cube) == before and bpy.context.mode == 'EDIT_MESH' and counts(cube)[2] == 1
    print("PASS shelf Center Pivot puts origin and manipulator at the object's center with only its top face selected", flush=True)
    with override():
        bpy.ops.uv_workbench.pivot(action='CENTER')
    yield lambda: None
    assert (cube.matrix_world.translation - Vector((0, 0, 1))).length < 1e-4, tuple(cube.matrix_world.translation)
    assert world_verts(cube) == before and bpy.context.mode == 'EDIT_MESH'
    assert tools.transform_pivot_point == 'CURSOR' and (scene.cursor.location - cube.matrix_world.translation).length < 1e-4
    print("PASS marking-menu Center Pivot aligns origin and manipulator at the center of the selected face", flush=True)

    # ---------------------------------------------------------------- pivot in Object Mode
    def object_mode():
        with override():
            bpy.ops.object.mode_set(mode='OBJECT')
            bpy.ops.object.select_all(action='DESELECT')
            cube.select_set(True)
            bpy.context.view_layer.objects.active = cube
            bpy.ops.wm.tool_set_by_id(name='builtin.select_box')
            bpy.ops.uv_workbench.pivot(action='CENTER')
            view.spaces.active.show_gizmo = False
            view.spaces.active.show_gizmo_tool = False
        with override():
            bpy.ops.ed.undo_push(message="Test: Object Mode")  # operators called from Python push no step
    yield object_mode
    yield lambda: None
    assert cube.matrix_world.translation.length < 1e-4, tuple(cube.matrix_world.translation)
    print("PASS Center Pivot in Object Mode: origin in the centre of the bounding box", flush=True)
    vertex = Vector((1, -1, -1))
    at = screen(vertex + Vector((-.05, .05, 0)))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', at)
    yield lambda: ev('D', 'PRESS', at)
    yield lambda: None
    assert tools.use_transform_data_origin, "D held in Object Mode: the manipulator should move origins"
    assert view.spaces.active.show_gizmo and view.spaces.active.show_gizmo_tool
    assert bpy.context.workspace.tools.from_space_view3d_mode('OBJECT').idname == 'builtin.move'
    print("PASS D in Object Mode shows Move handles starting from Select Box and hidden gizmos", flush=True)
    yield lambda: ev('LEFTMOUSE', 'PRESS', at)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', at)
    yield lambda: None
    yield lambda: ev('D', 'RELEASE', at)
    yield lambda: None
    assert not tools.use_transform_data_origin
    assert (cube.matrix_world.translation - vertex).length < 1e-4, tuple(cube.matrix_world.translation)
    assert world_verts(cube) == before and cube.select_get()
    assert tools.transform_pivot_point == 'BOUNDING_BOX_CENTER'
    print("PASS Object Mode: D + click puts the origin and manipulator on the same vertex", flush=True)
    yield lambda: ev('Z', 'PRESS', (cx, cy))
    yield lambda: ev('Z', 'RELEASE', (cx, cy))
    yield lambda: None
    cube = bpy.data.objects['Cube']
    assert cube.matrix_world.translation.length < 1e-4, tuple(cube.matrix_world.translation)
    assert world_verts(cube) == before
    print("PASS one Z undoes the origin change", flush=True)

    # Undo after D in Edit Mode: the origin and the mesh go back together, the geometry never jumps.
    def edit_again():
        with override():
            bpy.ops.object.mode_set(mode='EDIT')
            bpy.ops.mesh.select_mode(type='FACE')
            bpy.ops.mesh.select_all(action='SELECT')
            bpy.ops.ed.undo_push(message="Test: enter Edit Mode")
        s.pivot_snap_orientation = False
    yield edit_again
    yield lambda: None
    at = screen(Vector((1, -1, 1)) + Vector((-.06, .06, 0)))
    yield lambda: ev('MOUSEMOVE', 'NOTHING', at)
    yield lambda: ev('D', 'PRESS', at)
    yield lambda: None
    yield lambda: ev('LEFTMOUSE', 'PRESS', at)
    yield lambda: ev('LEFTMOUSE', 'RELEASE', at)
    yield lambda: ev('D', 'RELEASE', at)
    yield lambda: None
    yield lambda: None
    cube = bpy.data.objects['Cube']
    assert (cube.matrix_world.translation - Vector((1, -1, 1))).length < 1e-4
    seen = []
    for _ in range(2):
        yield lambda: ev('Z', 'PRESS', (cx, cy))
        yield lambda: ev('Z', 'RELEASE', (cx, cy))
        yield lambda: None
        yield lambda: None
        cube = bpy.data.objects['Cube']
        origin = tuple(round(c, 4) for c in cube.matrix_world.translation)
        seen.append((bpy.context.mode, origin))
        assert world_verts(cube) == before, ("the geometry jumped after undo", seen)
    assert seen[0] == ('EDIT_MESH', (0, 0, 0)), seen
    print(f"PASS one Z after D in Edit Mode brings the origin back, the geometry stays ({seen})", flush=True)
    def back_to_object():
        with override():
            if bpy.context.mode != 'OBJECT':
                bpy.ops.object.mode_set(mode='OBJECT')
            bpy.ops.wm.tool_set_by_id(name='builtin.select_box')
    yield back_to_object
    yield lambda: None

    # Object Mode marquee takes objects behind others; Shift toggles.
    def second():
        with override():
            bpy.ops.mesh.primitive_cube_add(size=1, location=(-3, 3, -2.4))
            bpy.ops.object.select_all(action='DESELECT')
    yield second
    yield lambda: None
    yield from drag(*whole)
    names = {o.name for o in bpy.context.selected_objects if o.type == 'MESH'}
    assert len(names) == 2, names
    yield from drag(*whole, shift=True)
    assert not [o for o in bpy.context.selected_objects if o.type == 'MESH']
    print("PASS Object Mode marquee selects both cubes; Shift toggles them off", flush=True)

    print("RESULT maya select and pivot passed", flush=True)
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

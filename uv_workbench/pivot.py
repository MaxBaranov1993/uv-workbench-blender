"""Maya pivots in the 3D View: hold D to edit the pivot, in Object Mode and in Edit Mode.

Maya 2026 (manipMoveContext, manipPivot, xform):
* D held = Edit Pivot. A click on a component snaps the pivot to it (a vertex, the middle of an edge, the
  centre of a face) and aligns its axes (snapPivotPos and snapPivotOri, both on by default).
  Shift+click: position only, Ctrl+click: orientation only.
* Object mode edits the object's pivot. Component mode keeps a pivot on the tool; it is dropped at the next
  selection change unless Pin Component Pivot is on (-pinPivot, off by default).
* Without a custom pivot the manipulator sits in the bounding-box centre of the selection.
* Center Pivot (xform -cpc): bounding-box centre of the selected components, otherwise of the object.

Blender: the object's pivot is its origin; the manipulator pivot is the 3D cursor with Pivot Point = 3D Cursor.
The cursor's own place, the pivot mode and the orientation come back when the custom pivot is dropped.
By request D sets both at once in Edit Mode: the manipulator pivot and the object's origin
("D Also Moves the Origin"; off gives Maya's component pivot that leaves the object alone).
"""

import time

import bmesh
import bpy
import gpu
import numpy as np
from bpy.props import EnumProperty
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_origin_3d, region_2d_to_vector_3d
from gpu_extras.batch import batch_for_shader
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import intersect_point_line

STRONG_LIMIT = 200_000  # elements up to which the selection is compared in Python; above, through the mesh arrays
ORIGIN_TYPES = {'MESH', 'CURVE', 'SURFACE', 'FONT', 'ARMATURE', 'LATTICE', 'META', 'GREASEPENCIL', 'CURVES',
                'POINTCLOUD'}
# Modal operators that have to finish before the selection is compared (a transform, a marquee, D itself).
WAIT_FOR = ('TRANSFORM_OT_', 'UV_WORKBENCH_OT_', 'VIEW3D_OT_', 'MESH_OT_')
# Modal operators whose mouse events D must not take: a drag of the manipulator, navigation, the marking menu.
FOREIGN_MODALS = ('TRANSFORM_OT_', 'VIEW3D_OT_', 'UV_WORKBENCH_OT_marking', 'UV_WORKBENCH_OT_mm_')

_EDITING = {}    # window pointer → running UVW_OT_pivot_point
_DRAW = {}       # window pointer → its draw handler
_SIGNATURE = {}  # scene session_uid → selection the custom pivot belongs to
_BEFORE_UNDO = {}
_STATE = {"busy": 0, "pending": False, "waited": 0}


def editing(window):
    """True while D is held in a 3D View of this window."""
    return window is not None and window.as_pointer() in _EDITING


def redraw_views():
    manager = getattr(bpy.context, "window_manager", None)
    for window in (manager.windows if manager else ()):
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


# ------------------------------------------------------------------ custom pivot state

def selected_hash(obj, bm):
    """Which components are selected, in every enabled select mode."""
    domains = [(name, elements) for name, elements in (('VERT', bm.verts), ('EDGE', bm.edges), ('FACE', bm.faces))
               if name in bm.select_mode]
    if max(len(elements) for _name, elements in domains) <= STRONG_LIMIT:
        return tuple(hash(tuple(e.index for e in elements if e.select)) for _name, elements in domains)
    # A heavy mesh: read the flags through the mesh arrays instead of a Python loop.
    obj.update_from_editmode()
    mesh = obj.data
    result = []
    for name, _elements in domains:
        collection = {'VERT': mesh.vertices, 'EDGE': mesh.edges, 'FACE': mesh.polygons}[name]
        flags = np.empty(len(collection), dtype=bool)
        collection.foreach_get('select', flags)
        result.append(hash(flags.tobytes()))
    return tuple(result)


def signature(context):
    """What is selected. A change of it drops the custom pivot, like Maya without Pin Component Pivot."""
    layer = context.view_layer
    edit = [obj for obj in layer.objects if obj.mode == 'EDIT' and obj.type == 'MESH']
    if edit:
        parts, seen = [], set()
        for obj in edit:
            mesh = obj.data
            if mesh.name in seen:
                continue
            seen.add(mesh.name)
            bm = bmesh.from_edit_mesh(mesh)
            key = (obj.name, mesh.total_vert_sel, mesh.total_edge_sel, mesh.total_face_sel)
            if mesh.total_vert_sel:
                # Equal counts can hide a different selection (a marquee over other components).
                key += selected_hash(obj, bm)
            parts.append(key)
        return 'EDIT', tuple(parts)
    return context.mode, tuple(sorted(obj.name for obj in layer.objects if obj.select_get(view_layer=layer)))


def remember_selection(context):
    _SIGNATURE[context.scene.session_uid] = signature(context)


def cursor_matrix(values):
    values = tuple(values)
    return Matrix([values[i:i + 4] for i in range(0, 16, 4)]) if any(values) else None


def place(context, point=None, rotation=None):
    """Put the manipulator pivot on a world point and / or give it an orientation (a 3×3 matrix).

    The position is the 3D cursor with Pivot Point = 3D Cursor; the orientation is the cursor's rotation with
    Transform Orientation = Cursor. Each of the two is taken over only when asked for."""
    scene = context.scene
    s, tools, cursor = scene.uv_workbench, scene.tool_settings, scene.cursor
    if not s.pivot3d_custom:
        s.pivot3d_cursor = [value for row in cursor.matrix for value in row]
        s.pivot3d_orientation = ""
        s.pivot3d_position = False
        s.pivot3d_custom = True
    location, quaternion = cursor.location.copy(), cursor.matrix.to_quaternion()
    if point is not None:
        if not s.pivot3d_position:
            s.pivot3d_mode = tools.transform_pivot_point
            s.pivot3d_position = True
        location = Vector(point)
        tools.transform_pivot_point = 'CURSOR'
    if rotation is not None:
        slot = scene.transform_orientation_slots[0]
        if not s.pivot3d_orientation:
            s.pivot3d_orientation = slot.type
        quaternion = rotation.to_quaternion()
        slot.type = 'CURSOR'
    cursor.matrix = Matrix.LocRotScale(location, quaternion, None)
    s.pivot3d_matrix = [value for row in cursor.matrix for value in row]
    remember_selection(context)
    redraw_views()


def reset_scene(scene, position=True, orientation=True, stale=False):
    """Drop the custom pivot of a scene (or only its position / orientation). True when something changed.

    stale: without a custom pivot of ours, a Pivot Point left on 3D Cursor goes to the selection as well."""
    s, tools, cursor = scene.uv_workbench, scene.tool_settings, scene.cursor
    if not s.pivot3d_custom:
        _SIGNATURE.pop(scene.session_uid, None)
        if not (stale and position) or tools.transform_pivot_point != 'CURSOR':
            return False
        tools.transform_pivot_point = 'BOUNDING_BOX_CENTER'  # Maya: bounding-box centre of the selection
        return True
    saved = cursor_matrix(s.pivot3d_cursor)
    location, quaternion = cursor.location.copy(), cursor.matrix.to_quaternion()
    changed = False
    if position and s.pivot3d_position:
        if tools.transform_pivot_point == 'CURSOR':
            try:
                tools.transform_pivot_point = s.pivot3d_mode or 'BOUNDING_BOX_CENTER'
            except TypeError:
                tools.transform_pivot_point = 'BOUNDING_BOX_CENTER'
        if saved is not None:
            location = saved.translation
        s.pivot3d_position = False
        changed = True
    if orientation and s.pivot3d_orientation:
        slot = scene.transform_orientation_slots[0]
        if slot.type == 'CURSOR':
            try:
                slot.type = s.pivot3d_orientation
            except TypeError:  # a custom orientation that was removed meanwhile
                slot.type = 'GLOBAL'
        if saved is not None:
            quaternion = saved.to_quaternion()
        s.pivot3d_orientation = ""
        changed = True
    cursor.matrix = Matrix.LocRotScale(location, quaternion, None)
    if not s.pivot3d_position and not s.pivot3d_orientation:
        s.pivot3d_custom = False
        _SIGNATURE.pop(scene.session_uid, None)
    else:
        s.pivot3d_matrix = [value for row in cursor.matrix for value in row]
    return changed


def reset(context, position=True, orientation=True, stale=True):
    """Drop the custom pivot: the manipulator goes back to the selection. Returns True when something changed."""
    changed = reset_scene(context.scene, position, orientation, stale)
    redraw_views()
    return changed


STATE_PROPS = ('pivot3d_custom', 'pivot3d_position', 'pivot3d_mode', 'pivot3d_orientation')


def snapshot(scene):
    s = scene.uv_workbench
    return ({name: getattr(s, name) for name in STATE_PROPS}, tuple(s.pivot3d_cursor), tuple(s.pivot3d_matrix),
            scene.cursor.matrix.copy(), scene.tool_settings.transform_pivot_point,
            scene.transform_orientation_slots[0].type, _SIGNATURE.get(scene.session_uid))


def restore(scene, saved):
    """Esc while D is held: everything as it was when D went down."""
    props, cursor_props, pivot_matrix, matrix, mode, orientation, sig = saved
    s = scene.uv_workbench
    for name, value in props.items():
        setattr(s, name, value)
    s.pivot3d_cursor = cursor_props
    s.pivot3d_matrix = pivot_matrix
    scene.cursor.matrix = matrix
    scene.tool_settings.transform_pivot_point = mode
    try:
        scene.transform_orientation_slots[0].type = orientation
    except TypeError:
        pass
    if sig is None:
        _SIGNATURE.pop(scene.session_uid, None)
    else:
        _SIGNATURE[scene.session_uid] = sig
    redraw_views()


def modal_running(context):
    for window in context.window_manager.windows:
        for operator in window.modal_operators:
            if operator.bl_idname.startswith(WAIT_FOR):
                return True
    return False


def check():
    """Timer: drop the custom pivot once the selection it was made for has changed."""
    context = bpy.context
    scene = getattr(context, "scene", None)
    if scene is None or getattr(scene, "uv_workbench", None) is None:
        _STATE["pending"] = False
        return None
    try:
        # A transform, a marquee or D itself is still running (give up waiting after a minute).
        if (_STATE["busy"] or modal_running(context)) and _STATE["waited"] < 600:
            _STATE["waited"] += 1
            return .1
    except (AttributeError, ReferenceError):
        pass
    _STATE["pending"], _STATE["waited"] = False, 0
    try:
        s = scene.uv_workbench
        if not s.pivot3d_custom or s.pivot_pin:
            return None
        if s.pivot3d_position and scene.tool_settings.transform_pivot_point != 'CURSOR':
            reset(context, orientation=False)  # another pivot mode was chosen by hand: give the 3D cursor back
            if not s.pivot3d_custom:
                return None
        now = signature(context)
        before = _SIGNATURE.setdefault(scene.session_uid, now)  # first look after loading a file
        if now != before:
            reset(context)
    except (AttributeError, ReferenceError, RuntimeError):
        pass
    return None


def schedule_check():
    if not _STATE["pending"]:
        _STATE["pending"] = True
        bpy.app.timers.register(check, first_interval=0.0)


@bpy.app.handlers.persistent
def on_depsgraph(scene, _depsgraph):
    # Every selection path ends in a dependency-graph update (the add-on's own ones as a geometry update), so
    # any update is a reason to look; the comparison itself runs once, from a timer, after modal tools finished.
    if _STATE["busy"] or _STATE["pending"]:
        return
    s = getattr(scene, "uv_workbench", None)
    if s is None or not s.pivot3d_custom or s.pivot_pin:
        return
    schedule_check()


def adopt_stale_cursor_pivot():
    """1.12.3 left Pivot Point on 3D Cursor after D (it had no way back but a tap of D). Once per scene, with the
    Maya hotkeys on, such a pivot goes back to the selection; the 3D cursor itself is not touched."""
    for scene in bpy.data.scenes:
        s = getattr(scene, "uv_workbench", None)
        if s is None or s.pivot3d_checked:
            continue
        s.pivot3d_checked = True
        if (s.navigation_hotkeys and not s.pivot3d_custom
                and scene.tool_settings.transform_pivot_point == 'CURSOR'):
            scene.tool_settings.transform_pivot_point = 'BOUNDING_BOX_CENTER'
    return None


@bpy.app.handlers.persistent
def before_undo(scene):
    s = scene.uv_workbench
    if s.pivot3d_custom:
        _BEFORE_UNDO[scene.session_uid] = (s.pivot3d_position, s.pivot3d_mode, s.pivot3d_orientation,
                                           tuple(s.pivot3d_cursor))


@bpy.app.handlers.persistent
def after_undo(scene):
    # Edit Mesh undo loads Scene properties, but keeps the cursor and tool settings from the live scene.
    _SIGNATURE.pop(scene.session_uid, None)
    previous = _BEFORE_UNDO.pop(scene.session_uid, None)
    s = scene.uv_workbench
    if not (previous or s.pivot3d_custom):
        return
    tools, cursor, slot = scene.tool_settings, scene.cursor, scene.transform_orientation_slots[0]
    had_position, old_mode, old_orientation, old_cursor = previous or (False, '', '', ())
    position = s.pivot3d_custom and s.pivot3d_position
    orientation = s.pivot3d_orientation if s.pivot3d_custom else ''
    current = cursor_matrix(s.pivot3d_matrix) if s.pivot3d_custom else None
    backup = cursor_matrix(old_cursor)
    location, rotation = cursor.location.copy(), cursor.matrix.to_quaternion()
    if position:
        tools.transform_pivot_point = 'CURSOR'
        if current is not None:
            location = current.translation
    elif had_position:
        try:
            tools.transform_pivot_point = old_mode or 'BOUNDING_BOX_CENTER'
        except TypeError:
            tools.transform_pivot_point = 'BOUNDING_BOX_CENTER'
        if backup is not None:
            location = backup.translation
    if orientation:
        slot.type = 'CURSOR'
        if current is not None:
            rotation = current.to_quaternion()
    elif old_orientation:
        try:
            slot.type = old_orientation
        except TypeError:
            slot.type = 'GLOBAL'
        if backup is not None:
            rotation = backup.to_quaternion()
    cursor.matrix = Matrix.LocRotScale(location, rotation, None)
    redraw_views()


def undo_handlers():
    handlers = bpy.app.handlers
    return ((handlers.undo_pre, before_undo), (handlers.redo_pre, before_undo),
            (handlers.undo_post, after_undo), (handlers.redo_post, after_undo))


@bpy.app.handlers.persistent
def on_load(*_args):
    end_editing()
    _SIGNATURE.clear()
    _BEFORE_UNDO.clear()
    _STATE.update(busy=0, pending=False, waited=0)
    bpy.app.timers.register(adopt_stale_cursor_pivot, first_interval=0.0)


# ------------------------------------------------------------------ origins

def movable(obj):
    """Objects whose origin can move: they have data of their own to shift the other way."""
    data = obj.data
    return (obj.type in ORIGIN_TYPES and data is not None and obj.library is None and data.library is None
            and not obj.override_library)


def origin_objects(objects):
    return [obj for obj in objects if movable(obj)]


def selected_or_active(context):
    return list(context.selected_objects) or ([context.active_object] if context.active_object else [])


def keep_other_users(context, obj, offsets):
    """The data moved the other way under one object; every other object using the same data keeps its
    geometry in place (its origin shifts by the same local offset), and so do its children."""
    others = [(other, other.matrix_world.copy(), [(child, child.matrix_world.copy()) for child in other.children])
              for other in bpy.data.objects if other is not obj and other.data == obj.data and other.library is None]
    if not others:
        return
    offset = Matrix.Translation(offsets)
    for other, world, _children in others:
        other.matrix_world = world @ offset
    context.view_layer.update()
    for _other, _world, children in others:
        for child, world in children:
            child.matrix_world = world


def align_to_origins(context, objects, *, editing):
    """Put the shared manipulator on the newly centered origin(s)."""
    reset_scene(context.scene)
    if editing:
        active = context.view_layer.objects.active
        owner = active if active in objects else objects[0]
        place(context, owner.matrix_world.translation)
    else:
        context.tool_settings.transform_pivot_point = 'BOUNDING_BOX_CENTER'
        redraw_views()


def set_origins(context, targets, *, align=False):
    """Move object origins to world points; the geometry stays where it is. targets: [(object, point)].
    Returns the number of origins that reached their point.

    Blender's own operator does it (shape keys and children are handled there); it needs Object Mode, so Edit
    Mode is left for the call and entered again. An Edit Mode undo step stores the mesh only, not the object's
    place, so the change is recorded as an Object Mode step before Edit Mode returns: one undo brings back both.
    Objects that share their data are moved once; the other users keep their geometry in place."""
    seen, work = set(), []
    for obj, point in targets:
        if movable(obj) and obj.data.name not in seen:
            seen.add(obj.data.name)
            work.append((obj, Vector(point)))
    if not work:
        return 0
    scene = context.scene
    saved = scene.cursor.matrix.copy()
    was_edit = context.mode == 'EDIT_MESH'
    moved = []
    _STATE["busy"] += 1
    try:
        try:
            if was_edit:
                bpy.ops.object.mode_set(mode='OBJECT')
            for obj, point in work:
                local = obj.matrix_world.inverted_safe() @ point
                scene.cursor.location = point
                with context.temp_override(selected_editable_objects=[obj], selected_objects=[obj],
                                           active_object=obj, object=obj):
                    bpy.ops.object.origin_set('EXEC_DEFAULT', False, type='ORIGIN_CURSOR')
                context.view_layer.update()
                if (obj.matrix_world.translation - point).length <= 1e-4 * max(1.0, point.length):
                    moved.append(obj)
                    keep_other_users(context, obj, local)
        finally:
            scene.cursor.matrix = saved
            if align and moved:
                align_to_origins(context, moved, editing=was_edit)
                scene.update_tag()
                for obj in moved:
                    obj.update_tag()
            if was_edit:
                if moved and not align:
                    bpy.ops.ed.undo_push(message="Move Origin")
                bpy.ops.object.mode_set(mode='EDIT')
                if align and moved:
                    remember_selection(context)
    finally:
        _STATE["busy"] -= 1
    return len(moved)


def edit_objects(context):
    seen, objects = set(), []
    for obj in context.view_layer.objects:
        if obj.mode == 'EDIT' and obj.type == 'MESH' and obj.data.name not in seen:
            seen.add(obj.data.name)
            objects.append(obj)
    return objects


def selection_owners(context):
    """Edit-mode objects that own the selected components (all of them when nothing is selected)."""
    objects = edit_objects(context)
    return [obj for obj in objects if obj.data.total_vert_sel] or objects


def box_centre(points):
    low = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
    high = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    return (low + high) * .5


def component_centres(context):
    """Maya xform -cpc: the bounding-box centre of the selected components, else of the whole mesh."""
    objects = edit_objects(context)
    selected = any(obj.data.total_vert_sel for obj in objects)
    targets = []
    for obj in objects:
        if selected and not obj.data.total_vert_sel:
            continue
        bm = bmesh.from_edit_mesh(obj.data)
        points = [v.co for v in bm.verts if (v.select if selected else not v.hide)]
        if points:
            targets.append((obj, obj.matrix_world @ box_centre(points)))
    return targets


def geometry_centre(obj):
    """World centre of an object's own bounding box (its data, without modifiers)."""
    return obj.matrix_world @ box_centre([Vector(corner) for corner in obj.bound_box])


def center_pivot(context):
    """Center Pivot in any mode: the origin goes to the centre of the geometry, the manipulator follows."""
    if context.mode == 'EDIT_MESH':
        targets = component_centres(context)
        if not targets:
            raise ValueError("The mesh has no geometry")
    else:
        objects = origin_objects(selected_or_active(context))
        if not objects:
            raise ValueError("Select an object with geometry")
        targets = [(obj, geometry_centre(obj)) for obj in objects]
    return set_origins(context, targets, align=True)


def bake_pivot(context):
    """Maya Bake Pivot: the object's origin takes the place of the custom manipulator pivot."""
    scene = context.scene
    if scene.tool_settings.transform_pivot_point != 'CURSOR':
        raise ValueError("Place a pivot first: hold D and click")
    point = scene.cursor.location.copy()
    objects = selection_owners(context) if context.mode == 'EDIT_MESH' else origin_objects(selected_or_active(context))
    if not objects:
        raise ValueError("Select an object with geometry")
    moved = set_origins(context, [(obj, point) for obj in objects])
    remember_selection(context)
    return moved


# ------------------------------------------------------------------ what is under the pointer

def axes(x, z):
    """Rotation matrix with Z along z and X as close to x as possible."""
    z = z.normalized() if z.length > 1e-9 else Vector((0, 0, 1))
    x = x - z * x.dot(z)
    if x.length < 1e-9:
        x = z.orthogonal()
    x.normalize()
    y = z.cross(x).normalized()
    return Matrix((x, y, z)).transposed()


def edge_normal(edge):
    normal = Vector()
    for face in edge.link_faces:
        normal += face.normal
    if normal.length < 1e-9:
        normal = edge.verts[0].normal + edge.verts[1].normal
    return normal


def bmesh_candidates(obj, bm, face):
    """Vertices, edges and the centre of an edit-mesh face, with the orientation Maya gives the pivot."""
    world = obj.matrix_world
    rot = world.to_3x3()
    normals = rot.inverted_safe().transposed()
    verts = []
    for vert in face.verts:
        hint = next((edge.other_vert(vert).co - vert.co for edge in vert.link_edges), Vector((1, 0, 0)))
        verts.append((world @ vert.co, axes(rot @ hint, normals @ vert.normal)))
    edges = []
    for edge in face.edges:
        a, b = (world @ v.co for v in edge.verts)
        edges.append((a, b, axes(b - a, normals @ edge_normal(edge))))
    first = face.edges[0]
    direction = rot @ (first.verts[1].co - first.verts[0].co)
    return verts, edges, (world @ face.calc_center_median(), axes(direction, normals @ face.normal))


def mesh_candidates(obj, depsgraph, index, world):
    """The same for an object that is not being edited (its evaluated mesh); position only.
    world: the matrix the ray cast returned (an instance of a collection sits elsewhere than its source)."""
    if obj.type != 'MESH':
        return None
    mesh = obj.evaluated_get(depsgraph).data
    if not 0 <= index < len(mesh.polygons):
        return None
    polygon = mesh.polygons[index]
    points = [world @ mesh.vertices[i].co for i in polygon.vertices]
    edges = [(a, b, None) for a, b in zip(points, points[1:] + points[:1])]
    return [(p, None) for p in points], edges, (world @ polygon.center, None)


def find(context, region, rv3d, space, mouse, cache):
    """What a click at the region position hits: {'kind', 'point', 'rotation', 'object'} or None."""
    origin = region_2d_to_origin_3d(region, rv3d, mouse, clamp=space.clip_end)
    direction = region_2d_to_vector_3d(region, rv3d, mouse)
    depsgraph = context.evaluated_depsgraph_get()
    hit, location, _normal, index, obj, matrix = context.scene.ray_cast(depsgraph, origin, direction)
    if not hit or obj is None:
        return None
    target = {'kind': 'SURFACE', 'point': location.copy(), 'rotation': None, 'object': obj}
    exact = None if context.scene.uv_workbench.pivot_snap_position else location.copy()
    candidates = None
    if obj.type == 'MESH' and obj.mode == 'EDIT':
        bm = bmesh.from_edit_mesh(obj.data)
        cached = cache.get(obj.name)
        if cached is None:
            bm.verts.index_update()
            visible = [f for f in bm.faces if not f.hide]
            tree = BVHTree.FromPolygons([v.co for v in bm.verts],
                                        [[v.index for v in f.verts] for f in visible]) if visible else None
            cached = cache[obj.name] = (tree, visible)
        tree, visible = cached
        if tree is not None:
            _co, _no, face_index, _distance = tree.find_nearest(obj.matrix_world.inverted_safe() @ location)
            if face_index is not None and 0 <= face_index < len(visible):
                candidates = bmesh_candidates(obj, bm, visible[face_index])
    else:
        candidates = mesh_candidates(obj, depsgraph, index, matrix.copy())
    if candidates is None:
        return target
    verts, edges, centre = candidates
    scale = context.preferences.system.ui_scale or 1.0

    def distance(point):
        screen = location_3d_to_region_2d(region, rv3d, point)
        return (screen - mouse).length if screen is not None else float('inf')

    near, (point, rotation) = min(((distance(p), (p, r)) for p, r in verts), key=lambda item: item[0])
    if near <= 12 * scale:
        return {'kind': 'VERTEX', 'point': exact or point.copy(), 'rotation': rotation, 'object': obj}
    best = None
    for a, b, rotation in edges:
        sa, sb = location_3d_to_region_2d(region, rv3d, a), location_3d_to_region_2d(region, rv3d, b)
        if sa is None or sb is None:
            continue
        closest, factor = intersect_point_line(mouse, sa, sb)
        closest = sa if factor < 0 else sb if factor > 1 else closest
        gap = (closest - mouse).length
        if gap <= 8 * scale and (best is None or gap < best[0]):
            best = (gap, (a + b) * .5, rotation)
    if best is not None:
        return {'kind': 'EDGE', 'point': exact or best[1], 'rotation': best[2], 'object': obj}
    return {'kind': 'FACE', 'point': exact or centre[0].copy(), 'rotation': centre[1], 'object': obj}


# ------------------------------------------------------------------ hold D

class UVW_OT_pivot_point(bpy.types.Operator):
    """Maya D: hold D and click a vertex, an edge or a face to put the pivot there. Object Mode moves the origin (dragging the manipulator moves it freely); Edit Mode places the manipulator pivot and the origin. A short tap of D puts the manipulator back on the selection"""
    bl_idname = "uv_workbench.pivot_point"
    bl_label = "Edit Pivot (D)"
    bl_options = {'INTERNAL', 'MODAL_PRIORITY'}

    @classmethod
    def poll(cls, context):
        return bool(context.area and context.area.type == 'VIEW_3D' and context.window
                    and context.mode in {'OBJECT', 'EDIT_MESH'})

    def invoke(self, context, event):
        self.key = context.window.as_pointer()
        if self.key in _EDITING:
            return {'CANCELLED'}
        self.area = context.area
        self.space = self.area.spaces.active
        # The quadrant under the pointer in Quad View; the main region otherwise.
        if context.region is not None and context.region.type == 'WINDOW' and context.region_data is not None:
            self.region, self.rv3d = context.region, context.region_data
        else:
            self.region = next(r for r in self.area.regions if r.type == 'WINDOW')
            self.rv3d = self.space.region_3d
        self.scene = context.scene
        self.object_mode = context.mode == 'OBJECT'
        self.started = time.monotonic()
        self.used = self.changed = self.moved = self.dragging = self.passing = False
        self.saved = snapshot(context.scene)
        self.hover = self.pending = self.last_object = None
        self.cache = {}
        tools = context.tool_settings
        self.origins_only = tools.use_transform_data_origin
        self.saved_tool = None
        self.saved_gizmo = None
        if self.object_mode:
            current_tool = context.workspace.tools.from_space_view3d_mode('OBJECT', create=False)
            self.saved_tool = current_tool.idname if current_tool is not None else None
            self.saved_gizmo = (self.space.show_gizmo, self.space.show_gizmo_tool)
            from .maya_keys import move_tool
            move_tool(context)
            tools.use_transform_data_origin = True  # dragging the manipulator moves the origin, as in Maya
            text = ("Pivot  ·  click a vertex, edge or face: the origin goes there  ·  drag the manipulator to move "
                    "the origin  ·  RMB: pivot menu  ·  release D to finish")
        else:
            text = ("Pivot  ·  click a vertex, edge or face (Shift: position only, Ctrl: orientation only)  ·  "
                    "RMB: pivot menu  ·  release D to keep it  ·  tap D: back to the selection")
        self.area.header_text_set(text)
        _DRAW[self.key] = bpy.types.SpaceView3D.draw_handler_add(self.draw_overlay, (), 'WINDOW', 'POST_PIXEL')
        _EDITING[self.key] = self
        context.window_manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    # -- drawing

    def draw_overlay(self):
        if bpy.context.region != self.region or self.hover is None:
            return
        centre = location_3d_to_region_2d(self.region, self.rv3d, self.hover['point'])
        if centre is None:
            return
        from math import cos, pi, sin
        scale = bpy.context.preferences.system.ui_scale or 1.0
        radius = 7 * scale
        ring = [(centre.x + cos(i * pi / 12) * radius, centre.y + sin(i * pi / 12) * radius) for i in range(25)]
        cross = [(centre.x - radius * 1.6, centre.y), (centre.x + radius * 1.6, centre.y),
                 (centre.x, centre.y - radius * 1.6), (centre.x, centre.y + radius * 1.6)]
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        gpu.state.blend_set('ALPHA')
        try:
            shader.bind()
            for width, color in ((4, (0.0, 0.0, 0.0, .7)), (2, (1.0, .85, .1, 1.0))):
                gpu.state.line_width_set(width)
                shader.uniform_float('color', color)
                batch_for_shader(shader, 'LINE_STRIP', {'pos': ring}).draw(shader)
                batch_for_shader(shader, 'LINES', {'pos': cross}).draw(shader)
        finally:
            gpu.state.line_width_set(1)
            gpu.state.blend_set('NONE')

    # -- helpers

    def mouse(self, event):
        return Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))

    def inside(self, event):
        point = self.mouse(event)
        if not (0 <= point.x < self.region.width and 0 <= point.y < self.region.height):
            return False
        # The toolbar, the sidebar and the header overlap the view.
        return not any(r.type != 'WINDOW' and r.width > 1 and r.height > 1
                       and r.x <= event.mouse_x < r.x + r.width and r.y <= event.mouse_y < r.y + r.height
                       for r in self.area.regions)

    def manipulator_axes(self, context):
        kind = context.scene.transform_orientation_slots[0].type
        active = context.active_object
        try:
            if kind in {'LOCAL', 'NORMAL', 'GIMBAL'} and active is not None:
                matrix = active.matrix_world.to_3x3().normalized()
            elif kind == 'PARENT' and active is not None and active.parent is not None:
                matrix = active.parent.matrix_world.to_3x3().normalized()
            elif kind == 'CURSOR':
                matrix = context.scene.cursor.matrix.to_3x3()
            elif kind == 'VIEW':
                matrix = self.rv3d.view_matrix.inverted().to_3x3()
            elif kind == 'GLOBAL':
                matrix = Matrix.Identity(3)
            else:
                matrix = context.scene.transform_orientation_slots[0].custom_orientation.matrix
        except AttributeError:
            matrix = Matrix.Identity(3)
        return [matrix.col[i].normalized() for i in range(3)]

    def on_manipulator(self, context, event):
        """Object Mode: a press on the manipulator belongs to it (the drag moves the origin).
        Blender does not tell which handle is under the pointer, so the handles are located on the screen."""
        space = self.space
        if not space.show_gizmo or not context.selected_objects:
            return False
        tool = context.workspace.tools.from_space_view3d_mode('OBJECT', create=False)
        name = tool.idname if tool is not None else ""
        arrows = (name in {'builtin.move', 'builtin.scale', 'builtin.transform'}
                  or space.show_gizmo_object_translate or space.show_gizmo_object_scale)
        ball = name in {'builtin.rotate', 'builtin.transform'} or space.show_gizmo_object_rotate
        if not (arrows or ball):
            return False
        mode = context.tool_settings.transform_pivot_point
        active = context.active_object
        if mode == 'CURSOR':
            centre = context.scene.cursor.location
        elif mode == 'ACTIVE_ELEMENT' and active is not None and active.select_get():
            centre = active.matrix_world.translation
        else:
            origins = [obj.matrix_world.translation for obj in context.selected_objects]
            centre = box_centre(origins) if mode == 'BOUNDING_BOX_CENTER' else sum(origins, Vector()) / len(origins)
        project = lambda point: location_3d_to_region_2d(self.region, self.rv3d, point)
        middle = project(centre)
        if middle is None:
            return False
        scale = context.preferences.system.ui_scale or 1.0
        length = context.preferences.view.gizmo_size * scale * 1.2  # the arrows, in pixels
        mouse = self.mouse(event)
        gap = (mouse - middle).length
        if gap <= length * (1.1 if ball else .35):  # the rotation ball, or the centre and the plane handles
            return True
        if not arrows:
            return False
        side = project(centre + self.rv3d.view_matrix.inverted().col[0].xyz.normalized())
        per_unit = (side - middle).length if side is not None else 0.0
        if per_unit < 1e-6:
            return False
        for axis in self.manipulator_axes(context):
            tip = project(centre + axis * (length / per_unit))
            if tip is None or (tip - middle).length < 1e-6:
                continue
            closest, factor = intersect_point_line(mouse, middle, tip)
            closest = middle if factor < 0 else tip if factor > 1 else closest
            if (closest - mouse).length <= 12 * scale:
                return True
        return False

    def other_modal(self, context):
        """A transform started from the manipulator, the marking menu…: their events are theirs."""
        return any(operator.bl_idname.startswith(FOREIGN_MODALS) for operator in context.window.modal_operators)

    def pick(self, context, event, apply):
        with context.temp_override(area=self.area, region=self.region):
            target = find(context, self.region, self.rv3d, self.space, self.mouse(event), self.cache)
        self.hover = target
        self.area.tag_redraw()
        if not apply or target is None:
            return
        if self.object_mode:
            self.pending = target
            return
        s = context.scene.uv_workbench
        rotation = target['rotation'] if (event.ctrl or (s.pivot_snap_orientation and not event.shift)) else None
        if event.ctrl and rotation is None:
            return
        # Ctrl: orientation only, the pivot stays where it is.
        place(context, None if event.ctrl else target['point'], rotation)
        self.last_object = target['object']
        self.changed = True
        self.moved = self.moved or not event.ctrl

    def apply_object(self, context):
        """Object Mode: the origins of the selected objects go to the clicked component."""
        target, self.pending = self.pending, None
        if target is None:
            return
        selected = list(context.selected_objects)
        objects = origin_objects(selected if selected else [target['object']])
        if not objects:
            self.report({'WARNING'}, "The selected objects have no origin that can move")
            return
        try:
            moved = set_origins(context, [(obj, target['point']) for obj in objects], align=True)
        except RuntimeError as error:
            self.report({'WARNING'}, str(error).strip().splitlines()[-1])
            return
        if moved:
            bpy.ops.ed.undo_push(message="Edit Pivot")
            self.changed = True

    def release(self, context):
        tap = not self.used and time.monotonic() - self.started < .3
        s = context.scene.uv_workbench
        try:
            if tap:
                # Scene settings are part of an Object Mode undo step; an Edit Mode step stores the mesh only.
                if reset(context) and self.object_mode:
                    bpy.ops.ed.undo_push(message="Reset Pivot")
            elif self.object_mode:
                if self.dragging and self.pending is not None:
                    self.apply_object(context)  # D came up before the mouse button
            elif self.changed and context.mode == 'EDIT_MESH':
                # The pivot may have been reset from the menu meanwhile: then there is nothing to give the origin.
                placed = s.pivot3d_position and context.tool_settings.transform_pivot_point == 'CURSOR'
                if self.moved and placed and s.pivot_origin:
                    owners = selection_owners(context)
                    last = self.last_object
                    if not any(obj.data.total_vert_sel for obj in owners) and last is not None and last.mode == 'EDIT':
                        owners = [last]
                    point = context.scene.cursor.location.copy()
                    self.cache.clear()
                    with context.temp_override(area=self.area, region=self.region):
                        set_origins(context, [(obj, point) for obj in owners])
                if s.pivot3d_custom:
                    remember_selection(context)
        except RuntimeError as error:
            self.report({'WARNING'}, str(error).strip().splitlines()[-1])
        self.finish(context)
        return {'FINISHED'}

    def finish(self, context):
        if _EDITING.get(self.key) is self:
            del _EDITING[self.key]
            handle = _DRAW.pop(self.key, None)
            if handle is not None:
                bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
        try:
            if self.object_mode:
                self.scene.tool_settings.use_transform_data_origin = self.origins_only
                # Like Maya, releasing D returns to whatever tool (Rotate, Scale, Select…) was active before D.
                if self.saved_tool and self.saved_tool != 'builtin.move' and context is not None:
                    try:
                        with context.temp_override(area=self.area, region=self.region):
                            bpy.ops.wm.tool_set_by_id(name=self.saved_tool)
                    except (RuntimeError, ReferenceError, TypeError):
                        pass
                if self.saved_gizmo is not None:
                    self.space.show_gizmo, self.space.show_gizmo_tool = self.saved_gizmo
            self.area.header_text_set(None)
            self.area.tag_redraw()
        except ReferenceError:
            pass

    def cancel(self, context):
        self.finish(context)

    # -- events

    def modal(self, context, event):
        try:
            return self.handle_event(context, event)
        except Exception as error:  # never leave D dead: Blender drops a modal that raised without calling cancel()
            self.finish(context)
            self.report({'ERROR'}, f"Edit Pivot: {error}")
            return {'CANCELLED'}

    def handle_event(self, context, event):
        kind, value = event.type, event.value
        if (_EDITING.get(self.key) is not self or context.scene != self.scene
                or context.mode != ('OBJECT' if self.object_mode else 'EDIT_MESH')):
            self.finish(context)
            return {'CANCELLED', 'PASS_THROUGH'}
        if kind == 'D':
            if value == 'RELEASE':
                return self.release(context)
            return {'RUNNING_MODAL'}  # key repeat while held
        if kind == 'WINDOW_DEACTIVATE':
            self.finish(context)
            return {'CANCELLED'}
        if kind == 'RIGHTMOUSE' and value == 'PRESS':
            self.used = True  # the pivot marking menu
        if self.passing:
            if kind == 'LEFTMOUSE' and value == 'RELEASE':
                self.passing = False
            return {'PASS_THROUGH'}
        if self.other_modal(context):
            return {'PASS_THROUGH'}
        if kind == 'ESC':
            if not self.object_mode and self.changed:
                restore(self.scene, self.saved)  # Object Mode clicks are undo steps of their own
            self.finish(context)
            return {'CANCELLED'}
        if kind == 'LEFTMOUSE':
            if value in {'PRESS', 'DOUBLE_CLICK'}:
                if event.alt or not self.inside(event):
                    return {'PASS_THROUGH'}
                self.used = True
                if self.object_mode and self.on_manipulator(context, event):
                    self.passing = True
                    return {'PASS_THROUGH'}
                self.dragging = True
                self.pick(context, event, True)
                return {'RUNNING_MODAL'}
            if value == 'RELEASE' and self.dragging:
                self.dragging = False
                if self.object_mode:
                    self.apply_object(context)
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        if kind in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            if self.dragging:
                self.pick(context, event, True)
                return {'RUNNING_MODAL'}
            if kind == 'MOUSEMOVE' and self.inside(event):
                self.pick(context, event, False)
            return {'PASS_THROUGH'}
        return {'PASS_THROUGH'}


class UVW_OT_pivot(bpy.types.Operator):
    """Pivot commands of the marking menu"""
    bl_idname = "uv_workbench.pivot"
    bl_label = "Pivot"
    bl_options = {'UNDO', 'INTERNAL'}
    action: EnumProperty(items=[
        ('CENTER', "Center Pivot", "Move the origin to the bounding-box centre of the selected components, or of "
                                   "the object, and put the manipulator on the centered origin"),
        ('RESET', "Reset Pivot", "Drop the custom pivot: the manipulator goes back to the selection"),
        ('RESET_POSITION', "Reset Pivot Position", "Put the manipulator back on the selection, keep its orientation"),
        ('RESET_ORIENTATION', "Reset Pivot Orientation", "Give the manipulator its axes back, keep its position"),
        ('BAKE', "Origin to Pivot", "Move the object's origin to the custom manipulator pivot (Maya: Bake Pivot)"),
    ], options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode in {'OBJECT', 'EDIT_MESH'}

    @classmethod
    def description(cls, context, properties):
        return cls.bl_rna.properties['action'].enum_items[properties.action].description

    def execute(self, context):
        was_edit = context.mode == 'EDIT_MESH'
        for operator in _EDITING.values():
            operator.moved = False  # D is still held: this command decides about the origin, not its release
        try:
            if self.action == 'CENTER':
                moved = center_pivot(context)
                self.report({'INFO'}, f"Pivot centred on {moved} object(s)")
            elif self.action == 'BAKE':
                moved = bake_pivot(context)
                self.report({'INFO'}, f"Origin moved to the pivot on {moved} object(s)")
            else:
                reset(context, position=self.action != 'RESET_ORIENTATION',
                      orientation=self.action != 'RESET_POSITION')
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error).strip().splitlines()[-1])
            return {'CANCELLED'}
        # Center tags the modified object and scene so the operator undo stores them with the edit mesh.
        # The other Edit Mode actions already handled undo in set_origins or only changed tool state.
        return {'CANCELLED'} if was_edit and self.action != 'CENTER' else {'FINISHED'}


def end_editing(scene=None):
    """Leave Edit Pivot (D) at once: the Maya hotkeys were switched off, a file was loaded, or the add-on unloads."""
    for key, operator in tuple(_EDITING.items()):
        try:
            if scene is not None and operator.scene != scene:
                continue
            operator.finish(bpy.context)
        except (ReferenceError, AttributeError):
            pass
        if _EDITING.pop(key, None) is not None:
            handle = _DRAW.pop(key, None)
            if handle is not None:
                bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')


def pin_changed(s, context):
    """Maya: switching Pin Component Pivot off drops the pivot (manipPivot -pin 0 -reset)."""
    if not s.pivot_pin and s.pivot3d_custom:
        reset(context)


classes = (UVW_OT_pivot_point, UVW_OT_pivot)


def register():
    handlers = bpy.app.handlers
    if on_depsgraph not in handlers.depsgraph_update_post:
        handlers.depsgraph_update_post.append(on_depsgraph)
    if on_load not in handlers.load_post:
        handlers.load_post.append(on_load)
    for callbacks, callback in undo_handlers():
        if callback not in callbacks:
            callbacks.append(callback)
    _STATE.update(busy=0, pending=False, waited=0)
    bpy.app.timers.register(adopt_stale_cursor_pivot, first_interval=0.0)


def unregister():
    end_editing()
    handlers = bpy.app.handlers
    if on_depsgraph in handlers.depsgraph_update_post:
        handlers.depsgraph_update_post.remove(on_depsgraph)
    if on_load in handlers.load_post:
        handlers.load_post.remove(on_load)
    for callbacks, callback in undo_handlers():
        if callback in callbacks:
            callbacks.remove(callback)
    _BEFORE_UNDO.clear()
    for timer in (check, adopt_stale_cursor_pivot):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    # Give the 3D cursor, the pivot mode and the orientation back: nothing would drop the custom pivot any more.
    for scene in bpy.data.scenes:
        try:
            if getattr(scene, "uv_workbench", None) is not None and scene.uv_workbench.pivot3d_custom:
                reset_scene(scene)
        except (AttributeError, ReferenceError):
            pass
    _SIGNATURE.clear()
    _STATE.update(busy=0, pending=False, waited=0)

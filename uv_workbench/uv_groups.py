"""UV groups: named rectangles of the UV space that shells are unfolded, fitted or packed into.

RizomUV packs every island group into the box of that group. Here a group is a region of the tile with a name
and a colour, which is what a trim sheet or an atlas is made of: one region per trim. Shells are sent to a
group in one step (cut out, unfolded, straightened into a rectangle, turned and fitted), and each group
remembers its shells (a face attribute), so a whole sheet can be laid out again at any time.

How shells go into a region is chosen per group:
  Fit          each shell fits inside the region, proportions kept
  Fill         each shell is stretched over the whole region (a straight strip on a trim)
  Trim Height  the shell takes the height of the region and may run past it along U (a tiling trim)
  Trim Width   the same for a vertical trim
  Pack         the shells are packed side by side inside the region (an atlas cell)
  Move Only    the shells keep their size
Everything is done with the add-on's own UV code and Blender's unwrap and pack operators.
"""

import json
from collections import deque
from contextlib import contextmanager
from math import ceil, cos, isfinite, log, pi, radians, sqrt

import blf
import bmesh
import bpy
import gpu
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import command, edit
from .topology import EPSILON, bounds, connected, meshes, native_uv, selection_mode, window_region

MIN_REGION = 1e-4  # UVs are single precision: a smaller region would collapse the shells put into it
LAYER = "uvw_group"  # face attribute: the uid of the UV group the face belongs to (0: none)
STATE_LAYER = ".uvw_group_state"  # hidden face attribute: which snapshot of the groups this mesh state goes with
PALETTE = ((.25, .70, 1.0), (1.0, .62, .20), (.45, .85, .40), (.95, .40, .55), (.70, .55, 1.0), (.95, .85, .30),
           (.30, .85, .80), (.90, .50, .90))
_HANDLE = []
_DRAWING = {}  # window pointer → running UVW_OT_uv_group_draw
_EDITING = {}  # window pointer → running UVW_OT_uv_group_edit
SNAP_TOL = 1e-4  # UV tolerance for considering two group borders touching/linked


# ------------------------------------------------------------------ groups

def groups_of(context):
    return context.scene.uv_workbench.uv_groups


def active_group(context, index=-1):
    s = context.scene.uv_workbench
    index = s.uv_group_index if index < 0 else index
    if not 0 <= index < len(s.uv_groups):
        raise ValueError("Create a UV group first")
    return s.uv_groups[index]


def rect_of(group, margin=True):
    """(u0, v0, u1, v1) of a group's region, without its margin."""
    u0, u1 = sorted((group.u_min, group.u_max))
    v0, v1 = sorted((group.v_min, group.v_max))
    gap = min(group.margin, (u1 - u0) * .45, (v1 - v0) * .45) if margin else 0.0
    return u0 + gap, v0 + gap, u1 - gap, v1 - gap


def add_group(context, rect, name="", uid=0):
    """A new group. uid: keep this membership id (a pasted layout) when no group of the scene has it yet."""
    s = context.scene.uv_workbench
    taken = {g.uid for g in s.uv_groups}
    group = s.uv_groups.add()
    if 0 < uid < 2 ** 31 and uid not in taken:
        s.uv_group_uid = max(s.uv_group_uid, uid)
    else:
        s.uv_group_uid = max([s.uv_group_uid, *taken]) + 1
        uid = s.uv_group_uid
    group.uid = uid
    group.name = name or f"Group {group.uid}"
    group.u_min, group.v_min, group.u_max, group.v_max = rect
    group.color = PALETTE[(group.uid - 1) % len(PALETTE)]
    s.uv_group_index = len(s.uv_groups) - 1
    return group


def groups_to_json(context):
    """All groups as text: a trim layout that can be pasted into another scene or file."""
    groups = groups_of(context)
    if not len(groups):
        raise ValueError("There are no UV groups to copy")
    return json.dumps([{'uid': g.uid, 'name': g.name, 'rect': [g.u_min, g.v_min, g.u_max, g.v_max], 'mode': g.mode,
                        'anchor': g.anchor, 'margin': g.margin, 'orient': g.orient, 'color': list(g.color),
                        'spread_scale': g.spread_scale, 'spread_step': g.spread_step, 'spread_order': g.spread_order}
                       for g in groups])


def groups_from_json(context, text):
    try:
        items = json.loads(text)
        if not (isinstance(items, list) and items and all(len(item['rect']) == 4 for item in items)):
            raise ValueError
        rects = [[float(value) for value in item['rect']] for item in items]
        if not all(isfinite(value) for rect in rects for value in rect):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise ValueError("The clipboard holds no UV groups")
    for item, rect in zip(items, rects):
        uid = item.get('uid', 0)
        group = add_group(context, rect, str(item.get('name', "")), uid if isinstance(uid, int) else 0)
        for name in ('mode', 'anchor', 'margin', 'orient', 'color', 'spread_scale', 'spread_step', 'spread_order'):
            if name in item:
                try:
                    setattr(group, name, item[name])
                except (TypeError, ValueError):
                    pass
    return len(items)


def group_layer(mesh, create=False):
    layers = mesh.bm.faces.layers.int
    layer = layers.get(LAYER)
    if layer is None and create:
        layer = layers.new(LAYER)
    return layer


def ensure_layers(context):
    """Create the membership attribute before any topology is read: a new layer moves the face data."""
    for obj in context.objects_in_mode_unique_data:
        if obj.type == 'MESH':
            layers = bmesh.from_edit_mesh(obj.data).faces.layers.int
            for name in (LAYER, STATE_LAYER):
                if layers.get(name) is None:
                    layers.new(name)


def members(mesh, uid):
    """Shells of a mesh that belong to a group: the indices of the islands with faces tagged for it."""
    layer = group_layer(mesh)
    if layer is None:
        return []
    return [index for index, (faces, _nodes) in enumerate(mesh.islands) if any(face[layer] == uid for face in faces)]


def tag(mesh, faces, uid):
    layer = group_layer(mesh, create=True)
    for face in faces:
        face[layer] = uid


# ------------------------------------------------------------------ undo in Edit Mode
#
# The groups live on the scene. In Edit Mode Ctrl+Z only restores the meshes being edited, so a group command
# would be undone for the UVs and not for the regions. Every command that changes the groups therefore stamps
# the faces of the edit meshes with a number (a hidden attribute, restored by the mesh undo) and keeps a
# snapshot of the groups under that number. When an undo or redo in Edit Mode lands on another number, the
# groups of that number come back. In Object Mode Blender's global undo restores the scene by itself.

_SNAPSHOTS = {}  # (scene session uid, stamp) → groups as JSON
_STAMP = [0]
_BEFORE_UNDO = {}  # scene session uid → stamp before the undo / redo step
_MAX_SNAPSHOTS = 2000


def group_state(scene):
    """The groups of a scene (every property of every group) as text; the active index is kept separately."""
    s = scene.uv_workbench
    items = []
    for group in s.uv_groups:
        item = {}
        for prop in group.bl_rna.properties:
            if prop.identifier == 'rna_type' or prop.is_readonly:
                continue
            value = getattr(group, prop.identifier)
            item[prop.identifier] = list(value) if hasattr(value, '__len__') and not isinstance(value, str) else value
        items.append(item)
    return json.dumps({'groups': items, 'uid': s.uv_group_uid}, sort_keys=True)


def apply_state(scene, text):
    s = scene.uv_workbench
    state = json.loads(text)
    index = s.uv_group_index
    s.uv_groups.clear()
    for item in state['groups']:
        group = s.uv_groups.add()
        for name, value in item.items():
            try:
                setattr(group, name, value)
            except (AttributeError, TypeError, ValueError):
                pass
    s.uv_group_uid = max([state.get('uid', 0), *(group.uid for group in s.uv_groups)])
    s.uv_group_index = max(0, min(index, len(s.uv_groups) - 1))


def _edit_meshes(scene):
    """Meshes being edited in the scene, in a stable order: (object, bmesh)."""
    found = []
    for obj in sorted(scene.objects, key=lambda o: o.name):
        data = obj.data
        if obj.type == 'MESH' and data.is_editmode and data not in (d for _o, d in found):
            found.append((obj, data))
    return [(obj, bmesh.from_edit_mesh(data)) for obj, data in found]


def read_stamp(scene):
    """The stamp of the meshes being edited (0: none yet), or None when nothing is in Edit Mode."""
    edited = _edit_meshes(scene)
    if not edited:
        return None
    for _obj, bm in edited:
        layer = bm.faces.layers.int.get(STATE_LAYER)
        if layer is not None and len(bm.faces):
            bm.faces.ensure_lookup_table()
            return bm.faces[0][layer]
    return 0


def remember(context, before):
    """After a command changed the groups in Edit Mode: stamp the meshes so Ctrl+Z / Ctrl+Shift+Z follow."""
    scene = context.scene
    if scene is None or context.mode != 'EDIT_MESH':
        return
    after = group_state(scene)
    if after == before:
        return
    previous = read_stamp(scene)
    if previous is None:
        return
    if not _STAMP[0]:
        from random import randint
        _STAMP[0] = randint(1 << 20, 1 << 29)  # numbers of an earlier session in the file are not mistaken for these
    _STAMP[0] += 1
    key = scene.session_uid
    _SNAPSHOTS[key, previous] = before  # what undoing this command brings back
    _SNAPSHOTS[key, _STAMP[0]] = after  # what redoing it brings back
    while len(_SNAPSHOTS) > _MAX_SNAPSHOTS:
        del _SNAPSHOTS[next(iter(_SNAPSHOTS))]
    for obj, bm in _edit_meshes(scene):
        layer = bm.faces.layers.int.get(STATE_LAYER) or bm.faces.layers.int.new(STATE_LAYER)
        for face in bm.faces:
            face[layer] = _STAMP[0]


@bpy.app.handlers.persistent
def before_undo(scene, *_args):
    # A region being drawn or edited ends: the groups may change under it. Ctrl+Z during Edit Region drops the
    # session's unsaved mesh changes, so its regions go back too (as with Esc).
    for operator in tuple(_DRAWING.values()):
        try:
            operator.finish(bpy.context)
        except (ReferenceError, AttributeError):
            pass
    for operator in tuple(_EDITING.values()):
        try:
            operator.restore_all(bpy.context)
            operator.finish(bpy.context)
        except (ReferenceError, AttributeError):
            pass
    try:
        stamp = read_stamp(scene)
    except (ReferenceError, AttributeError):
        stamp = None
    if stamp is not None:
        _BEFORE_UNDO[scene.session_uid] = stamp


@bpy.app.handlers.persistent
def after_undo(scene, *_args):
    before = _BEFORE_UNDO.pop(scene.session_uid, None)
    if before is None:
        return
    try:
        stamp = read_stamp(scene)
    except (ReferenceError, AttributeError):
        return
    if stamp is None or stamp == before:
        return  # the step did not touch the groups (or left Edit Mode: the global undo restored the scene)
    text = _SNAPSHOTS.get((scene.session_uid, stamp))
    if text is not None and text != group_state(scene):
        apply_state(scene, text)


@bpy.app.handlers.persistent
def forget_snapshots(*_args):
    _SNAPSHOTS.clear()
    _BEFORE_UNDO.clear()


def undo_handlers():
    handlers = bpy.app.handlers
    return ((handlers.undo_pre, before_undo), (handlers.redo_pre, before_undo),
            (handlers.undo_post, after_undo), (handlers.redo_post, after_undo),
            (handlers.load_post, forget_snapshots))


# ------------------------------------------------------------------ placing shells

def box(mesh, nodes):
    (u0, u1), (v0, v1) = bounds(mesh.coords(node) for node in nodes)
    return u0, v0, u1, v1


def move_nodes(mesh, nodes, fn):
    for node in nodes:
        mesh.set_coords(node, fn(mesh.coords(node)), pins=False)


def turn(mesh, nodes, angle):
    from math import cos, sin
    u0, v0, u1, v1 = box(mesh, nodes)
    centre = Vector(((u0 + u1) * .5, (v0 + v1) * .5))
    c, s = cos(angle), sin(angle)

    def rotate(point):
        x, y = point - centre
        return centre + Vector((c * x - s * y, s * x + c * y))
    move_nodes(mesh, nodes, rotate)


def quarter_helps(mode, width, height, region_width, region_height):
    """Would the shell sit better in the region turned by 90°?"""
    if min(width, height, region_width, region_height) <= EPSILON:
        return False
    if mode == 'FIT_V':
        return height > width * 1.0001
    if mode == 'FIT_U':
        return width > height * 1.0001
    if mode == 'FILL':
        wanted = log(region_width / region_height)
        return abs(log(height / width) - wanted) < abs(log(width / height) - wanted) - 1e-6
    straight = min(region_width / width, region_height / height)
    turned = min(region_width / height, region_height / width)
    return turned > straight * 1.0001


def place(mesh, nodes, rect, mode, anchor=4, orient=True):
    """Put one shell into a region the way the group asks for."""
    if orient:
        angle = edit.orientation(mesh, nodes)
        if abs(angle) > 1e-6:
            turn(mesh, nodes, angle)
    r0, s0, r1, s1 = rect
    region_width, region_height = r1 - r0, s1 - s0
    u0, v0, u1, v1 = box(mesh, nodes)
    if orient and quarter_helps(mode, u1 - u0, v1 - v0, region_width, region_height):
        turn(mesh, nodes, pi / 2)
        u0, v0, u1, v1 = box(mesh, nodes)
    flat_u, flat_v = u1 - u0 <= EPSILON, v1 - v0 <= EPSILON
    width, height = max(u1 - u0, EPSILON), max(v1 - v0, EPSILON)
    if mode == 'FIT_V' and flat_v:
        mode = 'KEEP' if flat_u else 'FIT_U'
    elif mode == 'FIT_U' and flat_u:
        mode = 'KEEP' if flat_v else 'FIT_V'
    elif mode in {'FILL', 'FIT'} and (flat_u or flat_v):
        mode = 'KEEP' if flat_u and flat_v else ('FIT_V' if flat_u else 'FIT_U')
    if mode == 'FILL':
        scale = Vector((region_width / width, region_height / height))
    elif mode == 'FIT_V':
        scale = Vector((region_height / height,) * 2)
    elif mode == 'FIT_U':
        scale = Vector((region_width / width,) * 2)
    elif mode == 'KEEP':
        scale = Vector((1.0, 1.0))
    else:
        scale = Vector((min(region_width / width, region_height / height),) * 2)
    ax, ay = (anchor % 3) / 2, (anchor // 3) / 2
    size = Vector((width * scale.x, height * scale.y))
    corner = Vector((r0 + (region_width - size.x) * ax, s0 + (region_height - size.y) * ay))
    low = Vector((u0, v0))
    move_nodes(mesh, nodes, lambda point: corner + Vector(((point.x - low.x) * scale.x, (point.y - low.y) * scale.y)))


@contextmanager
def native_faces(context, wanted):
    """Run one of Blender's UV operators on exactly these faces: {object name: face indices}.

    Blender's operators take the mesh selection (with UV Sync off they only see selected mesh faces at all), so
    for the call UV Sync is on and nothing but the wanted faces is selected, in every mesh being edited.
    Afterwards the selection of the mesh and of the UV Editor is as it was."""
    tools = context.tool_settings
    settings = (tools.use_uv_select_sync, tools.use_uv_select_island, tuple(tools.mesh_select_mode))
    saved = []
    for obj in context.objects_in_mode_unique_data:
        if obj.type != 'MESH':
            continue
        bm = bmesh.from_edit_mesh(obj.data)
        mapped = bm.loops.layers.uv.active is not None
        saved.append((obj, bm, [v.select for v in bm.verts], [e.select for e in bm.edges], [f.select for f in bm.faces],
                      [(f.uv_select, [(l.uv_select_vert, l.uv_select_edge) for l in f.loops]) for f in bm.faces]
                      if mapped else None))
    try:
        tools.use_uv_select_sync = True
        tools.use_uv_select_island = False
        tools.mesh_select_mode = (False, False, True)
        for obj, bm, _verts, _edges, _faces, uv_flags in saved:
            chosen = wanted.get(obj.name, ())
            for elements in (bm.verts, bm.edges, bm.faces):
                for element in elements:
                    element.select = False
            for face in bm.faces:
                if face.index in chosen and not face.hide:
                    face.select_set(True)
            bm.select_flush_mode()
            if uv_flags is not None:
                bm.uv_select_sync_from_mesh()
            bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        yield
    finally:
        tools.mesh_select_mode = settings[2]
        tools.use_uv_select_island = settings[1]
        tools.use_uv_select_sync = settings[0]
        for obj, bm, verts, edges, faces, uv_flags in saved:
            try:
                for elements, flags in ((bm.verts, verts), (bm.edges, edges), (bm.faces, faces)):
                    for element, flag in zip(elements, flags):
                        element.select = flag
                if uv_flags is not None:
                    if settings[0]:
                        bm.uv_select_sync_from_mesh()
                    else:
                        for face, (flag, corners) in zip(bm.faces, uv_flags):
                            face.uv_select_set(flag)
                            for loop, (vert, edge) in zip(face.loops, corners):
                                loop.uv_select_vert_set(vert)
                                loop.uv_select_edge_set(edge)
                bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
            except ReferenceError:
                pass


def face_indices(shells):
    wanted = {}
    for mesh, _nodes, faces in shells:
        mesh.bm.faces.index_update()
        wanted.setdefault(mesh.obj.name, set()).update(face.index for face in faces)
    return wanted


def pack(context, shells, rect, rotate, margin):
    """Pack several shells side by side inside a region with Blender's packer.

    The packer can fill "the bounding box the shells had", so the shells are first made small and two of them
    are put into opposite corners of the region: their bounding box is then exactly the region."""
    r0, s0, r1, s1 = rect
    region = Vector((r1 - r0, s1 - s0))
    before = [(mesh, {node: mesh.coords(node) for node in nodes}) for mesh, nodes, _faces in shells]

    def undo():
        for mesh, coords in before:
            for node, point in coords.items():
                mesh.set_coords(node, point, pins=False)
            mesh.flush()

    sizes = []
    for mesh, nodes, _faces in shells:
        u0, v0, u1, v1 = box(mesh, nodes)
        sizes.append(max(u1 - u0, v1 - v0, EPSILON))
    shrink = min(region) * .2 / max(sizes)
    for index, (mesh, nodes, _faces) in enumerate(shells):
        u0, v0, u1, v1 = box(mesh, nodes)
        size = Vector((u1 - u0, v1 - v0)) * shrink
        if index == 0:
            corner = Vector((r0, s0))
        elif index == 1:
            corner = Vector((r1, s1)) - size
        else:
            corner = Vector((r0, s0)) + (region - size) * .5
        low = Vector((u0, v0))
        move_nodes(mesh, nodes, lambda point: corner + (point - low) * shrink)
    for mesh in {shell[0] for shell in shells}:
        mesh.flush()
    try:
        with native_faces(context, face_indices(shells)):
            # The spacing is a share of the region, whatever its size.
            native_uv(context, 'pack_islands', udim_source='ORIGINAL_AABB', rotate=rotate,
                      rotate_method='CARDINAL', scale=True, pin=False,
                      margin_method='FRACTION', margin=margin * min(region.x, region.y, 1.0))
    except (ValueError, RuntimeError):
        undo()
        raise ValueError("Blender could not pack these shells")
    points = [mesh.coords(node) for mesh, nodes, _faces in shells for node in nodes]
    (u0, u1), (v0, v1) = bounds(points)
    width, height = u1 - u0, v1 - v0
    smallest = min(max(b[2] - b[0], b[3] - b[1]) for b in (box(mesh, nodes) for mesh, nodes, _faces in shells))
    if min(width, height) <= EPSILON or smallest <= min(region) * 1e-4:
        undo()
        raise ValueError("The region is too small for these shells and the layout margin")
    # Whatever the packer did, the result ends inside the region.
    if u0 < r0 - 1e-5 or v0 < s0 - 1e-5 or u1 > r1 + 1e-5 or v1 > s1 + 1e-5:
        scale = min(region.x / width, region.y / height, 1.0)
        corner = Vector((r0 + (region.x - width * scale) * .5, s0 + (region.y - height * scale) * .5))
        low = Vector((u0, v0))
        for mesh, nodes, _faces in shells:
            move_nodes(mesh, nodes, lambda point: corner + (point - low) * scale)


def check_region(group):
    rect = rect_of(group)
    if min(rect[2] - rect[0], rect[3] - rect[1]) < MIN_REGION:
        raise ValueError(f"The region of “{group.name}” has no size")
    return rect


def _halton(index, base=2):
    """Low-discrepancy Van der Corput / Halton value in [0, 1) for anti-repeat slot ordering."""
    result = 0.0
    factor = 1.0 / base
    while index > 0:
        result += factor * (index % base)
        index //= base
        factor /= base
    return result


def _anti_repeat_perm(count):
    """Bijective permutation of range(count) where consecutive items jump across the full range."""
    if count <= 2:
        return list(range(count))
    # Sort indices by Van der Corput radical inverse: neighbours in the output sit far apart in slot index.
    return sorted(range(count), key=lambda i: (_halton(i, 2), i))


def _sort_shells_3d(shells):
    """Order shells along their dominant 3D world-space axis so adjacent walls are consecutive."""
    if len(shells) <= 1:
        return list(shells)
    entries = []
    for shell in shells:
        mesh, _nodes, faces = shell
        world = mesh.obj.matrix_world
        if faces:
            center = sum((world @ face.calc_center_median() for face in faces), Vector()) / len(faces)
        else:
            center = Vector()
        entries.append((center, shell))
    spans = [max(c[a] for c, _ in entries) - min(c[a] for c, _ in entries) for a in range(3)]
    axes = sorted(range(3), key=lambda a: spans[a], reverse=True)
    entries.sort(key=lambda item: (item[0][axes[0]], item[0][axes[1]], item[0][axes[2]]))
    return [shell for _center, shell in entries]


def _up_turn(mesh, faces):
    """Nearest 90° turn (0, pi/2, pi, -pi/2) that points world +Z toward UV +V, or None if shell is flat in Z."""
    world = mesh.obj.matrix_world.to_3x3()
    layer = mesh.layer
    vec = Vector((0.0, 0.0))
    total_dz = 0.0
    for face in faces:
        loops = face.loops
        count = len(loops)
        for i in range(count):
            a, b = loops[i], loops[(i + 1) % count]
            dz = (world @ (b.vert.co - a.vert.co)).z
            if abs(dz) > 1e-6:
                duv = b[layer].uv - a[layer].uv
                if duv.length_squared > 1e-12:
                    vec += duv * dz
                    total_dz += abs(dz)
    if total_dz <= 1e-5 or vec.length_squared <= 1e-12:
        return None
    if abs(vec.y) >= abs(vec.x):
        return 0.0 if vec.y >= 0.0 else pi
    return (pi / 2) if vec.x >= 0.0 else (-pi / 2)


def _orient_shells(shells, rect, mode, orient):
    r0, s0, r1, s1 = rect
    region_w, region_h = r1 - r0, s1 - s0
    boxes = []
    ref_portrait = None
    for mesh, nodes, faces in shells:
        if orient:
            angle = edit.orientation(mesh, nodes)
            if abs(angle) > 1e-6:
                turn(mesh, nodes, angle)
            up = _up_turn(mesh, faces)
            if up is not None:
                if abs(up) > 1e-6:
                    turn(mesh, nodes, up)
            else:
                u0, v0, u1, v1 = box(mesh, nodes)
                w, h = u1 - u0, v1 - v0
                if quarter_helps(mode, w, h, region_w, region_h):
                    turn(mesh, nodes, pi / 2)
                elif abs(w - h) > EPSILON:
                    # Keep flat shells oriented consistently with each other in square regions.
                    if ref_portrait is None:
                        ref_portrait = (h > w) if mode != 'SPREAD_V' else False
                    if (h > w) != ref_portrait and abs(region_w - region_h) <= max(region_w, region_h) * 0.05:
                        turn(mesh, nodes, pi / 2)
        u0, v0, u1, v1 = box(mesh, nodes)
        boxes.append((u0, v0, max(u1 - u0, EPSILON), max(v1 - v0, EPSILON)))
    return boxes


def _shell_world_area(mesh, faces):
    """True 3D surface area of faces in world space (accounts for non-uniform object scale)."""
    world = mesh.obj.matrix_world
    total = 0.0
    for face in faces:
        verts = [world @ v.co for v in face.verts]
        if len(verts) < 3:
            continue
        p0 = verts[0]
        for i in range(1, len(verts) - 1):
            total += (verts[i] - p0).cross(verts[i + 1] - p0).length * 0.5
    return total


def _shell_uv_area(mesh, faces):
    """Unsigned 2D UV area of faces."""
    layer = mesh.layer
    total = 0.0
    for face in faces:
        pts = [loop[layer].uv for loop in face.loops]
        n = len(pts)
        if n < 3:
            continue
        area = 0.0
        for i in range(n):
            a, b = pts[i], pts[(i + 1) % n]
            area += a.x * b.y - b.x * a.y
        total += abs(area) * 0.5
    return total


def equalize_world_scale(shells):
    """Normalize every shell to 1 UV unit = 1 world meter so all shells share identical world texel density."""
    for mesh, nodes, faces in shells:
        area_3d = _shell_world_area(mesh, faces)
        area_uv = _shell_uv_area(mesh, faces)
        if area_3d <= 1e-10 or area_uv <= 1e-10:
            continue
        factor = sqrt(area_3d / area_uv)
        if abs(factor - 1.0) <= 1e-4:
            continue
        u0, v0, u1, v1 = box(mesh, nodes)
        center = Vector(((u0 + u1) * 0.5, (v0 + v1) * 0.5))
        move_nodes(mesh, nodes, lambda point, c=center, k=factor: c + (point - c) * k)


def _project_planar_world(mesh, faces, max_angle_deg=5.0):
    """If faces form a flat planar island in world space, project them directly onto their exact world plane.

    Guarantees 0% distortion, 1:1 world-meter scale, immune to non-uniform object scale, window cutouts and
    skinny triangulation, with vertical walls aligned strictly upright (+Z → +V) and positive non-flipped winding.
    Returns True if projected, False if the island is curved/multi-angle."""
    if not faces:
        return False
    world = mesh.obj.matrix_world
    normal_mat = world.to_3x3().inverted_safe().transposed()
    avg_n = Vector((0.0, 0.0, 0.0))
    face_normals = []
    for face in faces:
        verts = [world @ v.co for v in face.verts]
        if len(verts) < 3:
            continue
        # Area-weighted world normal via triangle fan so degenerate triangles cannot skew the plane.
        fn = Vector((0.0, 0.0, 0.0))
        p0 = verts[0]
        for i in range(1, len(verts) - 1):
            fn += (verts[i] - p0).cross(verts[i + 1] - p0)
        area2 = fn.length
        if area2 <= 1e-12:
            n = (normal_mat @ face.normal).normalized()
        else:
            n = fn / area2
        avg_n += n * max(area2, 1e-9)
        face_normals.append(n)
    if avg_n.length <= 1e-10 or not face_normals:
        return False
    avg_n.normalize()
    cos_limit = cos(radians(max_angle_deg))
    if any(n.dot(avg_n) < cos_limit for n in face_normals):
        return False
    # Build right-handed orthonormal basis (U, V) with U × V = +avg_n so UV winding is always positive (non-flipped).
    ref_v = Vector((0.0, 0.0, 1.0)) if abs(avg_n.z) < 0.95 else Vector((0.0, 1.0, 0.0))
    v_axis = ref_v - avg_n * ref_v.dot(avg_n)
    if v_axis.length <= 1e-8:
        return False
    v_axis.normalize()
    u_axis = v_axis.cross(avg_n).normalized()
    layer = mesh.layer
    for face in faces:
        for loop in face.loops:
            pw = world @ loop.vert.co
            loop[layer].uv = (pw.dot(u_axis), pw.dot(v_axis))
    return True


def _patch_needs_cut(patch, angle_defect_rad=radians(30.0)):
    """True when a seam-bounded patch is closed or has non-developable 3D corners (box corners, frames, solids)."""
    edges = {edge for face in patch for edge in face.edges}
    inner = {edge for edge in edges if not edge.seam and sum(other in patch for other in edge.link_faces) == 2}
    rim = edges - inner
    if not rim:
        return True  # closed solid (box, beam with caps, closed truss) cannot unfold flat without seams
    rim_verts = {v for edge in rim for v in edge.verts}
    patch_verts = {v for face in patch for v in face.verts}
    # Check Gaussian curvature (angle defect) at strictly interior vertices.
    for vert in patch_verts - rim_verts:
        total_angle = 0.0
        for loop in vert.link_loops:
            if loop.face in patch:
                total_angle += loop.calc_angle()
        if abs(2.0 * pi - total_angle) > angle_defect_rad:
            return True
    # Also split if a patch mixes faces at sharp angles (>60°) AND has explicit cyan sharp edges inside it.
    sharp_inner = [edge for edge in inner if not edge.smooth]
    if sharp_inner:
        ref = next(iter(patch)).normal
        if any(face.normal.dot(ref) < 0.5 for face in patch):
            return True
    return False


def _auto_cut_hard_surface(faces, angle_deg=45.0):
    """Automatically mark seams on closed 3D solids and non-developable hard-surface corners (frames, beams, walls).

    Leaves open developable patches (flat walls, 2-face L-corners, open smooth strips/pipes) intact.
    Returns number of edges marked as seams."""
    faces = set(faces)
    angle_rad = radians(max(1.0, angle_deg))
    cuts = 0

    def split_patches(predicate):
        nonlocal cuts
        neighbours = lambda face: (other for edge in face.edges if not edge.seam
                                   for other in edge.link_faces if other in faces and other is not face)
        for patch in connected(list(faces), neighbours):
            patch = set(patch)
            if not _patch_needs_cut(patch):
                continue
            edges = {edge for face in patch for edge in face.edges}
            for edge in edges:
                if not edge.seam and sum(other in patch for other in edge.link_faces) == 2 and predicate(edge):
                    edge.seam = True
                    cuts += 1

    # Pass 1: honour explicit Maya Hard / Blender cyan Sharp edges first.
    split_patches(lambda e: not e.smooth)
    # Pass 2: if any sub-patch is still closed or has 3D box corners, cut along hard angle creases.
    split_patches(lambda e: e.is_manifold and e.calc_face_angle() >= angle_rad)
    return cuts


def stack_in_region(shells, rect, anchor=4, orient=True):
    """Stack shells cleanly on top of each other inside rect with uniform texel density and zero overflow."""
    equalize_world_scale(shells)
    r0, s0, r1, s1 = rect
    region_w, region_h = r1 - r0, s1 - s0
    boxes = _orient_shells(shells, rect, 'FIT', orient)
    max_w = max(w for _u0, _v0, w, _h in boxes)
    max_h = max(h for _u0, _v0, _w, h in boxes)
    scale = min(region_w / max(max_w, EPSILON), region_h / max(max_h, EPSILON))
    ax, ay = (anchor % 3) / 2, (anchor // 3) / 2
    for (mesh, nodes, _faces), (u0, v0, w, h) in zip(shells, boxes):
        sw, sh = w * scale, h * scale
        corner = Vector((r0 + (region_w - sw) * ax, s0 + (region_h - sh) * ay))
        low = Vector((u0, v0))
        move_nodes(mesh, nodes, lambda point: corner + (point - low) * scale)


def spread_in_region(shells, rect, mode, anchor=4, orient=True, spread_scale=1.0, spread_step=0.0, order='ANTI_REPEAT'):
    """Distribute shells along U (SPREAD_U), V (SPREAD_V), or both (SPREAD_UV) inside rect.

    Overlaps are allowed so shells keep full texel density instead of shrinking like Pack, while every shell
    stays strictly inside rect and adjacent 3D walls get distinct UV offsets to break texture repetition."""
    equalize_world_scale(shells)
    r0, s0, r1, s1 = rect
    region_w, region_h = r1 - r0, s1 - s0
    ordered = _sort_shells_3d(shells)
    boxes = _orient_shells(ordered, rect, mode, orient)
    max_w = max(w for _u0, _v0, w, _h in boxes)
    max_h = max(h for _u0, _v0, _w, h in boxes)
    base_scale = min(region_w / max(max_w, EPSILON), region_h / max(max_h, EPSILON))
    factor = max(0.1, min(1.0, spread_scale))
    scale = base_scale * factor
    count = len(ordered)

    # If shells completely fill the spread axis (e.g. square panels in a square region) at default scale=1.0,
    # shrink slightly so multi-shell spread always produces visible texture variation right away.
    if count > 1 and factor >= 0.999:
        travel_u = region_w - max_w * scale
        travel_v = region_h - max_h * scale
        needs_room = ((mode == 'SPREAD_U' and travel_u < 0.02 * region_w)
                      or (mode == 'SPREAD_V' and travel_v < 0.02 * region_h)
                      or (mode == 'SPREAD_UV' and min(travel_u / max(region_w, EPSILON),
                                                      travel_v / max(region_h, EPSILON)) < 0.02))
        if needs_room:
            scale *= 0.80

    ax, ay = (anchor % 3) / 2, (anchor // 3) / 2
    perm = _anti_repeat_perm(count) if order == 'ANTI_REPEAT' else list(range(count))

    def wrap_fraction(offset, travel):
        if travel <= EPSILON:
            return 0.0
        ratio = offset / travel
        if ratio <= 1.0 + 1e-6:
            return min(ratio, 1.0)
        frac = ratio % 1.0
        return frac

    # Precompute 2D grid slots for SPREAD_UV when step == 0 (Auto).
    grid_slots = []
    if mode == 'SPREAD_UV' and count > 1:
        cols = max(1, min(count, round(sqrt(count * (region_w / max(region_h, EPSILON))))))
        rows = max(1, ceil(count / cols))
        for i in range(count):
            col, row = i % cols, i // cols
            tx = (col / (cols - 1)) if cols > 1 else ax
            ty = (row / (rows - 1)) if rows > 1 else ay
            grid_slots.append((tx, ty))

    for k, ((mesh, nodes, _faces), (u0, v0, w, h)) in enumerate(zip(ordered, boxes)):
        sw, sh = w * scale, h * scale
        travel_u = max(0.0, region_w - sw)
        travel_v = max(0.0, region_h - sh)
        slot = perm[k]
        if count == 1:
            tx, ty = ax, ay
        elif mode == 'SPREAD_U':
            if spread_step > 1e-6:
                tx = wrap_fraction(slot * spread_step * region_w, travel_u)
            else:
                tx = slot / (count - 1)
            ty = ay
        elif mode == 'SPREAD_V':
            tx = ax
            if spread_step > 1e-6:
                ty = wrap_fraction(slot * spread_step * region_h, travel_v)
            else:
                ty = slot / (count - 1)
        else:  # SPREAD_UV
            if spread_step > 1e-6:
                cols = max(1, int(travel_u / max(spread_step * region_w, EPSILON)) + 1)
                tx = wrap_fraction((slot % cols) * spread_step * region_w, travel_u)
                ty = wrap_fraction((slot // cols) * spread_step * region_h, travel_v)
            else:
                tx, ty = grid_slots[slot]
        corner = Vector((r0 + travel_u * tx, s0 + travel_v * ty))
        low = Vector((u0, v0))
        move_nodes(mesh, nodes, lambda point: corner + (point - low) * scale)


def _metric(g11, g12, g22):
    """Stretch of a UV map from its metric (world length² per UV length²): 1 for square texels."""
    det = g11 * g22 - g12 * g12
    trace = g11 + g22
    if det <= 1e-24 or trace <= 1e-12:
        return float('inf')
    spread = sqrt(max(trace * trace * .25 - det, 0.0))
    return sqrt((trace * .5 + spread) / max(trace * .5 - spread, 1e-30))


def _world_normal(world, face):
    points = [world @ v.co for v in face.verts]
    normal = Vector((0.0, 0.0, 0.0))
    for i in range(1, len(points) - 1):
        normal += (points[i] - points[0]).cross(points[i + 1] - points[0])
    return normal.normalized() if normal.length > 1e-12 else None


def _unfold_hinged(mesh, nodes, faces):
    """Lay a shell out flat face by face, turning each face about the edge it shares with one laid out before,
    the way a folded strip of card is opened: exact for shells that fold only along edges (two sides of a beam,
    a strip round a pillar), every face keeps its true shape and the first face stands upright (+Z → +V).
    Nothing changes and False comes back where that is not possible: a face that is not flat, a corner reached
    from two sides at different places (a box corner), or faces that would come out mirrored."""
    world = mesh.obj.matrix_world
    node = mesh.node
    face_set = set(faces)
    seed = max(faces, key=lambda f: f.calc_area())
    normal = _world_normal(world, seed)
    if normal is None:
        return False
    up = Vector((0.0, 0.0, 1.0)) if abs(normal.z) < 0.95 else Vector((0.0, 1.0, 0.0))
    v_axis = (up - normal * up.dot(normal)).normalized()
    u_axis = v_axis.cross(normal).normalized()
    pos = {}
    for loop in seed.loops:
        point = world @ loop.vert.co
        pos[node[loop]] = Vector((point.dot(u_axis), point.dot(v_axis)))
    size = max(seed.calc_perimeter(), 1e-6)
    done, queue = {seed}, deque([seed])
    while queue:
        face = queue.popleft()
        for loop in face.loops:
            a, b = node[loop], node[loop.link_loop_next]
            for other in mesh.edges[mesh.edge_key(a, b)]:
                nxt = other.face
                if nxt in done or nxt not in face_set:
                    continue
                n = _world_normal(world, nxt)
                hinge = {node[l]: world @ l.vert.co for l in nxt.loops if node[l] in (a, b)}
                if n is None or len(hinge) != 2:
                    return False
                pa, pb = hinge[a], hinge[b]
                ex = pb - pa
                if ex.length <= 1e-9:
                    return False
                ex.normalize()
                ey = n.cross(ex)
                dx = pos[b] - pos[a]
                if dx.length <= 1e-12:
                    return False
                dx.normalize()
                dy = Vector((-dx.y, dx.x))
                for l in nxt.loops:
                    d = world @ l.vert.co - pa
                    if abs(d.dot(n)) > 0.01 * size:           # the face is not flat
                        return False
                    p = pos[a] + dx * d.dot(ex) + dy * d.dot(ey)
                    known = pos.get(node[l])
                    if known is None:
                        pos[node[l]] = p
                    elif (known - p).length > 0.01 * size:     # a corner that does not open flat
                        return False
                done.add(nxt)
                queue.append(nxt)
    if len(done) != len(face_set) or any(n not in pos for n in nodes):
        return False
    for face in faces:                                         # no face may come out mirrored
        pts = [pos[node[l]] for l in face.loops]
        area = sum(pts[i].x * pts[i - 1].y - pts[i - 1].x * pts[i].y for i in range(len(pts)))
        if area > 0:  # the sum above is clockwise-positive: counter-clockwise faces give a negative one
            return False
    for n, p in pos.items():
        mesh.set_coords(n, p, pins=False)
    return True


def square_texels(mesh, nodes, faces, tolerance=1.02):
    """Take out the stretch a shell carries (texels longer one way than the other, as on a shell squeezed onto a
    trim strip), so the texture keeps its proportions on the model. Returns True if the shell changed.

    A shell whose texels are square everywhere is left as it is. A flat shell is laid out again from its world
    plane, and one folded along edges (two sides of a beam) is opened flat about those edges: no stretch at all,
    walls upright. Any other gets one linear map of its UVs: the square root of its mean metric, a pure stretch
    along two perpendicular directions with no turn or shear. Either way the
    shell keeps its centre and its UV area, so its texel density stays the same on average."""
    world = mesh.obj.matrix_world
    layer = mesh.layer
    total = [0.0, 0.0, 0.0]
    worst = 1.0
    for face in faces:
        loops = face.loops
        p0, t0 = world @ loops[0].vert.co, loops[0][layer].uv
        g = [0.0, 0.0, 0.0]
        for i in range(1, len(loops) - 1):
            e1, e2 = world @ loops[i].vert.co - p0, world @ loops[i + 1].vert.co - p0
            d1, d2 = loops[i][layer].uv - t0, loops[i + 1][layer].uv - t0
            det = d1.x * d2.y - d1.y * d2.x
            weight = e1.cross(e2).length                     # world area of the triangle
            if weight <= 1e-12:
                continue
            if abs(det) <= 1e-12:                            # collapsed in UV: as stretched as it gets
                worst = float('inf')
                continue
            along_u = (e1 * d2.y - e2 * d1.y) / det           # world change per unit of U
            along_v = (e2 * d1.x - e1 * d2.x) / det           # world change per unit of V
            g[0] += along_u.dot(along_u) * weight
            g[1] += along_u.dot(along_v) * weight
            g[2] += along_v.dot(along_v) * weight
        if g[0] + g[2] > 0.0:
            worst = max(worst, _metric(*g))
            total = [a + b for a, b in zip(total, g)]
    if worst < tolerance:
        return False
    area = _shell_uv_area(mesh, faces)
    u0, v0, u1, v1 = box(mesh, nodes)
    centre = Vector(((u0 + u1) * .5, (v0 + v1) * .5))
    if _project_planar_world(mesh, faces) or _unfold_hinged(mesh, nodes, faces):
        new_area = _shell_uv_area(mesh, faces)
        k = sqrt(area / new_area) if area > 1e-12 and new_area > 1e-12 else 1.0
        u0, v0, u1, v1 = box(mesh, nodes)
        middle = Vector(((u0 + u1) * .5, (v0 + v1) * .5))
        move_nodes(mesh, nodes, lambda point: centre + (point - middle) * k)
        return True
    g11, g12, g22 = total
    if _metric(g11, g12, g22) == float('inf'):
        return False
    root = sqrt(g11 * g22 - g12 * g12)
    k = 1.0 / sqrt(g11 + g22 + 2.0 * root)                  # √M = (M + √det·I) / √(trace + 2√det)
    a11, a12, a22 = (g11 + root) * k, g12 * k, (g22 + root) * k
    keep = 1.0 / sqrt(a11 * a22 - a12 * a12)                  # same UV area as before
    cu, cv = centre

    def unstretch(point):
        x, y = point.x - cu, point.y - cv
        return Vector((cu + keep * (a11 * x + a12 * y), cv + keep * (a12 * x + a22 * y)))
    move_nodes(mesh, nodes, unstretch)
    return True


def send(context, group, shells):
    """Put shells [(mesh, nodes, faces)] into a group's region and make them members of the group."""
    if not shells:
        raise ValueError("Select a UV shell or faces first")
    rect = check_region(group)
    before = [(mesh, {node: mesh.coords(node) for node in nodes}) for mesh, nodes, _faces in shells]
    try:
        _send(context, group, shells, rect)
    except Exception:
        for mesh, coords in before:
            for node, point in coords.items():
                mesh.set_coords(node, point, pins=False)
        for mesh in {shell[0] for shell in shells}:
            mesh.flush()
        raise
    for mesh, _nodes, faces in shells:
        tag(mesh, faces, group.uid)
    for mesh in {shell[0] for shell in shells}:
        mesh.flush()


def _send(context, group, shells, rect):
    if group.mode not in {'FILL', 'KEEP'}:  # Fill stretches on purpose; Move Only leaves the shells as they are
        for mesh, nodes, faces in shells:
            square_texels(mesh, nodes, faces)
    if group.mode == 'PACK' and len(shells) > 1:
        equalize_world_scale(shells)
        if group.orient:
            _orient_shells(shells, rect, 'PACK', True)
        pack(context, shells, rect, group.orient, context.scene.uv_workbench.layout_margin)
    elif group.mode == 'STACK':
        stack_in_region(shells, rect, group.anchor, group.orient)
    elif group.mode in {'SPREAD_U', 'SPREAD_V', 'SPREAD_UV'}:
        spread_in_region(shells, rect, group.mode, group.anchor, group.orient,
                         group.spread_scale, group.spread_step, group.spread_order)
    else:
        mode = 'FIT' if group.mode == 'PACK' else group.mode
        for mesh, nodes, _faces in shells:
            place(mesh, nodes, rect, mode, group.anchor, group.orient)


def picked_faces(context, create=False):
    """{object name: indices of the faces the selection touches}, from what the editor shows."""
    mode = selection_mode(context)
    picked = {}
    for mesh in meshes(context, create):
        faces = mesh.chosen_faces(mode)
        if faces:
            mesh.bm.faces.index_update()
            picked[mesh.obj.name] = {face.index for face in faces}
    return picked


def selected_shells(context):
    """The shells the selection touches, whole: with UV Sync off the UV Editor shows only the selected mesh
    faces, and a shell must not be torn where it goes on outside of them."""
    picked = picked_faces(context)
    return shells_of_faces(meshes(context, include_unselected=True), picked) if picked else []


def shells_of_faces(data, picked):
    shells = []
    for mesh in data:
        wanted = picked.get(mesh.obj.name)
        if not wanted:
            continue
        for faces, nodes in mesh.islands:
            if any(face.index in wanted for face in faces):
                shells.append((mesh, nodes, faces))
    return shells


def open_rings(faces):
    """A closed band of faces (around a pillar, a pipe, a frame) cannot be laid flat. Each one is cut open along
    the shortest way from one rim to the other. A band that already has a seam across it is left alone.
    Returns the number of bands that were cut."""
    faces = set(faces)
    neighbours = lambda face: (other for edge in face.edges if not edge.seam
                               for other in edge.link_faces if other in faces and other is not face)
    cuts = 0
    for patch in connected(list(faces), neighbours):
        patch = set(patch)
        edges = {edge for face in patch for edge in face.edges}
        inner = {edge for edge in edges if sum(other in patch for other in edge.link_faces) == 2}
        if any(edge.seam for edge in inner):
            continue
        verts = {vert for edge in edges for vert in edge.verts}
        if len(verts) - len(edges) + len(patch) != 0:
            continue  # a disc (1) unfolds as it is; anything else is not a simple band
        rim = edges - inner
        links = {}
        for edge in rim:
            for vert in edge.verts:
                links.setdefault(vert, set()).update(edge.verts)
        rims = [set(group) for group in connected(list(links), lambda vert: links[vert] - {vert})]
        if len(rims) != 2:
            continue
        source, target = rims
        came_from = {vert: None for vert in source}
        queue = list(source)
        reached = None
        for vert in queue:
            if vert in target:
                reached = vert
                break
            for edge in vert.link_edges:
                other = edge.other_vert(vert)
                if edge in inner and other not in came_from:
                    came_from[other] = (vert, edge)
                    queue.append(other)
        while reached is not None and came_from[reached] is not None:
            reached, edge = came_from[reached]
            edge.seam = True
        cuts += 1
    return cuts


def unfold_to_group(context, group):
    """The selected faces become shells of their own, are unfolded, straightened and fitted into the region.

    Faces that touch on the model unfold as one piece, also across an old UV border; an edge marked as a seam
    keeps them apart (a ring of faces around a pillar needs one). The outline of the selection becomes a seam,
    as with Create UV Shell, so later unfolds keep the new shell."""
    s = context.scene.uv_workbench
    check_region(group)  # before anything is cut or unfolded
    mode = selection_mode(context)
    # Check selection and create missing UV maps only on meshes that actually have selected faces.
    without_uvs = {obj.data for obj in context.objects_in_mode_unique_data
                   if obj.type == 'MESH' and not obj.data.uv_layers}
    candidates = meshes(context, create=True)
    picked, others, saved_seams, mine = {}, [], [], []
    selected_meshes = []
    for mesh in candidates:
        if mode in {'FACE', 'ISLAND'}:
            faces = mesh.chosen_faces(mode)
        else:
            # Selected vertices or edges mean the faces they enclose, not every face that touches one of them.
            nodes = mesh.chosen_nodes(mode)
            faces = {face for face in mesh.faces if all(mesh.node[loop] in nodes for loop in face.loops)}
        if not faces:
            if mesh.obj.data in without_uvs and mesh.bm.loops.layers.uv.active is not None:
                mesh.bm.loops.layers.uv.remove(mesh.bm.loops.layers.uv.active)
                bmesh.update_edit_mesh(mesh.obj.data)
            continue
        selected_meshes.append((mesh, faces))
    if not selected_meshes:
        raise ValueError("Select faces or a UV shell first")
    for mesh, faces in selected_meshes:
        saved_seams.append((mesh, {edge: edge.seam for face in faces for edge in face.edges}))
        layer = mesh.bm.loops.layers.uv.active
        if s.uv_group_keep_uv_cuts and mesh.obj.data not in without_uvs and layer is not None:
            (u0, u1), (v0, v1) = bounds(loop[layer].uv for face in faces for loop in face.loops)
            if u1 - u0 > 1e-5 or v1 - v0 > 1e-5:
                for edge_key, sides in mesh.edges.items():
                    bm_edge = sides[0].edge
                    if (mesh.boundary(edge_key) and not bm_edge.seam
                            and len(bm_edge.link_faces) >= 2 and all(f in faces for f in bm_edge.link_faces)):
                        bm_edge.seam = True
        for face in faces:
            for loop in face.loops:
                if any(other not in faces for other in loop.edge.link_faces):
                    loop.edge.seam = True
        if s.uv_group_auto_cut:
            _auto_cut_hard_surface(faces, s.seam_angle)
        open_rings(faces)
        mesh.bm.faces.index_update()
        picked[mesh.obj.name] = {face.index for face in faces}
        # Blender's unwrap also moves UVs of faces around the selection: they are put back.
        others.append((mesh, layer, [(loop, loop[layer].uv.copy()) for face in mesh.bm.faces if face not in faces
                                     for loop in face.loops]))
        # The picked faces are unfolded as a new shell: their pins would keep them welded to the old one.
        mine.append((mesh, layer, [(loop, loop[layer].uv.copy(), loop[layer].pin_uv) for face in faces
                                   for loop in face.loops]))
        for face in faces:
            for loop in face.loops:
                loop[layer].pin_uv = False

    def put_back(uvs=True):
        if uvs:  # the whole unfold is undone: the outline seams go as well
            for mesh, seams in saved_seams:
                for edge, was_seam in seams.items():
                    edge.seam = was_seam
        for mesh, layer, loops in mine:
            for loop, uv, pinned in loops:
                if uvs:
                    loop[layer].uv = uv
                loop[layer].pin_uv = pinned
            bmesh.update_edit_mesh(mesh.obj.data, loop_triangles=False, destructive=False)

    failed = False
    try:
        with native_faces(context, picked):
            native_uv(context, 'unwrap', method=s.unfold_method, iterations=s.iterations, no_flip=True,
                      use_original_bounds=False, margin_method='FRACTION', margin=.01)
    except Exception:
        failed = True
        raise
    finally:
        for mesh, layer, loops in others:
            for loop, uv in loops:
                loop[layer].uv = uv
        if failed:
            put_back()
    try:
        ensure_layers(context)
        shells = shells_of_faces(meshes(context, include_unselected=True), picked)
        if not shells:
            raise ValueError("The selection has no mapped faces")
        straightened = 0
        for mesh, _nodes, faces in shells:
            if _project_planar_world(mesh, faces):
                continue  # exact 0%-distortion world-space planar projection, upright +Z → +V
            if s.uv_group_rectify:
                try:
                    edit.rectify(mesh, faces)
                    straightened += 1
                except ValueError:
                    pass  # triangles, n-gons, a pole or a closed ring: the unfolded shape is fitted as it is
        equalize_world_scale(shells)
        send(context, group, shells)
    except Exception:
        # A refused fit (region too small, ...) leaves the faces, their seams and pins as they were.
        put_back()
        raise
    put_back(uvs=False)  # the pins come back on the new shell
    return len(shells), straightened


def best_group(context, mesh, nodes):
    """The group whose region has the proportions of the shell (turned by 90° if that is closer); among equal
    ones the region nearest to the shell's present size."""
    angle = edit.orientation(mesh, nodes)
    points = [edit.rotated(mesh.coords(node), Vector((0, 0)), angle) for node in nodes]
    (u0, u1), (v0, v1) = bounds(points)
    width, height = max(u1 - u0, EPSILON), max(v1 - v0, EPSILON)
    best = None
    for group in groups_of(context):
        r0, s0, r1, s1 = rect_of(group)
        region_width, region_height = max(r1 - r0, EPSILON), max(s1 - s0, EPSILON)
        wanted = log(region_width / region_height)
        shape = min(abs(log(width / height) - wanted),
                    abs(log(height / width) - wanted) if group.orient else float('inf'))
        size = abs(log((width * height) / (region_width * region_height)))
        score = shape + size * .05
        if best is None or score < best[0]:
            best = score, group
    return best[1] if best else None


# ------------------------------------------------------------------ interactive editing & snapping

def snap_targets(context, skip_indices=()):
    """Snap lines along U and V: tile borders, tile centre, and every other visible group's edges and centre."""
    s = context.scene.uv_workbench
    skip = set(skip_indices)
    u_borders = [0.0, 1.0]
    v_borders = [0.0, 1.0]
    u_centers = [0.5]
    v_centers = [0.5]
    for index, group in enumerate(s.uv_groups):
        if index in skip or not group.show:
            continue
        u0, v0, u1, v1 = rect_of(group, margin=False)
        u_borders.extend((u0, u1))
        v_borders.extend((v0, v1))
        u_centers.append((u0 + u1) * .5)
        v_centers.append((v0 + v1) * .5)
    return (u_borders, u_centers), (v_borders, v_centers)


def snap_axis(value, borders, centers, to_px, px_value, reach, grid_step=0.0, free=False):
    """Snap one U or V coordinate. Returns (snapped_value, guide_or_None)."""
    if free:
        return value, None
    if grid_step > 0.0:
        snapped = round(value / grid_step) * grid_step
        return snapped, snapped
    candidates = list(borders)
    nearest_tile = float(round(value))
    if nearest_tile not in candidates:
        candidates.append(nearest_tile)
    best = None
    best_px = reach + 1.0
    for line in candidates:
        dist = abs(to_px(line) - px_value)
        if dist <= reach and dist < best_px:
            best, best_px = line, dist
    if best is not None:
        return best, best
    for line in centers:
        dist = abs(to_px(line) - px_value)
        if dist <= reach * .75 and dist < best_px:
            best, best_px = line, dist
    return (best, best) if best is not None else (value, None)


def snap_move_rect(u0, v0, u1, v1, du, dv, u_targets, v_targets, view, reach, grid_step=0.0, free=False):
    """Translate (u0, v0, u1, v1) by (du, dv) with docking of BOTH opposite edges onto neighbours / tile / grid.

    Returns (new_u0, new_v0, new_u1, new_v1, guides_u, guides_v) while keeping exact width and height."""
    mu0, mv0, mu1, mv1 = u0 + du, v0 + dv, u1 + du, v1 + dv
    if free:
        return mu0, mv0, mu1, mv1, (), ()
    width, height = u1 - u0, v1 - v0

    def solve_axis(a0, a1, targets, axis):
        borders, centers = targets
        to_px = (lambda val: view.view_to_region(val, mv0, clip=False)[0]) if axis == 0 else (
            lambda val: view.view_to_region(mu0, val, clip=False)[1])
        if grid_step > 0.0:
            s0 = round(a0 / grid_step) * grid_step
            s1 = round(a1 / grid_step) * grid_step
            delta = (s0 - a0) if abs(s0 - a0) <= abs(s1 - a1) else (s1 - a1)
            na0, na1 = a0 + delta, a1 + delta
            guides = [s0] if abs(s0 - a0) <= abs(s1 - a1) else [s1]
            return na0, na1, tuple(guides)
        lines = list(borders)
        for edge in (a0, a1):
            tile = float(round(edge))
            if tile not in lines:
                lines.append(tile)
        best_delta = None
        best_px = reach + 1.0
        for edge in (a0, a1):
            px = to_px(edge)
            for line in lines:
                dist = abs(to_px(line) - px)
                if dist <= reach and dist < best_px:
                    best_px = dist
                    best_delta = line - edge
        if best_delta is None:
            mid = (a0 + a1) * .5
            px = to_px(mid)
            for line in centers:
                dist = abs(to_px(line) - px)
                if dist <= reach * .75 and dist < best_px:
                    best_px = dist
                    best_delta = line - mid
        if best_delta is None:
            return a0, a1, ()
        na0, na1 = a0 + best_delta, a1 + best_delta
        all_lines = set(lines) | set(centers)
        guides = sorted({line for line in all_lines
                         if abs(na0 - line) <= 1e-5 or abs(na1 - line) <= 1e-5
                         or abs((na0 + na1) * .5 - line) <= 1e-5})
        return na0, na1, tuple(guides)

    nu0, nu1, gu = solve_axis(mu0, mu1, u_targets, 0)
    nv0, nv1, gv = solve_axis(mv0, mv1, v_targets, 1)
    # Guard floating-point drift on width/height.
    return nu0, nv0, nu0 + width, nv0 + height, gu, gv


def linked_neighbors(groups, active_index, handle, rect, tol=SNAP_TOL):
    """Other visible groups that share an edge with the dragged handle(s) of the active group.

    Returns a list of (group_index, attr_name, orig_rect) for every touching border."""
    u0, v0, u1, v1 = rect
    checks = []
    if 'L' in handle or handle in {'SW', 'NW'}:
        checks.append((0, u0))
    if 'R' in handle or handle in {'SE', 'NE'}:
        checks.append((0, u1))
    if 'B' in handle or handle in {'SW', 'SE'}:
        checks.append((1, v0))
    if 'T' in handle or handle in {'NW', 'NE'}:
        checks.append((1, v1))
    found = []
    for index, group in enumerate(groups):
        if index == active_index or not group.show:
            continue
        gu0, gv0, gu1, gv1 = rect_of(group, margin=False)
        for axis, value in checks:
            if axis == 0:
                shared = min(gv1, v1) - max(gv0, v0) > tol
                if abs(gu0 - value) <= tol and shared:
                    found.append((index, 'u_min', (gu0, gv0, gu1, gv1)))
                if abs(gu1 - value) <= tol and shared:
                    found.append((index, 'u_max', (gu0, gv0, gu1, gv1)))
            else:
                shared = min(gu1, u1) - max(gu0, u0) > tol
                if abs(gv0 - value) <= tol and shared:
                    found.append((index, 'v_min', (gu0, gv0, gu1, gv1)))
                if abs(gv1 - value) <= tol and shared:
                    found.append((index, 'v_max', (gu0, gv0, gu1, gv1)))
    return found


def hit_test_region(region, rect, mx, my, scale=1.0):
    """Which handle of rect is under region-local pixel (mx, my)?

    Returns one of 'SW', 'SE', 'NE', 'NW', 'L', 'R', 'B', 'T', 'MOVE', or None."""
    corners = region_corners(region, rect)
    x0 = min(c[0] for c in corners)
    x1 = max(c[0] for c in corners)
    y0 = min(c[1] for c in corners)
    y1 = max(c[1] for c in corners)
    corner_r = 11.0 * scale
    edge_r = 9.0 * scale
    arrow_r = 14.0 * scale
    for name, cx, cy in (('SW', x0, y0), ('SE', x1, y0), ('NE', x1, y1), ('NW', x0, y1)):
        if (mx - cx) ** 2 + (my - cy) ** 2 <= corner_r ** 2:
            return name
    xm, ym = (x0 + x1) * .5, (y0 + y1) * .5
    for name, cx, cy in (('L', x0, ym), ('R', x1, ym), ('B', xm, y0), ('T', xm, y1)):
        if (mx - cx) ** 2 + (my - cy) ** 2 <= arrow_r ** 2:
            return name
    if y0 - edge_r <= my <= y1 + edge_r:
        if abs(mx - x0) <= edge_r:
            return 'L'
        if abs(mx - x1) <= edge_r:
            return 'R'
    if x0 - edge_r <= mx <= x1 + edge_r:
        if abs(my - y0) <= edge_r:
            return 'B'
        if abs(my - y1) <= edge_r:
            return 'T'
    if x0 <= mx <= x1 and y0 <= my <= y1:
        return 'MOVE'
    return None


def nudge_region(groups, active_index, du, dv, mode='MOVE', link=False):
    """Nudge active group by (du, dv) in UV space: mode is 'MOVE', 'MAX' (right/top), or 'MIN' (left/bottom).

    Returns set of affected group uids."""
    group = groups[active_index]
    u0, v0, u1, v1 = rect_of(group, margin=False)
    touched = {group.uid}
    if mode == 'MOVE':
        group.u_min, group.v_min, group.u_max, group.v_max = u0 + du, v0 + dv, u1 + du, v1 + dv
        return touched
    handle = ""
    if mode == 'MAX':
        if abs(du) > 0.0:
            handle += 'R'
        if abs(dv) > 0.0:
            handle += 'T'
    elif mode == 'MIN':
        if abs(du) > 0.0:
            handle += 'L'
        if abs(dv) > 0.0:
            handle += 'B'
    links = linked_neighbors(groups, active_index, handle, (u0, v0, u1, v1)) if link and handle else []
    nu0, nv0, nu1, nv1 = u0, v0, u1, v1
    if mode == 'MAX':
        nu1 = max(u0 + MIN_REGION, u1 + du)
        nv1 = max(v0 + MIN_REGION, v1 + dv)
    else:
        nu0 = min(u1 - MIN_REGION, u0 + du)
        nv0 = min(v1 - MIN_REGION, v0 + dv)
    # Clamp against linked neighbours so none of them collapses below MIN_REGION.
    for idx, attr, (gu0, gv0, gu1, gv1) in links:
        if attr == 'u_min':
            if mode == 'MAX':
                nu1 = min(nu1, gu1 - MIN_REGION)
            else:
                nu0 = min(nu0, gu1 - MIN_REGION)
        elif attr == 'u_max':
            if mode == 'MAX':
                nu1 = max(nu1, gu0 + MIN_REGION)
            else:
                nu0 = max(nu0, gu0 + MIN_REGION)
        elif attr == 'v_min':
            if mode == 'MAX':
                nv1 = min(nv1, gv1 - MIN_REGION)
            else:
                nv0 = min(nv0, gv1 - MIN_REGION)
        elif attr == 'v_max':
            if mode == 'MAX':
                nv1 = max(nv1, gv0 + MIN_REGION)
            else:
                nv0 = max(nv0, gv0 + MIN_REGION)
    group.u_min, group.v_min, group.u_max, group.v_max = nu0, nv0, nu1, nv1
    for idx, attr, _orig in links:
        neighbor = groups[idx]
        if attr in {'u_min', 'u_max'}:
            setattr(neighbor, attr, nu1 if mode == 'MAX' else nu0)
        else:
            setattr(neighbor, attr, nv1 if mode == 'MAX' else nv0)
        touched.add(neighbor.uid)
    return touched


def rect_changed(a, b, tol=1e-7):
    return any(abs(x - y) > tol for x, y in zip(a, b))


def refit_groups(context, uids):
    """Refit shells belonging to any group in uids into their updated regions (Edit Mode only)."""
    if context.mode != 'EDIT_MESH' or not uids:
        return 0
    s = context.scene.uv_workbench
    ensure_layers(context)
    data = meshes(context, include_unselected=True)
    count = 0
    for group in s.uv_groups:
        if group.uid not in uids:
            continue
        shells = [(mesh, mesh.islands[i][1], mesh.islands[i][0]) for mesh in data for i in members(mesh, group.uid)]
        if shells:
            try:
                send(context, group, shells)
                count += len(shells)
            except ValueError:
                pass
    return count


# ------------------------------------------------------------------ drawing

def region_corners(region, rect):
    u0, v0, u1, v1 = rect
    to_region = region.view2d.view_to_region
    return [to_region(u, v, clip=False) for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]


def _draw_square(shader, cx, cy, half, fill, border, scale):
    verts = ((cx - half, cy - half), (cx + half, cy - half), (cx + half, cy + half), (cx - half, cy + half))
    shader.uniform_float("color", fill)
    batch_for_shader(shader, 'TRI_FAN', {'pos': verts}).draw(shader)
    gpu.state.line_width_set(1.5 * scale)
    shader.uniform_float("color", border)
    batch_for_shader(shader, 'LINE_STRIP', {'pos': verts + verts[:1]}).draw(shader)


def _draw_double_arrow(shader, cx, cy, horizontal, fill, border, scale, active=False):
    """Crisp double-headed resize arrow centred at (cx, cy) with dark backing for contrast on any texture."""
    span = (11.0 if active else 9.0) * scale
    head = (5.0 if active else 4.2) * scale
    wing = (4.2 if active else 3.5) * scale
    # Backing pill for readability over busy trim textures.
    pill_w = (span + 3.0 * scale) if horizontal else (wing + 3.5 * scale)
    pill_h = (wing + 3.5 * scale) if horizontal else (span + 3.0 * scale)
    pill = ((cx - pill_w, cy - pill_h), (cx + pill_w, cy - pill_h),
            (cx + pill_w, cy + pill_h), (cx - pill_w, cy + pill_h))
    shader.uniform_float("color", (0.08, 0.08, 0.10, 0.78 if active else 0.62))
    batch_for_shader(shader, 'TRI_FAN', {'pos': pill}).draw(shader)
    gpu.state.line_width_set(1.2 * scale)
    shader.uniform_float("color", border)
    batch_for_shader(shader, 'LINE_STRIP', {'pos': pill + pill[:1]}).draw(shader)
    # Arrow shaft + two arrowheads.
    if horizontal:
        shaft = ((cx - span + head * .6, cy), (cx + span - head * .6, cy))
        tris = (
            (cx - span, cy), (cx - span + head, cy + wing), (cx - span + head, cy - wing),
            (cx + span, cy), (cx + span - head, cy - wing), (cx + span - head, cy + wing),
        )
    else:
        shaft = ((cx, cy - span + head * .6), (cx, cy + span - head * .6))
        tris = (
            (cx, cy - span), (cx - wing, cy - span + head), (cx + wing, cy - span + head),
            (cx, cy + span), (cx + wing, cy + span - head), (cx - wing, cy + span - head),
        )
    gpu.state.line_width_set((2.2 if active else 1.8) * scale)
    shader.uniform_float("color", fill)
    batch_for_shader(shader, 'LINES', {'pos': shaft}).draw(shader)
    batch_for_shader(shader, 'TRIS', {'pos': tris}).draw(shader)


def _draw_edit_handles(shader, region, editor, group, scale):
    """Draw corner squares, edge double-arrows, centre move crosshair, and snap alignment guide lines."""
    rect = rect_of(group, margin=False)
    corners = region_corners(region, rect)
    x0 = min(c[0] for c in corners)
    x1 = max(c[0] for c in corners)
    y0 = min(c[1] for c in corners)
    y1 = max(c[1] for c in corners)
    xm, ym = (x0 + x1) * .5, (y0 + y1) * .5
    hot = editor.drag_handle or editor.hover_handle
    idle_fill = (0.96, 0.96, 0.98, 0.95)
    hot_fill = (1.0, 0.88, 0.25, 1.0)
    dark = (0.05, 0.05, 0.08, 0.95)

    # Full-canvas snap alignment guide lines when docking to a neighbour, tile border, or grid.
    view = region.view2d
    for u in editor.guides_u:
        gx = view.view_to_region(u, rect[1], clip=False)[0]
        line = ((gx, 0.0), (gx, float(region.height)))
        gpu.state.line_width_set(3.0 * scale)
        shader.uniform_float("color", (0.0, 0.0, 0.0, 0.55))
        batch_for_shader(shader, 'LINES', {'pos': line}).draw(shader)
        gpu.state.line_width_set(1.5 * scale)
        shader.uniform_float("color", (1.0, 0.85, 0.20, 0.95))
        batch_for_shader(shader, 'LINES', {'pos': line}).draw(shader)
    for v in editor.guides_v:
        gy = view.view_to_region(rect[0], v, clip=False)[1]
        line = ((0.0, gy), (float(region.width), gy))
        gpu.state.line_width_set(3.0 * scale)
        shader.uniform_float("color", (0.0, 0.0, 0.0, 0.55))
        batch_for_shader(shader, 'LINES', {'pos': line}).draw(shader)
        gpu.state.line_width_set(1.5 * scale)
        shader.uniform_float("color", (1.0, 0.85, 0.20, 0.95))
        batch_for_shader(shader, 'LINES', {'pos': line}).draw(shader)

    # Highlight the specific edge(s) being hovered or dragged.
    edge_segs = {'L': ((x0, y0), (x0, y1)), 'R': ((x1, y0), (x1, y1)),
                 'B': ((x0, y0), (x1, y0)), 'T': ((x0, y1), (x1, y1))}
    active_edges = set()
    if hot in edge_segs:
        active_edges.add(hot)
    elif hot == 'SW':
        active_edges.update(('L', 'B'))
    elif hot == 'SE':
        active_edges.update(('R', 'B'))
    elif hot == 'NE':
        active_edges.update(('R', 'T'))
    elif hot == 'NW':
        active_edges.update(('L', 'T'))
    elif hot == 'MOVE':
        active_edges.update(('L', 'R', 'B', 'T'))
    for edge in active_edges:
        gpu.state.line_width_set(3.0 * scale)
        shader.uniform_float("color", hot_fill)
        batch_for_shader(shader, 'LINES', {'pos': edge_segs[edge]}).draw(shader)

    # Edge double-arrow handles at the four midpoints.
    for name, cx, cy, horiz in (('L', x0, ym, True), ('R', x1, ym, True),
                                ('B', xm, y0, False), ('T', xm, y1, False)):
        is_hot = (hot == name)
        _draw_double_arrow(shader, cx, cy, horiz, hot_fill if is_hot else idle_fill,
                           hot_fill if is_hot else dark, scale, active=is_hot)

    # Corner squares.
    for name, cx, cy in (('SW', x0, y0), ('SE', x1, y0), ('NE', x1, y1), ('NW', x0, y1)):
        is_hot = (hot == name)
        half = (6.0 if is_hot else 4.5) * scale
        _draw_square(shader, cx, cy, half, hot_fill if is_hot else idle_fill, dark, scale)

    # Centre move badge when the box has room.
    if (x1 - x0) > 48 * scale and (y1 - y0) > 48 * scale:
        is_hot = (hot == 'MOVE')
        fill = hot_fill if is_hot else (0.95, 0.95, 0.98, 0.78)
        arm = (9.0 if is_hot else 7.5) * scale
        head = 3.5 * scale
        wing = 2.6 * scale
        gpu.state.line_width_set(1.6 * scale)
        shader.uniform_float("color", fill)
        batch_for_shader(shader, 'LINES', {'pos': ((xm - arm + head, ym), (xm + arm - head, ym),
                                                   (xm, ym - arm + head), (xm, ym + arm - head))}).draw(shader)
        tris = (
            (xm - arm, ym), (xm - arm + head, ym + wing), (xm - arm + head, ym - wing),
            (xm + arm, ym), (xm + arm - head, ym - wing), (xm + arm - head, ym + wing),
            (xm, ym - arm), (xm - wing, ym - arm + head), (xm + wing, ym - arm + head),
            (xm, ym + arm), (xm + wing, ym + arm - head), (xm - wing, ym + arm - head),
        )
        batch_for_shader(shader, 'TRIS', {'pos': tris}).draw(shader)


def draw_groups():
    context = bpy.context
    area, region = context.area, context.region
    if area is None or area.ui_type != 'UV' or region is None or region.type != 'WINDOW':
        return
    s = getattr(context.scene, "uv_workbench", None) if context.scene else None
    if s is None or not s.uv_groups_show:
        return
    win_ptr = context.window.as_pointer() if context.window else None
    drawing = _DRAWING.get(win_ptr) if win_ptr is not None else None
    editing = _EDITING.get(win_ptr) if win_ptr is not None else None
    preview = drawing.rect() if drawing is not None and drawing.region == region else None
    if not len(s.uv_groups) and preview is None:
        return
    scale = (context.preferences.system.ui_scale or 1.0) if context.preferences else 1.0
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    depth = gpu.state.depth_test_get()
    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('ALPHA')
    shader.bind()
    font = 0
    blf.size(font, 11 * scale)
    items = [(rect_of(group, margin=False), tuple(group.color), group.name, index == s.uv_group_index)
             for index, group in enumerate(s.uv_groups) if group.show]
    if preview is not None:
        items.append((preview, (1.0, 1.0, 1.0), "", True))
    try:
        for rect, color, name, active in items:
            corners = region_corners(region, rect)
            gpu.state.blend_set('ALPHA')  # drawing text switches blending off
            shader.bind()
            shader.uniform_float("color", (*color, .16 if active else .07))
            batch_for_shader(shader, 'TRI_FAN', {'pos': corners}).draw(shader)
            outline = corners + corners[:1]
            for width, rgba in ((3.0 if active else 2.0, (0, 0, 0, .55)), (2.0 if active else 1.0, (*color, 1.0))):
                gpu.state.line_width_set(width * scale)
                shader.uniform_float("color", rgba)
                batch_for_shader(shader, 'LINE_STRIP', {'pos': outline}).draw(shader)
            if name and abs(corners[1][0] - corners[0][0]) > 30 * scale:
                x, y = min(c[0] for c in corners), max(c[1] for c in corners)
                blf.position(font, x + 4 * scale, y - 14 * scale, 0)
                blf.color(font, *(.55 + .45 * c for c in color), 1.0)
                blf.enable(font, blf.SHADOW)
                blf.shadow(font, 3, 0, 0, 0, .9)
                blf.draw(font, name)
                blf.disable(font, blf.SHADOW)
        if editing is not None and editing.region == region and 0 <= s.uv_group_index < len(s.uv_groups):
            active = s.uv_groups[s.uv_group_index]
            if active.show:
                gpu.state.blend_set('ALPHA')
                shader.bind()
                _draw_edit_handles(shader, region, editing, active, scale)
    finally:
        gpu.state.line_width_set(1.0)
        gpu.state.blend_set('NONE')
        gpu.state.depth_test_set(depth)


# ------------------------------------------------------------------ operators

def report_error(operator, error):
    operator.report({'WARNING'}, str(error).strip().splitlines()[-1])
    return {'CANCELLED'}


class UVW_OT_uv_group(bpy.types.Operator):
    """UV group commands"""
    bl_idname = "uv_workbench.uv_group"
    bl_label = "UV Group"
    # No REGISTER: re-running a group command from Adjust Last Operation would act on the changed groups again.
    bl_options = {'UNDO'}
    action: EnumProperty(items=[
        ('ADD', "New UV Group", "A new group: its region is the bounding box of the selected UVs, or the tile"),
        ('REMOVE', "Remove UV Group", "Remove the active group (its shells stay where they are)"),
        ('UP', "Move Up", "Move the group up in the list"),
        ('DOWN', "Move Down", "Move the group down in the list"),
        ('GRID', "Split into Grid", "Replace the active group by a grid of groups: rows and columns of trims"),
        ('FROM_SELECTION', "Region from Selection", "The region of the active group becomes the bounding box of "
                                                    "the selected UVs"),
        ('UNFOLD', "Unfold to Group", "The selected faces become shells of their own, are unfolded, straightened "
                                      "and fitted into the region of the group"),
        ('FIT', "Fit to Group", "Put the selected shells into the region of the group as they are"),
        ('STACK', "Stack in Group", "Stack the selected shells (or the group's shells) on top of each other inside "
                                    "the region with uniform texel density"),
        ('SPREAD_U', "Layout X in Group", "Distribute shells along U inside the region (overlaps allowed) so "
                                          "adjacent walls do not repeat the same texture spot"),
        ('SPREAD_V', "Layout Y in Group", "Distribute shells along V inside the region (overlaps allowed) so "
                                          "adjacent walls do not repeat the same texture spot"),
        ('SPREAD_UV', "Layout XY in Group", "Distribute shells across U and V inside the region (overlaps allowed) "
                                            "to break texture repetition on modular panels"),
        ('AUTO', "Auto Group", "Send every selected shell to the group whose region has its proportions"),
        ('ASSIGN', "Assign", "Make the selected shells members of the group without moving them"),
        ('UNASSIGN', "Remove from Groups", "The selected shells belong to no group any more"),
        ('SELECT', "Select Group", "Select the shells of the group"),
        ('PACK_ALL', "Lay Out All Groups", "Put the shells of every group into the region of their group again"),
        ('CUT_SHARP', "Cut Sharp Edges", "Split UVs and mark seams along all cyan Sharp / hard edges on the selection"),
        ('ACTIVATE', "Set Active Group", "Make this UV group active"),
        ('COPY', "Copy Groups", "Copy all groups (regions, names, settings) to the clipboard"),
        ('PASTE', "Paste Groups", "Add the groups from the clipboard: a trim layout from another scene or file"),
    ], options={'SKIP_SAVE'})
    group: IntProperty(default=-1, options={'SKIP_SAVE', 'HIDDEN'})
    rows: IntProperty(name="Rows", default=4, min=1, max=64)
    columns: IntProperty(name="Columns", default=1, min=1, max=64)
    gap: FloatProperty(name="Gap", default=0.0, min=0.0, max=.2, precision=4,
                       description="Space between the new regions, in UV units")
    extend: BoolProperty(options={'SKIP_SAVE', 'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return context.scene is not None and getattr(context.scene, "uv_workbench", None) is not None

    @classmethod
    def description(cls, context, properties):
        return cls.bl_rna.properties['action'].enum_items[properties.action].description

    def draw(self, context):
        if self.action == 'GRID':
            for name in ("rows", "columns", "gap"):
                self.layout.prop(self, name)

    def invoke(self, context, event):
        self.extend = event.shift
        if self.action == 'GRID':
            return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        # From the 3D View the command works on what is selected there: with UV Sync off the UV Editor keeps a
        # selection of its own, so sync is on for the command (as for the UV commands of the marking menus).
        before = group_state(context.scene)
        tools = context.tool_settings
        synced = tools.use_uv_select_sync
        from_viewport = (context.area is not None and context.area.type == 'VIEW_3D'
                         and context.mode == 'EDIT_MESH' and not synced)
        if from_viewport:
            tools.use_uv_select_sync = True
        try:
            message = self.run(context)
        except (ValueError, RuntimeError) as error:
            return report_error(self, error)
        finally:
            if from_viewport:
                tools.use_uv_select_sync = synced
        if message:
            self.report({'INFO'}, message)
        remember(context, before)
        manager = context.window_manager
        for window in (manager.windows if manager else ()):
            screen = window.screen
            for area in (screen.areas if screen else ()):
                if area.type in {'IMAGE_EDITOR', 'VIEW_3D'}:
                    area.tag_redraw()
        return {'FINISHED'}

    def need_edit(self, context):
        if context.mode != 'EDIT_MESH':
            raise ValueError("Enter Edit Mode")

    def run(self, context):
        s = context.scene.uv_workbench
        groups = s.uv_groups
        action = self.action
        if action == 'ADD':
            rect = (0.0, 0.0, 1.0, 1.0)
            if context.mode == 'EDIT_MESH':
                mode = selection_mode(context)
                points = [mesh.coords(n) for mesh in meshes(context) for n in mesh.chosen_nodes(mode)]
                if points:
                    (u0, u1), (v0, v1) = bounds(points)
                    if u1 - u0 > EPSILON and v1 - v0 > EPSILON:
                        rect = (u0, v0, u1, v1)
            add_group(context, rect)
            return None
        if action == 'PASTE':
            return f"Added {groups_from_json(context, context.window_manager.clipboard)} UV group(s)"
        if action == 'COPY':
            context.window_manager.clipboard = groups_to_json(context)
            return f"Copied {len(groups)} UV group(s)"
        if action == 'PACK_ALL':
            self.need_edit(context)
            ensure_layers(context)
            data = meshes(context, include_unselected=True)
            work = [(group, [(mesh, mesh.islands[i][1], mesh.islands[i][0])
                             for mesh in data for i in members(mesh, group.uid)]) for group in groups]
            work = [(group, shells) for group, shells in work if shells]
            if not work:
                raise ValueError("No shell belongs to a UV group yet")
            for group, _shells in work:
                check_region(group)
            count, refused = 0, []
            for group, shells in work:
                try:
                    send(context, group, shells)
                    count += len(shells)
                except ValueError:
                    refused.append(group.name)
            if not count:
                raise ValueError("No group could take its shells: " + ", ".join(refused))
            if refused:
                self.report({'WARNING'}, "Left as they were: " + ", ".join(refused))
            return f"Laid out {count} shell(s)"
        if action == 'AUTO':
            self.need_edit(context)
            if not len(groups):
                raise ValueError("Create a UV group first")
            ensure_layers(context)
            shells = selected_shells(context)
            if not shells:
                raise ValueError("Select a UV shell or components on it")
            wanted = {}
            for shell in shells:
                group = best_group(context, shell[0], shell[1])
                wanted.setdefault(group.uid, (group, []))[1].append(shell)
            for group, items in wanted.values():
                check_region(group)
            refused = []
            for group, items in wanted.values():
                try:
                    send(context, group, items)
                except ValueError:
                    refused.append(group.name)
            if len(refused) == len(wanted):
                raise ValueError("No group could take the shells: " + ", ".join(refused))
            if refused:
                self.report({'WARNING'}, "Left as they were (region too small): " + ", ".join(refused))
            return f"{len(shells)} shell(s) → " + ", ".join(sorted(group.name for group, _items in wanted.values()))
        if action == 'UNASSIGN':
            self.need_edit(context)
            ensure_layers(context)
            shells = selected_shells(context)
            for mesh, _nodes, faces in shells:
                tag(mesh, faces, 0)
                mesh.flush()
            return None
        if action == 'CUT_SHARP':
            self.need_edit(context)
            mode = selection_mode(context)
            count = 0
            for mesh in meshes(context, create=True):
                faces = mesh.chosen_faces(mode) or set(mesh.faces)
                sharp = {edge for face in faces for edge in face.edges if len(edge.link_faces) > 1 and not edge.smooth}
                if sharp:
                    count += edit.cut(mesh, sharp)
                    mesh.flush()
            if not count:
                raise ValueError("No sharp (hard) edges found on the selection")
            return f"Cut {count} sharp edge(s) into UV shells"

        group = active_group(context, self.group)
        index = list(groups).index(group)
        if action == 'REMOVE':
            groups.remove(index)
            s.uv_group_index = max(0, min(index, len(groups) - 1))
            return None
        if action in {'UP', 'DOWN'}:
            other = index + (-1 if action == 'UP' else 1)
            if 0 <= other < len(groups):
                groups.move(index, other)
                s.uv_group_index = other
            return None
        if action == 'GRID':
            u0, v0, u1, v1 = rect_of(group, margin=False)
            name, mode, anchor, orient, margin = group.name, group.mode, group.anchor, group.orient, group.margin
            width = (u1 - u0 - self.gap * (self.columns - 1)) / self.columns
            height = (v1 - v0 - self.gap * (self.rows - 1)) / self.rows
            if width <= EPSILON or height <= EPSILON:
                raise ValueError("The gap leaves no room for the regions")
            groups.remove(index)
            for row in range(self.rows):  # the first row is the top one, like a trim sheet is read
                for column in range(self.columns):
                    left = u0 + column * (width + self.gap)
                    top = v1 - row * (height + self.gap)
                    label = f"{name} {row + 1}" + (f".{column + 1}" if self.columns > 1 else "")
                    new = add_group(context, (left, top - height, left + width, top), label)
                    new.mode, new.anchor, new.orient, new.margin = mode, anchor, orient, margin
            return None

        if action == 'ACTIVATE':
            s.uv_group_index = index
            return None
        self.need_edit(context)
        s.uv_group_index = index
        if action == 'FROM_SELECTION':
            mode = selection_mode(context)
            points = [mesh.coords(n) for mesh in meshes(context) for n in mesh.chosen_nodes(mode)]
            if not points:
                raise ValueError("Select UVs first")
            (u0, u1), (v0, v1) = bounds(points)
            if u1 - u0 <= EPSILON or v1 - v0 <= EPSILON:
                raise ValueError("The selection has no size")
            group.u_min, group.v_min, group.u_max, group.v_max = u0, v0, u1, v1
            return None
        ensure_layers(context)
        if action == 'UNFOLD':
            count, straightened = unfold_to_group(context, group)
            return f"{count} shell(s) → {group.name}" + (f" ({straightened} rectified)" if straightened else "")
        if action == 'SELECT':
            sync = context.tool_settings.use_uv_select_sync
            mode = selection_mode(context)
            prior_visible = {}
            if self.extend and not sync:
                # Capture only what is currently visible before revealing new group faces.
                for mesh in meshes(context):
                    mesh.bm.faces.index_update()
                    prior_visible[mesh.obj.name] = {
                        (loop.face.index, i) for face in mesh.faces for i, loop in enumerate(face.loops)
                        if loop.uv_select_vert
                    }
            if not sync:
                # With UV Sync off the UV Editor shows selected mesh faces only: the members become visible.
                for mesh in meshes(context, include_unselected=True):
                    shown = False
                    for index in members(mesh, group.uid):
                        for face in mesh.islands[index][0]:
                            if not face.select:
                                face.select_set(True)
                                shown = True
                    if shown:
                        mesh.bm.select_flush_mode()
                        bmesh.update_edit_mesh(mesh.obj.data, loop_triangles=False, destructive=False)
            data = meshes(context, include_unselected=True)
            found = 0
            for mesh in data:
                wanted = set(members(mesh, group.uid))
                found += len(wanted)
                items = mesh.convert('ISLAND', mode, wanted)
                if self.extend:
                    if sync:
                        items = set(items) | mesh.selected(mode)
                    else:
                        mesh.bm.faces.index_update()
                        kept = prior_visible.get(mesh.obj.name, set())
                        prior_nodes = {mesh.node[loop] for face in mesh.faces
                                       for i, loop in enumerate(face.loops) if (face.index, i) in kept}
                        items = set(items) | {item for item in mesh.items(mode)
                                              if all(n in prior_nodes for n in mesh.item_nodes(mode, item))}
                mesh.write_selection(mode, items)
            if not found:
                raise ValueError(f"No shell belongs to “{group.name}”")
            return f"{found} shell(s) in {group.name}"
        if action in {'STACK', 'SPREAD_U', 'SPREAD_V', 'SPREAD_UV'}:
            shells = selected_shells(context)
            if not shells:
                # If nothing is selected, re-lay out the shells that already belong to this group.
                data = meshes(context, include_unselected=True)
                shells = [(mesh, mesh.islands[i][1], mesh.islands[i][0])
                          for mesh in data for i in members(mesh, group.uid)]
            if not shells:
                raise ValueError(f"Select shells or assign shells to “{group.name}” first")
            previous = group.mode
            group.mode = action
            try:
                send(context, group, shells)
            except Exception:
                group.mode = previous
                raise
            labels = {'STACK': "Stack", 'SPREAD_U': "Layout X", 'SPREAD_V': "Layout Y", 'SPREAD_UV': "Layout XY"}
            if len(shells) == 1 and action != 'STACK':
                return f"Only 1 UV shell → {group.name} (use Cut Sharp / Auto Seams / Cut to split into multiple shells)"
            return f"{len(shells)} shell(s) → {group.name} ({labels[action]})"
        shells = selected_shells(context)
        if not shells:
            raise ValueError("Select a UV shell or components on it")
        if action == 'ASSIGN':
            for mesh, _nodes, faces in shells:
                tag(mesh, faces, group.uid)
                mesh.flush()
            return f"{len(shells)} shell(s) assigned to {group.name}"
        send(context, group, shells)
        return f"{len(shells)} shell(s) → {group.name}"


class UVW_OT_uv_group_draw(bpy.types.Operator):
    """Drag a rectangle in the UV Editor: it becomes the region of a new UV group. Ctrl snaps to the grid; the corners also catch the borders of the tile and of other groups"""
    bl_idname = "uv_workbench.uv_group_draw"
    bl_label = "Draw UV Group Region"
    bl_options = {'REGISTER', 'UNDO'}
    replace: BoolProperty(name="Replace", options={'SKIP_SAVE'},
                          description="Redraw the region of the active group instead of adding a group")

    @classmethod
    def poll(cls, context):
        return bool(context.area and context.area.ui_type == 'UV' and context.window)

    @classmethod
    def description(cls, context, properties):
        if properties.replace:
            return "Drag a rectangle in the UV Editor: it becomes the region of the active UV group"
        return cls.__doc__

    def invoke(self, context, event):
        if self.replace:
            try:
                active_group(context)
            except ValueError as error:
                return report_error(self, error)
        self.area = context.area
        self.region = window_region(self.area)
        self.key = context.window.as_pointer()
        existing = _EDITING.get(self.key)
        if existing is not None:
            existing.finish(context)
            existing.commit(context)
        self.start = self.end = None
        self.before = group_state(context.scene)
        self.manager = context.window_manager
        _DRAWING[self.key] = self
        self.manager.uv_workbench_tool_running = True
        context.scene.uv_workbench.uv_groups_show = True
        self.area.header_text_set("UV group region  ·  drag a rectangle  ·  Ctrl: snap to the grid  ·  "
                                  "Shift: no snapping to borders  ·  Esc: cancel")
        self.manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def rect(self):
        if self.start is None or self.end is None:
            return None
        return (min(self.start[0], self.end[0]), min(self.start[1], self.end[1]),
                max(self.start[0], self.end[0]), max(self.start[1], self.end[1]))

    def point(self, context, event):
        """The UV under the pointer, snapped: Ctrl to the grid, otherwise to nearby borders of tile and groups."""
        x, y = event.mouse_x - self.region.x, event.mouse_y - self.region.y
        view = self.region.view2d
        u, v = view.region_to_view(x, y)
        s = context.scene.uv_workbench
        if event.ctrl:
            step = 1.0 / max(1, s.uv_group_snap)
            return round(u / step) * step, round(v / step) * step
        if event.shift:
            return u, v
        reach = 8 * (context.preferences.system.ui_scale or 1.0)
        lines = ([0.0, 1.0], [0.0, 1.0])
        skip = s.uv_group_index if self.replace else -1
        for index, group in enumerate(s.uv_groups):
            if index != skip and group.show:
                lines[0].extend((group.u_min, group.u_max))
                lines[1].extend((group.v_min, group.v_max))
        result = [u, v]
        for axis, value in enumerate((u, v)):
            nearest = min(lines[axis], key=lambda line: abs(line - value))
            a = view.view_to_region(nearest, v, clip=False)[0] if axis == 0 else view.view_to_region(u, nearest, clip=False)[1]
            if abs(a - (x, y)[axis]) <= reach:
                result[axis] = nearest
        return tuple(result)

    def inside(self, event):
        r = self.region
        if not (r.x <= event.mouse_x < r.x + r.width and r.y <= event.mouse_y < r.y + r.height):
            return False
        return not any(o.type != 'WINDOW' and o.width > 1 and o.height > 1
                       and o.x <= event.mouse_x < o.x + o.width and o.y <= event.mouse_y < o.y + o.height
                       for o in self.area.regions)

    def finish(self, context):
        if _DRAWING.get(self.key) is self:
            del _DRAWING[self.key]
            self.manager.uv_workbench_tool_running = False
        try:
            self.area.header_text_set(None)
            self.area.tag_redraw()
        except ReferenceError:
            pass

    def cancel(self, context):
        self.finish(context)

    def alive(self):
        try:
            return self.area.ui_type == 'UV' and any(region == self.region for region in self.area.regions)
        except ReferenceError:
            return False

    def modal(self, context, event):
        if _DRAWING.get(self.key) is not self:
            return {'CANCELLED'}
        if not self.alive():  # the UV Editor was closed or turned into another editor
            self.finish(context)
            return {'CANCELLED', 'PASS_THROUGH'}
        if event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'MIDDLEMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM'}:
            return {'PASS_THROUGH'}  # navigation
        if event.alt and event.type == 'RIGHTMOUSE':
            return {'PASS_THROUGH'}  # Maya Alt+RMB zoom
        if event.type in {'ESC', 'RIGHTMOUSE', 'WINDOW_DEACTIVATE'}:
            self.finish(context)
            return {'CANCELLED'}
        if event.type == 'LEFTMOUSE':
            if event.value == 'PRESS':
                if not self.inside(event):
                    if self.start is None:
                        return {'PASS_THROUGH'}
                    return {'RUNNING_MODAL'}
                self.start = self.end = self.point(context, event)
                return {'RUNNING_MODAL'}
            if event.value == 'RELEASE' and self.start is not None:
                self.end = self.point(context, event)
                rect = self.rect()
                self.finish(context)
                if rect[2] - rect[0] < MIN_REGION or rect[3] - rect[1] < MIN_REGION:
                    return {'CANCELLED'}
                if self.replace:
                    try:
                        group = active_group(context)
                    except ValueError as error:
                        return report_error(self, error)
                    group.u_min, group.v_min, group.u_max, group.v_max = rect
                else:
                    add_group(context, rect)
                remember(context, self.before)
                return {'FINISHED'}
            return {'RUNNING_MODAL'}
        if event.type in {'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_SHIFT', 'RIGHT_SHIFT'} and self.start is not None:
            self.end = self.point(context, event)
            self.area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            if self.start is not None:
                self.end = self.point(context, event)
                self.area.tag_redraw()
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        if event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'MIDDLEMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM'}:
            return {'PASS_THROUGH'}  # navigation
        return {'RUNNING_MODAL'}


CURSOR_FOR_HANDLE = {
    'L': 'MOVE_X', 'R': 'MOVE_X',
    'B': 'MOVE_Y', 'T': 'MOVE_Y',
    'SW': 'SCROLL_XY', 'SE': 'SCROLL_XY', 'NE': 'SCROLL_XY', 'NW': 'SCROLL_XY',
    'MOVE': 'HAND',
}


class UVW_OT_uv_group_edit(bpy.types.Operator):
    """Interactively edit UV group regions with arrow handles, magnetic docking to neighbours, grid snap (Ctrl) and keyboard arrows"""
    bl_idname = "uv_workbench.uv_group_edit"
    bl_label = "Edit UV Group Regions"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        s = getattr(context.scene, "uv_workbench", None) if context.scene else None
        return bool(context.area and context.area.ui_type == 'UV' and context.window and s and len(s.uv_groups))

    def invoke(self, context, event):
        key = context.window.as_pointer()
        # Clicking the button while already editing cleanly finishes the session (toggle).
        running = _EDITING.get(key)
        if running is not None:
            running.finish(context)
            running.commit(context)
            return {'FINISHED'}
        drawing = _DRAWING.get(key)
        if drawing is not None:
            drawing.finish(context)
        s = context.scene.uv_workbench
        if not 0 <= s.uv_group_index < len(s.uv_groups):
            s.uv_group_index = 0
        self.area = context.area
        self.region = window_region(self.area)
        self.window = context.window
        self.key = key
        self.manager = context.window_manager
        self.hover_handle = None
        self.drag_handle = None
        self.drag_start_uv = (0.0, 0.0)
        self.drag_start_rect = (0.0, 0.0, 1.0, 1.0)
        self.drag_links = []
        self.drag_orig_rects = {}
        self.guides_u = ()
        self.guides_v = ()
        self.saved_uvs = None  # lazily captured before first Auto Fit so Esc restores UVs too
        self.refitted = set()  # uids of the groups whose shells Auto Fit moved: Esc puts only those back
        self.grab = (0.0, 0.0)  # pointer-to-border offset of the handle being dragged
        self.initial_index = s.uv_group_index
        self.before = group_state(context.scene)
        self.initial_rects = [(g.uid, g.u_min, g.v_min, g.u_max, g.v_max) for g in s.uv_groups]
        _EDITING[self.key] = self
        self.manager.uv_workbench_tool_running = True
        s.uv_groups_show = True
        self.update_header(context)
        self.manager.modal_handler_add(self)
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def update_header(self, context):
        s = context.scene.uv_workbench
        label = ""
        if 0 <= s.uv_group_index < len(s.uv_groups):
            g = s.uv_groups[s.uv_group_index]
            label = f"{g.name}  ·  "
        link_state = "ON" if s.uv_group_link_edges else "OFF"
        fit_state = "ON" if s.uv_group_auto_fit else "OFF"
        self.area.header_text_set(
            f"{label}Drag arrows/corners  ·  ←↑↓→ nudge (Ctrl/Alt: edge)  ·  "
            f"Ctrl: grid · Shift: free  ·  L: Link ({link_state}) · F: Fit ({fit_state})  ·  Enter/RMB: Done · Esc: Cancel"
        )

    def inside(self, event):
        r = self.region
        if not (r.x <= event.mouse_x < r.x + r.width and r.y <= event.mouse_y < r.y + r.height):
            return False
        return not any(o.type != 'WINDOW' and o.width > 1 and o.height > 1
                       and o.x <= event.mouse_x < o.x + o.width and o.y <= event.mouse_y < o.y + o.height
                       for o in self.area.regions)

    def set_cursor(self, handle):
        try:
            self.window.cursor_modal_set(CURSOR_FOR_HANDLE.get(handle, 'DEFAULT'))
        except (AttributeError, ReferenceError, TypeError):
            pass

    def snapshot_uvs(self, context):
        if self.saved_uvs is not None or context.mode != 'EDIT_MESH':
            return
        saved = {}
        for mesh in meshes(context, include_unselected=True):
            mesh.bm.faces.index_update()
            saved[mesh.obj.name] = [
                [tuple(loop[mesh.layer].uv) for loop in face.loops]
                for face in mesh.bm.faces
            ]
        self.saved_uvs = saved

    def restore_all(self, context):
        s = context.scene.uv_workbench
        by_uid = {uid: (u0, v0, u1, v1) for uid, u0, v0, u1, v1 in self.initial_rects}
        for group in s.uv_groups:
            if group.uid in by_uid:
                group.u_min, group.v_min, group.u_max, group.v_max = by_uid[group.uid]
        if len(s.uv_groups):
            s.uv_group_index = max(0, min(self.initial_index, len(s.uv_groups) - 1))
        if self.saved_uvs and context.mode == 'EDIT_MESH':
            for mesh in meshes(context, include_unselected=True):
                coords = self.saved_uvs.get(mesh.obj.name)
                if coords is None or len(coords) != len(mesh.bm.faces):
                    continue
                layer = group_layer(mesh)
                if layer is None:
                    continue
                for face, face_uvs in zip(mesh.bm.faces, coords):
                    # UV work done meanwhile on other shells stays: only what Auto Fit moved goes back.
                    if len(face.loops) != len(face_uvs) or face[layer] not in self.refitted:
                        continue
                    for loop, uv in zip(face.loops, face_uvs):
                        loop[mesh.layer].uv = uv
                mesh.flush()

    def finish(self, context):
        if _EDITING.get(self.key) is self:
            del _EDITING[self.key]
            self.manager.uv_workbench_tool_running = False
        self.drag_handle = None
        self.guides_u = ()
        self.guides_v = ()
        try:
            self.window.cursor_modal_restore()
        except (AttributeError, ReferenceError, TypeError):
            pass
        try:
            self.area.header_text_set(None)
            self.area.tag_redraw()
        except ReferenceError:
            pass

    def cancel(self, context):
        self.finish(context)
        self.commit(context)

    def commit(self, context):
        """The session ends with its changes kept: they become one step of Ctrl+Z in Edit Mode."""
        try:
            remember(context, self.before)
        except (ReferenceError, AttributeError):
            pass

    def alive(self):
        try:
            return self.area.ui_type == 'UV' and any(region == self.region for region in self.area.regions)
        except ReferenceError:
            return False

    def pick_target(self, context, mx, my):
        """Hit-test the active group first; if missed, hit-test other visible groups (smallest area first)."""
        s = context.scene.uv_workbench
        scale = (context.preferences.system.ui_scale or 1.0) if context.preferences else 1.0
        if 0 <= s.uv_group_index < len(s.uv_groups):
            active = s.uv_groups[s.uv_group_index]
            if active.show:
                handle = hit_test_region(self.region, rect_of(active, margin=False), mx, my, scale)
                if handle is not None:
                    return s.uv_group_index, handle
        candidates = []
        for idx, group in enumerate(s.uv_groups):
            if idx == s.uv_group_index or not group.show:
                continue
            r = rect_of(group, margin=False)
            area = max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1])
            candidates.append((area, idx, r))
        candidates.sort(key=lambda item: item[0])
        for _area, idx, r in candidates:
            handle = hit_test_region(self.region, r, mx, my, scale)
            if handle is not None:
                return idx, handle
        return None, None

    def begin_drag(self, context, index, handle, mx, my):
        s = context.scene.uv_workbench
        s.uv_group_index = index
        group = s.uv_groups[index]
        rect = rect_of(group, margin=False)
        self.drag_handle = handle
        self.drag_start_uv = self.region.view2d.region_to_view(mx, my)
        self.drag_start_rect = rect
        # An edge keeps its distance to the pointer: grabbing a handle off-centre must not make the border jump.
        u, v = self.drag_start_uv
        grab_u = (rect[0] - u if 'L' in handle or handle in {'SW', 'NW'} else
                  rect[2] - u if 'R' in handle or handle in {'SE', 'NE'} else 0.0)
        grab_v = (rect[1] - v if 'B' in handle or handle in {'SW', 'SE'} else
                  rect[3] - v if 'T' in handle or handle in {'NW', 'NE'} else 0.0)
        self.grab = (grab_u, grab_v)
        self.drag_links = (linked_neighbors(s.uv_groups, index, handle, rect)
                           if s.uv_group_link_edges and handle != 'MOVE' else [])
        self.drag_orig_rects = {index: rect}
        for idx, _attr, orig in self.drag_links:
            self.drag_orig_rects[idx] = orig
        self.guides_u = ()
        self.guides_v = ()
        self.set_cursor(handle)
        self.update_header(context)
        self.area.tag_redraw()

    def apply_drag(self, context, event):
        s = context.scene.uv_workbench
        index = s.uv_group_index
        if not 0 <= index < len(s.uv_groups):
            return
        group = s.uv_groups[index]
        mx = event.mouse_x - self.region.x
        my = event.mouse_y - self.region.y
        view = self.region.view2d
        u_now, v_now = view.region_to_view(mx, my)
        scale = (context.preferences.system.ui_scale or 1.0) if context.preferences else 1.0
        reach = 10.0 * scale
        grid_step = (1.0 / max(1, s.uv_group_snap)) if event.ctrl else 0.0
        free = bool(event.shift)
        skip = {index} | {idx for idx, _attr, _orig in self.drag_links}
        u_targets, v_targets = snap_targets(context, skip)
        u0, v0, u1, v1 = self.drag_start_rect
        handle = self.drag_handle

        if handle == 'MOVE':
            du = u_now - self.drag_start_uv[0]
            dv = v_now - self.drag_start_uv[1]
            nu0, nv0, nu1, nv1, gu, gv = snap_move_rect(
                u0, v0, u1, v1, du, dv, u_targets, v_targets, view, reach, grid_step, free)
            group.u_min, group.v_min, group.u_max, group.v_max = nu0, nv0, nu1, nv1
            self.guides_u, self.guides_v = gu, gv
        else:
            nu0, nv0, nu1, nv1 = u0, v0, u1, v1
            gu, gv = [], []
            u_now += self.grab[0]
            v_now += self.grab[1]
            mx, my = view.view_to_region(u_now, v_now, clip=False)
            move_l = 'L' in handle or handle in {'SW', 'NW'}
            move_r = 'R' in handle or handle in {'SE', 'NE'}
            move_b = 'B' in handle or handle in {'SW', 'SE'}
            move_t = 'T' in handle or handle in {'NW', 'NE'}

            if move_l:
                val, guide = snap_axis(u_now, u_targets[0], u_targets[1],
                                       lambda u: view.view_to_region(u, v_now, clip=False)[0], mx, reach, grid_step, free)
                nu0 = min(val, nu1 - MIN_REGION)
                if guide is not None and abs(nu0 - guide) <= 1e-5:
                    gu.append(guide)
            elif move_r:
                val, guide = snap_axis(u_now, u_targets[0], u_targets[1],
                                       lambda u: view.view_to_region(u, v_now, clip=False)[0], mx, reach, grid_step, free)
                nu1 = max(val, nu0 + MIN_REGION)
                if guide is not None and abs(nu1 - guide) <= 1e-5:
                    gu.append(guide)

            if move_b:
                val, guide = snap_axis(v_now, v_targets[0], v_targets[1],
                                       lambda v: view.view_to_region(u_now, v, clip=False)[1], my, reach, grid_step, free)
                nv0 = min(val, nv1 - MIN_REGION)
                if guide is not None and abs(nv0 - guide) <= 1e-5:
                    gv.append(guide)
            elif move_t:
                val, guide = snap_axis(v_now, v_targets[0], v_targets[1],
                                       lambda v: view.view_to_region(u_now, v, clip=False)[1], my, reach, grid_step, free)
                nv1 = max(val, nv0 + MIN_REGION)
                if guide is not None and abs(nv1 - guide) <= 1e-5:
                    gv.append(guide)

            # Clamp against linked neighbouring regions so none of them collapses or inverts.
            for idx, attr, (lu0, lv0, lu1, lv1) in self.drag_links:
                if attr == 'u_min':
                    if move_l:
                        nu0 = min(nu0, lu1 - MIN_REGION)
                    elif move_r:
                        nu1 = min(nu1, lu1 - MIN_REGION)
                elif attr == 'u_max':
                    if move_l:
                        nu0 = max(nu0, lu0 + MIN_REGION)
                    elif move_r:
                        nu1 = max(nu1, lu0 + MIN_REGION)
                elif attr == 'v_min':
                    if move_b:
                        nv0 = min(nv0, lv1 - MIN_REGION)
                    elif move_t:
                        nv1 = min(nv1, lv1 - MIN_REGION)
                elif attr == 'v_max':
                    if move_b:
                        nv0 = max(nv0, lv0 + MIN_REGION)
                    elif move_t:
                        nv1 = max(nv1, lv0 + MIN_REGION)

            group.u_min, group.v_min, group.u_max, group.v_max = nu0, nv0, nu1, nv1
            for idx, attr, _orig in self.drag_links:
                neighbor = s.uv_groups[idx]
                if attr in {'u_min', 'u_max'}:
                    setattr(neighbor, attr, nu0 if move_l else nu1)
                else:
                    setattr(neighbor, attr, nv0 if move_b else nv1)
            self.guides_u, self.guides_v = tuple(gu), tuple(gv)

        self.update_header(context)
        self.area.tag_redraw()

    def end_drag(self, context, cancel=False):
        s = context.scene.uv_workbench
        touched = set()
        if cancel:
            for idx, orig in self.drag_orig_rects.items():
                if 0 <= idx < len(s.uv_groups):
                    g = s.uv_groups[idx]
                    g.u_min, g.v_min, g.u_max, g.v_max = orig
        else:
            for idx, orig in self.drag_orig_rects.items():
                if 0 <= idx < len(s.uv_groups):
                    g = s.uv_groups[idx]
                    g.u_min, g.u_max = sorted((g.u_min, g.u_max))
                    g.v_min, g.v_max = sorted((g.v_min, g.v_max))
                    # A click that only makes a group active must not lay out its shells again.
                    if rect_changed(rect_of(g, margin=False), orig):
                        touched.add(g.uid)
        self.drag_handle = None
        self.drag_links = []
        self.drag_orig_rects = {}
        self.guides_u = ()
        self.guides_v = ()
        if not cancel and s.uv_group_auto_fit and touched and context.mode == 'EDIT_MESH':
            self.refit(context, touched)
        self.update_header(context)
        self.area.tag_redraw()

    def refit(self, context, uids):
        self.snapshot_uvs(context)
        self.refitted |= set(uids)
        refit_groups(context, uids)

    def modal(self, context, event):
        if _EDITING.get(self.key) is not self:
            return {'CANCELLED'}
        if not self.alive():
            self.finish(context)
            self.commit(context)
            return {'CANCELLED', 'PASS_THROUGH'}
        s = context.scene.uv_workbench
        if not len(s.uv_groups):
            self.finish(context)
            self.commit(context)
            return {'FINISHED'}

        # Navigation always passes through (including Maya Alt+RMB zoom).
        if event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'MIDDLEMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM'}:
            return {'PASS_THROUGH'}
        if event.alt and event.type == 'RIGHTMOUSE':
            return {'PASS_THROUGH'}

        if event.type == 'WINDOW_DEACTIVATE':
            # Cmd-Tab or another Blender window: only the drag in progress is dropped, the session goes on.
            if self.drag_handle is not None:
                self.end_drag(context, cancel=True)
            return {'PASS_THROUGH'}

        # Keys and RMB belong to the UV Editor being edited: elsewhere (3D View marking menus, Tab, L, F...)
        # they keep their usual meaning.
        if (self.drag_handle is None and event.type not in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'LEFTMOUSE'}
                and not self.inside(event)):
            return {'PASS_THROUGH'}

        if event.type == 'ESC':
            self.restore_all(context)
            self.finish(context)
            return {'CANCELLED'}

        if event.type == 'RIGHTMOUSE' and event.value == 'PRESS':
            if self.drag_handle is not None:
                self.end_drag(context, cancel=True)
                return {'RUNNING_MODAL'}
            self.finish(context)
            self.commit(context)
            return {'FINISHED'}

        if event.type in {'RET', 'NUMPAD_ENTER', 'SPACE'} and event.value == 'PRESS':
            if self.drag_handle is not None:
                self.end_drag(context, cancel=False)
            self.finish(context)
            self.commit(context)
            return {'FINISHED'}

        if event.type == 'L' and event.value == 'PRESS' and not event.ctrl and not event.alt:
            s.uv_group_link_edges = not s.uv_group_link_edges
            self.update_header(context)
            self.area.tag_redraw()
            return {'RUNNING_MODAL'}

        if event.type == 'F' and event.value == 'PRESS' and not event.ctrl and not event.alt:
            s.uv_group_auto_fit = not s.uv_group_auto_fit
            self.update_header(context)
            self.area.tag_redraw()
            return {'RUNNING_MODAL'}

        if event.type == 'TAB' and event.value == 'PRESS' and self.drag_handle is None:
            visible = [i for i, g in enumerate(s.uv_groups) if g.show]
            if visible:
                pos = (visible.index(s.uv_group_index) + (-1 if event.shift else 1)) % len(visible) if (
                    s.uv_group_index in visible) else 0
                s.uv_group_index = visible[pos]
                self.update_header(context)
                self.area.tag_redraw()
            return {'RUNNING_MODAL'}

        if event.type in {'LEFT_ARROW', 'RIGHT_ARROW', 'UP_ARROW', 'DOWN_ARROW'} and event.value == 'PRESS':
            if self.drag_handle is None and 0 <= s.uv_group_index < len(s.uv_groups):
                step = 1.0 / max(1, s.uv_group_snap)
                if event.shift:
                    step *= 0.25
                du = (-step if event.type == 'LEFT_ARROW' else step if event.type == 'RIGHT_ARROW' else 0.0)
                dv = (-step if event.type == 'DOWN_ARROW' else step if event.type == 'UP_ARROW' else 0.0)
                mode = 'MAX' if event.ctrl else ('MIN' if event.alt else 'MOVE')
                before = {g.uid: rect_of(g, margin=False) for g in s.uv_groups}
                touched = nudge_region(s.uv_groups, s.uv_group_index, du, dv, mode=mode, link=s.uv_group_link_edges)
                touched = {g.uid for g in s.uv_groups
                           if g.uid in touched and rect_changed(rect_of(g, margin=False), before[g.uid])}
                if touched and s.uv_group_auto_fit and context.mode == 'EDIT_MESH':
                    self.refit(context, touched)
                self.update_header(context)
                self.area.tag_redraw()
            return {'RUNNING_MODAL'}

        if event.type == 'LEFTMOUSE':
            if event.value == 'PRESS':
                if not self.inside(event):
                    return {'PASS_THROUGH'}
                mx = event.mouse_x - self.region.x
                my = event.mouse_y - self.region.y
                idx, handle = self.pick_target(context, mx, my)
                if idx is not None and handle is not None:
                    if idx != s.uv_group_index:
                        handle = 'MOVE'  # as the cursor shows: a group that isn't active is picked and moved
                    self.begin_drag(context, idx, handle, mx, my)
                return {'RUNNING_MODAL'}
            if event.value == 'RELEASE' and self.drag_handle is not None:
                self.end_drag(context, cancel=False)
                return {'RUNNING_MODAL'}
            return {'RUNNING_MODAL'} if self.drag_handle is not None else {'PASS_THROUGH'}

        if event.type in {'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_SHIFT', 'RIGHT_SHIFT'} and self.drag_handle is not None:
            self.apply_drag(context, event)
            return {'RUNNING_MODAL'}

        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            if self.drag_handle is not None:
                self.apply_drag(context, event)
                return {'RUNNING_MODAL'}
            if not self.inside(event):
                if self.hover_handle is not None:
                    self.hover_handle = None
                    self.set_cursor(None)
                    self.area.tag_redraw()
                return {'PASS_THROUGH'}
            mx = event.mouse_x - self.region.x
            my = event.mouse_y - self.region.y
            idx, handle = self.pick_target(context, mx, my)
            new_hover = handle if idx == s.uv_group_index else ('MOVE' if idx is not None else None)
            if new_hover != self.hover_handle:
                self.hover_handle = new_hover
                self.set_cursor(new_hover)
                self.area.tag_redraw()
            return {'PASS_THROUGH'}

        return {'RUNNING_MODAL'} if self.drag_handle is not None else {'PASS_THROUGH'}


# ------------------------------------------------------------------ interface

class UVW_UL_uv_groups(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        swatch = row.row()
        swatch.ui_units_x = 1.2
        swatch.prop(item, "color", text="")
        row.prop(item, "name", text="", emboss=False)
        row.prop(item, "show", text="", icon='HIDE_OFF' if item.show else 'HIDE_ON', emboss=False)


def group_button(layout, action, text=None, icon='NONE', index=-1):
    op = layout.operator("uv_workbench.uv_group", text=text, icon=icon) if text is not None else (
        layout.operator("uv_workbench.uv_group", icon=icon))
    op.action = action
    op.group = index
    return op


def draw_groups_ui(layout, context, compact=False):
    s = context.scene.uv_workbench
    row = layout.row()
    row.template_list("UVW_UL_uv_groups", "", s, "uv_groups", s, "uv_group_index", rows=4)
    column = row.column(align=True)
    group_button(column, 'ADD', "", 'ADD')
    group_button(column, 'REMOVE', "", 'REMOVE')
    column.separator()
    group_button(column, 'UP', "", 'TRIA_UP')
    group_button(column, 'DOWN', "", 'TRIA_DOWN')
    column.separator()
    column.prop(s, "uv_groups_show", text="", icon='OVERLAY')
    if not compact:
        editing = bool(context.window and _EDITING.get(context.window.as_pointer()) is not None)
        row = layout.row(align=True)
        row.operator("uv_workbench.uv_group_draw", text="Draw Region", icon='SELECT_SET').replace = False
        row.operator("uv_workbench.uv_group_edit", text="Edit Region", icon='ARROW_LEFTRIGHT', depress=editing)
        group_button(layout, 'GRID', "Split into Grid", 'MESH_GRID')
    if not 0 <= s.uv_group_index < len(s.uv_groups):
        layout.label(text="Add a group or draw a region in the UV Editor", icon='INFO')
        return
    group = s.uv_groups[s.uv_group_index]
    column = layout.column(align=True)
    group_button(column, 'UNFOLD', "Unfold to Group", 'UV')
    row = column.row(align=True)
    group_button(row, 'FIT', "Fit to Group")
    group_button(row, 'AUTO', "Auto Group")
    row = column.row(align=True)
    group_button(row, 'STACK', "Stack")
    group_button(row, 'SPREAD_U', "Layout X")
    group_button(row, 'SPREAD_V', "Layout Y")
    group_button(row, 'SPREAD_UV', "XY")
    row = column.row(align=True)
    group_button(row, 'ASSIGN', "Assign")
    group_button(row, 'UNASSIGN', "Remove")
    group_button(row, 'SELECT', "Select")
    group_button(layout, 'PACK_ALL', "Lay Out All Groups", 'FILE_REFRESH')
    box_layout = layout.box()
    box_layout.prop(group, "mode")
    if group.mode in {'SPREAD_U', 'SPREAD_V', 'SPREAD_UV'}:
        row = box_layout.row(align=True)
        row.prop(group, "spread_scale", text="Scale")
        row.prop(group, "spread_step", text="Step")
        box_layout.prop(group, "spread_order")
    row = box_layout.row(align=True)
    row.prop(group, "orient", toggle=True)
    row.prop(s, "uv_group_rectify", text="Rectify", toggle=True)
    row = box_layout.row(align=True)
    row.prop(s, "uv_group_keep_uv_cuts", text="Keep Cuts", toggle=True)
    row.prop(s, "uv_group_auto_cut", text="Auto Cut", toggle=True)
    group_button(row, 'CUT_SHARP', "Cut Sharp")
    box_layout.prop(group, "margin")
    grid = box_layout.column(align=True)
    grid.label(text="Place on")
    for y in (2, 1, 0):
        line = grid.row(align=True)
        line.alignment = 'CENTER'
        for x in range(3):
            index = y * 3 + x
            op = line.operator("uv_workbench.uv_group_anchor",
                               text=('↙', '↓', '↘', '←', '•', '→', '↖', '↑', '↗')[index], depress=group.anchor == index)
            op.anchor = index
    if compact:
        return
    region_layout = layout.box()
    region_layout.label(text="Region")
    for axis in "uv":
        row = region_layout.row(align=True)
        row.prop(group, f"{axis}_min", text=f"{axis.upper()} Min")
        row.prop(group, f"{axis}_max", text="Max")
    row = region_layout.row(align=True)
    row.operator("uv_workbench.uv_group_draw", text="Redraw").replace = True
    group_button(row, 'FROM_SELECTION', "From Selection")
    row = region_layout.row(align=True)
    row.prop(s, "uv_group_auto_fit", text="Auto Fit", toggle=True)
    row.prop(s, "uv_group_link_edges", text="Link Borders", toggle=True)
    row = layout.row(align=True)
    group_button(row, 'COPY', "Copy Groups", 'COPYDOWN')
    group_button(row, 'PASTE', "Paste", 'PASTEDOWN')
    layout.prop(s, "uv_group_snap")


class UVW_OT_uv_group_anchor(bpy.types.Operator):
    """Corner, side or centre of the region the shells are placed on"""
    bl_idname = "uv_workbench.uv_group_anchor"
    bl_label = "Place on"
    bl_options = {'INTERNAL', 'UNDO'}
    anchor: IntProperty(min=0, max=8)

    def execute(self, context):
        before = group_state(context.scene)
        try:
            active_group(context).anchor = self.anchor
        except ValueError as error:
            return report_error(self, error)
        remember(context, before)
        return {'FINISHED'}


class UVW_MT_uv_group_pick(bpy.types.Menu):
    bl_idname = "UVW_MT_uv_group_pick"
    bl_label = "Active UV Group"

    def draw(self, context):
        s = context.scene.uv_workbench
        for idx, group in enumerate(s.uv_groups):
            icon = 'RADIOBUT_ON' if idx == s.uv_group_index else 'RADIOBUT_OFF'
            op = self.layout.operator("uv_workbench.uv_group", text=group.name, icon=icon)
            op.action = 'ACTIVATE'
            op.group = idx


class UVW_PT_groups(bpy.types.Panel):
    bl_idname = "UVW_PT_groups"
    bl_label = "UV Groups"
    bl_space_type = 'IMAGE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "UV Workbench"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return context.area and context.area.ui_type == 'UV'

    def draw(self, context):
        draw_groups_ui(self.layout, context)


classes = (UVW_UL_uv_groups, UVW_MT_uv_group_pick, UVW_OT_uv_group, UVW_OT_uv_group_draw,
           UVW_OT_uv_group_edit, UVW_OT_uv_group_anchor)


def register():
    for callbacks, callback in undo_handlers():
        if callback not in callbacks:
            callbacks.append(callback)
    if not _HANDLE:
        _HANDLE.append(bpy.types.SpaceImageEditor.draw_handler_add(draw_groups, (), 'WINDOW', 'POST_PIXEL'))


def unregister():
    for callbacks, callback in undo_handlers():
        if callback in callbacks:
            callbacks.remove(callback)
    forget_snapshots()
    for store in (_DRAWING, _EDITING):
        for operator in tuple(store.values()):
            try:
                operator.finish(bpy.context)
            except (ReferenceError, AttributeError):
                pass
        store.clear()
    while _HANDLE:
        bpy.types.SpaceImageEditor.draw_handler_remove(_HANDLE.pop(), 'WINDOW')

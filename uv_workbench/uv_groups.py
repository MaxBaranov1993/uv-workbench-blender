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
from contextlib import contextmanager
from math import log, pi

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
PALETTE = ((.25, .70, 1.0), (1.0, .62, .20), (.45, .85, .40), (.95, .40, .55), (.70, .55, 1.0), (.95, .85, .30),
           (.30, .85, .80), (.90, .50, .90))
_HANDLE = []
_DRAWING = {}  # window pointer → running UVW_OT_uv_group_draw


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


def add_group(context, rect, name=""):
    s = context.scene.uv_workbench
    group = s.uv_groups.add()
    s.uv_group_uid += 1
    group.uid = s.uv_group_uid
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
    return json.dumps([{'name': g.name, 'rect': [g.u_min, g.v_min, g.u_max, g.v_max], 'mode': g.mode,
                        'anchor': g.anchor, 'margin': g.margin, 'orient': g.orient, 'color': list(g.color)}
                       for g in groups])


def groups_from_json(context, text):
    try:
        items = json.loads(text)
        if not (isinstance(items, list) and items and all(len(item['rect']) == 4 for item in items)):
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise ValueError("The clipboard holds no UV groups")
    for item in items:
        group = add_group(context, [float(value) for value in item['rect']], str(item.get('name', "")))
        for name in ('mode', 'anchor', 'margin', 'orient', 'color'):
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
            if layers.get(LAYER) is None:
                layers.new(LAYER)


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
    width, height = max(u1 - u0, EPSILON), max(v1 - v0, EPSILON)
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
            native_uv(context, 'pack_islands', udim_source='ORIGINAL_AABB', rotate=rotate, scale=True, pin=False,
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


def send(context, group, shells):
    """Put shells [(mesh, nodes, faces)] into a group's region and make them members of the group."""
    if not shells:
        raise ValueError("Select a UV shell or faces first")
    rect = check_region(group)
    if group.mode == 'PACK' and len(shells) > 1:
        if group.orient:
            for mesh, nodes, _faces in shells:
                angle = edit.orientation(mesh, nodes)
                if abs(angle) > 1e-6:
                    turn(mesh, nodes, angle)
        pack(context, shells, rect, group.orient, context.scene.uv_workbench.layout_margin)
    else:
        mode = 'FIT' if group.mode == 'PACK' else group.mode
        for mesh, nodes, _faces in shells:
            place(mesh, nodes, rect, mode, group.anchor, group.orient)
    for mesh, _nodes, faces in shells:
        tag(mesh, faces, group.uid)
    for mesh in {shell[0] for shell in shells}:
        mesh.flush()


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
    picked, others, saved_seams = {}, [], []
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
        for face in faces:
            for loop in face.loops:
                if any(other not in faces for other in loop.edge.link_faces):
                    loop.edge.seam = True
        open_rings(faces)
        mesh.bm.faces.index_update()
        picked[mesh.obj.name] = {face.index for face in faces}
        # Blender's unwrap also moves UVs of faces around the selection: they are put back.
        layer = mesh.bm.loops.layers.uv.active
        others.append((mesh, layer, [(loop, loop[layer].uv.copy()) for face in mesh.bm.faces if face not in faces
                                     for loop in face.loops]))
    failed = False
    try:
        with native_faces(context, picked):
            native_uv(context, 'unwrap', method=s.unfold_method, iterations=s.iterations, no_flip=True,
                      use_original_bounds=False, margin_method='FRACTION', margin=.01)
    except Exception:
        failed = True
        for mesh, seams in saved_seams:
            for edge, was_seam in seams.items():
                edge.seam = was_seam
        raise
    finally:
        for mesh, layer, loops in others:
            for loop, uv in loops:
                loop[layer].uv = uv
            if failed:
                bmesh.update_edit_mesh(mesh.obj.data, loop_triangles=False, destructive=False)
    ensure_layers(context)
    shells = shells_of_faces(meshes(context, include_unselected=True), picked)
    if not shells:
        raise ValueError("The selection has no mapped faces")
    straightened = 0
    if s.uv_group_rectify:
        for mesh, _nodes, faces in shells:
            try:
                edit.rectify(mesh, faces)
                straightened += 1
            except ValueError:
                pass  # triangles, n-gons, a pole or a closed ring: the unfolded shape is fitted as it is
    send(context, group, shells)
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


# ------------------------------------------------------------------ drawing

def region_corners(region, rect):
    u0, v0, u1, v1 = rect
    to_region = region.view2d.view_to_region
    return [to_region(u, v, clip=False) for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))]


def draw_groups():
    context = bpy.context
    area, region = context.area, context.region
    if area is None or area.ui_type != 'UV' or region is None or region.type != 'WINDOW':
        return
    s = getattr(context.scene, "uv_workbench", None) if context.scene else None
    if s is None or not s.uv_groups_show:
        return
    drawing = _DRAWING.get(context.window.as_pointer()) if context.window else None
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
    bl_options = {'REGISTER', 'UNDO'}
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
        ('AUTO', "Auto Group", "Send every selected shell to the group whose region has its proportions"),
        ('ASSIGN', "Assign", "Make the selected shells members of the group without moving them"),
        ('UNASSIGN', "Remove from Groups", "The selected shells belong to no group any more"),
        ('SELECT', "Select Group", "Select the shells of the group"),
        ('PACK_ALL', "Lay Out All Groups", "Put the shells of every group into the region of their group again"),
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
            count = 0
            for group in groups:
                shells = [(mesh, mesh.islands[i][1], mesh.islands[i][0]) for mesh in data for i in members(mesh, group.uid)]
                if shells:
                    send(context, group, shells)
                    count += len(shells)
            if not count:
                raise ValueError("No shell belongs to a UV group yet")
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
            for group, items in wanted.values():
                send(context, group, items)
            return f"{len(shells)} shell(s) → " + ", ".join(sorted(group.name for group, _items in wanted.values()))
        if action == 'UNASSIGN':
            self.need_edit(context)
            ensure_layers(context)
            shells = selected_shells(context)
            for mesh, _nodes, faces in shells:
                tag(mesh, faces, 0)
                mesh.flush()
            return None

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
        self.start = self.end = None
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
                if rect[2] - rect[0] <= 1e-5 or rect[3] - rect[1] <= 1e-5:
                    return {'CANCELLED'}
                if self.replace:
                    try:
                        group = active_group(context)
                    except ValueError as error:
                        return report_error(self, error)
                    group.u_min, group.v_min, group.u_max, group.v_max = rect
                else:
                    add_group(context, rect)
                return {'FINISHED'}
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
        row = layout.row(align=True)
        row.operator("uv_workbench.uv_group_draw", text="Draw Region", icon='SELECT_SET').replace = False
        group_button(row, 'GRID', "Split into Grid", 'MESH_GRID')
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
    group_button(row, 'ASSIGN', "Assign")
    group_button(row, 'UNASSIGN', "Remove")
    group_button(row, 'SELECT', "Select")
    group_button(layout, 'PACK_ALL', "Lay Out All Groups", 'FILE_REFRESH')
    box_layout = layout.box()
    box_layout.prop(group, "mode")
    row = box_layout.row(align=True)
    row.prop(group, "orient", toggle=True)
    row.prop(s, "uv_group_rectify", text="Rectify", toggle=True)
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
        try:
            active_group(context).anchor = self.anchor
        except ValueError as error:
            return report_error(self, error)
        return {'FINISHED'}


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


classes = (UVW_UL_uv_groups, UVW_OT_uv_group, UVW_OT_uv_group_draw, UVW_OT_uv_group_anchor)


def register():
    if not _HANDLE:
        _HANDLE.append(bpy.types.SpaceImageEditor.draw_handler_add(draw_groups, (), 'WINDOW', 'POST_PIXEL'))


def unregister():
    for operator in tuple(_DRAWING.values()):
        try:
            operator.finish(bpy.context)
        except (ReferenceError, AttributeError):
            pass
    _DRAWING.clear()
    while _HANDLE:
        bpy.types.SpaceImageEditor.draw_handler_remove(_HANDLE.pop(), 'WINDOW')

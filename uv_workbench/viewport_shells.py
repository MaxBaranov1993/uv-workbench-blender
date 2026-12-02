"""Pick UV islands from editable faces in the 3D View."""

import bmesh
import bpy
from bpy_extras import view3d_utils
from mathutils.bvhtree import BVHTree

from . import command
from .topology import leave_corner_selection, meshes, set_mode


def face_at(context, coords, data):
    if coords is None or not context.region or context.region.type != 'WINDOW':
        return None, None
    region, view = context.region, context.region_data
    if view is None:
        return None, None
    origin = view3d_utils.region_2d_to_origin_3d(region, view, coords, clamp=context.space_data.clip_end)
    ray = view3d_utils.region_2d_to_vector_3d(region, view, coords)
    nearest = None
    picked = (None, None)
    for mesh in data:
        if not mesh.all_faces or not mesh.obj.visible_get(viewport=context.space_data):
            continue
        world = mesh.obj.matrix_world
        local = world.inverted_safe()
        verts = mesh.bm.verts
        verts.index_update()
        tree = BVHTree.FromPolygons([vert.co for vert in verts],
                                    [[vert.index for vert in face.verts] for face in mesh.all_faces])
        direction = (local.to_3x3() @ ray).normalized()
        location, _, index, _ = tree.ray_cast(local @ origin, direction)
        if index is not None:
            depth = ((world @ location) - origin).dot(ray)
            if nearest is None or depth < nearest:
                nearest = depth
                picked = mesh, mesh.all_faces[index]
    return picked


# ---------------------------------------------------------------- fast path
# Clicks must not rebuild the UV topology of the whole mesh (seconds on production meshes): the face
# under the cursor comes from Blender's own ray cast and only the clicked island is walked.

UV_TOLERANCE = 1e-6


def editable(context):
    return [obj for obj in context.objects_in_mode_unique_data if obj.type == 'MESH']


def pick_face(context, coords):
    """Nearest visible edit-mode face under the region coordinates: (object, bmesh, face) or Nones."""
    if coords is None or not context.region or context.region_data is None:
        return None, None, None
    region, view = context.region, context.region_data
    origin = view3d_utils.region_2d_to_origin_3d(region, view, coords, clamp=context.space_data.clip_end)
    ray = view3d_utils.region_2d_to_vector_3d(region, view, coords)
    best = (None, None, None, None)
    for obj in editable(context):
        if not obj.visible_get(viewport=context.space_data):
            continue
        bm = bmesh.from_edit_mesh(obj.data)
        visible = [f for f in bm.faces if not f.hide]
        if not visible:
            continue
        local = obj.matrix_world.inverted_safe()
        start, direction = local @ origin, (local.to_3x3() @ ray).normalized()
        if len(visible) == len(bm.faces):
            # Object.ray_cast does not work in Edit Mode; a BVH of the edit mesh builds in C
            # (about 0.13 s per million faces) and casts in microseconds.
            bm.faces.index_update()
            bm.faces.ensure_lookup_table()
            tree = BVHTree.FromBMesh(bm)
            faces = bm.faces
        else:
            # Exclude hidden faces so a hidden face in front never blocks picking visible geometry behind it.
            bm.verts.index_update()
            tree = BVHTree.FromPolygons([v.co for v in bm.verts], [[v.index for v in f.verts] for f in visible])
            faces = visible
        location, _, index, _ = tree.ray_cast(start, direction)
        if index is None or index >= len(faces):
            continue
        face = faces[index]
        depth = ((obj.matrix_world @ location) - origin).dot(ray)
        if best[0] is None or depth < best[0]:
            best = (depth, obj, bm, face)
    return best[1:]


def same_uv(a, b):
    return (a - b).length_squared <= UV_TOLERANCE * UV_TOLERANCE


def island_faces(face, layer):
    """Faces UV-connected to ``face``: neighbours across an edge whose two UV corners match."""
    island, stack = {face}, [face]
    while stack:
        current = stack.pop()
        for loop in current.loops:
            a, b = loop[layer].uv, loop.link_loop_next[layer].uv
            other = loop.link_loop_radial_next
            while other is not loop:
                neighbour = other.face
                if neighbour not in island and not neighbour.hide:
                    if other.vert is loop.vert:
                        c, d = other[layer].uv, other.link_loop_next[layer].uv
                    else:
                        c, d = other.link_loop_next[layer].uv, other[layer].uv
                    if same_uv(a, c) and same_uv(b, d):
                        island.add(neighbour)
                        stack.append(neighbour)
                other = other.link_loop_radial_next
    return island


def commit(obj, bm):
    bm.select_flush_mode()
    if bm.loops.layers.uv.active is not None:
        bm.uv_select_sync_from_mesh()
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)


def fast_select_at(context, coords, operation):
    obj, bm, face = pick_face(context, coords)
    if face is None and operation != 'REPLACE':
        return False
    if operation == 'REPLACE':
        command.clear_order(context)
        if any(o.data.total_vert_sel for o in editable(context)):
            bpy.ops.mesh.select_all(action='DESELECT')
    if face is not None:
        layer = bm.loops.layers.uv.active
        faces = island_faces(face, layer) if layer is not None else {face}
        if operation == 'TOGGLE':
            operation = 'REMOVE' if face.select else 'ADD'
        state = operation != 'REMOVE'
        for f in faces:
            f.select_set(state)
        if state:
            bm.faces.active = face
        commit(obj, bm)
    context.area.tag_redraw()
    return True


def enter(context, coords, from_object):
    leave_corner_selection(context)
    tools = context.tool_settings
    if not any(obj.data.uv_layers for obj in editable(context)):
        raise ValueError("The editable mesh needs a UV map")
    if not from_object and any(o.data.total_vert_sel for o in editable(context)):
        # Native conversion: expand the current components to faces, then grow to whole UV islands.
        if not tools.mesh_select_mode[2]:
            bpy.ops.mesh.select_mode(type='FACE', use_expand=True)
        tools.use_uv_select_sync = True
        set_mode(context, 'ISLAND')
        bpy.ops.mesh.select_linked(delimit={'UV'})
        context.scene.uv_workbench.marking_component = 'SHELL'
        command.clear_order(context)
        return
    tools.use_uv_select_sync = True
    set_mode(context, 'ISLAND')
    context.scene.uv_workbench.marking_component = 'SHELL'
    fast_select_at(context, coords, 'REPLACE')


def select_at(context, coords, operation):
    settings = context.scene.uv_workbench
    if settings.selection_constraint == 'OFF' and settings.symmetry == 'OFF':
        return fast_select_at(context, coords, operation)
    data = meshes(context)
    hit, face = face_at(context, coords, data)
    if hit is None and operation != 'REPLACE':
        return False
    settings = context.scene.uv_workbench
    if operation == 'REPLACE':
        command.clear_order(context)
    for mesh in data:
        current = {mesh.face_island[face]} if mesh is hit else set()
        current = mesh.extend_constraint('ISLAND', current, settings.selection_constraint)
        current = mesh.mirror_items('ISLAND', current, settings)
        if operation in {'ADD', 'TOGGLE'}:
            prior = mesh.selected('ISLAND')
            current = prior | current if operation == 'ADD' else prior ^ current
        elif operation == 'REMOVE':
            current = mesh.selected('ISLAND') - current
        mesh.write_selection('ISLAND', current)
        if mesh is hit and face.uv_select:
            mesh.bm.faces.active = face
            command.touch(context, mesh, 'ISLAND', mesh.face_island[face])
    context.area.tag_redraw()
    return True


def enabled(context):
    tools = context.tool_settings
    return tools.use_uv_select_sync and tools.use_uv_select_island


class UVW_OT_viewport_shell_select(bpy.types.Operator):
    bl_idname = "uv_workbench.viewport_shell_select"
    bl_label = "Select UV Shell in 3D View"
    bl_options = {'UNDO', 'INTERNAL'}

    @classmethod
    def poll(cls, context):
        if not (context.area and context.area.type == 'VIEW_3D' and context.region
                and context.region.type == 'WINDOW' and context.mode == 'EDIT_MESH'
                and enabled(context) and context.scene.uv_workbench.marking_enabled):
            return False
        tool = context.workspace.tools.from_space_view3d_mode('EDIT_MESH')
        return tool is None or tool.idname.startswith('builtin.select') or tool.idname in {
            'builtin.move', 'builtin.rotate', 'builtin.scale', 'builtin.transform',
        }

    def invoke(self, context, event):
        operation = ('ADD' if event.shift and event.ctrl else 'REMOVE' if event.ctrl
                     else 'TOGGLE' if event.shift else 'REPLACE')
        return {'FINISHED'} if select_at(context, (event.mouse_region_x, event.mouse_region_y), operation) else {
            'CANCELLED'}

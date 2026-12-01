"""P62 modeling shortcuts in Blender's top editor tool header."""

from collections import deque
from contextlib import nullcontext
from ctypes import c_float
from math import cos, radians, sqrt

import bmesh
import bpy
from bpy.props import EnumProperty
from mathutils import Matrix

from . import command, icons, mm_menus, pivot, same_geometry
from .topology import window_region


BUTTONS = (
    ('HISTORY', "Delete History", "Bake all modifiers on the selected editable meshes, including viewport-hidden modifiers", 'MODIFIER'),
    ('NON_DEFORM', "Non-Deformer History", "Bake modeling modifiers up to the first deformer", 'MOD_MESHDEFORM'),
    ('INVERT', "Invert Selection", "Invert the current object, mesh or UV selection", 'SELECT_SUBTRACT'),
    ('SAME_GEOMETRY', "Select Same Geometry",
     "Select visible meshes or connected pieces matching the active sample's base shape, size and topology", 'DUPLICATE'),
    ('MERGE_SHELLS', "Merge Shells",
     "Delete the faces where pieces of the selected meshes overlap or touch and weld them into one clean shell "
     "(several selected meshes are combined first)", 'AUTOMERGE_ON'),
    ('RESET', "Reset Transformations", "Reset location, rotation and scale of selected objects", 'LOOP_BACK'),
    ('FREEZE', "Freeze Transformations", "Apply location, rotation and scale to selected objects", 'TRANSFORM_ORIGINS'),
    ('CENTER', "Center Pivot", "Move the origin and manipulator to the center of the selected object's bounding box", 'PIVOT_BOUNDBOX'),
    ('BAKE_PIVOT', "Bake Pivot", "Use the 3D Cursor's position and orientation as the selected object's pivot", 'CURSOR'),
    ('FACE_NORMALS', "Set to Face", "Set the selected corner normals to their face normals", 'NORMALS_FACE'),
    ('CONTIGUOUS', "Contiguous Edges", "Extend selected edges along contiguous paths", 'EDGESEL'),
    ('PERIMETER', "To Edge Perimeter", "Select edges on the border of the selected components", 'UV_EDGESEL'),
)
LABELS = {key: (label, help_text) for key, label, help_text, _ in BUTTONS}

TRANSFORM_ACTIONS = {'RESET', 'FREEZE', 'CENTER', 'BAKE_PIVOT'}

MODELING_MODIFIERS = {
    'ARRAY', 'BEVEL', 'BOOLEAN', 'BUILD', 'DECIMATE', 'EDGE_SPLIT', 'MASK', 'MIRROR', 'REMESH',
    'SCREW', 'SKIN', 'SOLIDIFY', 'SUBSURF', 'TRIANGULATE', 'WELD', 'WIREFRAME',
}


def usable_mesh(obj):
    return obj.type == 'MESH' and obj.is_editable and obj.data.is_editable


def bake_history(context, selected, modeling_only):
    objects = [obj for obj in selected if usable_mesh(obj) and obj.modifiers]
    if not objects:
        raise ValueError("Select editable meshes with modifier history")
    if modeling_only:
        count = 0
        failures = []
        for obj in objects:
            if obj.data.shape_keys:
                continue
            leading = []
            for mod in obj.modifiers:
                if mod.type not in MODELING_MODIFIERS or not mod.show_viewport:
                    break
                leading.append(mod.name)
            with context.temp_override(object=obj, active_object=obj, selected_editable_objects=[obj]):
                for name in leading:
                    try:
                        result = bpy.ops.object.modifier_apply(modifier=name, single_user=True)
                        if 'FINISHED' not in result:
                            break
                    except RuntimeError:
                        failures.append(obj.name)
                        break
                    count += 1
        if not count:
            raise ValueError("No leading modeling modifiers could be applied")
        return f"Applied {count} modeling modifiers" + (f" · {len(failures)} meshes stopped on an error" if failures else "")

    # Evaluate every mesh before changing any inputs used by other objects' modifiers.
    hidden = [mod for obj in objects for mod in obj.modifiers if not mod.show_viewport]
    prepared = []
    try:
        for mod in hidden:
            mod.show_viewport = True
        graph = context.evaluated_depsgraph_get()
        for obj in objects:
            baked = bpy.data.meshes.new_from_object(obj.evaluated_get(graph), preserve_all_data_layers=True,
                                                   depsgraph=graph)
            prepared.append((obj, baked, obj.data.name))
    except (RuntimeError, ValueError):
        for _, baked, _ in prepared:
            bpy.data.meshes.remove(baked)
        raise
    finally:
        for mod in hidden:
            mod.show_viewport = False
    for obj, baked, name in prepared:
        obj.data = baked
        obj.modifiers.clear()
        baked.name = f"{name} · Baked"
    return f"Baked {len(prepared)} meshes"


def apply_pivot_to_copy(context, obj, compensation):
    # These geometry types expose transform_apply but no data.transform().
    # Operate on a copy so Blender's parenting adjustments do not move children.
    data = obj.data.copy()
    scratch = bpy.data.objects.new("Pivot transform", data)
    try:
        context.collection.objects.link(scratch)
        scratch.matrix_world = compensation
        with context.temp_override(object=scratch, active_object=scratch, selected_objects=[scratch],
                                   selected_editable_objects=[scratch]):
            if 'FINISHED' not in bpy.ops.object.transform_apply(location=True, rotation=True, scale=True):
                raise ValueError("Cannot transform " + obj.name)
        obj.data = data
    finally:
        bpy.data.objects.remove(scratch, do_unlink=True)
        if not data.users:
            bpy.data.batch_remove(ids=(data,))


def bake_cursor_pivot(context, objects):
    cursor = context.scene.cursor.matrix
    prepared = []
    skipped = []
    path_children = {}
    native_types = {'CURVES', 'POINTCLOUD', 'GREASEPENCIL'}
    for obj in objects:
        data = obj.data
        plain_empty = obj.type == 'EMPTY' and data is None and obj.instance_type == 'NONE'
        can_transform = (data and data.is_editable and obj.type != 'FONT'
                         and (hasattr(data, "transform") or obj.type in native_types))
        if (not (plain_empty or can_transform) or obj.parent or obj.constraints or obj.animation_data
                or obj.modifiers or any(child.parent_type != 'OBJECT' for child in obj.children)):
            skipped.append(obj.name)
            continue
        # A curve path contributes another transform between parent and child.
        follows_path = obj.type == 'CURVE' and data.use_path
        if follows_path and any(child.constraints or abs(child.matrix_world.determinant()) < 1e-10
                                for child in obj.children):
            skipped.append(obj.name)
            continue
        world = obj.matrix_world.copy()
        _, _, scale = world.decompose()
        if any(abs(axis) < 1e-8 for axis in scale):
            skipped.append(obj.name)
            continue
        target = Matrix.LocRotScale(cursor.translation, cursor.to_quaternion(), scale)
        compensation = target.inverted() @ world
        linear = compensation.to_3x3()
        if obj.type == 'CURVE':
            # Blender regenerates bevel/extrusion in local space. Rotating the
            # spline can twist that profile. A 2D spline must also stay in its plane.
            out_of_plane = any(abs(compensation[2][i]) > 1e-6 for i in (0, 1, 3))
            has_profile = data.bevel_depth or data.extrude or data.bevel_object or data.taper_object or data.offset
            rotates_profile = any(abs(linear[r][c] - (r == c)) > 1e-6 for r in range(3) for c in range(3))
            if (data.dimensions == '2D' and out_of_plane) or (has_profile and rotates_profile):
                skipped.append(obj.name)
                continue
        if obj.type in native_types and not linear.is_orthogonal_axis_vectors:
            # Blender object channels cannot represent a sheared compensation matrix.
            skipped.append(obj.name)
            continue
        prepared.append((obj, target, compensation))
        if follows_path:
            path_children.update((child, child.matrix_world.copy()) for child in obj.children)
    for obj, target, compensation in prepared:
        if obj.type in native_types:
            try:
                apply_pivot_to_copy(context, obj, compensation)
            except (RuntimeError, ValueError):
                skipped.append(obj.name)
                continue
        elif obj.data is not None:
            if obj.data.users > 1:
                obj.data = obj.data.copy()
            if obj.type in {'MESH', 'CURVE', 'SURFACE', 'LATTICE'}:
                obj.data.transform(compensation, shape_keys=True)
            else:
                obj.data.transform(compensation)
            obj.data.update_tag()
        for child in obj.children:
            if child not in path_children:
                child.matrix_parent_inverse = compensation @ child.matrix_parent_inverse
        obj.matrix_world = target
    context.view_layer.update()
    for child, previous_world in path_children.items():
        # world = evaluated_path_parent @ parent_inverse @ basis. Preserve basis
        # (and its animation) while cancelling the path's evaluated displacement.
        basis = child.matrix_basis
        child.matrix_parent_inverse = (child.matrix_parent_inverse @ basis @ child.matrix_world.inverted()
                                       @ previous_world @ basis.inverted())
    if path_children:
        context.view_layer.update()
    if len(skipped) == len(objects):
        raise ValueError("Cannot bake cursor pivot on " + ", ".join(skipped))
    return f"Baked {len(objects) - len(skipped)} pivots" + (" · skipped " + ", ".join(skipped) if skipped else "")


def edit_normal_corners(context):
    use_vert, use_edge, use_face = context.tool_settings.mesh_select_mode
    groups = {}
    for obj, mesh in mm_menus.edit_mesh_items(context):
        mesh.faces.index_update()
        groups[obj] = [(face.index, corner) for face in mesh.faces if not face.hide
                       for corner, loop in enumerate(face.loops)
                       if (use_face and face.select) or (use_vert and loop.vert.select)
                       or (use_edge and (loop.edge.select or loop.link_loop_prev.edge.select))]
    return groups


def set_face_normals(context, objects, selected_corners):
    changed = 0
    for obj in objects:
        mesh = obj.data
        if selected_corners is not None:
            corners = selected_corners.get(obj, ())
        else:
            corners = [(face.index, corner) for face in mesh.polygons for corner in range(face.loop_total)]
        if not corners:
            continue
        if mesh.users > 1 and selected_corners is None:
            obj.data = mesh = mesh.copy()
        normals = [tuple(item.vector) for item in mesh.corner_normals]
        for index, corner in corners:
            face = mesh.polygons[index]
            normals[face.loop_start + corner] = tuple(face.normal)
        mesh.normals_split_custom_set(normals)
        mesh.update()
        changed += 1
    if not changed:
        raise ValueError("Select mesh components to set their normals")
    return f"Set face normals on {changed} meshes"



def first_tied_edge(joint, tied):
    # Maya starts its edge fan at the last incident polygon supplied to MFnMesh.
    loop = max(joint.link_loops, key=lambda item: item.face.index)
    visited = set()
    while loop not in visited:
        visited.add(loop)
        if loop.edge in tied:
            return loop.edge
        previous = loop.link_loop_prev
        if previous.edge in tied:
            return previous.edge
        loop = previous.link_loop_radial_next
        if loop.vert != joint:
            break
    return min(tied, key=lambda edge: edge.index)


def tangent_direction(vector, normal):
    tangent = vector - normal * vector.dot(normal)
    # Match Maya's single-precision normalization, including its branch ties.
    length = c_float(sqrt(c_float(tangent.dot(tangent)).value)).value
    return tangent * c_float(1.0 / length).value if length else tangent


def contiguous_edges(edges):
    # Maya tests the turn in the tangent plane (30 degrees) and in 3D (90 degrees).
    selected = set(edges)
    queue = deque((edge, vert) for edge in edges for vert in edge.verts)
    max_turn = cos(radians(30))
    while queue:
        incoming, joint = queue.popleft()
        direction = joint.co - incoming.other_vert(joint).co
        normal = joint.normal
        tangent = tangent_direction(direction, normal)
        direction.normalize()
        best, best_score = [], max_turn - 1e-7
        for candidate in joint.link_edges:
            if candidate == incoming or not candidate.link_faces:
                continue
            following = candidate.other_vert(joint).co - joint.co
            if direction.dot(following.normalized()) < -1e-7:
                continue
            projected = tangent_direction(following, normal)
            score = c_float(tangent.dot(projected)).value
            if score > best_score:
                best, best_score = [candidate], score
            elif score == best_score:
                best.append(candidate)
        if best:
            next_edge = best[0] if len(best) == 1 else first_tied_edge(joint, best)
            if next_edge not in selected:
                selected.add(next_edge)
                queue.append((next_edge, next_edge.other_vert(joint)))
    return selected


def local_shelf_edges(context, action):
    use_vert, use_edge, use_face = context.tool_settings.mesh_select_mode
    results = []
    for obj, bm in mm_menus.edit_mesh_items(context):
        edges = {e for e in bm.edges if use_edge and e.select and not e.hide and e.link_faces}
        verts = {v for v in bm.verts if use_vert and v.select and not v.hide}
        faces = {f for f in bm.faces if use_face and f.select and not f.hide}
        if not (edges or verts or faces) or not bm.faces:
            continue
        if action == 'CONTIGUOUS':
            bm.faces.index_update()
            bm.edges.index_update()
            edges = contiguous_edges(edges)
        else:
            edges.update(e for v in verts for e in v.link_edges if e.link_faces and e.other_vert(v) not in verts)
            edges.update(e for f in faces for e in f.edges
                         if e.is_boundary or any(neighbor not in faces for neighbor in e.link_faces))
        results.append((obj, bm, edges))
    if not results:
        raise ValueError("Select mesh components on faces")
    bpy.ops.mesh.select_all(action='DESELECT')
    context.tool_settings.mesh_select_mode = (False, True, False)
    for obj, bm, edges in results:
        for edge in edges:
            if not edge.hide:
                edge.select_set(True)
        bm.select_flush_mode()
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)


def run_edge_selection(context, action):
    if action == 'CONTIGUOUS' and not context.tool_settings.mesh_select_mode[1]:
        raise ValueError("Switch to Edge Select and select the starting edges")
    return local_shelf_edges(context, action)


def invert(context):
    if context.mode == 'EDIT_MESH':
        if context.area.ui_type == 'UV':
            return command.run(context, 'INVERSE')
        bpy.ops.mesh.select_all(action='INVERT')
    else:
        bpy.ops.object.select_all(action='INVERT')
    return None


def apply_transforms(context, action, objects, *, editing=False):
    skipped = []
    centered = []
    for obj in objects:
        # origin_set returns FINISHED even for objects without a geometry center.
        if action == 'CENTER' and obj.type not in {
                'MESH', 'CURVE', 'SURFACE', 'FONT', 'ARMATURE', 'LATTICE', 'META',
                'CURVES', 'GREASEPENCIL', 'POINTCLOUD'} and not obj.instance_collection:
            skipped.append(obj.name)
            continue
        with context.temp_override(object=obj, active_object=obj, selected_editable_objects=[obj],
                                   selected_objects=[obj]):
            try:
                if action == 'FREEZE':
                    result = bpy.ops.object.transform_apply(location=True, rotation=True, scale=True, isolate_users=True)
                else:
                    result = bpy.ops.object.origin_set('EXEC_DEFAULT', False, type='ORIGIN_GEOMETRY', center='BOUNDS')
            except RuntimeError:
                result = {'CANCELLED'}
            if 'FINISHED' not in result:
                skipped.append(obj.name)
            elif action == 'CENTER':
                centered.append(obj)
    if centered:
        context.view_layer.update()
        pivot.align_to_origins(context, centered, editing=editing)
        context.scene.update_tag()
        for obj in centered:
            obj.update_tag()
    if len(skipped) == len(objects):
        raise ValueError("Cannot apply " + LABELS[action][0] + " to " + ", ".join(skipped))
    if skipped:
        return LABELS[action][0] + " · skipped " + ", ".join(skipped)


def operate(context, action):
    if context.mode not in {'OBJECT', 'EDIT_MESH'} and action not in TRANSFORM_ACTIONS:
        raise ValueError("This shelf action requires Object Mode or mesh Edit Mode")
    if action == 'INVERT':
        return invert(context)
    if action == 'SAME_GEOMETRY':
        if context.area.type != 'VIEW_3D':
            raise ValueError("Use Select Same Geometry in the 3D View")
        if context.mode == 'EDIT_MESH':
            return same_geometry.select_pieces(context)
        return same_geometry.select_objects(context)
    if action == 'MERGE_SHELLS':
        from .merge_shells import merge_shells
        stats = merge_shells(context)
        return (f"Merged {stats['pieces_before']} pieces into {stats['pieces_after']} · removed "
                f"{stats['faces_removed']} faces · welded {stats['verts_welded']} vertices")
    if action in {'CONTIGUOUS', 'PERIMETER'}:
        if context.mode != 'EDIT_MESH':
            raise ValueError("Select components in Edit Mode")
        return run_edge_selection(context, action)
    editing = context.mode.startswith('EDIT_')
    objects = list(context.objects_in_mode if editing else context.selected_editable_objects)
    selected_corners = edit_normal_corners(context) if editing and action == 'FACE_NORMALS' else None
    if editing and 'FINISHED' not in bpy.ops.object.mode_set(mode='OBJECT'):
        raise ValueError("Could not leave Edit Mode")
    try:
        if action in {'HISTORY', 'NON_DEFORM'}:
            return bake_history(context, objects, action == 'NON_DEFORM')
        if not objects:
            raise ValueError("Select editable objects")
        if action == 'FACE_NORMALS':
            return set_face_normals(context, [obj for obj in objects if usable_mesh(obj)], selected_corners)
        if action == 'BAKE_PIVOT':
            return bake_cursor_pivot(context, objects)
        if action in {'FREEZE', 'CENTER'}:
            return apply_transforms(context, action, objects, editing=editing)
        if action == 'RESET':
            with context.temp_override(selected_editable_objects=objects, selected_objects=objects):
                bpy.ops.object.location_clear()
                bpy.ops.object.rotation_clear()
                bpy.ops.object.scale_clear()
    finally:
        if editing:
            # Blender rebuilds multi-object Edit Mode from actual selection flags.
            # An object selected via the Outliner may never have been in Edit Mode.
            changed = set(context.selected_objects).symmetric_difference(objects)
            for obj in changed:
                obj.select_set(obj in objects)
            try:
                bpy.ops.object.mode_set(mode='EDIT')
            finally:
                for obj in changed:
                    obj.select_set(obj not in objects)
            if action == 'CENTER' and context.scene.uv_workbench.pivot3d_position:
                pivot.remember_selection(context)
    return None


class UVW_OT_shelf_action(bpy.types.Operator):
    bl_idname = "uv_workbench.shelf_action"
    bl_label = "Workbench Shelf"
    bl_options = {'UNDO'}
    action: EnumProperty(items=[(key, label, help_text) for key, label, help_text, _ in BUTTONS],
                         options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(context.area and context.area.ui_type in {'VIEW_3D', 'UV'}
                    and (context.mode == 'OBJECT' or context.mode.startswith('EDIT_')))

    @classmethod
    def description(cls, context, properties):
        label, help_text = LABELS[properties.action]
        return f"{label} • {help_text}"

    def invoke(self, context, _event):
        if self.action in {'HISTORY', 'NON_DEFORM'}:
            return context.window_manager.invoke_props_dialog(self, confirm_text="Bake History")
        return self.execute(context)

    def draw(self, _context):
        self.layout.label(text=LABELS[self.action][0], icon='INFO')
        self.layout.label(text="Applies to the selected meshes (meshes in Edit Mode while editing)")

        if self.action == 'HISTORY':
            self.layout.label(text="Includes viewport-hidden modifiers at their viewport settings")

    def execute(self, context):
        area = context.area
        viewport = (next((a for a in context.screen.areas if a.type == 'VIEW_3D'), None)
                    if context.screen and area.type != 'VIEW_3D' and self.action != 'INVERT' else None)
        override = context.temp_override(area=viewport, region=window_region(viewport)) if viewport else nullcontext()
        try:
            with override:
                result = operate(context, self.action)
        except (RuntimeError, ValueError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        if result:
            self.report({'INFO'}, result)
        return {'FINISHED'}


def draw_buttons(layout, context, compact=False):
    layout.operator_context = 'INVOKE_DEFAULT'
    for key, label, _, icon in BUTTONS:
        if not compact and key in {'INVERT', 'RESET', 'FACE_NORMALS'}:
            layout.separator(factor=.5)
        row = layout.row(align=True)
        row.enabled = (key in TRANSFORM_ACTIONS or context.mode == 'EDIT_MESH'
                       or (context.mode == 'OBJECT' and key not in {'CONTIGUOUS', 'PERIMETER'}))
        # Workbench shelf artwork (icons/workbench, or local Maya icons/maya) with a Blender icon fallback.
        maya_icon = icons.get("shelf_" + key.lower())
        text = label if compact else ""
        if maya_icon:
            row.operator('uv_workbench.shelf_action', text=text, icon_value=maya_icon).action = key
        else:
            row.operator('uv_workbench.shelf_action', text=text, icon=icon).action = key


class UVW_MT_shelf(bpy.types.Menu):
    bl_idname = "UVW_MT_shelf"
    bl_label = "Workbench Shelf"

    def draw(self, context):
        draw_buttons(self.layout, context, compact=True)


def shelf_areas(screen):
    """3D viewports whose top tool header is visible: the shelf lives in the modeling view only."""
    return [area for area in screen.areas if area.type == 'VIEW_3D'
            and area.spaces.active.show_region_tool_header
            and area.spaces.active.show_region_header
            and any(region.type == 'TOOL_HEADER' and region.alignment == 'TOP' for region in area.regions)]


def shelf_area(screen):
    """The top-left 3D viewport that shows the shelf (kept for callers and tests)."""
    return min(shelf_areas(screen), key=lambda a: (-a.y - a.height, a.x), default=None)


def draw_shelf(self, context):
    settings = getattr(context.scene, "uv_workbench", None)
    if (settings is None or not settings.shelf_enabled
            or (context.mode != 'OBJECT' and not context.mode.startswith('EDIT_'))
            or context.area is None or context.area.type != 'VIEW_3D'):
        return
    row = self.layout.row(align=True)
    unit = context.preferences.system.ui_scale or 1
    if context.region.width < 315 * unit:
        row.menu('UVW_MT_shelf', text="Shelf", icon='TOOL_SETTINGS')
    else:
        draw_buttons(row, context)
    self.layout.separator(type='LINE')


def headers():
    return (bpy.types.VIEW3D_HT_tool_header,)


def register():
    for header in headers():
        header.prepend(draw_shelf)


def unregister():
    for header in headers():
        header.remove(draw_shelf)


classes = (UVW_OT_shelf_action, UVW_MT_shelf)

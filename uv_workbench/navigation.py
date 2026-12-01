"""Maya frame and isolate shortcuts in the 3D View and UV Editor."""

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty

from .topology import edit_objects, selection_mode, window_region


_ISOLATION_LAYER = ".uvw_view_isolation"
_HIDDEN_BY_ISOLATION = 1
_RESELECT_ON_RESTORE = 2


def editable_meshes(context):
    return [(obj.data, bmesh.from_edit_mesh(obj.data)) for obj in edit_objects(context)]


def domains(bm):
    return (bm.verts, bm.edges, bm.faces)


def frame_uv_all(context):
    # Frame the visible UV bounds instead of the background image. The native
    # framing operator reads the corner flags without flushing to the mesh.
    changed = []
    has_uvs = False
    try:
        sync = context.tool_settings.use_uv_select_sync
        for _, bm in editable_meshes(context):
            if bm.loops.layers.uv.active is None:
                continue
            if sync and not bm.uv_select_sync_valid:
                bm.uv_select_sync_from_mesh()
            for face in bm.faces:
                if face.hide or not (sync or face.select):
                    continue
                has_uvs = True
                for loop in face.loops:
                    if not loop.uv_select_vert:
                        changed.append(loop)
                        loop.uv_select_vert_set(True)
        if has_uvs and bpy.ops.image.view_selected.poll():
            result = bpy.ops.image.view_selected()
            if 'FINISHED' in result:
                return result
    finally:
        for loop in changed:
            loop.uv_select_vert_set(False)
    return bpy.ops.image.view_all()


def frame_view(context, operation):
    if context.area.ui_type == 'UV':
        return bpy.ops.image.view_selected() if operation == 'SELECTED' else frame_uv_all(context)
    selected = operation in {'SELECTED', 'SELECTED_VIEWS'}
    all_views = operation.endswith('_VIEWS')
    op = bpy.ops.view3d.view_selected if selected else bpy.ops.view3d.view_all
    if all_views:
        manager = context.window_manager
        targets = [(window, area) for window in (manager.windows if manager else ())
                   if window.screen for area in window.screen.areas if area.type == 'VIEW_3D']
    else:
        targets = [(context.window, context.area)]
    changed = False
    for window, area in targets:
        region = context.region if area == context.area else window_region(area)
        if region is None:
            continue
        with context.temp_override(window=window, area=area, region=region):
            if op.poll() and 'FINISHED' in op(use_all_regions=all_views):
                changed = True
    return {'FINISHED'} if changed else {'CANCELLED'}


def isolation_active(meshes):
    return any(seq.layers.int.get(_ISOLATION_LAYER) is not None for _, bm in meshes for seq in domains(bm))


def uv_faces_to_keep(context, meshes):
    mode = selection_mode(context)
    sync = context.tool_settings.use_uv_select_sync
    keep = {}
    for mesh, bm in meshes:
        if bm.loops.layers.uv.active is None:
            continue
        if sync and not bm.uv_select_sync_valid:
            bm.uv_select_sync_from_mesh()
        visible = [f for f in bm.faces if not f.hide and (sync or f.select)]
        if mode == 'FACE':
            selected = {f for f in visible if f.uv_select}
        elif mode == 'EDGE':
            selected = {f for f in visible if any(l.uv_select_edge for l in f.loops)}
        else:
            selected = {f for f in visible if any(l.uv_select_vert for l in f.loops)}
        keep[mesh] = (selected, visible)
    return keep


def restore_visibility(context, meshes):
    sync = context.tool_settings.use_uv_select_sync
    for mesh, bm in meshes:
        changed = False
        for seq in domains(bm):
            layer = seq.layers.int.get(_ISOLATION_LAYER)
            if layer is None:
                continue
            for elem in seq:
                flag = elem[layer]
                if flag & _HIDDEN_BY_ISOLATION:
                    elem.hide = False
                if flag & _RESELECT_ON_RESTORE and not elem.hide:
                    elem.select = True
            seq.layers.int.remove(layer)
            changed = True
        if changed:
            bm.select_flush_mode()
            if sync and bm.loops.layers.uv.active is not None:
                bm.uv_select_sync_from_mesh()
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)


def isolate_mesh(context, uv):
    meshes = editable_meshes(context)
    if isolation_active(meshes):
        restore_visibility(context, meshes)
        return {'FINISHED'}
    keep = uv_faces_to_keep(context, meshes) if uv else {}
    has_selection = any(selection for selection, _ in keep.values()) if uv else any(
        any(v.select and not v.hide for v in bm.verts) for _, bm in meshes)
    if not has_selection:
        return {'CANCELLED'}
    before = [(mesh, [[(e.hide, e.select) for e in seq] for seq in domains(bm)])
              for mesh, bm in meshes if not uv or mesh in keep]
    if uv:
        for selected, visible in keep.values():
            for face in visible:
                if face not in selected:
                    face.hide_set(True)
    else:
        result = bpy.ops.mesh.hide(unselected=True)
        if 'FINISHED' not in result:
            return result
    for mesh, snapshots in before:
        bm = bmesh.from_edit_mesh(mesh)
        changed = False
        for seq, original in zip(domains(bm), snapshots):
            flags = [(_HIDDEN_BY_ISOLATION if not hidden and elem.hide else 0) |
                     (_RESELECT_ON_RESTORE if selected and not elem.select else 0)
                     for elem, (hidden, selected) in zip(seq, original)]
            if any(flags):
                # Adding a custom-data layer can invalidate existing BMesh elements.
                layer = seq.layers.int.new(_ISOLATION_LAYER)
                for elem, flag in zip(seq, flags):
                    elem[layer] = flag
                changed = True
        if changed:
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
    return {'FINISHED'}


class UVW_OT_frame(bpy.types.Operator):
    bl_idname = "uv_workbench.frame"
    bl_label = "Frame with Maya Hotkeys"
    operation: EnumProperty(items=(
        ('SELECTED', "Frame Selected", ""),
        ('ALL', "Frame All", ""),
        ('SELECTED_VIEWS', "Frame Selected in All Views", ""),
        ('ALL_VIEWS', "Frame All in All Views", ""),
    ), options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return (context.area is not None and context.region is not None and context.region.type == 'WINDOW'
                and context.area.ui_type in {'VIEW_3D', 'UV'} and context.scene.uv_workbench.navigation_hotkeys)

    def execute(self, context):
        return frame_view(context, self.operation)


class UVW_OT_isolate(bpy.types.Operator):
    bl_idname = "uv_workbench.isolate"
    bl_label = "Isolate Selection"
    bl_description = "Show only the selection, or restore the previous visibility"
    bl_options = {'UNDO'}
    from_hotkey: BoolProperty(options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return (context.area is not None and
                (context.area.type == 'VIEW_3D' or context.area.ui_type == 'UV' and context.mode == 'EDIT_MESH'))

    def execute(self, context):
        if self.from_hotkey and not context.scene.uv_workbench.navigation_hotkeys:
            return {'PASS_THROUGH'}
        uv = context.area.ui_type == 'UV'
        region = context.region
        if region is None or region.type != 'WINDOW':
            region = window_region(context.area)
        with context.temp_override(region=region):
            editing_mesh = context.mode == 'EDIT_MESH'
            close_local_view = (editing_mesh and not uv and context.space_data.local_view
                                and not isolation_active(editable_meshes(context)))
            if editing_mesh and not close_local_view:
                result = isolate_mesh(context, uv)
            else:
                result = bpy.ops.view3d.localview(frame_selected=False)
        if 'CANCELLED' in result:
            self.report({'INFO'}, "Select objects or components to isolate")
        return result


classes = (UVW_OT_frame, UVW_OT_isolate)

"""Blender modeling tools shown in the Workbench sidebar and marking menus."""

from pathlib import Path

import bmesh
import bpy
import bpy.utils.previews
from bpy.props import EnumProperty
from bpy_extras import view3d_utils
from mathutils import Vector

from . import icons
from .interaction import segment_distance
from .topology import window_region


GROUPS = (
    ("Mesh", ('COMBINE', 'SEPARATE', 'SMOOTH', 'BOOLEAN')),
    ("Components", ('EXTRUDE', 'BEVEL', 'SMART_EXTRUDE', 'DIVISIONS', 'BRIDGE')),
    ("Tools", ('MULTI_CUT', 'TARGET_WELD', 'CONNECT', 'QUAD_DRAW')),
)
TOOLS = {
    'COMBINE': ("Combine", "Join selected mesh objects into the active mesh"),
    'SEPARATE': ("Separate", "Separate selected geometry, or split an object by loose parts"),
    'SMOOTH': ("Smooth", "Subdivide and smooth selected geometry, or add a subdivision modifier"),
    'BOOLEAN': ("Boolean", "Add a Boolean modifier using the other selected mesh"),
    'EXTRUDE': ("Extrude", "Extrude the selected vertices, edges or face region"),
    'BEVEL': ("Bevel", "Bevel selected edges or vertices"),
    'SMART_EXTRUDE': ("Smart Extrude", "Extrude faces using Blender's manifold extrusion"),
    'DIVISIONS': ("Add Divisions", "Subdivide the selected mesh geometry"),
    'BRIDGE': ("Bridge", "Bridge selected edge loops or face regions"),
    'MULTI_CUT': ("Multi-Cut", "Maya Multi-Cut: click points to cut, Ctrl-click for edge loops, Ctrl+wheel for several"),
    'TARGET_WELD': ("Target Weld", "Drag a vertex or edge to its weld target"),
    'CONNECT': ("Connect", "Connect selected vertices, subdivide selected edges, or place a loop cut"),
    'QUAD_DRAW': ("Quad Draw", "Activate Poly Build for drawing and extending quads"),
}
BOOLEAN_ITEMS = [(name, name.title(), "") for name in ('DIFFERENCE', 'UNION', 'INTERSECT')]
EDIT_ACTIONS = {'EXTRUDE', 'BEVEL', 'SMART_EXTRUDE', 'DIVISIONS', 'BRIDGE',
                'MULTI_CUT', 'TARGET_WELD', 'CONNECT', 'QUAD_DRAW'}
ICON_SET = None


def register_icons():
    global ICON_SET
    ICON_SET = bpy.utils.previews.new()
    images = Path(__file__).with_name("icons")
    for key in TOOLS:
        path = images / f"{key.lower()}.png"
        if path.is_file():
            preview = ICON_SET.load(key, str(path), 'IMAGE', force_reload=True)
            preview.icon_size[:]
            preview.image_size[:]


def unregister_icons():
    global ICON_SET
    if ICON_SET is not None:
        bpy.utils.previews.remove(ICON_SET)
        ICON_SET = None


def visual_icon(key):
    return ICON_SET[key].icon_id if ICON_SET is not None and key in ICON_SET else 0


def mesh_button(layout, action, text=None):
    text = text or TOOLS[action][0]
    icon_value = visual_icon(action)
    if action == 'BOOLEAN':
        layout.menu("UVW_MT_boolean", text=text, icon_value=icon_value)
    else:
        layout.operator("uv_workbench.model", text=text, icon_value=icon_value).action = action


def view_poll(context):
    return bool(context.area and context.area.type == 'VIEW_3D' and
                context.mode in {'OBJECT', 'EDIT_MESH'} and context.active_object
                and context.active_object.type == 'MESH')


def enter_edit(context):
    if context.mode == 'OBJECT':
        bpy.ops.object.mode_set(mode='EDIT')


def invoke_tool(context, identifier):
    enter_edit(context)
    result = bpy.ops.wm.tool_set_by_id(name=identifier)
    if 'CANCELLED' in result:
        raise ValueError("The tool is unavailable in this workspace")
    return result


def add_boolean(context, operation):
    target = context.active_object
    others = [obj for obj in context.selected_objects if obj.type == 'MESH' and obj != target]
    if context.mode != 'OBJECT' or len(others) != 1:
        raise ValueError("In Object Mode select two mesh objects, with the result object active")
    modifier = target.modifiers.new(f"Boolean {operation.title()}", 'BOOLEAN')
    modifier.operation = operation
    modifier.object = others[0]
    return modifier


def model(context, action, operation='DIFFERENCE', interactive=False):
    if action == 'COMBINE':
        if context.mode != 'OBJECT' or sum(obj.type == 'MESH' for obj in context.selected_objects) < 2:
            raise ValueError("Select at least two meshes in Object Mode")
        return bpy.ops.object.join()
    if action == 'SEPARATE':
        was_object = context.mode == 'OBJECT'
        enter_edit(context)
        try:
            return bpy.ops.mesh.separate(type='LOOSE' if was_object else 'SELECTED')
        finally:
            if was_object:
                bpy.ops.object.mode_set(mode='OBJECT')
    if action == 'SMOOTH' and context.mode == 'OBJECT':
        modifier = context.active_object.modifiers.new("Smooth", 'SUBSURF')
        modifier.levels = 1
        return {'FINISHED'}
    if action == 'BOOLEAN':
        add_boolean(context, operation)
        return {'FINISHED'}
    if action == 'MULTI_CUT':
        enter_edit(context)
        return bpy.ops.uv_workbench.multi_cut('INVOKE_DEFAULT')
    if action == 'QUAD_DRAW':
        return invoke_tool(context, 'builtin.poly_build')
    if action == 'TARGET_WELD':
        enter_edit(context)
        return bpy.ops.uv_workbench.target_weld('INVOKE_DEFAULT')
    if action == 'EXTRUDE' and context.mode == 'OBJECT':
        enter_edit(context)
        bpy.ops.mesh.select_mode(type='FACE')
        bpy.ops.mesh.select_all(action='SELECT')
    if context.mode != 'EDIT_MESH':
        raise ValueError("Enter Edit Mode and select mesh components")
    vertex, edge, face = context.tool_settings.mesh_select_mode
    invocation = 'INVOKE_DEFAULT' if interactive else 'EXEC_DEFAULT'
    if action == 'SMOOTH':
        return bpy.ops.mesh.subdivide(number_cuts=1, smoothness=1.0)
    if action == 'EXTRUDE':
        if face:
            return bpy.ops.view3d.edit_mesh_extrude_move_normal('INVOKE_DEFAULT')
        if edge:
            return bpy.ops.view3d.edit_mesh_extrude_edges_move('INVOKE_DEFAULT')
        return bpy.ops.view3d.edit_mesh_extrude_vertices_move('INVOKE_DEFAULT')
    if action == 'SMART_EXTRUDE':
        if not face:
            raise ValueError("Select faces for manifold extrusion")
        return bpy.ops.view3d.edit_mesh_extrude_manifold_normal('INVOKE_DEFAULT')
    if action == 'BEVEL':
        kind = 'VERTICES' if vertex and not (edge or face) else 'EDGES'
        return bpy.ops.mesh.bevel(invocation, affect=kind, offset=.1 if not interactive else 0.0)
    if action == 'DIVISIONS':
        return bpy.ops.mesh.subdivide(number_cuts=1)
    if action == 'BRIDGE':
        return bpy.ops.mesh.bridge_edge_loops()
    if action == 'CONNECT':
        bm = bmesh.from_edit_mesh(context.edit_object.data)
        if vertex and not (edge or face):
            if len(bm.select_history) > 1:
                return bpy.ops.mesh.vert_connect_path()
            if sum(v.select and not v.hide for v in bm.verts) >= 2:
                return bpy.ops.mesh.vert_connect()
        if any(e.select and not e.hide for e in bm.edges):
            return bpy.ops.mesh.subdivide(number_cuts=1)
        return invoke_tool(context, 'builtin.loop_cut')
    raise ValueError("Unknown modeling operation")


def polygon_operation(context, action):
    if action in {'LOOP', 'APPEND'}:
        return invoke_tool(context, 'builtin.loop_cut' if action == 'LOOP' else 'builtin.poly_build')
    if action == 'OFFSET_LOOP':
        enter_edit(context)
        return bpy.ops.mesh.offset_edge_loops_slide('INVOKE_DEFAULT')
    if action in {'DECIMATE', 'REMESH', 'SUBSURF', 'MIRROR'}:
        return bpy.ops.object.modifier_add(type=action)
    if action == 'RETOPOLOGY':
        return bpy.ops.object.quadriflow_remesh('INVOKE_DEFAULT')
    if action in {'SOFT', 'HARD'}:
        if context.mode == 'OBJECT':
            return bpy.ops.object.shade_smooth() if action == 'SOFT' else bpy.ops.object.shade_flat()
        return bpy.ops.mesh.mark_sharp(clear=action == 'SOFT')
    edit_ops = {
        'FILL': (bpy.ops.mesh.fill_holes, {'sides': 0}),
        'TRIANGULATE': (bpy.ops.mesh.quads_convert_to_tris, {}),
        'QUADRANGULATE': (bpy.ops.mesh.tris_convert_to_quads, {}),
        'UNSUBDIVIDE': (bpy.ops.mesh.unsubdivide, {}),
    }
    was_object = context.mode == 'OBJECT'
    enter_edit(context)
    try:
        if was_object:
            bpy.ops.mesh.select_all(action='SELECT')
        operation, options = edit_ops[action]
        return operation(**options)
    finally:
        if was_object:
            bpy.ops.object.mode_set(mode='OBJECT')


class UVW_OT_polygon_tool(bpy.types.Operator):
    bl_idname = "uv_workbench.polygon_tool"
    bl_label = "Polygon Workbench Tool"
    bl_options = {'UNDO'}
    action: EnumProperty(items=[(key, label, "") for key, label in (
        ('LOOP', 'Insert Edge Loop'), ('APPEND', 'Append to Polygon'), ('FILL', 'Fill Holes'),
        ('SOFT', 'Soften Edges'), ('HARD', 'Harden Edges'), ('OFFSET_LOOP', 'Offset Edge Loop'),
        ('TRIANGULATE', 'Triangulate'), ('QUADRANGULATE', 'Quadrangulate'), ('UNSUBDIVIDE', 'Unsubdivide'),
        ('DECIMATE', 'Reduce'), ('REMESH', 'Remesh'), ('RETOPOLOGY', 'Retopologize'),
        ('SUBSURF', 'Subdivision Modifier'), ('MIRROR', 'Mirror Modifier'),
    )])

    @classmethod
    def poll(cls, context):
        return view_poll(context)

    def execute(self, context):
        try:
            with context.temp_override(region=window_region(context.area)):
                result = polygon_operation(context, self.action)
            return {'FINISHED'} if 'RUNNING_MODAL' in result else result
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}


class UVW_OT_model(bpy.types.Operator):
    bl_idname = "uv_workbench.model"
    bl_label = "Mesh Workbench Tool"
    bl_options = {'UNDO'}
    action: EnumProperty(items=[(key, label, help_text) for key, (label, help_text) in TOOLS.items()])
    operation: EnumProperty(items=BOOLEAN_ITEMS, default='DIFFERENCE')

    @classmethod
    def poll(cls, context):
        return view_poll(context)

    @classmethod
    def description(cls, context, properties):
        return TOOLS[properties.action][1]

    def invoke(self, context, event):
        return self.run(context, True)

    def execute(self, context):
        return self.run(context, False)

    def run(self, context, interactive):
        region = window_region(context.area)
        try:
            with context.temp_override(region=region):
                result = model(context, self.action, self.operation, interactive)
                return {'FINISHED'} if 'RUNNING_MODAL' in result else result
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}


class UVW_OT_target_weld(bpy.types.Operator):
    bl_idname = "uv_workbench.target_weld"
    bl_label = "Target Weld"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return view_poll(context) and context.mode == 'EDIT_MESH'

    def invoke(self, context, event):
        self.area = context.area
        self.region = window_region(self.area)
        self.view = self.area.spaces.active.region_3d
        self.obj = context.edit_object
        self.bm = bmesh.from_edit_mesh(self.obj.data)
        vertex, edge, _ = context.tool_settings.mesh_select_mode
        self.edge = edge and not vertex
        self.source = None
        self.area.header_text_set("Target Weld  •  Drag source onto target  •  Esc to cancel")
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def pick(self, context, event):
        point = Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))
        world = {v: self.obj.matrix_world @ v.co for v in self.bm.verts if not v.hide}
        screen = {v: co for v, position in world.items()
                  if (co := view3d_utils.location_3d_to_region_2d(self.region, self.view, position)) is not None}
        if self.edge:
            candidates = ((segment_distance(point, screen[a], screen[b]), e, (world[a] + world[b]) * .5)
                          for e in self.bm.edges if not e.hide
                          and (a := e.verts[0]) in screen and (b := e.verts[1]) in screen)
        else:
            candidates = (((co - point).length, v, world[v]) for v, co in screen.items())
        scale = (context.preferences.system.ui_scale or 1.0) if context.preferences else 1.0
        nearest = sorted((item for item in candidates if item[0] <= 20 * scale),
                         key=lambda item: (item[0], -(self.view.view_matrix @ item[2]).z))
        if not nearest:
            return None
        shading = self.area.spaces.active.shading
        xray = shading.show_xray_wireframe if shading.type == 'WIREFRAME' else shading.show_xray
        if xray:
            return nearest[0][1]
        depsgraph = context.evaluated_depsgraph_get()
        tolerance = max(.0001, self.obj.dimensions.length * .001)
        for _, item, position in nearest:
            pixel = view3d_utils.location_3d_to_region_2d(self.region, self.view, position)
            if pixel is None:
                continue
            origin = view3d_utils.region_2d_to_origin_3d(self.region, self.view, pixel)
            direction = view3d_utils.region_2d_to_vector_3d(self.region, self.view, pixel)
            distance = (position - origin).dot(direction)
            blocked, *_ = context.scene.ray_cast(depsgraph, origin, direction,
                                                 distance=max(0.0, distance - tolerance))
            if not blocked:
                return item
        return None

    def finish(self, cancelled):
        try:
            self.area.header_text_set(None)
        except ReferenceError:
            pass
        return {'CANCELLED'} if cancelled else {'FINISHED'}

    def cancel(self, context):
        self.finish(True)

    def modal(self, context, event):
        if event.type == 'WINDOW_DEACTIVATE':
            self.source = None
            return {'PASS_THROUGH'}
        if context.mode != 'EDIT_MESH':
            return self.finish(True)
        try:
            if not self.bm.is_valid:
                self.bm = bmesh.from_edit_mesh(self.obj.data)
                self.source = None
        except ReferenceError:
            return self.finish(True)
        if event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            return self.finish(True)
        if event.type == 'LEFTMOUSE':
            if event.value == 'PRESS':
                self.source = self.pick(context, event)
            elif event.value == 'RELEASE' and self.source is not None:
                if not self.source.is_valid:
                    self.source = None
                    return {'RUNNING_MODAL'}
                target = self.pick(context, event)
                if target is not None and target != self.source:
                    mapping = weld_map(self.source, target, self.edge)
                    if mapping:
                        bmesh.ops.weld_verts(self.bm, targetmap=mapping)
                        self.bm.select_flush_mode()
                        bmesh.update_edit_mesh(self.obj.data, loop_triangles=True, destructive=True)
                        return self.finish(False)
                self.source = None
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}


def weld_map(source, target, edge):
    if not edge:
        return {source: target}
    a, b = source.verts
    c, d = target.verts
    if a in (c, d):
        return {b: d if a == c else c}
    if b in (c, d):
        return {a: d if b == c else c}
    direct = (a.co - c.co).length_squared + (b.co - d.co).length_squared
    reverse = (a.co - d.co).length_squared + (b.co - c.co).length_squared
    return {a: c, b: d} if direct <= reverse else {a: d, b: c}


class UVW_MT_boolean(bpy.types.Menu):
    bl_idname = "UVW_MT_boolean"
    bl_label = "Boolean"

    def draw(self, context):
        for operation, name, _ in BOOLEAN_ITEMS:
            op = self.layout.operator("uv_workbench.model", text=name, icon_value=visual_icon('BOOLEAN'))
            op.action, op.operation = 'BOOLEAN', operation


class UVW_PT_mesh_workbench(bpy.types.Panel):
    bl_idname = "UVW_PT_mesh_workbench"
    bl_label = "Mesh Workbench"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Mesh Workbench"

    @classmethod
    def poll(cls, context):
        return view_poll(context)

    def draw(self, context):
        for label, actions in GROUPS:
            header, body = self.layout.panel(label, default_closed=False)
            header.label(text=label)
            if body is None:
                continue
            grid = body.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
            for action in actions:
                col = grid.column(align=True)
                col.enabled = action not in EDIT_ACTIONS or context.mode == 'EDIT_MESH' or action in {
                    'MULTI_CUT', 'TARGET_WELD', 'QUAD_DRAW'}
                if action in {'COMBINE', 'BOOLEAN'}:
                    col.enabled = context.mode == 'OBJECT'
                mesh_button(col, action)
        self.layout.prop(context.scene.uv_workbench, "marking_enabled")
        self.layout.prop(context.scene.uv_workbench, "shelf_enabled")
        icons.draw_icon_set(self.layout)
        self.layout.prop(context.scene.uv_workbench, "keyboard_profile")
        self.layout.prop(context.scene.uv_workbench, "paint_select_radius")
        row = self.layout.row(align=True)
        row.prop(context.scene.uv_workbench, "multicut_snap_step", text="Cut Snap %")
        row.prop(context.scene.uv_workbench, "multicut_edge_flow", text="Edge Flow", toggle=True)
        header, body = self.layout.panel("uvw_uv_groups", default_closed=True)
        header.label(text="UV Groups (Trims)")
        if body is not None:
            from . import uv_groups
            uv_groups.draw_groups_ui(body, context, compact=True)
        header, body = self.layout.panel("uvw_maya_select_pivot", default_closed=False)
        header.label(text="Selection and Pivot (Maya)")
        if body is not None:
            s = context.scene.uv_workbench
            col = body.column(align=True)
            col.prop(s, "camera_based_selection")
            col.prop(s, "select_whole_face")
            col = body.column(align=True)
            col.prop(s, "pivot_origin")
            col.prop(s, "pivot_pin")
            col.prop(s, "pivot_snap_position")
            col.prop(s, "pivot_snap_orientation")
            row = body.row(align=True)
            row.operator("uv_workbench.pivot", text="Center Pivot").action = 'CENTER'
            row.operator("uv_workbench.pivot", text="Reset").action = 'RESET'
            row.operator("uv_workbench.pivot", text="Bake").action = 'BAKE'


classes = (UVW_OT_target_weld, UVW_OT_model, UVW_OT_polygon_tool, UVW_MT_boolean, UVW_PT_mesh_workbench)

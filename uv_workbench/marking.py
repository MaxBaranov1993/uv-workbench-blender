"""Marking gestures and context menus for the 3D View and UV Editor."""

import bpy
from bpy.props import BoolProperty, EnumProperty, IntVectorProperty, StringProperty
from bpy_extras import view3d_utils

from . import modeling, viewport_shells
from .mm_engine import MarkingModal, UVW_OT_mm_run
from .topology import leave_corner_selection, meshes, selection_mode, set_mode


_TARGETS = {}
SECTIONS = ('TRAVERSAL', 'INPUTS', 'OUTPUTS', 'PAINT', 'METADATA', 'ACTIONS',
            'UV_SETS', 'COLOR_SETS', 'ANIMATION', 'COLLECTIONS', 'MATERIAL')
SECTION_NAMES = {
    'TRAVERSAL': "Dependency Traversal", 'INPUTS': "Inputs", 'OUTPUTS': "Outputs",
    'PAINT': "Paint", 'METADATA': "Metadata", 'ACTIONS': "Actions", 'UV_SETS': "UV Sets",
    'COLOR_SETS': "Color Sets", 'ANIMATION': "Animation Clips", 'COLLECTIONS': "Collections",
    'MATERIAL': "Materials",
}
MESH_MODES = {'VERTEX': 'VERT', 'EDGE': 'EDGE', 'FACE': 'FACE'}
UV_MODES = {'VERTEX': 'MESH_VERTEX', 'EDGE': 'EDGE', 'FACE': 'FACE', 'UV': 'VERTEX', 'SHELL': 'ISLAND'}
MODE_LABELS = {
    'VERTEX': ("Vertex", 'VERTEXSEL'), 'EDGE': ("Edge", 'EDGESEL'), 'FACE': ("Face", 'FACESEL'),
    'OBJECT': ("Object Mode", 'OBJECT_DATA'), 'MULTI': ("Multi", 'EDITMODE_HLT'),
    'UV': ("UV", 'UV_DATA'), 'SHELL': ("UV Shell", 'UV_ISLANDSEL'), 'CORNER': ("Vertex Face", 'UV_VERTEXSEL'),
}


def target_key(context):
    return (context.window.as_pointer(), context.area.as_pointer())


def hovered(context):
    if not context.window or not context.area:
        return context.active_object
    name, _ = _TARGETS.get(target_key(context), ("", None))
    return context.view_layer.objects.get(name) or context.active_object


def object_at(context, event):
    region, view = context.region, context.space_data.region_3d
    coords = event.mouse_region_x, event.mouse_region_y
    origin = view3d_utils.region_2d_to_origin_3d(region, view, coords, clamp=context.space_data.clip_end)
    ray = view3d_utils.region_2d_to_vector_3d(region, view, coords)
    hit, _, _, _, obj, _ = context.scene.ray_cast(context.evaluated_depsgraph_get(), origin, ray)
    return obj if hit and obj and obj.type == 'MESH' and obj.visible_get() else None


def set_active(context, obj, replace=False):
    if obj is None or context.view_layer.objects.get(obj.name) != obj:
        raise ValueError("The target object is unavailable in this view layer")
    if context.mode != 'OBJECT':
        if context.active_object == obj:
            return
        if not bpy.ops.object.mode_set.poll():
            raise ValueError("Exit the active tool before changing objects")
        bpy.ops.object.mode_set(mode='OBJECT')
    if replace:
        bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    context.view_layer.objects.active = obj


def open_editor(context, ui_type):
    editor = next((a for a in context.screen.areas if a.ui_type == ui_type), None)
    if editor:
        if ui_type == 'UV':
            editor.spaces.active.show_region_ui = True
        return
    if ui_type == 'UV':
        workspace = bpy.data.workspaces.get("UV Editing")
        if workspace and workspace != context.window.workspace:
            context.window.workspace = workspace
            for screen in workspace.screens:
                for area in screen.areas:
                    if area.ui_type == 'UV':
                        area.spaces.active.show_region_ui = True
            return
    context.area.ui_type = ui_type
    if ui_type == 'UV':
        context.area.spaces.active.show_region_ui = True


def show_properties(context, section, allow_replace=True):
    area = next((a for a in context.screen.areas if a.type == 'PROPERTIES'), None)
    if area is None:
        if not allow_replace:
            raise ValueError("Open a Properties editor in this layout")
        context.area.type = 'PROPERTIES'
        area = context.area
    area.spaces.active.context = section
    area.tag_redraw()


def convert_viewport_to_uv(context):
    leave_corner_selection(context)
    if context.tool_settings.use_uv_select_sync:
        bpy.ops.uv_workbench.mode(mode='VERTEX', convert=1)
        return
    # With Sync off, UVs exist in the editor only for faces selected in the mesh.
    data = meshes(context)
    selections = [(mesh, {node for node, loops in mesh.nodes.items() if loops[0].vert.select})
                  for mesh in data]
    set_mode(context, 'VERTEX')
    for mesh, nodes in selections:
        mesh.write_selection('VERTEX', nodes)


def select_mode(context, mode, obj, convert=False, mouse=None, from_hotkey=False):
    settings = context.scene.uv_workbench
    area = context.area
    if area is None:
        raise ValueError("Run this action from a 3D View or UV Editor")
    if mode != 'OBJECT' and (obj is None or obj.type != 'MESH'):
        raise ValueError("Select a mesh object")
    if area.type == 'VIEW_3D' and mode == 'SHELL':
        from_object = context.mode != 'EDIT_MESH'
        if from_object:
            if not obj.data.uv_layers:
                raise ValueError("The mesh needs a UV map")
            set_active(context, obj, replace=not obj.select_get())
            bpy.ops.object.mode_set(mode='EDIT')
        coords = mouse if from_hotkey else _TARGETS.get(target_key(context), ("", None))[1]
        viewport_shells.enter(context, coords, from_object)
        return
    if area.ui_type == 'UV' or mode in {'UV', 'SHELL', 'CORNER'}:
        if context.mode != 'EDIT_MESH':
            set_active(context, obj, replace=bool(obj and not obj.select_get()))
            bpy.ops.object.mode_set(mode='EDIT')
        settings.marking_component = mode if mode in {'UV', 'SHELL', 'CORNER'} else ''
        if mode == 'CORNER':
            if not settings.uv_corner_mode:
                settings.corner_saved_sync = context.tool_settings.use_uv_select_sync
                settings.corner_saved_sticky = context.tool_settings.uv_sticky_select_mode
            settings.uv_corner_mode = True
            context.tool_settings.use_uv_select_sync = False
            context.tool_settings.uv_sticky_select_mode = 'DISABLED'
            set_mode(context, 'VERTEX')
        elif mode == 'UV' and convert and context.area.type == 'VIEW_3D':
            convert_viewport_to_uv(context)
        elif context.area.ui_type == 'UV' and mode in UV_MODES:
            result = bpy.ops.uv_workbench.mode(mode=UV_MODES[mode], convert=int(convert))
            if 'CANCELLED' in result:
                raise ValueError("Show UVs for an editable mesh")
        elif mode in UV_MODES:
            leave_corner_selection(context)
            set_mode(context, UV_MODES[mode])
        if context.area.ui_type != 'UV':
            open_editor(context, 'UV')
        return
    settings.marking_component = ''
    leave_corner_selection(context)
    context.tool_settings.use_uv_select_island = False
    if mode == 'OBJECT':
        if context.mode == 'EDIT_MESH':
            bpy.ops.object.mode_set(mode='OBJECT')
        set_active(context, obj, replace=bool(obj and not obj.select_get()))
        return
    if context.mode != 'EDIT_MESH':
        set_active(context, obj, replace=bool(obj and not obj.select_get()))
        bpy.ops.object.mode_set(mode='EDIT')
    if mode == 'MULTI':
        context.tool_settings.mesh_select_mode = (True, True, True)
    else:
        bpy.ops.mesh.select_mode(type=MESH_MODES[mode], use_extend=False, use_expand=convert)


def related_inputs(obj):
    """Object-side dependencies exposed by Blender RNA."""
    result = set()
    if obj.parent is not None:
        result.add(obj.parent)
    for item in (*obj.modifiers, *obj.constraints):
        for prop in item.bl_rna.properties:
            if prop.type == 'POINTER':
                value = getattr(item, prop.identifier, None)
                if isinstance(value, bpy.types.Object) and value != obj:
                    result.add(value)
    animation = obj.animation_data
    if animation:
        for curve in animation.drivers:
            for variable in curve.driver.variables:
                result.update(t.id for t in variable.targets if isinstance(t.id, bpy.types.Object) and t.id != obj)
    if obj.instance_collection:
        result.update(candidate for candidate in obj.instance_collection.all_objects if candidate != obj)
    return result


def related_outputs(context, obj):
    return {other for other in context.view_layer.objects if other != obj and obj in related_inputs(other)}


def select_objects(context, objects, active=None):
    targets = sorted((o for o in objects if o.name in context.view_layer.objects
                      and o.visible_get() and not o.hide_select), key=lambda o: o.name)
    if not targets:
        raise ValueError("No selectable objects in this branch")
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    set_active(context, active if active in targets else targets[0], replace=True)
    for obj in targets:
        obj.select_set(True)


def assign_material(context, obj, material):
    if obj.data is None or not hasattr(obj.data, "materials"):
        raise ValueError("This object type cannot hold materials")
    set_active(context, obj)
    index = next((i for i, slot in enumerate(obj.material_slots) if slot.material == material), None)
    if index is None:
        obj.data.materials.append(material)
        index = len(obj.material_slots) - 1
    obj.active_material_index = index
    if context.mode == 'EDIT_MESH':
        bpy.ops.object.material_slot_assign()
    return index


def select_clips(context, obj, match):
    children = {obj, *obj.children_recursive}
    if match == 'EXACT':
        targets = {obj}
    elif match == 'HIERARCHY':
        targets = children
    else:
        targets = set(context.view_layer.objects) - children
    # NLA strips are owned by one animated ID (unlike multi-object Maya clips).
    for owner in context.view_layer.objects:
        if owner.animation_data:
            for track in owner.animation_data.nla_tracks:
                for strip in track.strips:
                    strip.select = owner in targets
    set_active(context, obj)
    open_editor(context, 'NLA_EDITOR')


class UVW_OT_marking(MarkingModal, bpy.types.Operator):
    """Maya marking menu: hold the button, drag toward an item and release"""
    bl_idname = "uv_workbench.marking"
    bl_label = "Workbench Marking Menu"
    variant: EnumProperty(items=[(key, title, "") for key, title in (
        ('MAIN', 'Components'), ('TOOLS', 'Tools'), ('CONVERT', 'Convert'), ('NATIVE', 'Blender Context'),
    )], options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(context.area and context.region and context.region.type == 'WINDOW' and
                    context.scene.uv_workbench.marking_enabled and
                    ((context.area.type == 'VIEW_3D' and context.mode in {'OBJECT', 'EDIT_MESH'}) or
                     (context.area.ui_type == 'UV' and context.mode == 'EDIT_MESH')))

    def invoke(self, context, event):
        uv = context.area.ui_type == 'UV'
        if self.variant == 'NATIVE':
            name = 'IMAGE_MT_uvs_context_menu' if uv else (
                'VIEW3D_MT_edit_mesh_context_menu' if context.mode == 'EDIT_MESH' else 'VIEW3D_MT_object_context_menu')
            return bpy.ops.wm.call_menu('INVOKE_DEFAULT', name=name)
        from . import mm_menus
        menu = mm_menus.build(context, event, self.variant)
        if menu is None:
            return {'PASS_THROUGH'}
        return self.start(context, event, menu)


ACTION_HELP = {
    'SELECT': "Select the object under the marking menu", 'HIERARCHY': "Select the object and its descendants",
    'SNAP': "Use surface snapping for modeling and Poly Build",
    'TEMPLATE': "Toggle selection lock on the object",
    'UNPARENT': "Clear the parent while preserving the object's world transform",
    'ACTIVE_UV': "Switch the active UV map", 'ACTIVE_COLOR': "Switch the active color attribute",
}
BUILTIN_MODES = {'SCULPT', 'VERTEX_PAINT', 'WEIGHT_PAINT', 'TEXTURE_PAINT'}


class UVW_OT_marking_action(bpy.types.Operator):
    bl_idname = "uv_workbench.marking_action"
    bl_label = "Workbench Context Action"
    bl_options = {'UNDO'}
    action: StringProperty(options={'SKIP_SAVE'})
    mode: StringProperty(options={'SKIP_SAVE'})
    name: StringProperty(options={'SKIP_SAVE'})
    from_hotkey: BoolProperty(options={'SKIP_SAVE'})
    mouse: IntVectorProperty(size=2, default=(-1, -1), options={'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        return ACTION_HELP.get(properties.action, properties.mode.replace("_", " ").title() or cls.bl_label)

    def execute(self, context):
        try:
            self.run(context)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}

    def run(self, context):
        action = self.action
        obj = context.edit_object or (context.active_object if self.from_hotkey else hovered(context))
        if obj is None:
            raise ValueError("Point at a mesh object")
        if action in {'MODE', 'CONVERT'}:
            mouse = tuple(self.mouse)
            if mouse == (-1, -1):
                mouse = None
            select_mode(context, self.mode, obj, convert=action == 'CONVERT',
                        mouse=mouse, from_hotkey=self.from_hotkey)
        elif action == 'SELECT':
            select_objects(context, [obj], obj)
        elif action == 'HIERARCHY':
            select_objects(context, [obj, *obj.children_recursive], obj)
        elif action in {'ALL', 'DESELECT', 'INVERT'}:
            state = {'ALL': 'SELECT', 'DESELECT': 'DESELECT', 'INVERT': 'INVERT'}[action]
            op = bpy.ops.mesh.select_all if context.mode == 'EDIT_MESH' else bpy.ops.object.select_all
            op(action=state)
        elif action == 'SIMILAR':
            if context.mode == 'EDIT_MESH':
                modes = context.tool_settings.mesh_select_mode
                kind = 'FACE_AREA' if modes[2] else 'EDGE_LENGTH' if modes[1] else 'VERT_NORMAL'
                bpy.ops.mesh.select_similar(type=kind)
            else:
                set_active(context, obj)
                bpy.ops.object.select_grouped(type='TYPE', extend=False)
        elif action == 'SELECT_RELATION':
            chosen = context.view_layer.objects.get(self.name)
            select_objects(context, [chosen] if chosen else [])
        elif action in {'RELATED_IN', 'RELATED_OUT'}:
            select_objects(context, related_inputs(obj) if action == 'RELATED_IN' else related_outputs(context, obj))
        elif action == 'PROPERTIES':
            set_active(context, obj)
            show_properties(context, self.mode, allow_replace=not self.from_hotkey)
        elif action == 'MODIFIER':
            set_active(context, obj)
            modifier = obj.modifiers.get(self.name)
            if modifier:
                obj.modifiers.active = modifier
            show_properties(context, 'MODIFIER')
        elif action == 'EDITOR':
            if self.mode == 'UV':
                if context.mode == 'EDIT_MESH' and selection_mode(context) == 'ISLAND':
                    open_editor(context, 'UV')
                else:
                    select_mode(context, 'UV', obj)
            else:
                set_active(context, obj)
                open_editor(context, self.mode)
        elif action == 'MAP':
            if obj.type != 'MESH':
                raise ValueError("Point at a mesh object")
            was_object = context.mode == 'OBJECT'
            if was_object:
                set_active(context, obj, replace=not obj.select_get())
                modeling.enter_edit(context)
            try:
                if was_object:
                    bpy.ops.mesh.select_all(action='SELECT')
                if 'CANCELLED' in bpy.ops.uv_workbench.command(action=self.mode):
                    raise ValueError("The projection could not use this mesh")
            finally:
                if was_object:
                    bpy.ops.object.mode_set(mode='OBJECT')
        elif action == 'SNAP':
            settings = context.tool_settings
            live = settings.use_snap and 'FACE_PROJECT' in settings.snap_elements
            settings.use_snap = not live
            if settings.use_snap:
                settings.snap_elements = {'FACE_PROJECT'}
        elif action == 'TEMPLATE':
            obj.hide_select = not obj.hide_select
        elif action == 'BOUNDS':
            obj.display_type = 'TEXTURED' if obj.display_type == 'BOUNDS' else 'BOUNDS'
        elif action == 'UNPARENT':
            world = obj.matrix_world.copy()
            obj.parent = None
            obj.matrix_world = world
        elif action == 'PAINT':
            if self.mode == 'SELECTION':
                set_active(context, obj, replace=not obj.select_get())
                modeling.invoke_tool(context, 'builtin.select_circle')
            elif self.mode in BUILTIN_MODES:
                set_active(context, obj)
                if context.mode != 'OBJECT':
                    bpy.ops.object.mode_set(mode='OBJECT')
                bpy.ops.object.mode_set(mode=self.mode)
        elif action == 'ACTIVE_UV':
            if obj.type != 'MESH':
                raise ValueError("Select a mesh object")
            layer = obj.data.uv_layers.get(self.name)
            if layer is None:
                raise ValueError("The UV map is no longer present")
            obj.data.uv_layers.active = layer
        elif action == 'UV_SET':
            if obj.type != 'MESH':
                raise ValueError("Select a mesh object")
            set_active(context, obj)
            with context.temp_override(object=obj, active_object=obj):
                result = bpy.ops.uv_workbench.uv_set('INVOKE_DEFAULT', action=self.mode)
            if 'CANCELLED' in result:
                raise ValueError('The UV Set operation could not run')
        elif action == 'ATTRIBUTE':
            if obj.type != 'MESH':
                raise ValueError("Select a mesh object")
            attrs = obj.data.attributes
            index = attrs.find(self.name)
            if index < 0:
                raise ValueError("The attribute is no longer present")
            attrs.active_index = index
            set_active(context, obj)
            show_properties(context, 'DATA')
        elif action == 'COLOR_NEW':
            if obj.type != 'MESH':
                raise ValueError("Select a mesh object")
            set_active(context, obj)
            bpy.ops.geometry.color_attribute_add('INVOKE_DEFAULT')
        elif action == 'ACTIVE_COLOR':
            if obj.type != 'MESH':
                raise ValueError("Select a mesh object")
            attrs = obj.data.color_attributes
            index = attrs.find(self.name)
            if index < 0:
                raise ValueError("The color attribute is no longer present")
            attrs.active_color_index = index
        elif action == 'COLLECTION':
            collection = bpy.data.collections.get(self.name)
            select_objects(context, collection.all_objects if collection else (), obj)
        elif action == 'CLIPS':
            select_clips(context, obj, self.mode)
        elif action in {'MATERIAL_NEW', 'MATERIAL_ASSIGN'}:
            material = bpy.data.materials.get(self.name) if action == 'MATERIAL_ASSIGN' else bpy.data.materials.new("Material")
            if material is None:
                raise ValueError("The material is no longer present")
            assign_material(context, obj, material)
        elif action == 'MATERIAL':
            index = obj.material_slots.find(self.name)
            if index >= 0:
                obj.active_material_index = index
            set_active(context, obj)
            show_properties(context, 'MATERIAL')
        else:
            raise ValueError("Unknown marking action")


classes = (UVW_OT_mm_run, UVW_OT_marking, UVW_OT_marking_action)

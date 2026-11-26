"""Maya 2026 default hotkeys (scripts/startup/hotkeySetup.mel) mapped onto Blender.

Blender keys the user keeps on purpose: G / R / S (move, rotate, scale), E (extrude),
A (select all) and L (select linked). Everything else follows Maya where Blender has an equivalent.
Every binding goes through UVW_OT_maya_key, whose poll reads "Maya Hotkeys" in the sidebar:
switching it off hands each key back to Blender's own key map.
"""

import json

import bmesh
import bpy
from bpy.props import StringProperty

SMOOTH_MODIFIER = "Maya Smooth Preview"
_SNAP_STATE = {}
_PIVOT_STATE = {}


def call(idname, invoke=True, **props):
    module, name = idname.split('.')
    fn = getattr(getattr(bpy.ops, module), name)
    # undo=True: maya_key has no UNDO flag (Z / Shift+Z must not push steps), so each called operator
    # pushes its own step. Without it Delete, Ctrl+D, Ctrl+L… merged into the previous undo step.
    return fn('INVOKE_DEFAULT' if invoke else 'EXEC_DEFAULT', True, **props)


def enabled(context):
    scene = context.scene
    return bool(scene and getattr(scene, "uv_workbench", None) and scene.uv_workbench.navigation_hotkeys)


# ------------------------------------------------------------------ actions

UV_SNAP = {'INCREMENT': 'GRID', 'EDGE': 'VERTEX', 'VERTEX': 'VERTEX'}


def snap_on(context, element):
    """Maya X / C / V: snapping while the key is held."""
    tools = context.tool_settings
    if context.area and context.area.ui_type == 'UV':
        # The UV Editor has its own snapping settings (grid / vertex, no edges).
        if not _SNAP_STATE:
            _SNAP_STATE.update(uv=True, use=tools.use_snap_uv, elements=set(tools.snap_uv_element))
        tools.snap_uv_element = {UV_SNAP[element]}
        tools.use_snap_uv = True
        return
    if not _SNAP_STATE:
        _SNAP_STATE.update(use=tools.use_snap, elements=set(tools.snap_elements),
                           absolute=tools.use_snap_grid_absolute)
    tools.snap_elements = {element}
    if element == 'INCREMENT':
        tools.use_snap_grid_absolute = True
    tools.use_snap = True


def snap_off(context):
    tools = context.tool_settings
    if _SNAP_STATE.get('uv'):
        tools.use_snap_uv = _SNAP_STATE['use']
        tools.snap_uv_element = _SNAP_STATE['elements'] or {'INCREMENT'}
        _SNAP_STATE.clear()
    elif _SNAP_STATE:
        tools.use_snap = _SNAP_STATE['use']
        tools.snap_elements = _SNAP_STATE['elements'] or {'INCREMENT'}
        tools.use_snap_grid_absolute = _SNAP_STATE['absolute']
        _SNAP_STATE.clear()


def pivot_edit(context, state):
    """Maya D (hold): move the pivot. Blender: transform only the origins while held."""
    tools = context.tool_settings
    if state:
        _PIVOT_STATE.setdefault('value', tools.use_transform_data_origin)
        tools.use_transform_data_origin = True
    else:
        tools.use_transform_data_origin = _PIVOT_STATE.pop('value', False)


def smooth_preview(context, level):
    """Maya 1 / 2 / 3: smooth mesh preview off / with cage / on."""
    objects = [o for o in context.selected_objects if o.type == 'MESH'] or (
        [context.active_object] if context.active_object and context.active_object.type == 'MESH' else [])
    if not objects:
        raise ValueError("Select a mesh")
    for obj in objects:
        modifier = obj.modifiers.get(SMOOTH_MODIFIER)
        if level == 1:
            if modifier:
                obj.modifiers.remove(modifier)
            obj.show_wire = False
            continue
        if modifier is None:
            modifier = obj.modifiers.new(SMOOTH_MODIFIER, 'SUBSURF')
            modifier.levels = modifier.render_levels = 2
        modifier.show_viewport = True
        modifier.show_on_cage = False
        obj.show_wire = level == 2


def shading(context, mode):
    """Maya 4 / 5 / 6 / 7: wireframe, shaded, shaded + textured, lights."""
    space = context.space_data
    if not space or space.type != 'VIEW_3D':
        return
    shade = space.shading
    if mode == 'TEXTURED':
        shade.type = 'SOLID'
        shade.color_type = 'TEXTURE'
    elif mode == 'SOLID':
        shade.type = 'SOLID'
        shade.color_type = 'MATERIAL'
    else:
        shade.type = mode


def group(context):
    """Maya Ctrl+G: put the selection under a new group transform at the world origin."""
    selected = list(context.selected_objects)
    empty = bpy.data.objects.new("group1", None)
    empty.empty_display_size = 0.5
    collection = context.view_layer.active_layer_collection.collection
    collection.objects.link(empty)
    for obj in selected:
        world = obj.matrix_world.copy()
        obj.parent = empty
        obj.matrix_world = world
        obj.select_set(False)
    empty.select_set(True)
    context.view_layer.objects.active = empty


def smart_delete(context, with_vertices=False):
    """Maya Delete: dissolve vertices / edges, delete faces. Ctrl+Delete also removes the edges' vertices."""
    if context.mode != 'EDIT_MESH':
        return call('object.delete', invoke=False)
    vertex, edge, face = context.tool_settings.mesh_select_mode
    if face:
        return call('mesh.delete', invoke=False, type='FACE')
    if edge:
        return call('mesh.dissolve_edges', invoke=False, use_verts=True if with_vertices else False)
    return call('mesh.dissolve_verts', invoke=False)


def along_loop(context, grow):
    from . import mm_menus
    mm_menus.along_loop(grow)(context)


def toggle_soft(context):
    tools = context.tool_settings
    if context.mode == 'OBJECT':
        tools.use_proportional_edit_objects = not tools.use_proportional_edit_objects
    elif context.area and context.area.ui_type == 'UV':
        context.scene.uv_workbench.soft_enable = not context.scene.uv_workbench.soft_enable
        tools.use_proportional_edit = context.scene.uv_workbench.soft_enable
    else:
        tools.use_proportional_edit = not tools.use_proportional_edit


def gizmo_size(context, step):
    view = context.preferences.view
    view.gizmo_size = max(10, min(200, view.gizmo_size + step))


def component(context, mode, convert=False):
    obj = context.edit_object or context.active_object
    if obj is None or obj.type != 'MESH':
        raise ValueError("Select a mesh")
    return call('uv_workbench.marking_action', invoke=False, action='CONVERT' if convert else 'MODE', mode=mode)


def toggle_component(context):
    """Maya F8: object ⇄ component mode."""
    return call('object.editmode_toggle', invoke=False)


def select(context, action):
    if context.area and context.area.ui_type == 'UV':
        return call('uv.select_all', invoke=False, action=action)
    if context.mode == 'EDIT_MESH':
        return call('mesh.select_all', invoke=False, action=action)
    return call('object.select_all', invoke=False, action=action)


# Python-only edits that need their own undo step (operators called by the others push theirs).
UNDOABLE = {'GROUP', 'SMOOTH_1', 'SMOOTH_2', 'SMOOTH_3', 'GROW_LOOP', 'SHRINK_LOOP'}

ACTIONS = {
    'SNAP_GRID': lambda c: snap_on(c, 'INCREMENT'), 'SNAP_CURVE': lambda c: snap_on(c, 'EDGE'),
    'SNAP_POINT': lambda c: snap_on(c, 'VERTEX'), 'SNAP_OFF': snap_off,
    'PIVOT_ON': lambda c: pivot_edit(c, True), 'PIVOT_OFF': lambda c: pivot_edit(c, False),
    'SMOOTH_1': lambda c: smooth_preview(c, 1), 'SMOOTH_2': lambda c: smooth_preview(c, 2),
    'SMOOTH_3': lambda c: smooth_preview(c, 3),
    'WIRE': lambda c: shading(c, 'WIREFRAME'), 'SHADED': lambda c: shading(c, 'SOLID'),
    'TEXTURED': lambda c: shading(c, 'TEXTURED'), 'LIGHTS': lambda c: shading(c, 'MATERIAL'),
    'GROUP': group, 'DELETE': smart_delete, 'DELETE_VERTS': lambda c: smart_delete(c, True),
    'GROW_LOOP': lambda c: along_loop(c, True), 'SHRINK_LOOP': lambda c: along_loop(c, False),
    'SOFT': toggle_soft, 'GIZMO_UP': lambda c: gizmo_size(c, 10), 'GIZMO_DOWN': lambda c: gizmo_size(c, -10),
    'F8': toggle_component, 'SELECT_NONE': lambda c: select(c, 'DESELECT'),
    'SELECT_INVERT': lambda c: select(c, 'INVERT'), 'SELECT_ALL': lambda c: select(c, 'SELECT'),
}


DEFERRED = {'screen.screen_full_area'}


def defer(context, idname, props):
    window, screen = context.window, context.screen
    index = next(i for i, a in enumerate(screen.areas) if a == context.area)

    def run():
        try:
            if window.screen != screen or index >= len(screen.areas):
                return None
            area = screen.areas[index]
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            with bpy.context.temp_override(window=window, screen=screen, area=area, region=region):
                call(idname, invoke=False, **props)
        except (ReferenceError, RuntimeError, StopIteration):
            pass
        return None

    bpy.app.timers.register(run, first_interval=0.0)


class UVW_OT_maya_key(bpy.types.Operator):
    """Maya hotkey (UV Workbench). Turn off "Maya Hotkeys" in the sidebar to get Blender's key back"""
    bl_idname = "uv_workbench.maya_key"
    bl_label = "Maya Hotkey"
    # No 'UNDO' flag: an undo step pushed after Z / Shift+Z would wipe the redo history, and navigation
    # must never add undo steps. Called operators push their own steps; Python-only edits push one below.
    bl_options = {'INTERNAL'}
    action: StringProperty(options={'SKIP_SAVE'})
    op: StringProperty(options={'SKIP_SAVE'})
    props: StringProperty(default="{}", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return enabled(context)

    @classmethod
    def description(cls, context, properties):
        return f"Maya hotkey: {properties.op or properties.action}"

    def invoke(self, context, event):
        try:
            if self.op in DEFERRED:
                # Rebuilding the screen from inside this key handler frees the area Blender is still
                # dispatching to (Space twice crashed Blender 5.3). Run it on the next tick instead.
                defer(context, self.op, json.loads(self.props))
                return {'FINISHED'}
            if self.op:
                result = call(self.op, True, **json.loads(self.props))
                return {'FINISHED'} if 'RUNNING_MODAL' in result else result
            if self.action.startswith('MODE_') or self.action.startswith('CONVERT_'):
                kind, mode = self.action.split('_', 1)
                component(context, mode, kind == 'CONVERT')
                return {'FINISHED'}
            ACTIONS[self.action](context)
            if self.action in UNDOABLE:
                bpy.ops.ed.undo_push(message=f"Maya {self.action.replace('_', ' ').title()}")
        except (ValueError, RuntimeError, KeyError) as error:
            self.report({'WARNING'}, str(error).strip().splitlines()[-1])
            return {'CANCELLED'}
        return {'FINISHED'}

    def execute(self, context):
        return self.invoke(context, None)


# ------------------------------------------------------------------ key map

def bind(items, keymap, key, value='PRESS', action='', op='', props=None, **mods):
    item = keymap.keymap_items.new("uv_workbench.maya_key", key, value, head=True, **mods)
    item.properties.action = action
    item.properties.op = op
    item.properties.props = json.dumps(props or {})
    items.append((keymap, item))
    return item


def register_keymaps(config, items):
    """Called before the other UV Workbench bindings, so their head=True items stay on top."""
    prefs = bpy.context.preferences
    numpad = bool(prefs and prefs.inputs.use_emulate_numpad)
    view = config.keymaps.new(name="3D View", space_type='VIEW_3D')
    obj = config.keymaps.new(name="Object Mode", space_type='EMPTY')
    mesh = config.keymaps.new(name="Mesh", space_type='EMPTY')
    uv = config.keymaps.new(name="UV Editor", space_type='EMPTY')
    image = config.keymaps.new(name="Image", space_type='IMAGE_EDITOR')
    viewport = (view, obj, mesh)

    def digits(n):
        return ('ONE TWO THREE FOUR FIVE SIX SEVEN'.split()[n - 1],) + ((f'NUMPAD_{n}',) if numpad else ())

    # Navigation: Alt + LMB orbit, Alt + MMB pan, Alt + RMB dolly (mode key maps first, they win over 3D View).
    for keymap in viewport:
        bind(items, keymap, 'LEFTMOUSE', op='view3d.rotate', alt=True)
        bind(items, keymap, 'MIDDLEMOUSE', op='view3d.move', alt=True)
        bind(items, keymap, 'RIGHTMOUSE', op='view3d.zoom', alt=True)
    for keymap in (uv, image):
        bind(items, keymap, 'MIDDLEMOUSE', op='image.view_pan', alt=True)
        bind(items, keymap, 'RIGHTMOUSE', op='image.view_zoom', alt=True)

    for keymap in viewport + (uv,):
        # Undo / redo
        bind(items, keymap, 'Z', op='ed.undo')
        bind(items, keymap, 'Z', op='ed.redo', shift=True)
        # Tools: Q select, W move (E and R stay Blender's extrude / rotate)
        bind(items, keymap, 'Q', op='wm.tool_set_by_id', props={'name': 'builtin.select_box'})
        bind(items, keymap, 'W', op='wm.tool_set_by_id', props={'name': 'builtin.move'})
        # Selection: Alt+D none, Ctrl+Shift+I invert, Ctrl+Shift+A all, B soft selection
        bind(items, keymap, 'D', action='SELECT_NONE', alt=True)
        bind(items, keymap, 'I', action='SELECT_INVERT', ctrl=True, shift=True)
        bind(items, keymap, 'A', action='SELECT_ALL', ctrl=True, shift=True)
        bind(items, keymap, 'B', action='SOFT')
        # Hold X / C / V: snap to grid / edge (curve) / vertex (point)
        for key, action in (('X', 'SNAP_GRID'), ('C', 'SNAP_CURVE'), ('V', 'SNAP_POINT')):
            bind(items, keymap, key, action=action)
            bind(items, keymap, key, 'RELEASE', action='SNAP_OFF')
        # Isolate: Shift+I like Maya (Ctrl+1 and Shift+1 are bound in __init__)
        bind(items, keymap, 'I', op='uv_workbench.isolate', props={'from_hotkey': True}, shift=True)

    for keymap in viewport:
        # Component modes F7–F12, Alt+F9 vertex face, Alt+F12 UV shell, Ctrl+F9–F12 convert
        bind(items, keymap, 'F8', action='F8')
        for key, mode in (('F7', 'MULTI'), ('F9', 'VERTEX'), ('F10', 'EDGE'), ('F11', 'FACE'), ('F12', 'UV')):
            bind(items, keymap, key, action=f'MODE_{mode}')
        bind(items, keymap, 'F9', action='MODE_CORNER', alt=True)
        bind(items, keymap, 'F12', action='MODE_SHELL', alt=True)
        for key, mode in (('F9', 'VERTEX'), ('F10', 'EDGE'), ('F11', 'FACE'), ('F12', 'UV')):
            bind(items, keymap, key, action=f'CONVERT_{mode}', ctrl=True)
        # Display: 1 / 2 / 3 smooth preview, 4 wireframe, 5 shaded, 6 textured, 7 lights
        for n, action in ((1, 'SMOOTH_1'), (2, 'SMOOTH_2'), (3, 'SMOOTH_3'), (4, 'WIRE'), (5, 'SHADED'),
                          (6, 'TEXTURED'), (7, 'LIGHTS')):
            for key in digits(n):
                bind(items, keymap, key, action=action)
        # Hold D: edit pivot (transform origins only)
        bind(items, keymap, 'D', action='PIVOT_ON')
        bind(items, keymap, 'D', 'RELEASE', action='PIVOT_OFF')
        # Duplicate, maximize, playback, manipulator size, modeling tools
        bind(items, keymap, 'SPACE', op='screen.screen_full_area')
        bind(items, keymap, 'V', op='screen.animation_play', alt=True)
        # Emulate Numpad turns the top-row - and = into Numpad - / + before key maps see them.
        for key in ('MINUS',) + (('NUMPAD_MINUS',) if numpad else ()):
            bind(items, keymap, key, action='GIZMO_DOWN')
        for key in ('EQUAL',) + (('NUMPAD_PLUS',) if numpad else ()):
            bind(items, keymap, key, action='GIZMO_UP')
        bind(items, keymap, 'A', op='uv_workbench.marking_action', props={'action': 'PROPERTIES', 'mode': 'OBJECT'},
             ctrl=True)

    # Object Mode: Ctrl+D / Cmd+D duplicate in place, Ctrl+G group, P / Shift+P parent, H family
    for mod in ({'ctrl': True}, {'oskey': True}):
        bind(items, obj, 'D', op='object.duplicate', **mod)
        bind(items, obj, 'G', action='GROUP', **mod)
    bind(items, obj, 'P', op='object.parent_set', props={'type': 'OBJECT', 'keep_transform': True})
    bind(items, obj, 'P', op='object.parent_clear', props={'type': 'CLEAR_KEEP_TRANSFORM'}, shift=True)
    bind(items, obj, 'H', op='object.hide_view_set', props={'unselected': False}, ctrl=True)
    bind(items, obj, 'H', op='object.hide_view_set', props={'unselected': True}, alt=True)
    bind(items, obj, 'H', op='object.hide_view_clear', props={'select': False}, shift=True)
    bind(items, obj, 'H', op='object.hide_view_clear', props={'select': False}, ctrl=True, shift=True)
    bind(items, obj, 'DEL', action='DELETE')
    bind(items, obj, 'BACK_SPACE', action='DELETE')

    # Edit Mode: duplicate, extrude/bevel, delete, hide, grow/shrink, double-click loops
    for mod in ({'ctrl': True}, {'oskey': True}):
        bind(items, mesh, 'D', op='mesh.duplicate', **mod)
        bind(items, mesh, 'E', op='view3d.edit_mesh_extrude_move_normal', **mod)
        bind(items, mesh, 'DEL', action='DELETE_VERTS', **mod)
        bind(items, mesh, 'BACK_SPACE', action='DELETE_VERTS', **mod)
    bind(items, mesh, 'DEL', action='DELETE')
    bind(items, mesh, 'BACK_SPACE', action='DELETE')
    # Quad Draw / Multi-Cut exist only in Edit Mode
    bind(items, mesh, 'Q', op='wm.tool_set_by_id', props={'name': 'builtin.poly_build'}, ctrl=True, shift=True)
    bind(items, mesh, 'X', op='wm.tool_set_by_id', props={'name': 'builtin.knife'}, ctrl=True, shift=True)
    bind(items, mesh, 'H', op='mesh.hide', props={'unselected': False}, ctrl=True)
    bind(items, mesh, 'H', op='mesh.hide', props={'unselected': True}, alt=True)
    bind(items, mesh, 'H', op='mesh.reveal', props={'select': False}, shift=True)
    bind(items, mesh, 'H', op='mesh.reveal', props={'select': False}, ctrl=True, shift=True)
    bind(items, mesh, 'H', op='mesh.reveal', props={'select': False}, ctrl=True, alt=True)
    bind(items, mesh, 'PERIOD', op='mesh.select_more', shift=True)
    bind(items, mesh, 'COMMA', op='mesh.select_less', shift=True)
    bind(items, mesh, 'PERIOD', action='GROW_LOOP', ctrl=True, shift=True)
    bind(items, mesh, 'COMMA', action='SHRINK_LOOP', ctrl=True, shift=True)
    bind(items, mesh, 'LEFTMOUSE', 'DOUBLE_CLICK', op='mesh.loop_select',
         props={'extend': False, 'deselect': False, 'toggle': False})
    bind(items, mesh, 'LEFTMOUSE', 'DOUBLE_CLICK', op='mesh.loop_select',
         props={'extend': False, 'deselect': False, 'toggle': True}, shift=True)

    # UV Editor: Maya UV Editor keys
    bind(items, uv, 'PERIOD', op='uv.select_more', shift=True)
    bind(items, uv, 'COMMA', op='uv.select_less', shift=True)
    bind(items, uv, 'L', op='uv_workbench.command', props={'action': 'LAYOUT'}, ctrl=True)
    bind(items, uv, 'X', op='uv_workbench.command', props={'action': 'SHELL'}, ctrl=True, shift=True)
    bind(items, uv, 'HOME', op='uv_workbench.frame', props={'operation': 'ALL'})


classes = (UVW_OT_maya_key,)

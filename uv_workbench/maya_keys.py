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
_PREVIEW_STATE = "_uvw_smooth_preview"
_HOLDS = {}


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

SNAP_KEYS = {'X': 'INCREMENT', 'C': 'EDGE', 'V': 'VERTEX'}
UV_SNAP = {'X': 'GRID', 'C': 'VERTEX', 'V': 'VERTEX'}


class HeldKeys:
    def __init__(self, scene):
        self.scene = scene
        self.tools = scene.tool_settings
        self.held = {}
        self.original = {}

    def press(self, key, uv=False):
        if key in self.held:
            return
        if key == 'D':
            values = {'use_transform_data_origin': True}
        elif uv:
            values = {'use_snap_uv': True, 'snap_uv_element': {UV_SNAP[key]}}
        else:
            values = {'use_snap': True, 'snap_elements': {SNAP_KEYS[key]}}
            if key == 'X':
                values['use_snap_grid_absolute'] = True
        for prop in values:
            if prop not in self.original:
                self.original[prop] = getattr(self.tools, prop)
        self.held[key] = values
        self.apply()

    def release(self, key):
        if self.held.pop(key, None) is not None:
            self.apply()

    def apply(self):
        current = {}
        for values in self.held.values():
            current.update(values)
        for prop, original in tuple(self.original.items()):
            setattr(self.tools, prop, current.get(prop, original))
            if prop not in current:
                del self.original[prop]

    def restore(self):
        self.held.clear()
        try:
            self.apply()
        except ReferenceError:
            self.original.clear()


def restore_holds(scene=None):
    for window, hold in tuple(_HOLDS.items()):
        if scene is None or scene == hold.scene:
            hold.restore()
            _HOLDS.pop(window, None)


def hotkeys_changed(settings):
    if not settings.navigation_hotkeys:
        restore_holds(settings.id_data)


def smooth_preview(context, level):
    """Maya 1 / 2 / 3: smooth mesh preview off / with cage / on."""
    objects = [o for o in context.selected_objects if o.type == 'MESH'] or (
        [context.active_object] if context.active_object and context.active_object.type == 'MESH' else [])
    objects = [o for o in objects if o.is_editable]
    if not objects:
        raise ValueError("Select an editable mesh")
    for obj in objects:
        state = obj.get(_PREVIEW_STATE)
        if state is None:
            # 1.5.4 identified its preview by name and cleared the cage on key 1.
            modifier = obj.modifiers.get(SMOOTH_MODIFIER)
            if modifier and modifier.type != 'SUBSURF':
                modifier = None
        else:
            modifier = next((m for m in obj.modifiers
                             if m.type == 'SUBSURF' and m.persistent_uid == state[0]), None)
        legacy_preview = state is None and modifier is not None
        if level == 1:
            if modifier is not None:
                obj.modifiers.remove(modifier)
            if legacy_preview or (state is not None and state[0] != -1):
                obj.show_wire = bool(state[1]) if state is not None else False
            # A migrated object must never adopt another modifier by name.
            obj[_PREVIEW_STATE] = (-1, int(obj.show_wire))
            continue
        if modifier is None:
            modifier = obj.modifiers.new(SMOOTH_MODIFIER, 'SUBSURF')
            modifier.levels = 2
        if state is None or modifier.persistent_uid != state[0]:
            original_wire = obj.show_wire if state is None or state[0] == -1 else state[1]
            obj[_PREVIEW_STATE] = (modifier.persistent_uid, 0 if legacy_preview else int(original_wire))
        modifier.show_render = False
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
    """Dissolve vertices or edges, or delete faces. Ctrl+Delete also dissolves eligible vertices."""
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


def component(context, mode, convert=False, event=None):
    obj = context.edit_object or context.active_object
    if obj is None or obj.type != 'MESH':
        raise ValueError("Select a mesh")
    props = {}
    if event is not None:
        props['mouse'] = (event.mouse_region_x, event.mouse_region_y)
    return call('uv_workbench.marking_action', invoke=False, action='CONVERT' if convert else 'MODE',
                mode=mode, from_hotkey=True, **props)


def toggle_component(context):
    """Maya F8: object ⇄ component mode."""
    return call('object.editmode_toggle', invoke=False)


def select(context, action):
    if context.area and context.area.ui_type == 'UV':
        return call('uv.select_all', invoke=False, action=action)
    if context.mode == 'EDIT_MESH':
        return call('mesh.select_all', invoke=False, action=action)
    return call('object.select_all', invoke=False, action=action)


def pick_piece(context, how='SET'):
    """The whole connected piece under the pointer (a combined mesh has several), ignoring seams, sharp
    edges and UV borders. how: SET replaces the selection, ADD adds, REMOVE deselects the piece."""
    if context.mode != 'EDIT_MESH':
        raise ValueError("Enter Edit Mode")
    if how == 'SET':
        # No undo step of its own: the pick below pushes one step for the whole click.
        bpy.ops.mesh.select_all('EXEC_DEFAULT', False, action='DESELECT')
    return call('mesh.select_linked_pick', True, deselect=how == 'REMOVE', delimit=set())


def double_click(context, extend=False):
    """Maya double-click: faces → the whole piece under the pointer; edges and vertices → the loop."""
    vertex, edge, face = context.tool_settings.mesh_select_mode
    if face and not (vertex or edge):
        return pick_piece(context, 'ADD' if extend else 'SET')
    return call('mesh.loop_select', True, extend=False, deselect=False, toggle=extend)


# Python-only edits that need their own undo step (operators called by the others push theirs).
UNDOABLE = {'GROUP', 'SMOOTH_1', 'SMOOTH_2', 'SMOOTH_3', 'GROW_LOOP', 'SHRINK_LOOP'}

ACTIONS = {
    'SMOOTH_1': lambda c: smooth_preview(c, 1), 'SMOOTH_2': lambda c: smooth_preview(c, 2),
    'SMOOTH_3': lambda c: smooth_preview(c, 3),
    'WIRE': lambda c: shading(c, 'WIREFRAME'), 'SHADED': lambda c: shading(c, 'SOLID'),
    'TEXTURED': lambda c: shading(c, 'TEXTURED'), 'LIGHTS': lambda c: shading(c, 'MATERIAL'),
    'GROUP': group, 'DELETE': smart_delete, 'DELETE_VERTS': lambda c: smart_delete(c, True),
    'GROW_LOOP': lambda c: along_loop(c, True), 'SHRINK_LOOP': lambda c: along_loop(c, False),
    'SOFT': toggle_soft, 'GIZMO_UP': lambda c: gizmo_size(c, 10), 'GIZMO_DOWN': lambda c: gizmo_size(c, -10),
    'F8': toggle_component, 'SELECT_NONE': lambda c: select(c, 'DESELECT'),
    'SELECT_INVERT': lambda c: select(c, 'INVERT'), 'SELECT_ALL': lambda c: select(c, 'SELECT'),
    'DOUBLE_CLICK': double_click, 'DOUBLE_CLICK_ADD': lambda c: double_click(c, True),
    'PIECE_ADD': lambda c: pick_piece(c, 'ADD'), 'PIECE_REMOVE': lambda c: pick_piece(c, 'REMOVE'),
    'PIECES': lambda c: call('mesh.select_linked', invoke=False, delimit=set()),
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
    # Observe key releases before Blender's native transform can consume them.
    bl_options = {'INTERNAL', 'MODAL_PRIORITY'}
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
            if self.action == 'HOLD':
                if event is None:
                    return {'CANCELLED'}
                if (event.type == 'D' and context.mode == 'EDIT_MESH' and context.area
                        and context.area.type == 'VIEW_3D'):
                    # Component mode: D edits the manipulator pivot (Affect Only Origins means nothing here).
                    return bpy.ops.uv_workbench.pivot_point('INVOKE_DEFAULT')
                return self.start_hold(context, event)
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
                return component(context, mode, kind == 'CONVERT', event)
            ACTIONS[self.action](context)
            if self.action in UNDOABLE:
                bpy.ops.ed.undo_push(message=f"Maya {self.action.replace('_', ' ').title()}")
        except (ValueError, RuntimeError, KeyError) as error:
            self.report({'WARNING'}, str(error).strip().splitlines()[-1])
            return {'CANCELLED'}
        return {'FINISHED'}

    def start_hold(self, context, event):
        window = context.window.as_pointer()
        hold = _HOLDS.get(window)
        if hold is not None and hold.scene == context.scene:
            hold.press(event.type, context.area.ui_type == 'UV')
            return {'FINISHED'}
        if hold is not None:
            hold.restore()
        self._window = window
        self._hold = _HOLDS[window] = HeldKeys(context.scene)
        self._hold.press(event.type, context.area.ui_type == 'UV')
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if (_HOLDS.get(self._window) is not self._hold or context.scene != self._hold.scene
                or event.type == 'WINDOW_DEACTIVATE'):
            self.cancel(context)
            return {'FINISHED', 'PASS_THROUGH'}
        if event.value == 'RELEASE':
            self._hold.release(event.type)
            if not self._hold.held:
                self.cancel(context)
                return {'FINISHED', 'PASS_THROUGH'}
        return {'PASS_THROUGH'}

    def cancel(self, context):
        self._hold.restore()
        if _HOLDS.get(self._window) is self._hold:
            del _HOLDS[self._window]

    def execute(self, context):
        return self.invoke(context, None)


class UVW_OT_pivot_point(bpy.types.Operator):
    """Maya D in component mode: hold D and click (or drag) to place the manipulator pivot, snapping to a vertex
    near the pointer; release D to keep it. A short tap of D puts the pivot back on the selection"""
    bl_idname = "uv_workbench.pivot_point"
    bl_label = "Edit Pivot (D)"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH' and context.area is not None and context.area.type == 'VIEW_3D'

    def invoke(self, context, event):
        import time
        self.started = time.monotonic()
        self.placed = False
        self.dragging = False
        self.area, self.region = context.area, context.region
        self.area.header_text_set("Pivot  ·  LMB click or drag to place it (snaps to vertices)  ·  "
                                  "release D to keep it  ·  tap D to reset to the selection")
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def place(self, context, event):
        from bpy_extras.view3d_utils import (location_3d_to_region_2d, region_2d_to_origin_3d,
                                             region_2d_to_vector_3d)
        from mathutils import Vector
        region = next((r for r in self.area.regions if r.type == 'WINDOW'), None)
        if region is None:
            return
        rv3d = self.area.spaces.active.region_3d
        mouse = Vector((event.mouse_x - region.x, event.mouse_y - region.y))
        origin = region_2d_to_origin_3d(region, rv3d, mouse)
        direction = region_2d_to_vector_3d(region, rv3d, mouse)
        graph = context.evaluated_depsgraph_get()
        hit, location, _normal, index, obj, _matrix = context.scene.ray_cast(graph, origin, direction)
        point = location if hit else None
        # Snap to the nearest vertex of the hit face (Maya snaps the pivot to components).
        if hit and obj is not None and obj.mode == 'EDIT' and obj.type == 'MESH':
            import bmesh
            bm = bmesh.from_edit_mesh(obj.data)
            bm.faces.ensure_lookup_table()
            if index < len(bm.faces):
                radius = 14 * (context.preferences.system.ui_scale or 1.0)
                best = None
                for v in bm.faces[index].verts:
                    world = obj.matrix_world @ v.co
                    screen = location_3d_to_region_2d(region, rv3d, world)
                    if screen is not None and (screen - mouse).length <= radius:
                        if best is None or (screen - mouse).length < best[0]:
                            best = ((screen - mouse).length, world)
                if best is not None:
                    point = best[1]
        if point is None:
            return
        context.scene.cursor.location = point
        context.tool_settings.transform_pivot_point = 'CURSOR'
        self.placed = True
        self.area.tag_redraw()

    def finish(self, context):
        try:
            self.area.header_text_set(None)
            self.area.tag_redraw()
        except ReferenceError:
            pass

    def modal(self, context, event):
        import time
        if event.type == 'LEFTMOUSE':
            if event.value == 'PRESS':
                self.dragging = True
                self.place(context, event)
            elif event.value == 'RELEASE':
                self.dragging = False
            return {'RUNNING_MODAL'}
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            if self.dragging:
                self.place(context, event)
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        if event.type == 'D' and event.value == 'RELEASE':
            if not self.placed and time.monotonic() - self.started < .3:
                context.tool_settings.transform_pivot_point = 'MEDIAN_POINT'  # tap: back on the selection
            if self.placed:
                bpy.ops.ed.undo_push(message="Edit Pivot")
            self.finish(context)
            return {'FINISHED'}
        if event.type == 'D':
            return {'RUNNING_MODAL'}  # key repeat while held
        if event.type in {'ESC', 'WINDOW_DEACTIVATE'}:
            self.finish(context)
            return {'CANCELLED'}
        return {'PASS_THROUGH'}

    def cancel(self, context):
        self.finish(context)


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
        for key in SNAP_KEYS:
            bind(items, keymap, key, action='HOLD')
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
        bind(items, keymap, 'D', action='HOLD')
        # Duplicate, maximize, playback, manipulator size, modeling tools
        bind(items, keymap, 'SPACE', op='screen.screen_full_area')
        bind(items, keymap, 'V', op='screen.animation_play', alt=True)
        # Emulate Numpad turns the top-row - and = into Numpad - / + before key maps see them.
        for key in ('MINUS',) + (('NUMPAD_MINUS',) if numpad else ()):
            bind(items, keymap, key, action='GIZMO_DOWN')
        for key in ('EQUAL',) + (('NUMPAD_PLUS',) if numpad else ()):
            bind(items, keymap, key, action='GIZMO_UP')
        bind(items, keymap, 'A', op='uv_workbench.marking_action',
             props={'action': 'PROPERTIES', 'mode': 'OBJECT', 'from_hotkey': True}, ctrl=True)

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
    bind(items, mesh, 'X', op='uv_workbench.multi_cut', ctrl=True, shift=True)
    bind(items, mesh, 'H', op='mesh.hide', props={'unselected': False}, ctrl=True)
    bind(items, mesh, 'H', op='mesh.hide', props={'unselected': True}, alt=True)
    bind(items, mesh, 'H', op='mesh.reveal', props={'select': False}, shift=True)
    bind(items, mesh, 'H', op='mesh.reveal', props={'select': False}, ctrl=True, shift=True)
    bind(items, mesh, 'H', op='mesh.reveal', props={'select': False}, ctrl=True, alt=True)
    bind(items, mesh, 'PERIOD', op='mesh.select_more', shift=True)
    bind(items, mesh, 'COMMA', op='mesh.select_less', shift=True)
    bind(items, mesh, 'PERIOD', action='GROW_LOOP', ctrl=True, shift=True)
    bind(items, mesh, 'COMMA', action='SHRINK_LOOP', ctrl=True, shift=True)
    # Double-click: faces → whole piece of a combined mesh, edges/vertices → loop (Maya).
    bind(items, mesh, 'LEFTMOUSE', 'DOUBLE_CLICK', action='DOUBLE_CLICK')
    bind(items, mesh, 'LEFTMOUSE', 'DOUBLE_CLICK', action='DOUBLE_CLICK_ADD', shift=True)
    # L / Shift+L: the piece under the pointer, without stopping at seams; Ctrl+L grows the selection to pieces.
    bind(items, mesh, 'L', action='PIECE_ADD')
    bind(items, mesh, 'L', action='PIECE_REMOVE', shift=True)
    bind(items, mesh, 'L', action='PIECES', ctrl=True)

    # UV Editor: Maya UV Editor keys
    bind(items, uv, 'PERIOD', op='uv.select_more', shift=True)
    bind(items, uv, 'COMMA', op='uv.select_less', shift=True)
    bind(items, uv, 'L', op='uv_workbench.command', props={'action': 'LAYOUT'}, ctrl=True)
    bind(items, uv, 'X', op='uv_workbench.command', props={'action': 'SHELL'}, ctrl=True, shift=True)
    bind(items, uv, 'HOME', op='uv_workbench.frame', props={'operation': 'ALL'})


classes = (UVW_OT_maya_key, UVW_OT_pivot_point)

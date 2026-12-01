"""Maya drag (paint) selection: hold Tab and click-drag over components.

Maya 2026: "Click-drag components to paint a selection (Tab)". While Tab is held the selection style
is Drag: a plain stroke starts a new selection, Shift flips each component once per stroke, Ctrl removes,
and Ctrl+Shift adds. A short Tab tap with no stroke toggles Blender's Edit Mode.
Painting uses Blender's own circle select along the stroke (C code, respects occlusion and X-Ray).
"""

import time
from math import cos, pi, sin

import bmesh
import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from collections import defaultdict

from . import viewport_shells
from .interaction import NATIVE_FACE_LIMIT, hit_items, screen_cache, visible_faces
from .topology import meshes, selection_mode

TAP_SECONDS = 0.3


def modified_tab_binding(context, event):
    # Native shortcuts usually run on PRESS. Defer the configured operator until
    # release so a modified Tab followed by LMB can still start a paint stroke.
    if context.area.ui_type == 'UV':
        names = ('UV Editor', 'Image', 'Image Generic')
    else:
        mode = 'Mesh' if context.mode == 'EDIT_MESH' else 'Object Mode'
        names = (mode, 'Object Non-modal', '3D View', '3D View Generic')
    keymaps = context.window_manager.keyconfigs.user.keymaps
    for name in names:
        keymap = keymaps.get(name)
        if keymap is None:
            continue
        for item in keymap.keymap_items:
            if (not item.active or item.type != 'TAB' or item.value not in {'PRESS', 'CLICK'}
                    or item.idname == "uv_workbench.paint_select" or item.key_modifier != 'NONE'):
                continue
            if not item.any and any(getattr(item, mod) not in {-1, getattr(event, mod)}
                                    for mod in ('shift', 'ctrl', 'alt', 'oskey', 'hyper')):
                continue
            group, op = item.idname.split('.')
            operator = getattr(getattr(bpy.ops, group), op)
            if operator.poll():
                properties = item.properties
                return operator, {key: getattr(properties, key) for key in properties.keys()} if properties else {}
    return None


def radius_px(context):
    scale = (context.preferences.system.ui_scale or 1.0) if context.preferences else 1.0
    return max(2, int(context.scene.uv_workbench.paint_select_radius * scale))


class UVW_OT_paint_select(bpy.types.Operator):
    """Hold Tab and drag to paint a selection (Maya Drag select). Shift toggles, Ctrl removes, Ctrl+Shift adds.
    A short tap toggles Edit Mode like Blender"""
    bl_idname = "uv_workbench.paint_select"
    bl_label = "Paint Select (Tab)"
    # UNDO groups every circle-select call of the hold into one step; MODAL_PRIORITY sees LMB first.
    bl_options = {'UNDO', 'MODAL_PRIORITY'}

    @classmethod
    def poll(cls, context):
        settings = getattr(context.scene, "uv_workbench", None)
        if settings is None or not settings.navigation_hotkeys or not context.area:
            return False
        if context.area.type == 'VIEW_3D':
            return context.mode in {'EDIT_MESH', 'OBJECT'}
        return context.area.ui_type == 'UV' and context.mode == 'EDIT_MESH'

    def invoke(self, context, event):
        if event.is_repeat:
            return {'CANCELLED'}
        self.modified_tap = None
        if event.shift or event.ctrl:
            self.modified_tap = modified_tab_binding(context, event)
            if self.modified_tap is None:
                return {'PASS_THROUGH'}
        self.area, self.region = context.area, context.region
        self.uv = context.area.ui_type == 'UV'
        self.key = event.type
        self.started = time.monotonic()
        self.stroked = False
        self.stroke = None
        self.point = Vector((event.mouse_region_x, event.mouse_region_y))
        self.last = None
        space = bpy.types.SpaceImageEditor if self.uv else bpy.types.SpaceView3D
        self._space = space
        self._handle = space.draw_handler_add(self.draw_brush, (), 'WINDOW', 'POST_PIXEL')
        context.window_manager.modal_handler_add(self)
        self.region.tag_redraw()
        return {'RUNNING_MODAL'}

    # -- drawing ------------------------------------------------------------
    def draw_brush(self):
        if bpy.context.region != self.region or self.point is None:
            return
        r = radius_px(bpy.context)
        ring = [(self.point.x + r * cos(i * pi / 16), self.point.y + r * sin(i * pi / 16)) for i in range(33)]
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        depth = gpu.state.depth_test_get()
        gpu.state.depth_test_set('NONE')
        gpu.state.blend_set('ALPHA')
        shader.bind()
        color = {'SUB': (1.0, .45, .35, .9), 'TOGGLE': (.85, .6, 1.0, .9)}.get(self.stroke, (.55, .83, 1.0, .9))
        shader.uniform_float("color", color)
        batch_for_shader(shader, 'LINE_STRIP', {'pos': ring}).draw(shader)
        gpu.state.blend_set('NONE')
        gpu.state.depth_test_set(depth)

    # -- painting -----------------------------------------------------------
    def circle(self, context, point, mode):
        if self.uv:
            return self.uv_paint(context, point, mode)
        with context.temp_override(area=self.area, region=self.region):
            if mode != 'TOGGLE':
                bpy.ops.view3d.select_circle(x=int(point.x), y=int(point.y), radius=radius_px(context),
                                             wait_for_input=False, mode=mode)
                return
            # Toggle: find what the brush covers with Blender's own circle select on an empty selection, then
            # write "selected before the stroke XOR touched in this stroke" (each component flips once).
            if context.mode == 'EDIT_MESH':
                bpy.ops.mesh.select_all(action='DESELECT')
            else:
                bpy.ops.object.select_all(action='DESELECT')
            bpy.ops.view3d.select_circle(x=int(point.x), y=int(point.y), radius=radius_px(context),
                                         wait_for_input=False, mode='ADD')
            self.toggle_write(context)

    def selection_state(self, context):
        """Selected components of the current select mode (per mesh), or the selected objects."""
        if context.mode != 'EDIT_MESH':
            return {None: {o.name for o in context.selected_objects}}
        vert, edge, _face = context.tool_settings.mesh_select_mode
        state = {}
        for obj in context.objects_in_mode_unique_data:
            bm = bmesh.from_edit_mesh(obj.data)
            seq = bm.verts if vert else bm.edges if edge else bm.faces
            seq.index_update()
            state[obj.name] = {e.index for e in seq if e.select}
        return state

    def toggle_write(self, context):
        touched = self.selection_state(context)
        for key, items in touched.items():
            self.touched.setdefault(key, set()).update(items)
        if context.mode != 'EDIT_MESH':
            wanted = self.prior_state.get(None, set()) ^ self.touched.get(None, set())
            for obj in context.view_layer.objects:
                if obj.visible_get():
                    obj.select_set(obj.name in wanted)
            return
        vert, edge, _face = context.tool_settings.mesh_select_mode
        for obj in context.objects_in_mode_unique_data:
            bm = bmesh.from_edit_mesh(obj.data)
            seq = bm.verts if vert else bm.edges if edge else bm.faces
            seq.index_update()
            wanted = self.prior_state.get(obj.name, set()) ^ self.touched.get(obj.name, set())
            for elem in (bm.verts, bm.edges, bm.faces):
                for e in elem:
                    e.select = False
            for e in seq:
                if e.index in wanted and not e.hide:
                    e.select_set(True)
            bm.select_flush_mode()
            bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)

    def uv_paint(self, context, point, mode):
        # uv.select_circle crashes Blender 5.3 when called from a script, so the UV Editor brush uses the
        # Workbench hit test (as the UV Toolkit Drag mode does) or, on very large meshes, native point picks.
        if self.cache is None:
            location = self.region.view2d.region_to_view(*point)
            with context.temp_override(area=self.area, region=self.region):
                bpy.ops.uv.select(extend=mode == 'ADD', deselect=mode == 'SUB', location=location)
            return
        constraint = context.scene.uv_workbench.selection_constraint
        for _, mesh, item in hit_items(self.cache, self.uv_mode, point, radius_px(context), constraint, all_hits=True):
            self.painted[mesh].add(item)

    def write_uv_selection(self, context, mode):
        s = context.scene.uv_workbench
        for mesh in self.uv_data:
            prior = self.prior[mesh]
            painted = mesh.extend_constraint(self.uv_mode, self.painted[mesh], s.selection_constraint)
            painted = mesh.mirror_items(self.uv_mode, painted, s)
            if mode == 'TOGGLE':
                selection = prior ^ painted
            elif mode == 'SUB':
                selection = prior - painted
            else:
                selection = prior | painted
            mesh.write_selection(self.uv_mode, selection)

    def paint_to(self, context, point):
        mode = self.stroke if self.stroke in {'SUB', 'TOGGLE'} else 'ADD'
        step = max(2.0, radius_px(context) * .5)
        start = self.last if self.last is not None else point
        count = max(1, int((point - start).length / step))
        for i in range(1, count + 1):
            self.circle(context, start.lerp(point, i / count), mode)
        if self.uv and self.cache is not None:
            self.write_uv_selection(context, mode)
        self.last = point.copy()

    def begin_stroke(self, context, event):
        self.stroked = True
        # Maya selection modifiers: Shift toggles, Ctrl removes, Ctrl+Shift adds.
        self.stroke = ('ADD' if event.shift else 'SUB') if event.ctrl else 'TOGGLE' if event.shift else 'SET'
        self.shell_before = None
        self.touched = {}
        if not self.uv and self.stroke == 'TOGGLE':
            self.prior_state = self.selection_state(context)
        if (not self.uv and context.mode == 'EDIT_MESH' and viewport_shells.enabled(context)
                and self.stroke in {'SUB', 'TOGGLE'}):
            self.shell_before = {}
            for obj in viewport_shells.editable(context):
                bm = bmesh.from_edit_mesh(obj.data)
                bm.faces.index_update()
                self.shell_before[obj.name] = {f.index for f in bm.faces if f.select}
        if self.uv:
            with context.temp_override(area=self.area, region=self.region):
                # The native click operator cannot track which UV items already flipped during the stroke.
                large = self.stroke != 'TOGGLE' and visible_faces(context) > NATIVE_FACE_LIMIT
                if self.stroke == 'SET':
                    bpy.ops.uv.select_all(action='DESELECT')
                self.uv_mode = selection_mode(context)
                self.uv_data = [] if large else meshes(context)
                self.cache = None if large else screen_cache(self.uv_data, self.region)
                self.prior = {m: m.selected(self.uv_mode) for m in self.uv_data}
                self.painted = defaultdict(set)
        elif self.stroke == 'SET':
            with context.temp_override(area=self.area, region=self.region):
                if context.mode == 'EDIT_MESH':
                    bpy.ops.mesh.select_all(action='DESELECT')
                else:
                    bpy.ops.object.select_all(action='DESELECT')
        self.last = None
        self.paint_to(context, self.point)

    def end_stroke(self, context):
        if not self.uv and context.mode == 'EDIT_MESH' and viewport_shells.enabled(context):
            self.whole_shells(context)
        self.stroke = None
        self.last = None

    def whole_shells(self, context):
        """In UV Shell mode a stroke picks or drops whole UV islands, like Maya."""
        if self.stroke == 'TOGGLE':
            return self.toggle_shells(context)
        if self.stroke != 'SUB':
            with context.temp_override(area=self.area, region=self.region):
                bpy.ops.mesh.select_linked(delimit={'UV'})
            return
        for obj in viewport_shells.editable(context):
            bm = bmesh.from_edit_mesh(obj.data)
            layer = bm.loops.layers.uv.active
            before = (self.shell_before or {}).get(obj.name, set())
            if not before or layer is None:
                continue
            bm.faces.index_update()
            bm.faces.ensure_lookup_table()
            dropped, seen = [], set()
            for index in before:
                if not 0 <= index < len(bm.faces):
                    continue
                face = bm.faces[index]
                if not face.select and face not in seen:
                    island = viewport_shells.island_faces(face, layer)
                    seen |= island
                    dropped.append(island)
            for island in dropped:
                for face in island:
                    face.select_set(False)
            viewport_shells.commit(obj, bm)

    def toggle_shells(self, context):
        """Shift stroke in UV Shell mode: every island the brush touched flips as a whole."""
        for obj in viewport_shells.editable(context):
            bm = bmesh.from_edit_mesh(obj.data)
            layer = bm.loops.layers.uv.active
            if layer is None:
                continue
            bm.faces.index_update()
            bm.faces.ensure_lookup_table()
            before = (self.shell_before or {}).get(obj.name, set())
            touched = self.touched.get(obj.name, set())
            seen = set()
            for index in touched:
                if index >= len(bm.faces):
                    continue
                face = bm.faces[index]
                if face in seen:
                    continue
                island = viewport_shells.island_faces(face, layer)
                seen |= island
                was = all(f.index in before for f in island)
                for f in island:
                    f.select_set(not was)
            viewport_shells.commit(obj, bm)

    # -- events -------------------------------------------------------------
    def finish(self, context):
        if self._handle is not None:
            self._space.draw_handler_remove(self._handle, 'WINDOW')
            self._handle = None
        try:
            self.region.tag_redraw()
        except ReferenceError:
            pass

    def modal(self, context, event):
        if event.type in {'WINDOW_DEACTIVATE', 'ESC'}:
            if self.stroke:
                self.end_stroke(context)
            self.finish(context)
            return {'FINISHED'}
        if event.type == self.key:
            if event.value == 'RELEASE':
                if self.stroke:
                    self.end_stroke(context)
                self.finish(context)
                if not self.stroked and time.monotonic() - self.started < TAP_SECONDS:
                    # A tap keeps Blender's Tab: toggle Edit Mode.
                    with context.temp_override(area=self.area, region=self.region):
                        if self.modified_tap:
                            operator, properties = self.modified_tap
                            if operator.poll():
                                operator('INVOKE_DEFAULT', **properties)
                        elif bpy.ops.object.editmode_toggle.poll():
                            bpy.ops.object.editmode_toggle()
                return {'FINISHED'}
            return {'RUNNING_MODAL'}  # key repeat while held
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            self.point = Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))
            if self.stroke:
                self.paint_to(context, self.point)
            self.region.tag_redraw()
            return {'RUNNING_MODAL'} if self.stroke else {'PASS_THROUGH'}
        if event.type == 'LEFTMOUSE':
            self.point = Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))
            if event.value == 'PRESS':
                self.begin_stroke(context, event)
            elif event.value == 'RELEASE' and self.stroke:
                self.end_stroke(context)
            self.region.tag_redraw()
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}

    def cancel(self, context):
        self.finish(context)


classes = (UVW_OT_paint_select,)


def register_keymaps(config, items):
    """Tab in Edit Mode, Object Mode and the UV Editor (a tap still toggles Edit Mode in the 3D View)."""
    for name, space in (("Mesh", 'EMPTY'), ("Object Mode", 'EMPTY'), ("UV Editor", 'EMPTY')):
        keymap = config.keymaps.new(name=name, space_type=space)
        for modifiers in ({}, {"shift": True}, {"ctrl": True}, {"ctrl": True, "shift": True}):
            item = keymap.keymap_items.new("uv_workbench.paint_select", 'TAB', 'PRESS', head=True, **modifiers)
            items.append((keymap, item))

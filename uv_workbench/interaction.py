"""UV Editor mouse selection, paint tools and lattice deformation."""

from collections import defaultdict
from math import atan2, degrees, floor

import bmesh
import bpy
import gpu
from bpy.props import StringProperty
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import command, edit
from .topology import edit_objects, meshes, midpoint, selection_mode, window_region


def segment_distance(point, a, b):
    edge = b - a
    t = max(0.0, min(1.0, (point - a).dot(edge) / edge.length_squared)) if edge.length_squared else 0.0
    return (point - a - edge * t).length


def polygon_contains(point, points):
    x, y = point
    inside = False
    a = points[-1]
    for b in points:
        if (a.y > y) != (b.y > y) and x < (b.x - a.x) * (y - a.y) / (b.y - a.y) + a.x:
            inside = not inside
        a = b
    return inside


def in_box(point, box):
    return all(lo <= point[i] <= hi for i, (lo, hi) in enumerate(box))


def mouse_point(region, event):
    return Vector((event.mouse_x - region.x, event.mouse_y - region.y))


def screen_cache(data, region):
    ui = region.view2d
    origin = Vector(ui.view_to_region(0, 0, clip=False))
    delta = Vector(ui.view_to_region(1, 1, clip=False)) - origin
    return {m: {n: Vector((co.x * delta.x, co.y * delta.y)) + origin
                for n in m.nodes if (co := m.coords(n)) is not None} for m in data}


def hit_items(cache, mode, point, radius, constraint='OFF', all_hits=False):
    hits = []
    for mesh, by_node in cache.items():
        for item in mesh.items(mode):
            points = [by_node[n] for n in mesh.item_nodes(mode, item)]
            if mode == 'EDGE':
                distance = segment_distance(point, *points)
            elif mode == 'FACE':
                distance = 0 if polygon_contains(point, points) else min(
                    segment_distance(point, a, b) for a, b in zip(points, points[1:] + points[:1]))
            elif mode == 'ISLAND':
                xs = [p.x for p in points]
                ys = [p.y for p in points]
                if not (min(xs) - radius <= point.x <= max(xs) + radius
                        and min(ys) - radius <= point.y <= max(ys) + radius):
                    continue
                if any(polygon_contains(point, [by_node[mesh.node[l]] for l in f.loops])
                       for f in mesh.islands[item][0]):
                    distance = 0
                else:
                    distance = min(segment_distance(point, by_node[a], by_node[b])
                                   for face in mesh.islands[item][0] for a, b in mesh.face_edges[face])
            else:
                distance = min((point - co).length for co in points)
            if distance <= radius:
                if constraint in {'BACK', 'FRONT', 'GEOMETRY', 'TEXTURE'} and not mesh.extend_constraint(
                        mode, {item}, constraint):
                    continue
                hits.append((distance, mesh, item))
    return sorted(hits, key=lambda hit: hit[0]) if all_hits else sorted(hits, key=lambda hit: hit[0])[:1]


def rectangle_crosses(a, b, box):
    if in_box(a, box) or in_box(b, box):
        return True
    delta = b - a
    lo, hi = 0.0, 1.0
    for i, (minimum, maximum) in enumerate(box):
        if abs(delta[i]) < 1e-10:
            if not minimum <= a[i] <= maximum:
                return False
            continue
        x, y = sorted(((minimum - a[i]) / delta[i], (maximum - a[i]) / delta[i]))
        lo, hi = max(lo, x), min(hi, y)
    return lo <= hi


def select_box(cache, mode, start, end):
    box = edit.bounds((start, end))
    found = defaultdict(set)
    for m, points in cache.items():
        for item in m.items(mode):
            if any(in_box(points[n], box) for n in m.item_nodes(mode, item)):
                found[m].add(item)
            elif mode == 'EDGE' and rectangle_crosses(points[item[0]], points[item[1]], box):
                found[m].add(item)
            elif mode == 'FACE' and (polygon_contains((start + end) / 2, [points[m.node[l]] for l in item.loops])
                                     or any(rectangle_crosses(points[a], points[b], box) for a, b in m.face_edges[item])):
                found[m].add(item)
    return found


# Above this many visible faces the per-click Python topology costs seconds, so clicks and marquees
# use Blender's native UV selection with the same Maya modifiers (Shift adds, Ctrl removes).
NATIVE_FACE_LIMIT = 30000


def visible_faces(context):
    import bmesh
    total = 0
    sync = context.tool_settings.use_uv_select_sync
    for obj in context.objects_in_mode_unique_data:
        if obj.type == 'MESH':
            total += len(bmesh.from_edit_mesh(obj.data).faces) if sync else obj.data.total_face_sel
    return total


_ACTIVE_TOOLS = []


def _select_operation(event, paint=False):
    """Maya selection modifiers: Ctrl+Shift adds, Ctrl removes, Shift toggles."""
    if event.ctrl and event.shift:
        return 'ADD'
    if event.ctrl:
        return 'REMOVE'
    if event.shift:
        return 'TOGGLE'
    return 'ADD' if paint else 'REPLACE'


class UVW_OT_mouse_select(bpy.types.Operator):
    bl_idname = "uv_workbench.mouse_select"
    bl_label = "UV Workbench Select"
    bl_options = {'UNDO', 'INTERNAL'}
    button: StringProperty(default='LEFTMOUSE', options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(command.edit_poll(context) and context.region and context.region.type == 'WINDOW'
                    and context.area.ui_type == 'UV' and context.scene.uv_workbench.interaction
                    and not context.scene.uv_workbench.uv_corner_mode)

    def invoke(self, context, event):
        s = context.scene.uv_workbench
        if self.button == 'MIDDLEMOUSE' and s.mouse_mode != 'TWEAK':
            return {'PASS_THROUGH'}
        if context.window_manager.uv_workbench_tool_running:
            return {'PASS_THROUGH'}
        self.area = context.area
        self.region = context.region
        self.handle = None
        # Blender's uv.select_box has no XOR mode, so Shift (toggle) always takes the add-on's own path.
        self.native = (s.selection_constraint == 'OFF' and s.symmetry == 'OFF'
                       and _select_operation(event) != 'TOGGLE'
                       and visible_faces(context) > NATIVE_FACE_LIMIT)
        if self.native:
            if self.button == 'MIDDLEMOUSE' or s.mouse_mode == 'DRAG':
                return {'PASS_THROUGH'}
            self.start = self.end = mouse_point(self.region, event)
            self.paint = self.tweak = False
            self.operation = _select_operation(event)
            self.handle = bpy.types.SpaceImageEditor.draw_handler_add(self.draw_overlay, (), 'WINDOW', 'POST_PIXEL')
            _ACTIVE_TOOLS.append(self)
            context.window_manager.modal_handler_add(self)
            return {'RUNNING_MODAL'}
        self.data = meshes(context)
        if not self.data:
            return {'PASS_THROUGH'}
        self.mode = selection_mode(context)
        self.start = mouse_point(self.region, event)
        self.end = self.start
        self.cache = screen_cache(self.data, self.region)
        self.prior = {m: m.selected(self.mode) for m in self.data}
        self.paint = s.mouse_mode == 'DRAG'
        self.tweak = self.button == 'MIDDLEMOUSE'
        self.operation = _select_operation(event, paint=self.paint)
        self.painted = defaultdict(set)
        if self.tweak:
            hits = hit_items(self.cache, self.mode, self.start, 12, s.selection_constraint)
            if not hits:
                return {'PASS_THROUGH'}
            _, m, picked = hits[0]
            if picked not in self.prior[m]:
                self.update_selection(context, {m: {picked}})
            self.original = {m: {n: m.coords(n) for n in m.nodes} for m in self.data}
            self.transform_data = [m for m in self.data if m.chosen_nodes(self.mode)]
            self.center = edit.pivot(context, [m.coords(n) for m in self.transform_data for n in m.chosen_nodes(self.mode)])
        else:
            self.handle = bpy.types.SpaceImageEditor.draw_handler_add(self.draw_overlay, (), 'WINDOW', 'POST_PIXEL')
            if self.paint:
                self.paint_at(context, self.start)
        _ACTIVE_TOOLS.append(self)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def draw_overlay(self):
        if self.paint or (self.end - self.start).length < 5:
            return
        if bpy.context.region != self.region:
            return
        a, b = self.start, self.end
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        batch = batch_for_shader(shader, 'LINE_STRIP',
                                 {'pos': [a, (a.x, b.y), b, (b.x, a.y), a]})
        depth = gpu.state.depth_test_get()
        gpu.state.depth_test_set('NONE')
        try:
            shader.bind()
            shader.uniform_float("color", (.55, .83, 1.0, 1.0))
            batch.draw(shader)
        finally:
            gpu.state.depth_test_set(depth)

    def update_selection(self, context, picked):
        s = context.scene.uv_workbench
        for m in self.data:
            current = m.extend_constraint(self.mode, picked.get(m, set()), s.selection_constraint)
            current = m.mirror_items(self.mode, current, s)
            if self.operation == 'REPLACE':
                result = current
            elif self.operation == 'ADD':
                result = self.prior[m] | current
            elif self.operation == 'TOGGLE':
                result = self.prior[m] ^ current
            else:
                result = self.prior[m] - current
            m.write_selection(self.mode, result)
        for m, items in picked.items():
            for item in sorted(items, key=lambda i: min(m.item_nodes(self.mode, i))):
                if self.operation != 'REMOVE':
                    command.touch(context, m, self.mode, item)

    def paint_at(self, context, point):
        for _, m, item in hit_items(self.cache, self.mode, point, context.scene.uv_workbench.brush_radius,
                                    context.scene.uv_workbench.selection_constraint, all_hits=True):
            self.painted[m].add(item)
        self.update_selection(context, self.painted)

    def native_select(self, point):
        if (point - self.start).length < 5:
            location = self.region.view2d.region_to_view(*point)
            bpy.ops.uv.select(extend=self.operation in {'ADD', 'TOGGLE'},
                              deselect=self.operation == 'REMOVE',
                              toggle=self.operation == 'TOGGLE',
                              deselect_all=self.operation == 'REPLACE', location=location)
        else:
            x0, x1 = sorted((int(self.start.x), int(point.x)))
            y0, y1 = sorted((int(self.start.y), int(point.y)))
            bpy.ops.uv.select_box(xmin=x0, xmax=x1, ymin=y0, ymax=y1, wait_for_input=False,
                                  mode={'REPLACE': 'SET', 'ADD': 'ADD', 'REMOVE': 'SUB'}[self.operation])

    def finish(self, context, cancelled=False):
        if self in _ACTIVE_TOOLS:
            _ACTIVE_TOOLS.remove(self)
        if getattr(self, "handle", None) is not None:
            bpy.types.SpaceImageEditor.draw_handler_remove(self.handle, 'WINDOW')
            self.handle = None
        if not getattr(self, "native", False):
            try:
                if self.tweak and cancelled:
                    for m, nodes in self.original.items():
                        for n, co in nodes.items():
                            m.set_coords(n, co, pins=False)
                if cancelled:
                    for m, items in self.prior.items():
                        m.write_selection(self.mode, items)
            except ReferenceError:
                pass
        try:
            area = context.area if context is not None and context.area else getattr(self, "area", None)
            if area is not None:
                area.tag_redraw()
        except ReferenceError:
            pass
        return {'CANCELLED'} if cancelled else {'FINISHED'}

    def cancel(self, context):
        self.finish(context, True)

    def modal(self, context, event):
        if event.type == 'ESC':
            return self.finish(context, True)
        if event.type == 'MOUSEMOVE':
            point = mouse_point(self.region, event)
            if self.paint:
                samples = max(1, int((point - self.end).length / max(4, context.scene.uv_workbench.brush_radius / 2)))
                for i in range(1, samples + 1):
                    self.paint_at(context, self.end.lerp(point, i / samples))
            self.end = point
            if self.tweak:
                for m, nodes in self.original.items():
                    for n, co in nodes.items():
                        m.set_coords(n, co, pins=False)
                ui = self.region.view2d
                a, b = (Vector(ui.region_to_view(*p)) for p in (self.start, point))
                delta = b - a
                settings = context.scene.uv_workbench
                if settings.tweak == 'ROTATE':
                    delta.x = degrees(atan2((a - self.center).cross(b - self.center),
                                            (a - self.center).dot(b - self.center)))
                elif settings.tweak == 'SCALE':
                    delta.x = delta.y = (b - self.center).length / max(.000001, (a - self.center).length)
                edit.transform(context, self.transform_data, self.mode, settings.tweak, *delta, center=self.center)
            context.area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == self.button and event.value == 'RELEASE' and self.native:
            try:
                self.native_select(mouse_point(self.region, event))
            finally:
                result = self.finish(context)
            return result
        if event.type == self.button and event.value == 'RELEASE':
            if not self.paint and not self.tweak:
                point = mouse_point(self.region, event)
                if (point - self.start).length < 5:
                    found = defaultdict(set)
                    for _, m, item in hit_items(self.cache, self.mode, point, 12,
                                                context.scene.uv_workbench.selection_constraint):
                        found[m].add(item)
                else:
                    found = select_box(self.cache, self.mode, self.start, point)
                if self.operation == 'REPLACE':
                    command.clear_order(context)
                self.update_selection(context, found)
            return self.finish(context)
        if event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM'}:
            return {'PASS_THROUGH'}
        return {'RUNNING_MODAL'}


_POINT_EDITS = {}
_ANCHOR_CURSORS = {}
_ANCHOR_BEFORE_UNDO = {}


def anchor_state(scene):
    s = scene.uv_workbench
    return s.custom_anchor_active, s.pivot_manual, tuple(s.pivot_uv)


def remember_anchor_cursor(context):
    # Screen settings aren't stored in Blender's undo snapshots.
    handlers = bpy.app.handlers
    if sync_anchor_cursors not in handlers.undo_post:
        _ANCHOR_CURSORS.clear()
        _ANCHOR_BEFORE_UNDO.clear()
        for callbacks, callback in anchor_undo_handlers():
            callbacks.append(callback)
    space = context.space_data
    cursors = _ANCHOR_CURSORS.setdefault(context.scene.session_uid, {})
    cursors.setdefault(space.as_pointer(), (space, tuple(space.cursor_location), space.pivot_point))


def capture_anchor_before_undo(scene):
    if scene.session_uid in _ANCHOR_CURSORS:
        _ANCHOR_BEFORE_UNDO[scene.session_uid] = anchor_state(scene)


def sync_anchor_cursors(scene):
    before = _ANCHOR_BEFORE_UNDO.pop(scene.session_uid, None)
    if before is None:
        return
    after = anchor_state(scene)
    if before == after or not (before[0] or after[0]):
        return
    cursors = _ANCHOR_CURSORS[scene.session_uid]
    _, manual, point = after
    for key, (space, cursor, pivot) in tuple(cursors.items()):
        try:
            space.cursor_location, space.pivot_point = (point, 'CURSOR') if manual else (cursor, pivot)
        except ReferenceError:
            del cursors[key]


def anchor_undo_handlers():
    handlers = bpy.app.handlers
    return ((handlers.undo_pre, capture_anchor_before_undo), (handlers.redo_pre, capture_anchor_before_undo),
            (handlers.undo_post, sync_anchor_cursors), (handlers.redo_post, sync_anchor_cursors))


def end_point_edits():
    for operator in tuple(_POINT_EDITS.values()):
        operator.cancel(bpy.context)
    for operator in tuple(_ACTIVE_TOOLS):
        try:
            operator.cancel(bpy.context)
        except (ReferenceError, AttributeError):
            pass
    _ACTIVE_TOOLS.clear()
    for callbacks, callback in anchor_undo_handlers():
        if callback in callbacks:
            callbacks.remove(callback)
    _ANCHOR_CURSORS.clear()
    _ANCHOR_BEFORE_UNDO.clear()


def moving_origin(context):
    operator = _POINT_EDITS.get(context.window.as_pointer()) if context.window else None
    return operator is not None and operator.area == context.area and operator.target in {'ORIGIN', 'BOTH'}


def point_on_selection(context):
    settings = context.scene.uv_workbench
    if settings.custom_anchor_active:
        return tuple(settings.pivot_uv)
    if settings.pivot_source == 'AREA':
        anchor = settings.pivot_anchor if settings.pivot_anchor >= 0 else 4
        return tuple(edit.box_point(settings.pivot_box, (anchor % 3) / 2, (anchor // 3) / 2))

    def selected_uvs():
        sync = context.tool_settings.use_uv_select_sync
        for obj in edit_objects(context):
            bm = bmesh.from_edit_mesh(obj.data)
            layer = bm.loops.layers.uv.active
            if layer is None:
                continue
            synced_from_mesh = sync and not bm.uv_select_sync_valid
            for face in bm.faces:
                if face.hide or (not sync and not face.select):
                    continue
                for loop in face.loops:
                    selected = loop.vert.select if synced_from_mesh else loop.uv_select_vert
                    if selected:
                        yield loop[layer].uv

    low, high = [float('inf')] * 2, [float('-inf')] * 2
    for uv in selected_uvs():
        for i, value in enumerate(uv):
            low[i], high[i] = min(low[i], value), max(high[i], value)
    if low[0] == float('inf'):
        return tuple(settings.pivot_uv)
    anchor = settings.pivot_anchor if settings.pivot_anchor >= 0 else 4
    fractions = ((anchor % 3) / 2, (anchor // 3) / 2)
    return tuple(start + (end - start) * f for start, end, f in zip(low, high, fractions))


class UVW_OT_hold_point(bpy.types.Operator):
    bl_idname = "uv_workbench.hold_point"
    bl_label = "Hold D to Edit UV Point"
    bl_description = "Hold D, drag with the left mouse button, then release D to place the point"
    bl_options = {'INTERNAL', 'UNDO', 'MODAL_PRIORITY'}

    @classmethod
    def poll(cls, context):
        return bool(context.window and context.area and context.area.ui_type == 'UV'
                    and context.region and context.region.type == 'WINDOW'
                    and command.edit_poll(context) and context.scene.uv_workbench.navigation_hotkeys
                    and not context.window_manager.uv_workbench_tool_running)

    def invoke(self, context, event):
        self.area, self.region, self.scene, self.window = context.area, context.region, context.scene, context.window
        self.screen = self.window.screen
        self.manager = context.window_manager
        self.window_key = self.window.as_pointer()
        settings = self.scene.uv_workbench
        self.target = settings.d_point_target
        self.point = tuple(settings.origin_uv) if self.target == 'ORIGIN' else point_on_selection(context)
        self.dragging = self.changed = False
        self.scale = context.preferences.system.ui_scale or 1.0
        self.handle = bpy.types.SpaceImageEditor.draw_handler_add(self.draw_marker, (), 'WINDOW', 'POST_PIXEL')
        _POINT_EDITS[self.window_key] = self
        self.manager.uv_workbench_tool_running = True
        self.manager.modal_handler_add(self)
        name = {'ANCHOR': "Anchor Point", 'ORIGIN': "Origin"}.get(self.target, "Anchor Point + Origin")
        self.area.header_text_set(f"{name}  ·  Drag with LMB  ·  Release D to apply  ·  Esc to cancel")
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def draw_marker(self):
        if bpy.context.region != self.region:
            return
        x, y = self.region.view2d.view_to_region(*self.point, clip=False)
        radius = 10 * self.scale
        cross = ((x - radius, y), (x + radius, y), (x, y - radius), (x, y + radius))
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        batch = batch_for_shader(shader, 'LINES', {'pos': cross})
        depth = gpu.state.depth_test_get()
        gpu.state.depth_test_set('NONE')
        try:
            shader.bind()
            color = (1., .79, .13, 1.) if self.target == 'ORIGIN' else (.53, .84, 1., 1.)
            for width, rgba in ((4, (0., 0., 0., 1.)), (2, color)):
                gpu.state.line_width_set(width)
                shader.uniform_float('color', rgba)
                batch.draw(shader)
        finally:
            gpu.state.line_width_set(1)
            gpu.state.depth_test_set(depth)

    def modal(self, context, event):
        if (_POINT_EDITS.get(self.window_key) is not self or context.scene != self.scene
                or self.window.screen != self.screen or self.area not in self.screen.areas[:]
                or self.area.ui_type != 'UV'
                or context.mode != 'EDIT_MESH' or not self.scene.uv_workbench.navigation_hotkeys
                or event.type in {'WINDOW_DEACTIVATE', 'ESC'}):
            self.cancel(context)
            return {'CANCELLED'}
        if event.type == 'D':
            if event.value != 'RELEASE':
                return {'RUNNING_MODAL'}
            if self.changed:
                with context.temp_override(window=self.window, area=self.area, region=self.region):
                    if self.target != 'ORIGIN':
                        remember_anchor_cursor(context)
                        command.place_anchor(context, self.point)
                    if self.target != 'ANCHOR':
                        command.run(context, 'ORIGIN_SET', x=self.point[0], y=self.point[1])
                    # Ask Blender to capture the scene change with the operator's mesh undo step.
                    context.scene.update_tag()
            self.cancel(context)
            return {'FINISHED'} if self.changed else {'CANCELLED'}
        point = mouse_point(self.region, event)
        inside = 0 <= point.x < self.region.width and 0 <= point.y < self.region.height
        if inside and event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            # Blender routes modal events through the invoking region even over the sidebar.
            inside = not any(r.type != 'WINDOW' and r.width > 1 and r.height > 1
                             and r.x <= event.mouse_x < r.x + r.width and r.y <= event.mouse_y < r.y + r.height
                             for r in self.area.regions)
        if event.type == 'LEFTMOUSE':
            if event.value == 'PRESS' and inside:
                self.dragging = True
                self.update_point(point)
            elif event.value == 'RELEASE' and self.dragging:
                if inside:
                    self.update_point(point)
                self.dragging = False
            else:
                return {'PASS_THROUGH'}
            return {'RUNNING_MODAL'}
        if self.dragging and event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            if inside:
                self.update_point(point)
            return {'RUNNING_MODAL'}
        return {'PASS_THROUGH'}

    def update_point(self, point):
        self.point = self.region.view2d.region_to_view(*point)
        self.changed = True
        self.area.tag_redraw()

    def cancel(self, context):
        if _POINT_EDITS.get(self.window_key) is self:
            del _POINT_EDITS[self.window_key]
            self.manager.uv_workbench_tool_running = False
        if self.handle is not None:
            bpy.types.SpaceImageEditor.draw_handler_remove(self.handle, 'WINDOW')
            self.handle = None
        try:
            self.area.header_text_set(None)
            self.area.tag_redraw()
        except ReferenceError:
            pass


TOOL_NAMES = {
    'PIN': 'Pin Tool', 'CUT': 'Cut Tool', 'SEW': 'Sew Tool', 'GRAB': 'Grab',
    'PINCH': 'Pinch', 'SMEAR': 'Smear', 'MIRROR': 'Symmetrize',
    'OPTIMIZE': 'Optimize Tool', 'UNFOLD': 'Unfold Tool', 'LATTICE': 'Lattice', 'PIVOT': 'Edit Pivot',
}


class UVW_OT_tool(bpy.types.Operator):
    bl_idname = "uv_workbench.tool"
    bl_label = "UV Workbench Tool"
    bl_options = {'UNDO'}
    tool: StringProperty(options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(command.edit_poll(context) and context.area and context.area.ui_type == 'UV'
                    and not context.window_manager.uv_workbench_tool_running)

    @classmethod
    def description(cls, context, properties):
        return TOOL_NAMES.get(properties.tool, cls.bl_label) + " • Drag to apply, Enter to finish, Esc to cancel"

    def invoke(self, context, event):
        self.area = context.area
        self.region = window_region(context.area)
        self.data = meshes(context)
        if not self.data:
            return {'CANCELLED'}
        self.scope = {}
        self.original = {}
        s = context.scene.uv_workbench
        if self.tool == 'PIVOT':
            space = self.area.spaces.active
            self.saved_pivot = (s.pivot_manual, tuple(s.pivot_uv), s.pivot_anchor,
                                s.custom_anchor_active, tuple(s.custom_anchor_uv),
                                tuple(space.cursor_location), space.pivot_point)
            command.run(context, 'PIVOT_EDIT')
            space.cursor_location = s.pivot_uv
            space.pivot_point = 'CURSOR'
        mode = selection_mode(context)
        for m in (() if self.tool == 'PIVOT' else self.data):
            picked = m.chosen_nodes(mode)
            self.scope[m] = picked or set(m.nodes)
            self.original[m] = ({l: (l[m.layer].uv.copy(), l[m.layer].pin_uv) for f in m.all_faces for l in f.loops},
                                {e: e.seam for e in m.bm.edges})
        self.active_stroke = False
        self.point = None
        self.last = None
        self.handle_index = None
        self.seen_edges = set()
        self.sym_pairs = {}
        self.manager = context.window_manager
        self.cache = screen_cache(self.data, self.region)
        if self.tool == 'MIRROR':
            mapping = s.symmetry if s.symmetry != 'OFF' else s.sym_uv_axis
            self.sym_pairs = {m: m.symmetry_pairs(mapping, s.topo_axis, s.sym_center, s.sym_tolerance)
                              for m in self.data}
        if self.tool == 'LATTICE':
            selected = {m: m.chosen_nodes(mode) for m in self.data}
            coords = [m.coords(n) for m, nodes in selected.items() for n in nodes]
            if not coords:
                self.report({'WARNING'}, "Select UVs to enclose in the lattice")
                return {'CANCELLED'}
            self.scope = selected
            s = context.scene.uv_workbench
            self.lattice_shape = (s.lattice_u, s.lattice_v)
            self.box = edit.bounds(coords)
            self.lattice = [edit.box_point(self.box, u / (s.lattice_u - 1), v / (s.lattice_v - 1))
                            for v in range(s.lattice_v) for u in range(s.lattice_u)]
            self.base_lattice = [co.copy() for co in self.lattice]
        self.handle = bpy.types.SpaceImageEditor.draw_handler_add(self.draw_overlay, (), 'WINDOW', 'POST_PIXEL')
        _ACTIVE_TOOLS.append(self)
        self.manager.uv_workbench_tool_running = True
        self.manager.modal_handler_add(self)
        self.area.header_text_set(f"{TOOL_NAMES[self.tool]}  •  Drag in the UV Editor  •  Enter: finish  •  Esc: cancel")
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def draw_overlay(self):
        if bpy.context.region != self.region:
            return
        from math import cos, sin, tau
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        depth = gpu.state.depth_test_get()
        gpu.state.depth_test_set('NONE')
        try:
            shader.bind()
            shader.uniform_float("color", (.52, .83, 1., 1.))
            if self.tool == 'LATTICE':
                coords = [self.region.view2d.view_to_region(*co, clip=False) for co in self.lattice]
                u, v = self.lattice_shape
                for group in [[coords[j * u + i] for i in range(u)] for j in range(v)] + [
                        [coords[j * u + i] for j in range(v)] for i in range(u)]:
                    batch_for_shader(shader, 'LINE_STRIP', {'pos': group}).draw(shader)
                gpu.state.point_size_set(8)
                batch_for_shader(shader, 'POINTS', {'pos': coords}).draw(shader)
                gpu.state.point_size_set(1)
            elif self.tool == 'PIVOT':
                xy = Vector(self.region.view2d.view_to_region(*bpy.context.scene.uv_workbench.pivot_uv, clip=False))
                lines = [xy + Vector(v) for v in ((-12, 0), (12, 0), (0, -12), (0, 12))]
                batch_for_shader(shader, 'LINES', {'pos': lines}).draw(shader)
            elif self.point is not None:
                radius = bpy.context.scene.uv_workbench.brush_radius
                ring = [self.point + radius * Vector((cos(i * tau / 48), sin(i * tau / 48))) for i in range(49)]
                batch_for_shader(shader, 'LINE_STRIP', {'pos': ring}).draw(shader)
        except ReferenceError:
            pass
        finally:
            gpu.state.point_size_set(1)
            gpu.state.depth_test_set(depth)

    def redraw_lattice(self):
        u, v = self.lattice_shape
        offsets = [q - p for p, q in zip(self.base_lattice, self.lattice)]
        for m, nodes in self.scope.items():
            for n in nodes:
                loop = m.nodes[n][0]
                point = self.original[m][0][loop][0]
                x, y = [(point[i] - minimum) / max(.000001, maximum - minimum) * (d - 1)
                        for i, ((minimum, maximum), d) in enumerate(zip(self.box, (u, v)))]
                j, k = min(u - 2, max(0, floor(x))), min(v - 2, max(0, floor(y)))
                bottom = offsets[k * u + j].lerp(offsets[k * u + j + 1], x - j)
                top = offsets[(k + 1) * u + j].lerp(offsets[(k + 1) * u + j + 1], x - j)
                m.set_coords(n, point + bottom.lerp(top, y - k))
            m.flush()

    def stamp(self, context, point, previous, inverse):
        s = context.scene.uv_workbench
        if self.tool in {'CUT', 'SEW'}:
            hits = hit_items(self.cache, 'EDGE', point, min(15, s.brush_radius))
            for _, old, key in hits:
                edge = old.edges[key][0].edge
                if (old.obj, edge) in self.seen_edges:
                    continue
                self.seen_edges.add((old.obj, edge))
                if self.tool == 'CUT':
                    edit.cut(old, {edge})
                else:
                    edit.sew(old, {edge})
                old.flush()
                self.data = meshes(context)
                self.cache = screen_cache(self.data, self.region)
            return
        ui = self.region.view2d
        center = Vector(ui.region_to_view(*point))
        movement = center - Vector(ui.region_to_view(*previous))
        self.cache = screen_cache(self.data, self.region)
        for m, screen in self.cache.items():
            weights = {n: (1.0 - (screen[n] - point).length / s.brush_radius) * s.brush_strength
                       for n in self.scope[m] if (screen[n] - point).length < s.brush_radius}
            if self.tool == 'MIRROR':
                edit.symmetrize(m, weights.keys(), s, pairs=self.sym_pairs.get(m))
                m.flush()
                continue
            if not weights:
                continue
            before = {n: m.coords(n) for n in m.nodes}
            for n, weight in weights.items():
                if self.tool == 'PIN':
                    for l in m.nodes[n]:
                        l[m.layer].pin_uv = not inverse
                    continue
                uv = before[n]
                if self.tool == 'GRAB':
                    target = uv + movement * weight
                elif self.tool == 'PINCH':
                    target = uv.lerp(center, -weight if inverse else weight)
                elif self.tool == 'SMEAR':
                    radial = uv - center
                    tangential = movement - radial * movement.dot(radial) / radial.length_squared if radial.length_squared else movement
                    target = uv + tangential * weight
                elif self.tool == 'UNFOLD' and m.adj[n]:
                    neighbors = list(m.adj[n])
                    avg = sum((before[k] - uv).length for k in neighbors) / len(neighbors)
                    mesh_avg = sum((m.world_position(k) - m.world_position(n)).length for k in neighbors) / len(neighbors)
                    desired = [before[k] + (uv - before[k]).normalized() *
                               ((m.world_position(k) - m.world_position(n)).length * avg / max(mesh_avg, 1e-8))
                               for k in neighbors]
                    target = uv.lerp(midpoint(desired), weight)
                elif m.adj[n]:
                    target = uv.lerp(midpoint([before[k] for k in m.adj[n]]), weight)
                else:
                    continue
                m.set_coords(n, target)
            m.flush()

    def finish(self, context, cancelled):
        if self in _ACTIVE_TOOLS:
            _ACTIVE_TOOLS.remove(self)
        try:
            if cancelled:
                if self.tool == 'PIVOT':
                    s = context.scene.uv_workbench
                    space = self.area.spaces.active
                    (s.pivot_manual, s.pivot_uv, s.pivot_anchor, s.custom_anchor_active, s.custom_anchor_uv,
                     space.cursor_location, space.pivot_point) = self.saved_pivot
                for m, (loops, seams) in self.original.items():
                    for l, (co, pinned) in loops.items():
                        l[m.layer].uv, l[m.layer].pin_uv = co, pinned
                    for edge, seam in seams.items():
                        edge.seam = seam
                    m.flush()
            elif self.tool == 'PIVOT':
                context.scene.update_tag()
        except (ReferenceError, AttributeError):
            pass
        if getattr(self, "handle", None) is not None:
            bpy.types.SpaceImageEditor.draw_handler_remove(self.handle, 'WINDOW')
            self.handle = None
        try:
            self.manager.uv_workbench_tool_running = False
        except (ReferenceError, AttributeError):
            pass
        try:
            self.area.header_text_set(None)
            self.area.tag_redraw()
        except ReferenceError:
            pass
        return {'CANCELLED'} if cancelled else {'FINISHED'}

    def cancel(self, context):
        self.finish(context, True)

    def modal(self, context, event):
        if event.type == 'WINDOW_DEACTIVATE':
            # Losing focus (Cmd-Tab, another Blender window) ends the stroke but keeps the session's work.
            self.active_stroke = False
            self.handle_index = None
            return {'PASS_THROUGH'}
        if context.mode != 'EDIT_MESH':
            return self.finish(context, True)
        try:
            if self.area.ui_type != 'UV':
                return self.finish(context, True)
        except ReferenceError:
            return self.finish(context, True)
        if event.type in {'RET', 'NUMPAD_ENTER', 'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            return self.finish(context, event.type in {'ESC', 'RIGHTMOUSE'})
        point = mouse_point(self.region, event)
        inside = 0 <= point.x < self.region.width and 0 <= point.y < self.region.height
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            self.active_stroke = False
            self.handle_index = None
            return {'RUNNING_MODAL'}
        if not inside:
            return {'PASS_THROUGH'}
        if self.tool == 'PIVOT':
            if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
                self.active_stroke = True
            if self.active_stroke and event.type in {'LEFTMOUSE', 'MOUSEMOVE'}:
                uv = self.region.view2d.region_to_view(*point)
                command.place_anchor(context, uv)
                self.area.tag_redraw()
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
            self.active_stroke = True
            self.last = point
            self.seen_edges.clear()
            self.cache = screen_cache(self.data, self.region)
            if self.tool == 'LATTICE':
                coords = [Vector(self.region.view2d.view_to_region(*co, clip=False)) for co in self.lattice]
                self.handle_index = min(range(len(coords)), key=lambda i: (coords[i] - point).length_squared)
                if (coords[self.handle_index] - point).length > 18:
                    self.handle_index = None
            else:
                self.stamp(context, point, point, event.shift)
        elif event.type == 'MOUSEMOVE':
            self.point = point
            if self.active_stroke:
                if self.tool == 'LATTICE' and self.handle_index is not None:
                    self.lattice[self.handle_index] = Vector(self.region.view2d.region_to_view(*point))
                    self.redraw_lattice()
                elif self.tool != 'LATTICE':
                    count = max(1, int((point - self.last).length / max(3, context.scene.uv_workbench.brush_radius / 3)))
                    previous = self.last
                    for i in range(1, count + 1):
                        current = self.last.lerp(point, i / count)
                        self.stamp(context, current, previous, event.shift)
                        previous = current
                self.last = point
            self.area.tag_redraw()
        else:
            return {'PASS_THROUGH'}
        return {'RUNNING_MODAL'}

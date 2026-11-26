"""UV Editor mouse selection, paint tools and lattice deformation."""

from collections import defaultdict
from math import atan2, degrees, floor

import bpy
import gpu
from bpy.props import StringProperty
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import command, edit
from .topology import meshes, midpoint, selection_mode, window_region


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
                distance = min(segment_distance(point, by_node[a], by_node[b])
                               for face in mesh.islands[item][0] for a, b in mesh.face_edges[face])
                if any(polygon_contains(point, [by_node[mesh.node[l]] for l in f.loops])
                       for f in mesh.islands[item][0]):
                    distance = 0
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
        self.region = context.region
        self.native = (s.selection_constraint == 'OFF' and s.symmetry == 'OFF'
                       and visible_faces(context) > NATIVE_FACE_LIMIT)
        if self.native:
            if self.button == 'MIDDLEMOUSE' or s.mouse_mode == 'DRAG':
                return {'PASS_THROUGH'}
            self.start = self.end = mouse_point(self.region, event)
            self.paint = self.tweak = False
            self.operation = 'REMOVE' if event.ctrl else 'ADD' if event.shift else 'REPLACE'
            self.handle = bpy.types.SpaceImageEditor.draw_handler_add(self.draw_overlay, (), 'WINDOW', 'POST_PIXEL')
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
        self.operation = 'REMOVE' if event.ctrl else 'ADD' if event.shift or self.paint else 'REPLACE'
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
        shader.bind()
        shader.uniform_float("color", (.55, .83, 1.0, 1.0))
        batch.draw(shader)

    def update_selection(self, context, picked):
        s = context.scene.uv_workbench
        for m in self.data:
            current = m.extend_constraint(self.mode, picked.get(m, set()), s.selection_constraint)
            current = m.mirror_items(self.mode, current, s)
            if self.operation == 'REPLACE':
                result = current
            elif self.operation == 'ADD':
                result = self.prior[m] | current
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
            bpy.ops.uv.select(extend=self.operation == 'ADD', deselect=self.operation == 'REMOVE',
                              deselect_all=self.operation == 'REPLACE', location=location)
        else:
            x0, x1 = sorted((int(self.start.x), int(point.x)))
            y0, y1 = sorted((int(self.start.y), int(point.y)))
            bpy.ops.uv.select_box(xmin=x0, xmax=x1, ymin=y0, ymax=y1, wait_for_input=False,
                                  mode={'REPLACE': 'SET', 'ADD': 'ADD', 'REMOVE': 'SUB'}[self.operation])

    def finish(self, context, cancelled=False):
        if getattr(self, "native", False):
            bpy.types.SpaceImageEditor.draw_handler_remove(self.handle, 'WINDOW')
            context.area.tag_redraw()
            return {'CANCELLED'} if cancelled else {'FINISHED'}
        if self.tweak and cancelled:
            for m, nodes in self.original.items():
                for n, co in nodes.items():
                    m.set_coords(n, co, pins=False)
        if cancelled:
            for m, items in self.prior.items():
                m.write_selection(self.mode, items)
        if hasattr(self, "handle"):
            bpy.types.SpaceImageEditor.draw_handler_remove(self.handle, 'WINDOW')
        context.area.tag_redraw()
        return {'CANCELLED'} if cancelled else {'FINISHED'}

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
            self.native_select(mouse_point(self.region, event))
            return self.finish(context)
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
            self.saved_pivot = (s.pivot_manual, tuple(s.pivot_uv), tuple(space.cursor_location), space.pivot_point)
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
        self.cache = screen_cache(self.data, self.region)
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
        context.window_manager.uv_workbench_tool_running = True
        context.window_manager.modal_handler_add(self)
        self.area.header_text_set(f"{TOOL_NAMES[self.tool]}  •  Drag in the UV Editor  •  Enter: finish  •  Esc: cancel")
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def draw_overlay(self):
        if bpy.context.region != self.region:
            return
        from math import cos, sin, tau
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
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
                edit.symmetrize(m, weights.keys(), s)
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
        if cancelled:
            if self.tool == 'PIVOT':
                s = context.scene.uv_workbench
                space = self.area.spaces.active
                s.pivot_manual, s.pivot_uv, space.cursor_location, space.pivot_point = self.saved_pivot
            for m, (loops, seams) in self.original.items():
                for l, (co, pinned) in loops.items():
                    l[m.layer].uv, l[m.layer].pin_uv = co, pinned
                for edge, seam in seams.items():
                    edge.seam = seam
                m.flush()
        bpy.types.SpaceImageEditor.draw_handler_remove(self.handle, 'WINDOW')
        context.window_manager.uv_workbench_tool_running = False
        self.area.header_text_set(None)
        self.area.tag_redraw()
        return {'CANCELLED'} if cancelled else {'FINISHED'}

    def modal(self, context, event):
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
                context.scene.uv_workbench.pivot_uv = uv
                self.area.spaces.active.cursor_location = uv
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

"""Maya marquee and lasso selection in the 3D View.

Maya 2026 (selectPref): the marquee takes every component inside it, also the ones behind the surface and
the back-facing ones, unless "Camera-based selection" is on (-useDepth, off by default). With
"Select faces with: Whole face" (polySelectConstraint -wholeSensitive, the default) a face is taken as soon
as the marquee touches it; edges too. A click still picks the front-most component.

Blender only selects through in X-Ray, where faces are picked by their centre dot, so the hidden components
are found here: the edit meshes are projected to the screen with numpy and tested against the shape.
Modifiers follow Maya: Shift toggles, Ctrl removes, Ctrl+Shift adds. In Object Mode (Blender's box select
already takes objects behind others) and with Camera-Based Selection on, Blender's own operator does the work.
"""

import bmesh
import bpy
import gpu
import numpy as np
from bpy.props import EnumProperty
from gpu_extras.batch import batch_for_shader

from . import maya_keys

_RUNNING = []  # marquees in progress, ended when the add-on unloads


# ------------------------------------------------------------------ geometry on screen

class Shape:
    """A marquee rectangle or a lasso polygon in region pixels."""

    def __init__(self, points, lasso):
        pts = np.asarray(points, dtype=np.float64).reshape(-1, 2)
        self.lasso = lasso and len(pts) >= 3
        self.low, self.high = pts.min(axis=0), pts.max(axis=0)
        self.points = pts
        self.first = pts[0]

    @property
    def centre(self):
        return (self.low + self.high) * .5

    def in_box(self, p):
        return ((p[:, 0] >= self.low[0]) & (p[:, 0] <= self.high[0])
                & (p[:, 1] >= self.low[1]) & (p[:, 1] <= self.high[1]))

    def contains(self, p):
        """Points inside the shape."""
        inside = self.in_box(p)
        if not self.lasso or not inside.any():
            return inside
        index = np.flatnonzero(inside)
        x, y = p[index, 0], p[index, 1]
        odd = np.zeros(len(index), dtype=bool)
        a, b = self.points, np.roll(self.points, -1, axis=0)
        for (ax, ay), (bx, by) in zip(a, b):
            if ay == by:
                continue
            crosses = (ay > y) != (by > y)
            odd ^= crosses & (x < (bx - ax) * (y - ay) / (by - ay) + ax)
        inside[index] = odd
        return inside

    def touches(self, p, q):
        """Segments p→q that touch the shape."""
        d = q - p
        t0, t1 = np.zeros(len(p)), np.ones(len(p))
        ok = np.ones(len(p), dtype=bool)
        with np.errstate(divide='ignore', invalid='ignore'):
            for axis in (0, 1):
                start, step = p[:, axis], d[:, axis]
                parallel = np.abs(step) < 1e-12
                ok &= ~(parallel & ((start < self.low[axis]) | (start > self.high[axis])))
                a, b = (self.low[axis] - start) / step, (self.high[axis] - start) / step
                t0 = np.maximum(t0, np.where(parallel, -np.inf, np.minimum(a, b)))
                t1 = np.minimum(t1, np.where(parallel, np.inf, np.maximum(a, b)))
        hit = ok & (t0 <= t1)
        if not self.lasso or not hit.any():
            return hit
        # Lasso: an end inside it, or the segment crosses one of its sides.
        index = np.flatnonzero(hit)
        p, q = p[index], q[index]
        found = self.contains(p) | self.contains(q)
        a, b = self.points, np.roll(self.points, -1, axis=0)
        r = q - p
        for (ax, ay), (bx, by) in zip(a, b):
            rest = ~found
            if not rest.any():
                break
            sx, sy = bx - ax, by - ay
            denom = r[rest, 0] * sy - r[rest, 1] * sx
            with np.errstate(divide='ignore', invalid='ignore'):
                t = ((ax - p[rest, 0]) * sy - (ay - p[rest, 1]) * sx) / denom
                u = ((ax - p[rest, 0]) * r[rest, 1] - (ay - p[rest, 1]) * r[rest, 0]) / denom
            cross = (np.abs(denom) > 1e-12) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)
            found[np.flatnonzero(rest)[cross]] = True
        hit[:] = False
        hit[index[found]] = True
        return hit


def point_in_polygon(point, polygon):
    x, y = point
    inside = False
    for (ax, ay), (bx, by) in zip(polygon, np.roll(polygon, -1, axis=0)):
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
    return inside


def clip_near(polygon):
    """The part of a polygon (clip-space points) in front of the near plane."""
    result = []
    depth = polygon[:, 2] + polygon[:, 3]
    for i in range(len(polygon)):
        a, b, da, db = polygon[i - 1], polygon[i], depth[i - 1], depth[i]
        if (da > 1e-9) != (db > 1e-9):
            t = (da - 1e-7) / (da - db)
            result.append(a + (b - a) * t)
        if db > 1e-9:
            result.append(b)
    return np.array(result).reshape(-1, 4)


def get(collection, name, count, dtype, size=1):
    values = np.empty(count * size, dtype=dtype)
    collection.foreach_get(name, values)
    return values.reshape(count, size) if size > 1 else values


def flag(collection, name):
    """A boolean per element: 'select' or 'hide' of mesh.vertices / edges / polygons."""
    return get(collection, name, len(collection), bool)


class Screen:
    """One edit mesh projected into the region. Indices match the BMesh."""

    def __init__(self, obj, region, rv3d):
        obj.update_from_editmode()
        mesh = self.mesh = obj.data
        self.nv, self.ne, self.nf = len(mesh.vertices), len(mesh.edges), len(mesh.polygons)
        co = get(mesh.vertices, 'co', self.nv, np.float32, 3).astype(np.float64)
        matrix = np.array(rv3d.perspective_matrix @ obj.matrix_world, dtype=np.float64)
        clip = np.empty((self.nv, 4))
        clip[:, :3] = co
        clip[:, 3] = 1.0
        self.clip = clip @ matrix.T
        self.size = np.array((region.width, region.height), dtype=np.float64)
        # In front of the near clipping plane (OpenGL clip space: -w <= z <= w).
        self.front = (self.clip[:, 2] + self.clip[:, 3]) > 1e-9
        self.in_depth = self.front & (self.clip[:, 2] <= self.clip[:, 3] + 1e-9)
        self.px = self.pixels(self.clip)
        self.hide_v = flag(mesh.vertices, 'hide')
        self.hide_e = flag(mesh.edges, 'hide')
        self.hide_f = flag(mesh.polygons, 'hide')

    def pixels(self, clip):
        w = np.where(np.abs(clip[:, 3:4]) < 1e-12, 1e-12, clip[:, 3:4])
        return (clip[:, :2] / w * .5 + .5) * self.size

    def verts(self, shape):
        return shape.contains(self.px) & self.in_depth & ~self.hide_v

    def edges(self, shape):
        if not self.ne:
            return np.zeros(0, dtype=bool)
        pair = get(self.mesh.edges, 'vertices', self.ne, np.int32, 2)
        a, b = self.clip[pair[:, 0]], self.clip[pair[:, 1]]
        da, db = a[:, 2] + a[:, 3], b[:, 2] + b[:, 3]
        visible = (da > 1e-9) | (db > 1e-9)
        # Cut the part behind the near plane away before the perspective divide.
        with np.errstate(divide='ignore', invalid='ignore'):
            t = np.where(da - db != 0, da / (da - db), 0.0)[:, None]
        cut = a + (b - a) * t
        a = np.where((da <= 1e-9)[:, None], cut + (b - cut) * 1e-5, a)
        b = np.where((db <= 1e-9)[:, None], cut + (a - cut) * 1e-5, b)
        return shape.touches(self.pixels(a), self.pixels(b)) & visible & ~self.hide_e

    def faces(self, shape, edge_hit, whole):
        if not self.nf:
            return np.zeros(0, dtype=bool)
        starts = get(self.mesh.polygons, 'loop_start', self.nf, np.int32)
        corners = len(self.mesh.loops)
        corner_vert = get(self.mesh.loops, 'vertex_index', corners, np.int32)
        counts = np.diff(np.append(starts, corners))
        if not whole:
            # "Select faces with: Center": the middle of the face has to be inside the shape.
            centre = np.add.reduceat(self.clip[corner_vert], starts, axis=0) / counts[:, None]
            front = (centre[:, 2] + centre[:, 3]) > 1e-9
            return shape.contains(self.pixels(centre)) & front & ~self.hide_f
        if edge_hit is None:
            edge_hit = self.edges(shape)
        corner_edge = get(self.mesh.loops, 'edge_index', corners, np.int32)
        hit = np.logical_or.reduceat(edge_hit[corner_edge], starts)
        # No edge touches the shape, yet the whole shape may lie inside one face.
        probe = shape.first if shape.lasso else shape.centre
        px = self.px[corner_vert]
        low = np.minimum.reduceat(px, starts, axis=0)
        high = np.maximum.reduceat(px, starts, axis=0)
        front = np.logical_and.reduceat(self.front[corner_vert], starts)
        around = (~hit & front & (low[:, 0] <= probe[0]) & (high[:, 0] >= probe[0])
                  & (low[:, 1] <= probe[1]) & (high[:, 1] >= probe[1]))
        for index in np.flatnonzero(around).tolist():
            start = starts[index]
            if point_in_polygon(probe, px[start:start + counts[index]]):
                hit[index] = True
        # A face that runs behind the camera (the floor or a wall of the room one stands in): its part in
        # front of the near plane is what is seen, so that part is tested.
        some_front = np.logical_or.reduceat(self.front[corner_vert], starts)
        for index in np.flatnonzero(~hit & ~front & some_front & ~self.hide_f).tolist():
            start = starts[index]
            visible = clip_near(self.clip[corner_vert[start:start + counts[index]]])
            if len(visible) >= 3 and point_in_polygon(probe, self.pixels(visible)):
                hit[index] = True
        return hit & ~self.hide_f


# ------------------------------------------------------------------ selection

def combine(mode, hit, current):
    """(elements to select, elements to deselect) for a selection mode."""
    if mode == 'ADD':
        return hit & ~current, None
    if mode == 'SUB':
        return None, hit & current
    if mode == 'XOR':
        return hit & ~current, hit & current
    if mode == 'AND':
        return None, current & ~hit
    return hit, None  # SET: everything was deselected first


def select_components(context, shape, mode):
    """Select through the surface in every edit mesh. Returns True when something was done."""
    tools = context.tool_settings
    use_vert, use_edge, use_face = tools.mesh_select_mode
    whole = context.scene.uv_workbench.select_whole_face
    region, rv3d, space = context.region, context.region_data, context.space_data
    objects = [obj for obj in context.objects_in_mode_unique_data
               if obj.type == 'MESH' and obj.visible_get(viewport=space)]
    if not objects:
        return False
    plans = []
    for obj in objects:
        screen = Screen(obj, region, rv3d)
        mesh = obj.data
        work = []
        edge_hit = screen.edges(shape) if use_edge or (use_face and whole) else None
        if use_vert:
            work.append(('verts', screen.verts(shape), flag(mesh.vertices, 'select')))
        if use_edge:
            work.append(('edges', edge_hit, flag(mesh.edges, 'select')))
        if use_face:
            work.append(('faces', screen.faces(shape, edge_hit, whole), flag(mesh.polygons, 'select')))
        plans.append((obj, work))
    if mode == 'SET':
        bpy.ops.mesh.select_all('EXEC_DEFAULT', False, action='DESELECT')
    for obj, work in plans:
        bm = bmesh.from_edit_mesh(obj.data)
        changed = False
        # Deselect first: a deselected face clears its vertices, which a selected neighbour needs back.
        for select in (False, True):
            for domain, hit, current in work:
                if mode == 'SET':
                    current = np.zeros(len(hit), dtype=bool)
                picked = combine(mode, hit, current)[0 if select else 1]
                if picked is None or not picked.any():
                    continue
                elements = getattr(bm, domain)
                elements.ensure_lookup_table()
                for index in np.flatnonzero(picked).tolist():
                    elements[index].select_set(select)
                changed = True
        if changed or mode == 'SET':
            bm.select_history.validate()
            bm.select_flush_mode()
            # With UV Sync off the UV Editor has a selection of its own: it is left alone.
            if tools.use_uv_select_sync and bm.loops.layers.uv.active is not None:
                bm.uv_select_sync_from_mesh()
            bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    return True


# ------------------------------------------------------------------ operator

class UVW_OT_select_through(bpy.types.Operator):
    """Maya marquee: drag to select, also what is hidden behind the surface. Shift toggles, Ctrl removes, Ctrl+Shift adds"""
    bl_idname = "uv_workbench.select_through"
    bl_label = "Marquee Select"
    bl_options = {'UNDO', 'INTERNAL'}
    shape: EnumProperty(items=[('BOX', "Box", ""), ('LASSO', "Lasso", "")], options={'SKIP_SAVE'})
    mode: EnumProperty(items=[(key, key.title(), "") for key in ('SET', 'ADD', 'SUB', 'XOR', 'AND')],
                       options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return bool(maya_keys.enabled(context) and context.area and context.area.type == 'VIEW_3D'
                    and context.region and context.region.type == 'WINDOW' and context.region_data
                    and context.mode in {'OBJECT', 'EDIT_MESH'})

    def tool_mode(self, context):
        """A plain drag uses the mode chosen in the tool's header (Set, Extend, Subtract…), as Blender's does."""
        idname = 'view3d.select_lasso' if self.shape == 'LASSO' else 'view3d.select_box'
        try:
            tool = context.workspace.tools.from_space_view3d_mode(context.mode, create=False)
            if tool is not None and tool.idname == ('builtin.select_lasso' if self.shape == 'LASSO'
                                                    else 'builtin.select_box'):
                return tool.operator_properties(idname).mode
        except (AttributeError, RuntimeError, TypeError, ValueError):
            pass
        return 'SET'

    def invoke(self, context, event):
        self.region = context.region
        if self.mode == 'SET' and not (event.shift or event.ctrl):
            self.mode = self.tool_mode(context)
        if event.value == 'CLICK_DRAG':
            start = (event.mouse_prev_press_x - self.region.x, event.mouse_prev_press_y - self.region.y)
        else:
            start = (event.mouse_region_x, event.mouse_region_y)
        self.path = [start, (event.mouse_region_x, event.mouse_region_y)]
        self.handle = bpy.types.SpaceView3D.draw_handler_add(self.draw_overlay, (), 'WINDOW', 'POST_PIXEL')
        _RUNNING.append(self)
        context.window_manager.modal_handler_add(self)
        context.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def outline(self):
        if self.shape == 'LASSO':
            return self.path
        (x0, y0), (x1, y1) = self.path[0], self.path[-1]
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]

    def draw_overlay(self):
        if bpy.context.region != self.region:
            return
        points = self.outline()
        if len(points) < 2:
            return
        shader = gpu.shader.from_builtin('UNIFORM_COLOR')
        gpu.state.blend_set('ALPHA')
        try:
            shader.bind()
            if self.shape == 'BOX':
                shader.uniform_float('color', (1.0, 1.0, 1.0, .06))
                batch_for_shader(shader, 'TRI_FAN', {'pos': points}).draw(shader)
            line = points + points[:1]
            for width, color in ((3, (0.0, 0.0, 0.0, .55)), (1, (.92, .92, .92, 1.0))):
                gpu.state.line_width_set(width)
                shader.uniform_float('color', color)
                batch_for_shader(shader, 'LINE_STRIP', {'pos': line}).draw(shader)
        finally:
            gpu.state.line_width_set(1)
            gpu.state.blend_set('NONE')

    def modal(self, context, event):
        if self.handle is None:  # ended from outside (the add-on was switched off)
            return {'CANCELLED'}
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            point = (event.mouse_x - self.region.x, event.mouse_y - self.region.y)
            if self.shape == 'LASSO':
                if point != self.path[-1]:
                    self.path.append(point)
            else:
                self.path[-1] = point
            context.area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE' and event.value == 'RELEASE':
            self.finish(context)
            try:
                done = self.apply(context)
            except (RuntimeError, ValueError) as error:
                self.report({'WARNING'}, str(error).strip().splitlines()[-1])
                return {'CANCELLED'}
            return {'FINISHED'} if done else {'CANCELLED'}
        if event.type in {'ESC', 'RIGHTMOUSE', 'WINDOW_DEACTIVATE'}:
            self.finish(context)
            return {'CANCELLED'}
        return {'RUNNING_MODAL'}

    def finish(self, context):
        if self in _RUNNING:
            _RUNNING.remove(self)
        if self.handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self.handle, 'WINDOW')
            self.handle = None
        if context is not None and context.area:
            context.area.tag_redraw()

    def cancel(self, context):
        self.finish(context)

    def native(self, context, depth=False):
        """Blender's own box / lasso select. depth: only what the camera sees (Camera-Based Selection), so X-Ray,
        which makes Blender select through, is off for the call and comes back right after it."""
        shading = context.space_data.shading if depth and context.space_data else None
        saved = (shading.show_xray, shading.show_xray_wireframe) if shading is not None else None
        if saved is not None:
            shading.show_xray = shading.show_xray_wireframe = False
        try:
            if self.shape == 'LASSO':
                path = [{"name": "", "loc": (float(x), float(y)), "time": 0.0} for x, y in self.path]
                return bpy.ops.view3d.select_lasso('EXEC_DEFAULT', False, path=path, mode=self.mode)
            (x0, y0), (x1, y1) = self.path[0], self.path[-1]
            return bpy.ops.view3d.select_box('EXEC_DEFAULT', False, xmin=int(min(x0, x1)), xmax=int(max(x0, x1)),
                                             ymin=int(min(y0, y1)), ymax=int(max(y0, y1)), wait_for_input=False,
                                             mode=self.mode)
        finally:
            if saved is not None:
                shading.show_xray, shading.show_xray_wireframe = saved

    def apply(self, context):
        if self.shape == 'LASSO' and len(self.path) < 3:
            return False
        if context.mode != 'EDIT_MESH':
            return 'FINISHED' in self.native(context)
        if context.scene.uv_workbench.camera_based_selection:
            return 'FINISHED' in self.native(context, depth=True)
        points = self.path if self.shape == 'LASSO' else [self.path[0], self.path[-1]]
        return select_components(context, Shape(points, self.shape == 'LASSO'), self.mode)


# Maya: Shift toggles, Ctrl removes, Ctrl+Shift adds.
MODIFIERS = ((False, False, 'SET'), (True, False, 'XOR'), (False, True, 'SUB'), (True, True, 'ADD'))
TOOL_KEYMAPS = (("3D View Tool: Select Box", 'BOX'), ("3D View Tool: Select Box (fallback)", 'BOX'),
                ("3D View Tool: Select Lasso", 'LASSO'), ("3D View Tool: Select Lasso (fallback)", 'LASSO'))


def register_keymaps(config, items):
    """The drag of Blender's Box and Lasso select tools (also as the fallback of Move / Rotate / Scale)."""
    for name, shape in TOOL_KEYMAPS:
        keymap = config.keymaps.new(name=name, space_type='VIEW_3D', region_type='WINDOW')
        for shift, ctrl, mode in MODIFIERS:
            item = keymap.keymap_items.new("uv_workbench.select_through", 'LEFTMOUSE', 'CLICK_DRAG',
                                           shift=shift, ctrl=ctrl, head=True)
            item.properties.shape = shape
            item.properties.mode = mode
            items.append((keymap, item))


def end_all():
    """The add-on unloads: no marquee may outlive its operator class."""
    for operator in tuple(_RUNNING):
        try:
            operator.finish(None)
        except (ReferenceError, AttributeError):
            pass
    _RUNNING.clear()


classes = (UVW_OT_select_through,)

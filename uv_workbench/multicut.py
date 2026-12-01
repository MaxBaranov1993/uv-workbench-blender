"""Maya Multi-Cut in Blender's 3D View.

Controls (Maya 2026 Multi-Cut, modelingToolkit):
  LMB                 drop a point on a vertex, an edge or inside a face; click the first point to close
  Shift + LMB         snap the point on an edge to Snap Step % (the midpoint at the default 25 / 50 %)
  Ctrl + LMB          insert an edge loop at the pointer along the hovered edge (Cmd works as Ctrl too)
  Ctrl + Shift + LMB  insert the loop snapped to Snap Step %
  Ctrl + MMB          insert a centered edge loop
  Ctrl + Wheel        number of edge loops (several loops are spaced evenly)
  LMB drag off mesh   slice the mesh with the dragged line (plane through the view)
  MMB drag            tweak the last dropped point
  Backspace / Delete  remove the last point
  Enter / Space       commit the cut;  RMB commits and leaves the tool;  Esc drops the points, then leaves
Navigation (Alt + mouse, wheel without Ctrl) and clicks in other editors keep working while the tool is active.
"""

from math import cos, sin, tau

import bmesh
import blf
import bpy
import gpu
from bpy_extras.view3d_utils import location_3d_to_region_2d, region_2d_to_origin_3d, region_2d_to_vector_3d
from gpu_extras.batch import batch_for_shader
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import intersect_line_line, intersect_point_line

COLORS = {'loop': (1.0, .85, .15, 1.0), 'path': (1.0, .55, .1, 1.0), 'point': (1.0, .55, .1, 1.0),
          'hover': (.35, .85, 1.0, 1.0), 'slice': (1.0, .3, .3, 1.0)}
MAX_LOOPS = 50
EPSILON = 1e-6
_RUNNING = []  # the active tool instance: a second start while it runs is ignored


class Target:
    """One mesh in Edit Mode with a BVH over its visible faces."""

    def __init__(self, obj):
        self.obj = obj
        self.tree = None
        self._bm = None
        self.dirty = True
        self.refresh()

    @property
    def bm(self):
        # Keep one wrapper alive: when a BMesh wrapper is freed, Blender invalidates every element taken from it.
        if self._bm is None or not self._bm.is_valid:
            self._bm = bmesh.from_edit_mesh(self.obj.data)
            self.dirty = True
        return self._bm

    def refresh(self):
        bm = self.bm
        if not self.dirty and self.tree is not None:
            return False
        for seq in (bm.verts, bm.edges, bm.faces):
            seq.index_update()
            seq.ensure_lookup_table()
        visible = [f for f in bm.faces if not f.hide]
        self.faces = visible
        self.tree = BVHTree.FromPolygons([v.co.copy() for v in bm.verts],
                                         [[v.index for v in f.verts] for f in visible], all_triangles=False) \
            if visible else None
        self.dirty = False
        return True


class Hit:
    def __init__(self, target, face, location, ray):
        self.target, self.face, self.location, self.ray = target, face, location, ray
        self.kind = 'FACE'      # FACE, EDGE or VERT
        self.edge = None
        self.vert = None
        self.t = 0.0            # along the edge from edge.verts[0], in 3D
        self.from_probe = False

    @property
    def co(self):
        if self.kind == 'VERT':
            return self.vert.co.copy()
        if self.kind == 'EDGE':
            a, b = self.edge.verts
            return a.co.lerp(b.co, self.t)
        return self.location.copy()


def resolve(target, co):
    """A CutPoint for a local position after the mesh changed: the vertex there, the edge it lies on, or the face."""
    from .cut_path import CutPoint
    bm = target.bm
    target.refresh()
    for v in bm.verts:
        if not v.hide and (v.co - co).length <= 1e-5:
            return CutPoint('VERT', v, v.co.copy())
    if target.tree is None:
        return None
    location, _normal, index, distance = target.tree.find_nearest(co)
    if location is None or distance > 1e-4:
        return None
    face = target.faces[index]
    for e in face.edges:
        a, b = (v.co for v in e.verts)
        closest, factor = intersect_point_line(co, a, b)
        if 0 < factor < 1 and (closest - co).length <= 1e-5:
            return CutPoint('EDGE', e, co.copy())
    return CutPoint('FACE', face, co.copy())


class UVW_OT_multi_cut(bpy.types.Operator):
    """Maya Multi-Cut: click points to cut across faces, Ctrl-click to insert edge loops, Ctrl+wheel for several"""
    bl_idname = "uv_workbench.multi_cut"
    bl_label = "Multi-Cut"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return (context.area is not None and context.area.type == 'VIEW_3D'
                and context.active_object is not None and context.active_object.type == 'MESH')

    # ---------------------------------------------------------------- setup
    def invoke(self, context, event):
        if any(getattr(op, '_alive', False) for op in _RUNNING):
            return {'CANCELLED'}  # already cutting
        if context.mode != 'EDIT_MESH':
            bpy.ops.object.mode_set(mode='EDIT')
        try:
            self.targets = [Target(o) for o in context.objects_in_mode_unique_data if o.type == 'MESH']
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        if not self.targets:
            self.report({'WARNING'}, "Edit a mesh to cut")
            return {'CANCELLED'}
        self.window = context.window
        self.area, self.region, self.rv3d = context.area, self.window_region(context.area), context.region_data
        self.points = []        # (target, CutPoint)
        self.loop_count = 1
        self.hit = None
        self.mouse = Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))
        # Ctrl as in Maya; Cmd too, since on a Mac it is the key the hand goes to.
        self.ctrl, self.shift = bool(event.ctrl or event.oskey), event.shift
        self.slice_start = None
        self.tweaking = False
        self._handle = self._text = None
        self._alive = True
        _RUNNING[:] = [self]
        self._handle = bpy.types.SpaceView3D.draw_handler_add(self.draw_view, (), 'WINDOW', 'POST_VIEW')
        self._text = bpy.types.SpaceView3D.draw_handler_add(self.draw_text, (), 'WINDOW', 'POST_PIXEL')
        context.window_manager.modal_handler_add(self)
        try:
            self.update_hover(context)
        except Exception:
            self.finish(context)
            raise
        self.status(context)
        return {'RUNNING_MODAL'}

    @staticmethod
    def window_region(area):
        return next((r for r in area.regions if r.type == 'WINDOW'), None)

    def finish(self, context):
        self._alive = False
        if self in _RUNNING:
            _RUNNING.remove(self)
        for attr in ('_handle', '_text'):
            handle = getattr(self, attr, None)
            if handle is not None:
                bpy.types.SpaceView3D.draw_handler_remove(handle, 'WINDOW')
                setattr(self, attr, None)
        try:
            context.workspace.status_text_set(None)
        except (ReferenceError, AttributeError):
            pass
        try:
            for area in context.screen.areas:
                if area.type == 'VIEW_3D':
                    area.tag_redraw()
        except (ReferenceError, AttributeError):
            pass

    def cancel(self, context):
        self.finish(context)

    def settings(self, context):
        return context.scene.uv_workbench

    def status(self, context):
        context.workspace.status_text_set(
            f"Multi-Cut  ·  LMB point  ·  Shift snap {self.settings(context).multicut_snap_step}%  ·  Ctrl+LMB loop  ·  "
            f"Ctrl+MMB center loop  ·  Ctrl+Wheel loops: {self.loop_count}  ·  drag off mesh: slice  ·  "
            f"Backspace undo point  ·  Enter commit  ·  RMB commit+exit  ·  Esc exit")

    def redraw(self):
        try:
            self.area.tag_redraw()
        except ReferenceError:
            pass

    # ---------------------------------------------------------------- hit testing
    def project(self, target, co):
        return location_3d_to_region_2d(self.region, self.rv3d, target.obj.matrix_world @ co)

    def ray(self, mouse):
        return (region_2d_to_origin_3d(self.region, self.rv3d, mouse),
                region_2d_to_vector_3d(self.region, self.rv3d, mouse))

    def raycast(self, mouse):
        origin, direction = self.ray(mouse)
        best = None
        for target in self.targets:
            try:
                target.refresh()
            except (ReferenceError, ValueError):
                continue
            if target.tree is None:
                continue
            inverse = target.obj.matrix_world.inverted_safe()
            local_origin = inverse @ origin
            local_dir = (inverse.to_3x3() @ direction).normalized()
            location, _normal, index, _dist = target.tree.ray_cast(local_origin, local_dir)
            if location is None:
                continue
            distance = (target.obj.matrix_world @ location - origin).length
            if best is None or distance < best[0]:
                best = (distance, Hit(target, target.faces[index], location, (local_origin, local_dir)))
        return best[1] if best else None

    def edge_factor(self, hit, edge, screen_factor):
        """Where the pointer's ray passes the edge, as a 3D fraction (screen fractions are skewed in perspective)."""
        a, b = (v.co for v in edge.verts)
        origin, direction = self.ray(self.mouse)
        inverse = hit.target.obj.matrix_world.inverted_safe()
        o, d = inverse @ origin, (inverse.to_3x3() @ direction).normalized()
        found = intersect_line_line(o, o + d, a, b)
        if found is None:
            return screen_factor
        _, factor = intersect_point_line(found[1], a, b)
        return min(max(factor, 0.0), 1.0)

    def update_hover(self, context):
        scale = context.preferences.system.ui_scale or 1.0
        radius = 12 * scale
        hit = self.raycast(self.mouse)
        if hit is None:
            # On or just outside a border edge the centre ray misses: probe a ring within the edge radius.
            for r in (radius / 2, radius):
                probes = [self.raycast(self.mouse + Vector((cos(a), sin(a))) * r)
                          for a in (tau * i / 8 for i in range(8))]
                probes = [p for p in probes if p is not None]
                if probes:
                    hit = probes[0]
                    hit.from_probe = True
                    break
        self.hit = hit
        if hit is None:
            return
        target = hit.target
        best = None
        for edge in hit.face.edges:
            a, b = (self.project(target, v.co) for v in edge.verts)
            if a is None or b is None or (b - a).length < 1e-6:
                continue
            _, factor = intersect_point_line(self.mouse, a, b)
            factor = min(max(factor, 0.0), 1.0)
            distance = (self.mouse - a.lerp(b, factor)).length
            if best is None or distance < best[0]:
                best = (distance, edge, factor)
        if best is None:
            return
        distance, edge, factor = best
        factor = self.edge_factor(hit, edge, factor)
        step = max(1, self.settings(context).multicut_snap_step) / 100
        if self.shift:
            factor = min(max(round(factor / step) * step, step), 1 - step) if step < .5 else .5
        if self.ctrl:
            hit.kind, hit.edge, hit.t = 'EDGE', edge, min(max(factor, .001), .999)
            return
        for vert in hit.face.verts:
            p = self.project(target, vert.co)
            if p is not None and (p - self.mouse).length <= radius:
                hit.kind, hit.vert = 'VERT', vert
                return
        if distance <= radius or self.shift or hit.from_probe:
            if factor <= EPSILON or factor >= 1 - EPSILON:
                hit.kind, hit.vert = 'VERT', edge.verts[0] if factor < .5 else edge.verts[1]
            else:
                hit.kind, hit.edge, hit.t = 'EDGE', edge, factor

    # ---------------------------------------------------------------- actions
    def cut_point(self, hit):
        from .cut_path import CutPoint
        elem = {'VERT': hit.vert, 'EDGE': hit.edge, 'FACE': hit.face}[hit.kind]
        return CutPoint(hit.kind, elem, hit.co)

    def revalidate(self):
        """Pending points after the mesh changed (a loop, a slice, undo): find them again by position."""
        kept = []
        for target, point in self.points:
            again = resolve(target, point.co)
            if again is None:
                kept = []
                self.report({'INFO'}, "The mesh changed under the cut points: they were dropped")
                break
            kept.append((target, again))
        self.points = kept

    def add_point(self, context):
        hit = self.hit
        if hit is None:
            return
        if self.points and self.points[0][0] is not hit.target:
            self.report({'WARNING'}, "Cut one mesh at a time: commit first")
            return
        if len(self.points) >= 3:
            first = self.project(hit.target, self.points[0][1].co)
            if first is not None and (first - self.mouse).length <= 12 * (context.preferences.system.ui_scale or 1):
                self.commit_path(context, closed=True)
                return
        point = self.cut_point(hit)
        if self.points and (self.points[-1][1].co - point.co).length < 1e-7:
            return
        self.points.append((hit.target, point))

    def view_dir(self, target):
        """Direction from the eye to the cut (perspective) or the view axis (ortho), independent of the pointer."""
        world = target.obj.matrix_world
        centre = sum((world @ p.co for _, p in self.points), Vector((0, 0, 0))) / len(self.points)
        if self.rv3d.is_perspective:
            eye = self.rv3d.view_matrix.inverted().translation
            direction = centre - eye
        else:
            direction = self.rv3d.view_rotation @ Vector((0, 0, -1))
        return (world.inverted_safe().to_3x3() @ direction).normalized()

    def changed(self, targets, message):
        for target in targets:
            bmesh.update_edit_mesh(target.obj.data)
            target.dirty = True
        bpy.ops.ed.undo_push(message=message)

    def commit_path(self, context, closed=False):
        from .cut_path import cut_path
        if len(self.points) < 2:
            self.points.clear()
            return
        self.revalidate()
        if len(self.points) < 2:
            self.points.clear()
            return
        target = self.points[0][0]
        try:
            cut_path(target.bm, [p for _, p in self.points], self.view_dir(target), closed=closed)
        except (ValueError, RuntimeError, ReferenceError) as error:
            self.report({'WARNING'}, str(error))
            return
        finally:
            self.points.clear()
        self.changed([target], "Multi-Cut")

    def insert_loops(self, context, centered=False):
        from .cut_loops import insert_loops
        hit = self.hit
        if hit is None or hit.kind != 'EDGE':
            return
        t = .5 if centered else hit.t
        try:
            insert_loops(hit.target.bm, hit.edge, t, self.loop_count, self.settings(context).multicut_edge_flow)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return
        self.changed([hit.target], "Insert Edge Loop")
        self.revalidate()

    def slice(self, context, a, b):
        """Maya: drag off the mesh to slice. The plane contains the dragged screen line and the view direction."""
        world = [region_2d_to_origin_3d(self.region, self.rv3d, p) for p in (a, b)]
        rays = [region_2d_to_vector_3d(self.region, self.rv3d, p) for p in (a, b)]
        # Three points of the plane: on both rays and further along the first (works in ortho and perspective).
        p0, p1, p2 = world[0] + rays[0], world[1] + rays[1], world[0] + rays[0] * 2
        normal = (p1 - p0).cross(p2 - p0)
        if normal.length < 1e-9:
            return
        normal.normalize()
        cut = []
        for target in self.targets:
            bm = target.bm
            plane_co = target.obj.matrix_world.inverted_safe() @ world[0]
            plane_no = (target.obj.matrix_world.to_3x3().transposed() @ normal).normalized()
            selected = [f for f in bm.faces if f.select and not f.hide]
            faces = selected or [f for f in bm.faces if not f.hide]
            if not faces:
                continue
            verts = list({v for f in faces for v in f.verts})
            edges = list({e for f in faces for e in f.edges})
            result = bmesh.ops.bisect_plane(bm, geom=verts + edges + faces, dist=1e-6, plane_co=plane_co,
                                            plane_no=plane_no)
            if any(isinstance(e, bmesh.types.BMEdge) for e in result["geom_cut"]):
                cut.append(target)
        if cut:
            self.changed(cut, "Multi-Cut Slice")  # one undo step for every object it cut
            self.revalidate()

    # ---------------------------------------------------------------- modal
    def modal(self, context, event):
        try:
            return self.handle(context, event)
        except Exception as error:  # noqa: BLE001 - never leave the draw handlers behind
            self.finish(context)
            if not isinstance(error, ReferenceError):
                self.report({'WARNING'}, f"Multi-Cut stopped: {error}")
            return {'CANCELLED'}

    def over_view(self, context, event):
        """The 3D View window region under the pointer, adopting a maximised / new 3D View of this window."""
        area = context.area
        if area is None or area.type != 'VIEW_3D':
            return False
        region = self.window_region(area)
        if region is None:
            return False
        if not (region.x <= event.mouse_x < region.x + region.width
                and region.y <= event.mouse_y < region.y + region.height):
            return False
        if area != self.area or region != self.region:
            self.area, self.region, self.rv3d = area, region, area.spaces.active.region_3d
        return True

    def handle(self, context, event):
        if not self._alive:
            return {'CANCELLED'}
        if context.mode != 'EDIT_MESH':
            self.finish(context)
            return {'CANCELLED'}
        kind, value = event.type, event.value
        if kind == 'ESC' and value == 'PRESS':
            if self.points:
                self.points.clear()
                self.redraw()
                return {'RUNNING_MODAL'}
            self.finish(context)
            return {'FINISHED'}
        busy = self.slice_start is not None or self.tweaking
        if not busy and not self.over_view(context, event):
            # Other editors, headers, sidebars: theirs. Mark the meshes for a fresh BVH, they may change there.
            if kind not in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'TIMER', 'TIMER_REPORT'}:
                for target in self.targets:
                    target.dirty = True
            return {'PASS_THROUGH'}
        self.mouse = Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))
        # Ctrl as in Maya; Cmd too, since on a Mac it is the key the hand goes to.
        self.ctrl, self.shift = bool(event.ctrl or event.oskey), event.shift
        if kind in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE', 'LEFT_CTRL', 'RIGHT_CTRL', 'LEFT_SHIFT', 'RIGHT_SHIFT',
                    'OSKEY'}:
            self.update_hover(context)
            if self.tweaking and self.points and self.hit is not None and self.hit.target is self.points[-1][0]:
                self.points[-1] = (self.hit.target, self.cut_point(self.hit))
            self.redraw()
            return {'RUNNING_MODAL'} if busy else {'PASS_THROUGH'}
        if event.alt:
            return {'PASS_THROUGH'}  # Maya navigation (Alt + mouse)
        if kind in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'NUMPAD_PLUS', 'NUMPAD_MINUS'} and self.ctrl:
            if value in {'PRESS', 'NOTHING'}:
                more = kind in {'WHEELUPMOUSE', 'NUMPAD_PLUS'}
                self.loop_count = min(max(self.loop_count + (1 if more else -1), 1), MAX_LOOPS)
                self.status(context)
                self.redraw()
            return {'RUNNING_MODAL'}
        if kind == 'LEFTMOUSE':
            if value == 'PRESS':
                self.update_hover(context)
                if self.ctrl:
                    self.insert_loops(context)
                elif self.hit is None:
                    self.slice_start = self.mouse.copy()
                else:
                    self.add_point(context)
            elif value == 'RELEASE' and self.slice_start is not None:
                scale = context.preferences.system.ui_scale or 1.0
                if (self.mouse - self.slice_start).length > 8 * scale:
                    self.slice(context, self.slice_start, self.mouse)
                self.slice_start = None
            self.redraw()
            return {'RUNNING_MODAL'}
        if kind == 'MIDDLEMOUSE':
            if value == 'PRESS' and self.ctrl:
                self.update_hover(context)
                self.insert_loops(context, centered=True)
                self.redraw()
                return {'RUNNING_MODAL'}
            if value == 'PRESS' and self.points:
                self.tweaking = True
                return {'RUNNING_MODAL'}
            if value == 'RELEASE' and self.tweaking:
                self.tweaking = False
                return {'RUNNING_MODAL'}
            return {'PASS_THROUGH'}
        if kind in {'BACK_SPACE', 'DEL'} and value == 'PRESS':
            if self.points:
                self.points.pop()
                self.redraw()
            return {'RUNNING_MODAL'}
        if kind in {'RET', 'NUMPAD_ENTER', 'SPACE'} and value == 'PRESS':
            self.commit_path(context)
            self.redraw()
            return {'RUNNING_MODAL'}
        if kind == 'RIGHTMOUSE' and value == 'PRESS' and self.ctrl:
            # macOS can turn Control-click into a right click: it still means "insert edge loop".
            self.update_hover(context)
            self.insert_loops(context)
            self.redraw()
            return {'RUNNING_MODAL'}
        if kind == 'RIGHTMOUSE' and value == 'PRESS':
            self.commit_path(context)
            self.finish(context)
            return {'FINISHED'}
        # Anything else (hotkeys, undo, transform) goes to Blender; the mesh may change, so rebuild the BVH and
        # find pending points again on the next use.
        for target in self.targets:
            target.dirty = True
        if self.points and kind in {'Z', 'Y'} and value == 'PRESS':
            self.points.clear()  # undo / redo: the points' faces may be gone
        return {'PASS_THROUGH'}

    # ---------------------------------------------------------------- drawing
    def lines(self, coords, color, width=2.0, kind='LINE_STRIP'):
        """Thick lines everywhere: Metal ignores gpu.state.line_width, the polyline shader does not."""
        if len(coords) < 2:
            return
        sh = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        batch = batch_for_shader(sh, kind, {"pos": coords})
        sh.bind()
        sh.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        sh.uniform_float("lineWidth", width * (bpy.context.preferences.system.ui_scale or 1.0))
        sh.uniform_float("color", color)
        batch.draw(sh)

    def dots(self, coords, color, size=8.0):
        if not coords:
            return
        gpu.state.point_size_set(size * (bpy.context.preferences.system.ui_scale or 1.0))
        sh = gpu.shader.from_builtin('POINT_UNIFORM_COLOR')
        batch = batch_for_shader(sh, 'POINTS', {"pos": coords})
        sh.bind()
        sh.uniform_float("color", color)
        batch.draw(sh)

    def draw_view(self):
        if bpy.context.region != getattr(self, 'region', None):
            return  # only the 3D View the tool works in
        depth = gpu.state.depth_test_get()
        try:
            gpu.state.blend_set('ALPHA')
            gpu.state.depth_test_set('NONE')
            hit = self.hit
            if hit is not None and hit.target.bm.is_valid:
                world = hit.target.obj.matrix_world
                if self.ctrl and hit.kind == 'EDGE':
                    from .cut_loops import loop_points
                    try:
                        polylines = loop_points(hit.target.bm, hit.edge, hit.t, self.loop_count,
                                                edge_flow=bpy.context.scene.uv_workbench.multicut_edge_flow)
                    except (ValueError, RuntimeError):
                        polylines = []
                    for line in polylines:
                        self.lines([tuple(world @ co) for co in line], COLORS['loop'], 2.5)
                elif hit.kind == 'EDGE':
                    self.lines([tuple(world @ v.co) for v in hit.edge.verts], COLORS['hover'], 3.0)
                    self.dots([tuple(world @ hit.co)], COLORS['hover'])
                elif hit.kind == 'VERT':
                    self.dots([tuple(world @ hit.vert.co)], COLORS['hover'], 10.0)
                else:
                    self.dots([tuple(world @ hit.co)], COLORS['hover'], 6.0)
            if self.points:
                target = self.points[0][0]
                world = target.obj.matrix_world
                coords = [tuple(world @ p.co) for _, p in self.points]
                self.lines(coords, COLORS['path'])
                if hit is not None and hit.target is target and not self.ctrl:
                    self.lines([coords[-1], tuple(world @ hit.co)], COLORS['path'], 1.0)
                self.dots(coords, COLORS['point'])
        except ReferenceError:
            pass
        finally:
            gpu.state.point_size_set(1.0)
            gpu.state.blend_set('NONE')
            gpu.state.depth_test_set(depth)

    def draw_text(self):
        if bpy.context.region != getattr(self, 'region', None):
            return
        scale = bpy.context.preferences.system.ui_scale or 1.0
        if self.slice_start is not None:
            gpu.state.blend_set('ALPHA')
            self.lines([tuple(self.slice_start), tuple(self.mouse)], COLORS['slice'], 2.0)
            gpu.state.blend_set('NONE')
        blf.size(0, 13 * scale)
        blf.position(0, self.mouse.x + 16 * scale, self.mouse.y + 14 * scale, 0)
        if self.ctrl:
            blf.color(0, 1, .85, .15, 1)
            blf.draw(0, f"{self.loop_count} loop{'s' if self.loop_count > 1 else ''}  ·  wheel: more")
        elif not self.points:
            blf.color(0, .8, .8, .8, .9)
            blf.draw(0, "Ctrl: edge loop")


def end_all():
    for operator in tuple(_RUNNING):
        try:
            operator.finish(bpy.context)
        except (ReferenceError, AttributeError):
            pass
    _RUNNING.clear()


classes = (UVW_OT_multi_cut,)

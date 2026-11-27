"""Inspect edit-mode UV islands and select islands that fail export checks."""

from math import floor, hypot, isfinite, sqrt
from typing import NamedTuple

import bpy
from bpy.props import EnumProperty, IntProperty, PointerProperty

from .command import clear_order, edit_poll
from .topology import UVTopology, edit_objects, leave_corner_selection, set_mode


TOLERANCE = 1e-7
CHECKS = (
    ('OVERLAP', "Overlaps", "Positive-area UV intersections, including stacked islands"),
    ('TILE', "Outside Tile", "Islands that do not fit entirely inside one allowed tile"),
    ('DENSITY', "Texel Density", "Density outside tolerance or islands with zero or invalid area"),
)


def allowed_tiles(context):
    settings = context.scene.uv_workbench
    image = context.space_data.image
    if settings.qa_tile_source == 'IMAGE' and image and image.source == 'TILED':
        numbers = {tile.number for tile in image.tiles}
    else:
        numbers = {settings.qa_tile if settings.qa_tile_source == 'SINGLE' else 1001}
    return {((n - 1001) % 10, (n - 1001) // 10) for n in numbers}


def fits_tile(points, tiles):
    if not all(isfinite(value) for point in points for value in point):
        return False
    u_min = min(point[0] for point in points)
    v_min = min(point[1] for point in points)
    u_max = max(point[0] for point in points)
    v_max = max(point[1] for point in points)
    u_start, v_start = floor(u_min + TOLERANCE), floor(v_min + TOLERANCE)
    # A collapsed island exactly on a grid line can belong to either neighbouring tile.
    for u in (u_start, u_start - 1):
        for v in (v_start, v_start - 1):
            if ((u, v) in tiles and u_min >= u - TOLERANCE and v_min >= v - TOLERANCE
                    and u_max <= u + 1 + TOLERANCE and v_max <= v + 1 + TOLERANCE):
                return True
    return False


class Triangle(NamedTuple):
    low: tuple
    high: tuple
    points: tuple
    axes: tuple
    island: tuple


def intersection(a, b):
    # The separating-axis test rejects zero-width intersections, such as shared seams.
    for axes in (a.axes, b.axes):
        for x, y in axes:
            pa = [u * x + v * y for u, v in a.points]
            pb = [u * x + v * y for u, v in b.points]
            if min(max(pa), max(pb)) - max(min(pa), min(pb)) <= TOLERANCE:
                return False
    return True


def overlapping_islands(triangles):
    if not triangles:
        return set()
    u_min = min(t.low[0] for t in triangles)
    v_min = min(t.low[1] for t in triangles)
    u_span = max(t.high[0] for t in triangles) - u_min
    v_span = max(t.high[1] for t in triangles) - v_min
    count = max(1, round(sqrt(len(triangles) / 8)))
    u_scale, v_scale = count / max(u_span, TOLERANCE), count / max(v_span, TOLERANCE)
    cells = {}
    large = []
    found = set()
    island_count = len({tri.island for tri in triangles})
    for i, tri in enumerate(triangles):
        u0, u1 = (floor((u - u_min) * u_scale) for u in (tri.low[0], tri.high[0]))
        v0, v1 = (floor((v - v_min) * v_scale) for v in (tri.low[1], tri.high[1]))
        if (u1 - u0 + 1) * (v1 - v0 + 1) > 16:
            # Large outliers are compared once to prior triangles, without filling the grid.
            candidates = range(i)
            large.append(i)
        else:
            candidates = set(large)
            for u in range(u0, u1 + 1):
                for v in range(v0, v1 + 1):
                    cell = cells.setdefault((u, v), [])
                    candidates.update(cell)
                    cell.append(i)
        for j in candidates:
            other = triangles[j]
            if tri.island in found and other.island in found:
                continue
            if (min(tri.high[0], other.high[0]) - max(tri.low[0], other.low[0]) > TOLERANCE
                    and min(tri.high[1], other.high[1]) - max(tri.low[1], other.low[1]) > TOLERANCE
                    and intersection(tri, other)):
                found.update((tri.island, other.island))
                if len(found) == island_count:
                    return found
    return found


def scan(context, data, requested):
    settings = context.scene.uv_workbench
    result = {name: set() for name in requested}
    tiles = allowed_tiles(context) if 'TILE' in requested else ()
    triangles = []
    for index, mesh in enumerate(data):
        if 'TILE' in requested:
            for island, (_, nodes) in enumerate(mesh.islands):
                if not fits_tile([tuple(mesh.coords(n)) for n in nodes], tiles):
                    result['TILE'].add((index, island))
        if not ({'DENSITY', 'OVERLAP'} & result.keys()):
            continue
        uv_areas = [0.0] * len(mesh.islands)
        world_areas = [0.0] * len(mesh.islands)
        matrix = mesh.obj.matrix_world.to_3x3()
        for l0, l1, l2 in mesh.bm.calc_loop_triangles():
            island = mesh.face_island.get(l0.face)
            if island is None:
                continue
            a, b, c = (loop[mesh.layer].uv for loop in (l0, l1, l2))
            area = abs((b - a).cross(c - a)) / 2
            uv_areas[island] += area
            if 'DENSITY' in requested:
                u = matrix @ (l1.vert.co - l0.vert.co)
                v = matrix @ (l2.vert.co - l0.vert.co)
                world_areas[island] += u.cross(v).length / 2
            if 'OVERLAP' in requested and isfinite(area) and area > TOLERANCE ** 2:
                points = (tuple(a), tuple(b), tuple(c))
                u, v = zip(*points)
                axes = []
                for x, y in (b - a, c - b, a - c):
                    length = hypot(x, y)
                    axes.append((-y / length, x / length))
                triangles.append(Triangle((min(u), min(v)), (max(u), max(v)), points, tuple(axes), (index, island)))
        if 'DENSITY' in requested:
            target = settings.texel_density
            tolerance = target * settings.qa_density_tolerance / 100
            for island, (uv, world) in enumerate(zip(uv_areas, world_areas)):
                density = settings.map_size * sqrt(uv / world) if min(uv, world) > TOLERANCE ** 2 else 0
                if (not isfinite(density) or density == 0
                        or abs(density - target) > tolerance + target * TOLERANCE):
                    result['DENSITY'].add((index, island))
    if 'OVERLAP' in requested:
        result['OVERLAP'] = overlapping_islands(triangles)
    return result


def source_meshes(context):
    return [mesh for obj in edit_objects(context)
            if (mesh := UVTopology(context, obj, include_unselected=True)).layer and mesh.islands]


def select_issues(context, data, issues):
    leave_corner_selection(context)
    sync = context.tool_settings.use_uv_select_sync
    if not sync:
        # In unsynchronized UV editing, the problem faces must be selected in 3D to be visible.
        # Preserve existing face visibility by expanding the mesh selection to those faces.
        context.tool_settings.mesh_select_mode = (False, False, True)
    set_mode(context, 'ISLAND')
    context.scene.uv_workbench.marking_component = 'SHELL'
    clear_order(context)
    for index, mesh in enumerate(data):
        islands = {island for obj, island in issues if obj == index}
        if not sync:
            for island in islands:
                for face in mesh.islands[island][0]:
                    face.select_set(True)
            mesh.bm.select_flush_mode()
        # Leaving Vertex Face can restore the previous UV Sync setting.
        mesh.sync = sync
        mesh.write_selection('ISLAND', islands)


class UVW_QA_Report(bpy.types.PropertyGroup):
    scene: PointerProperty(type=bpy.types.Scene, options={'SKIP_SAVE'})
    islands: IntProperty(options={'SKIP_SAVE'})
    overlap: IntProperty(options={'SKIP_SAVE'})
    tile: IntProperty(options={'SKIP_SAVE'})
    density: IntProperty(options={'SKIP_SAVE'})


class UVQAOperator:
    @classmethod
    def poll(cls, context):
        return bool(context.area and context.area.ui_type == 'UV' and edit_poll(context))

    def mapped_meshes(self, context):
        data = source_meshes(context)
        if not data:
            self.report({'WARNING'}, "No visible faces with an active UV map")
        return data


class UVW_OT_qa_scan(UVQAOperator, bpy.types.Operator):
    bl_idname = "uv_workbench.qa_scan"
    bl_label = "Scan UVs"
    bl_description = "Check all non-hidden faces of the editable meshes without changing their UV coordinates"

    def execute(self, context):
        report = context.window_manager.uv_workbench_qa
        report.scene = None
        data = self.mapped_meshes(context)
        if not data:
            return {'CANCELLED'}
        findings = scan(context, data, {key for key, _, _ in CHECKS})
        report.islands = sum(len(mesh.islands) for mesh in data)
        for name, islands in findings.items():
            setattr(report, name.lower(), len(islands))
        report.scene = context.scene
        self.report({'INFO'}, f"{len(set().union(*findings.values()))} of {report.islands} islands with issues")
        return {'FINISHED'}


class UVW_OT_qa_select(UVQAOperator, bpy.types.Operator):
    bl_idname = "uv_workbench.qa_select"
    bl_label = "Select UV Issues"
    bl_description = "Recheck the current UVs and select all islands with the chosen issue"
    bl_options = {'UNDO'}

    check: EnumProperty(items=(('ALL', "All Issues", "Check all issue types"), *CHECKS), options={'SKIP_SAVE'})

    def execute(self, context):
        data = self.mapped_meshes(context)
        if not data:
            return {'CANCELLED'}
        checks = {key for key, _, _ in CHECKS} if self.check == 'ALL' else {self.check}
        findings = scan(context, data, checks)
        issues = set().union(*findings.values())
        if not issues:
            self.report({'INFO'}, "No islands with the chosen issue")
            return {'CANCELLED'}
        select_issues(context, data, issues)
        self.report({'INFO'}, f"Selected {len(issues)} islands")
        return {'FINISHED'}


classes = (UVW_QA_Report, UVW_OT_qa_scan, UVW_OT_qa_select)

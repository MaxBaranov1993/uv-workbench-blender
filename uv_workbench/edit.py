"""UV transformations, projections, seam editing and layout commands."""

from collections import defaultdict
from heapq import heappop, heappush
from math import atan2, cos, degrees, floor, pi, radians, sin, sqrt
from random import Random

from mathutils import Vector
from mathutils.geometry import convex_hull_2d
from mathutils.kdtree import KDTree

from .topology import EPSILON, bounds, connected, midpoint, signed_area


def box_point(box, x, y):
    return Vector((box[0][0] + x * (box[0][1] - box[0][0]),
                   box[1][0] + y * (box[1][1] - box[1][0])))


def pivot(context, positions):
    settings = context.scene.uv_workbench
    if settings.pivot_manual:
        return Vector(settings.pivot_uv)
    box = settings.pivot_box if settings.pivot_source == 'AREA' else bounds(positions)
    if settings.pivot_anchor < 0:
        return midpoint(positions) if settings.pivot_source == 'SELECTION' else box_point(box, 0.5, 0.5)
    return box_point(box, (settings.pivot_anchor % 3) / 2, (settings.pivot_anchor // 3) / 2)


def falloff(settings, distance, mapping=None):
    t = max(0.0, 1.0 - distance / settings.soft_radius)
    if settings.soft_curve == 'LINEAR':
        return t
    if settings.soft_curve == 'SHARP':
        return t * t
    if settings.soft_curve == 'ROOT':
        return sqrt(t)
    if settings.soft_curve == 'CONSTANT':
        return float(t > 0)
    if settings.soft_curve == 'CUSTOM':
        if mapping is None:
            mapping = settings.soft_mapping
            if mapping is not None:
                mapping.initialize()
        if mapping is not None and mapping.curves:
            return max(0.0, min(1.0, mapping.evaluate(mapping.curves[0], t)))
    return t * t * (3.0 - 2.0 * t)


def soft_weights(mesh, selected, settings):
    if not settings.soft_enable or not selected:
        return dict.fromkeys(selected, 1.0)
    if settings.soft_space == 'OBJECT':
        return dict.fromkeys(mesh.nodes, 1.0)
    mapping = settings.soft_mapping if settings.soft_curve == 'CUSTOM' else None
    if mapping is not None:
        mapping.initialize()
    if settings.soft_space == 'SURFACE':
        distances = dict.fromkeys(selected, 0.0)
        queue = [(0.0, n) for n in selected]
        positions = {n: mesh.coords(n) for n in mesh.nodes}
        while queue:
            distance, node = heappop(queue)
            if distance > distances[node]:
                continue
            for other in mesh.adj[node]:
                length = distance + (positions[node] - positions[other]).length
                if length < min(settings.soft_radius, distances.get(other, float('inf'))):
                    distances[other] = length
                    heappush(queue, (length, other))
        return {n: falloff(settings, d, mapping) for n, d in distances.items()}
    # VOLUME uses 3D model distance (like Maya's Volume falloff); GLOBAL uses 2D UV distance across UV space.
    coord = mesh.world_position if settings.soft_space == 'VOLUME' else (lambda n: mesh.coords(n).to_3d())
    tree = KDTree(len(selected))
    for n in selected:
        tree.insert(coord(n), n)
    tree.balance()
    return {n: w for n in mesh.nodes if (w := falloff(settings, tree.find(coord(n))[2], mapping)) > 0}


def slide(mesh, node, target, original):
    start = original[node]
    delta = target - start
    offsets = [original[n] - start for n in mesh.adj[node]]
    candidates = [start + edge * min(1.0, max(0.0, delta.dot(edge) / edge.length_squared))
                  for edge in offsets if edge.length_squared > EPSILON ** 2]
    return min(candidates, key=lambda p: (p - target).length_squared, default=start)


def transform(context, data, mode, operation, x=0, y=0, center=None):
    settings = context.scene.uv_workbench
    groups = {mesh: mesh.chosen_nodes(mode) for mesh in data}
    selected = [mesh.coords(n) for mesh, nodes in groups.items() for n in nodes]
    if not selected:
        raise ValueError("Select UV components first")
    center = pivot(context, selected) if center is None else center
    if operation == 'MOVE':
        offset = Vector((x, y))
        if settings.move_snap:
            snapped = Vector(tuple(round(v / settings.move_step) * settings.move_step for v in center + offset))
            offset = snapped - center
        def apply(point):
            result = point + offset
            if settings.move_snap and not settings.retain_spacing:
                result = Vector(tuple(round(v / settings.move_step) * settings.move_step for v in result))
            return result
    elif operation == 'ROTATE':
        angle = round(x / settings.rotate_step) * settings.rotate_step if settings.rotate_snap else x
        c, s = cos(radians(angle)), sin(radians(angle))
        def apply(point):
            u, v = point - center
            return center + Vector((c * u - s * v, s * u + c * v))
    else:
        if operation != 'FLIP':
            if settings.scale_snap:
                x, y = (1.0 + round((v - 1.0) / settings.scale_step) * settings.scale_step for v in (x, y))
            if settings.prevent_negative:
                x, y = max(EPSILON, x), max(EPSILON, y)
        def apply(point):
            return center + Vector(((point.x - center.x) * x, (point.y - center.y) * y))
    for mesh, nodes in groups.items():
        weights = soft_weights(mesh, nodes, settings)
        pairs = mesh.symmetry_pairs(settings.symmetry, settings.topo_axis,
                                    settings.sym_center, settings.sym_tolerance) if settings.symmetry != 'OFF' else {}
        sliding = settings.transform_constraint == 'EDGE'
        before = {n: mesh.coords(n) for n in (mesh.nodes if sliding else weights.keys() | set(pairs.values()))}
        changes = {}
        done = set()
        for n in sorted(weights, key=lambda k: (weights[k], k), reverse=True):
            if n in done:
                continue
            other = pairs.get(n)
            source = before[n]
            target = source.lerp(apply(source), weights[n])
            if sliding:
                target = slide(mesh, n, target, before)
            if other == n:
                axis = int(settings.symmetry == 'UV_V')
                target[axis] = source[axis]
            changes[n] = target
            done.add(n)
            if other is not None and other != n and other not in done:
                delta = target - source
                delta[int(settings.symmetry == 'UV_V')] *= -1
                changes[other] = before[other] + delta
                done.add(other)
        for n, target in changes.items():
            mesh.set_coords(n, target)
        mesh.flush()


def symmetrize(mesh, nodes, settings, pairs=None):
    mapping = settings.symmetry if settings.symmetry != 'OFF' else settings.sym_uv_axis
    if pairs is None:
        pairs = mesh.symmetry_pairs(mapping, settings.topo_axis, settings.sym_center, settings.sym_tolerance)
    axis = int(mapping == 'UV_V')
    sources = {n: mesh.coords(n) for n in nodes}
    for n, point in sources.items():
        other = pairs.get(n)
        if other is None:
            continue
        if other in sources and (point[axis] > settings.sym_center) == (settings.sym_side == 'LOW'):
            continue
        point = point.copy()
        point[axis] = settings.sym_center if other == n else 2 * settings.sym_center - point[axis]
        mesh.set_coords(other, point)


def align(context, data, mode, action, arg, x, y):
    s = context.scene.uv_workbench
    selected = [(m, n) for m in data for n in sorted(m.chosen_nodes(mode))]
    if not selected:
        raise ValueError("Select UV components first")
    points = {(m, n): m.coords(n) for m, n in selected}
    box = bounds(points.values())
    result = {key: co.copy() for key, co in points.items()}
    if action == 'ALIGN':
        axis, side = divmod(arg, 3)
        target = box[axis][0] + (box[axis][1] - box[axis][0]) * side * 0.5
        if mode == 'ISLAND':
            for mesh in data:
                for index in mesh.selected_islands(mode):
                    nodes = mesh.islands[index][1]
                    own = bounds(mesh.coords(n) for n in nodes)[axis]
                    offset = target - (own[0] + (own[1] - own[0]) * side * 0.5)
                    for n in nodes:
                        result[mesh, n][axis] += offset
        else:
            for co in result.values():
                co[axis] = target
    elif action == 'LINEAR':
        center, direction = principal_line(points.values())
        result = {key: center + direction * (co - center).dot(direction) for key, co in points.items()}
    elif action == 'DISTRIBUTE':
        for axis, enabled in enumerate((s.distribute_u, s.distribute_v)):
            if not enabled:
                continue
            order = sorted(points, key=lambda key: points[key][axis])
            low, high = box[axis]
            increment = s.nudge if arg else (high - low) / max(1, len(order) - 1)
            for i, key in enumerate(order):
                result[key][axis] = low + increment * i
    elif action == 'GRID':
        result = {key: Vector((round(co.x * s.grid_u) / s.grid_u, round(co.y * s.grid_v) / s.grid_v))
                  for key, co in points.items()}
    elif action == 'NORMALIZE':
        result = {key: normalize(co, box, s.normalize_u, s.normalize_v, s.normalize_keep_aspect)
                  for key, co in points.items()}
    elif action == 'MATCH':
        tree = KDTree(len(selected))
        for i, key in enumerate(selected):
            tree.insert(points[key].to_3d(), i)
        tree.balance()
        nearby = lambda key: (selected[index] for _, index, _ in
                              tree.find_range(points[key].to_3d(), s.match_tolerance))
        for group in connected(selected, nearby):
            center = midpoint([points[key] for key in group])
            for key in group:
                result[key] = center
    for (mesh, n), co in result.items():
        mesh.set_coords(n, co)
    for mesh in data:
        mesh.flush()


def normalize(co, box, u=True, v=True, keep_aspect=False):
    spans = [end - start for start, end in box]
    uniform = max(spans[i] for i, active in enumerate((u, v)) if active) if u or v else 1.0
    result = co.copy()
    for i, active in enumerate((u, v)):
        if active:
            dim = uniform if keep_aspect else spans[i]
            result[i] = ((co[i] - box[i][0]) / dim + (1 - spans[i] / dim) / 2) if dim > EPSILON else 0.5
    return result


def principal_line(positions):
    points = tuple(positions)
    center = midpoint(points)
    delta = [co - center for co in points]
    angle = 0.5 * atan2(2 * sum(v.x * v.y for v in delta), sum(v.x * v.x - v.y * v.y for v in delta))
    return center, Vector((cos(angle), sin(angle)))


def apply_island(mesh, nodes, fn):
    for n in nodes:
        mesh.set_coords(n, fn(mesh.coords(n)))


def texel(context, data, mode, set_density):
    settings = context.scene.uv_workbench
    shells = []
    for mesh in data:
        selected = mesh.chosen_nodes(mode)
        if not selected:
            continue
        for index in mesh.selected_islands(mode):
            faces, nodes = mesh.islands[index]
            chosen = [f for f in faces if all(mesh.node[l] in selected for l in f.loops)] or faces
            def world_area(face):
                points = [mesh.obj.matrix_world @ l.vert.co for l in face.loops]
                origin = points[0]
                return sum(((a - origin).cross(b - origin) for a, b in zip(points[1:], points[2:])),
                           Vector((0, 0, 0))).length * 0.5
            area3d = sum(world_area(f) for f in chosen)
            area_uv = sum(abs(mesh.winding(f)) for f in chosen)
            if min(area3d, area_uv) > EPSILON ** 2:
                shells.append((mesh, nodes, area3d, area_uv))
    if not shells:
        raise ValueError("Select a mapped shell with nonzero area")
    if not set_density:
        settings.texel_density = settings.map_size * sqrt(sum(s[3] for s in shells) / sum(s[2] for s in shells))
        return
    for mesh, nodes, area3d, area_uv in shells:
        factor = settings.texel_density / (settings.map_size * sqrt(area_uv / area3d))
        center = box_point(bounds(mesh.coords(n) for n in nodes), 0.5, 0.5)
        apply_island(mesh, nodes, lambda co: center + (co - center) * factor)
        mesh.flush()


def all_mesh_edge_loops(edge):
    return [l for f in edge.link_faces if not f.hide for l in f.loops if l.edge == edge]


def cut(mesh, selected_edges):
    if not selected_edges:
        return 0
    affected = {vert for e in selected_edges for vert in e.verts}
    for edge in selected_edges:
        edge.seam = True
    for vert in affected:
        corners = [l for l in vert.link_loops if not l.face.hide]
        groups = defaultdict(list)
        for loop in corners:
            for edge in (loop.edge, loop.link_loop_prev.edge):
                if edge not in selected_edges:
                    groups[edge].append(loop)
        def adjacent(loop):
            return (l for e in (loop.edge, loop.link_loop_prev.edge) for l in groups[e]
                    if mesh.same_corner(loop, l) and mesh.same_corner(
                        loop.link_loop_next if loop.edge == e else loop.link_loop_prev,
                        l.link_loop_next if l.edge == e else l.link_loop_prev))
        fans = list(connected(corners, adjacent))
        by_position = defaultdict(list)
        for fan in fans:
            uv = fan[0][mesh.layer].uv
            by_position[tuple(round(v / EPSILON) for v in uv)].append(fan)
        for groups_at_uv in by_position.values():
            if len(groups_at_uv) < 2:
                continue
            for i, fan in enumerate(groups_at_uv[1:], 1):
                size = i * max(2e-6, fan[0][mesh.layer].uv.length * 3e-7)
                delta = Vector((size, size))
                for loop in fan:
                    loop[mesh.layer].uv += delta
    return len(selected_edges)


def sew(mesh, selected_edges, stitch=False, reverse=False, preferred=None):
    if not selected_edges:
        return 0
    controls = defaultdict(list)
    endpoint_pairs = []
    for e in selected_edges:
        loops = [l for l in all_mesh_edge_loops(e) if l in mesh.node]
        if len(loops) < 2:
            continue
        def stitch_priority(loop):
            island = mesh.face_island[loop.face]
            return (island == preferred) if preferred is not None else island
        loops.sort(key=stitch_priority, reverse=reverse)
        a = loops[0]
        source = mesh.face_island[a.face]
        for b in loops[1:]:
            target = mesh.face_island[b.face]
            ends = (b, b.link_loop_next) if b.vert == a.vert else (b.link_loop_next, b)
            pair = [(mesh.node[x], mesh.node[y]) for x, y in zip((a, a.link_loop_next), ends)]
            endpoint_pairs.extend(pair)
            if stitch and source != target:
                controls[source, target].extend(dict.fromkeys(pair))
        e.seam = False
    if stitch:
        moved = set()
        for (source, target), pair in sorted(controls.items(), key=lambda item: -len(item[1])):
            if source in moved or target in moved:
                continue
            a = [mesh.coords(n) for n, _ in pair]
            b = [mesh.coords(n) for _, n in pair]
            p, q = midpoint(a), midpoint(b)
            dot = sum((v - p).dot(w - q) for v, w in zip(a, b))
            cross = sum((v - p).cross(w - q) for v, w in zip(a, b))
            angle = atan2(cross, dot)
            norm = sum((v - p).length_squared for v in a)
            factor = sqrt(dot * dot + cross * cross) / norm if norm > EPSILON else 1.0
            apply_island(mesh, mesh.islands[source][1], lambda co: rotated(co, p, angle, factor) - p + q)
            moved.add(source)
    welds = defaultdict(set)
    for a, b in endpoint_pairs:
        welds[a].add(b)
        welds[b].add(a)
    for group in connected(welds, welds.__getitem__):
        pinned = [mesh.coords(n) for n in group if mesh.pinned(n)]
        destinations = {b for a, b in endpoint_pairs if a in group and b in group}
        preferred_points = [mesh.coords(n) for n in destinations] if stitch else []
        target = midpoint(pinned or preferred_points or [mesh.coords(n) for n in group])
        for n in group:
            mesh.set_coords(n, target)
    return len(endpoint_pairs)


def rotated(co, center, angle, scale=1.0):
    x, y = (co - center) * scale
    c, s = cos(angle), sin(angle)
    return center + Vector((c * x - s * y, s * x + c * y))


def projection(mesh, action, settings, camera_project=None, *, faces, maya_axis=None):
    if not faces:
        return False
    loops = [l for f in faces for l in f.loops]
    normal = sum((f.normal * (1.0 if action == 'NORMAL' else f.calc_area()) for f in faces), Vector((0, 0, 0)))
    if normal.length_squared < EPSILON:
        normal = max(faces, key=lambda f: f.calc_area()).normal.copy()
    axis = settings.projection_axis
    if maya_axis:
        # Convert Maya's +X, +Y, +Z to Blender's +X, +Z, -Y.
        normal = Vector({'x': (1, 0, 0), 'y': (0, 0, 1), 'z': (0, -1, 0)}[maya_axis])
    elif action == 'BEST_PLANE':
        import numpy as np
        vertices = tuple({l.vert for l in loops})
        if len(vertices) >= 3:
            points = np.array([tuple(v.co) for v in vertices])
            centered = points - points.mean(axis=0)
            _, vectors = np.linalg.eigh(centered.T @ centered)
            projected_normal = Vector(vectors[:, 0])
            normal = -projected_normal if projected_normal.dot(normal) < 0 else projected_normal
        normal.normalize()
    elif action == 'NORMAL' or axis == 'AUTO':
        normal.normalize()
    else:
        normal = Vector(tuple(float(axis == c) for c in 'XYZ'))
    if normal.length_squared < EPSILON:
        normal = Vector((0, 0, 1))
    reference = Vector((0, 0, 1)) if abs(normal.z) < 0.95 else Vector((0, 1, 0))
    horizontal = reference.cross(normal).normalized()
    vertical = normal.cross(horizontal).normalized()
    if action == 'CAMERA':
        values = {l: camera_project(mesh.obj.matrix_world @ l.vert.co) for l in loops}
    else:
        if maya_axis:
            matrix = mesh.obj.matrix_world
            coords = (matrix @ l.vert.co for l in loops)
        else:
            coords = (l.vert.co for l in loops)
        values = {l: Vector((co.dot(horizontal), co.dot(vertical))) for l, co in zip(loops, coords)}
        raw = bounds(values.values())
        keep_aspect = not maya_axis and settings.projection_keep_aspect
        values = {l: normalize(value, raw, keep_aspect=keep_aspect) for l, value in values.items()}
    for loop, point in values.items():
        loop[mesh.layer].uv = point
    mesh.flush()
    return True


def patch_boundary(mesh, faces):
    face_set = set(faces)
    edges = {e for f in faces for e in mesh.face_edges[f]
             if len([l for l in mesh.edges[e] if l.face in face_set]) == 1}
    adjacency = defaultdict(list)
    for a, b in edges:
        adjacency[a].append(b)
        adjacency[b].append(a)
    if not adjacency or any(len(adj) != 2 for adj in adjacency.values()):
        raise ValueError("Use a single simply connected patch with a closed border")
    start = min(adjacency)
    border = [start]
    previous, node = start, adjacency[start][0]
    while node != start and len(border) < len(adjacency):
        border.append(node)
        nxt = next(n for n in adjacency[node] if n != previous)
        previous, node = node, nxt
    if node != start or len(border) != len(adjacency):
        raise ValueError("The selected patch has multiple boundary loops")
    if signed_area([mesh.coords(n) for n in border]) < 0:
        border.reverse()
    return border


def square_patch(mesh, faces, anchors, iterations):
    faces = tuple(faces)
    if not faces:
        raise ValueError("Select a patch of faces")
    border = patch_boundary(mesh, faces)
    if len(border) < 4:
        raise ValueError("The patch needs four boundary UVs")
    corners = [i for i, n in enumerate(border) if n in anchors]
    if anchors and len(corners) != 4:
        raise ValueError("Select exactly four boundary UVs for Contour Stretch")
    corners = corners or [(len(border) * i) // 4 for i in range(4)]
    square = [Vector(v) for v in ((0, 0), (1, 0), (1, 1), (0, 1))]
    fixed = {}
    for i, start in enumerate(corners):
        stop = corners[i + 1] if i < 3 else corners[0] + len(border)
        segment = [border[j % len(border)] for j in range(start, stop + 1)]
        distances = [0.0]
        for a, b in zip(segment, segment[1:]):
            distances.append(distances[-1] + (mesh.world_position(a) - mesh.world_position(b)).length)
        for j, n in enumerate(segment):
            t = distances[j] / distances[-1] if distances[-1] > EPSILON else j / (len(segment) - 1)
            fixed[n] = square[i].lerp(square[(i + 1) % 4], t)
    nodes = {mesh.node[l] for f in faces for l in f.loops}
    neighbors = defaultdict(set)
    for face in faces:
        for a, b in mesh.face_edges[face]:
            neighbors[a].add(b)
            neighbors[b].add(a)
    values = {n: fixed.get(n, Vector((0.5, 0.5))) for n in nodes}
    values.update({n: mesh.coords(n) for n in nodes if mesh.pinned(n)})
    soft = [n for n in nodes if n not in fixed and not mesh.pinned(n)]
    for _ in range(max(30, iterations)):
        for n in soft:
            values[n] = midpoint([values[m] for m in neighbors[n]])
    by_loop = {loop: values[mesh.node[loop]] for face in faces for loop in face.loops}
    return by_loop


def quad_lattice(mesh, faces):
    """Integer grid coordinates of the UVs of a shell made of quads, or ValueError when it is not a regular grid
    (triangles, n-gons, a pole inside the shell, a shell closed on itself)."""
    faces = list(faces)
    if not faces:
        raise ValueError("Select a shell of quads")
    if any(len(face.loops) != 4 for face in faces):
        raise ValueError("Rectify needs a shell made of quads only")
    inside = set(faces)
    lattice = {}
    for loop, cell in zip(faces[0].loops, ((0, 0), (1, 0), (1, 1), (0, 1))):
        lattice[mesh.node[loop]] = cell
    seen, queue = {faces[0]}, [faces[0]]
    for face in queue:
        corners = [mesh.node[loop] for loop in face.loops]
        for k in range(4):
            a, b, behind = corners[k], corners[(k + 1) % 4], corners[k - 1]
            away = (lattice[a][0] - lattice[behind][0], lattice[a][1] - lattice[behind][1])
            for side in mesh.edges[mesh.edge_key(a, b)]:
                other = side.face
                if other in seen or other not in inside:
                    continue
                ring = [mesh.node[loop] for loop in other.loops]
                for base in (a, b):
                    at = ring.index(base)
                    far = ring[(at + 1) % 4] if ring[(at + 1) % 4] not in (a, b) else ring[at - 1]
                    cell = (lattice[base][0] + away[0], lattice[base][1] + away[1])
                    if lattice.setdefault(far, cell) != cell:
                        raise ValueError("Rectify needs a regular grid of quads (no poles inside the shell)")
                seen.add(other)
                queue.append(other)
    if len(seen) != len(faces):
        raise ValueError("Rectify works on one connected shell at a time")
    if len(set(lattice.values())) != len(lattice):
        raise ValueError("Rectify needs a shell that does not close on itself: cut it open first")
    return lattice


def rectify(mesh, faces):
    """RizomUV Rectangularize: a shell of quads becomes a straight grid. Every column is as wide and every row
    as tall as its edges are on the model on average, so the shell gets the proportions of the model; it keeps
    the UV area it had. Pinned UVs move with the rest: a rectangle has no room for them to stay."""
    faces = list(faces)
    lattice = quad_lattice(mesh, faces)
    spans = (defaultdict(list), defaultdict(list))
    world_total = uv_total = 0.0
    edges = {edge for face in faces for edge in mesh.face_edges[face]}
    for a, b in edges:
        (ia, ja), (ib, jb) = lattice[a], lattice[b]
        length = (mesh.world_position(a) - mesh.world_position(b)).length
        world_total += length
        uv_total += (mesh.coords(a) - mesh.coords(b)).length
        if ja == jb:
            spans[0][min(ia, ib)].append(length)
        else:
            spans[1][min(ja, jb)].append(length)

    def positions(axis):
        low = min(cell[axis] for cell in lattice.values())
        high = max(cell[axis] for cell in lattice.values())
        result, value = {low: 0.0}, 0.0
        for index in range(low, high):
            lengths = spans[axis].get(index) or [0.0]
            value += sum(lengths) / len(lengths)
            result[index + 1] = value
        return result

    xs, ys = positions(0), positions(1)
    cells = {(min(lattice[mesh.node[loop]][0] for loop in face.loops),
              min(lattice[mesh.node[loop]][1] for loop in face.loops)) for face in faces}
    grid_area = sum((xs[i + 1] - xs[i]) * (ys[j + 1] - ys[j]) for i, j in cells)
    uv_area = sum(abs(mesh.winding(face)) for face in faces)
    if grid_area > EPSILON ** 2 and uv_area > EPSILON ** 2:
        scale = sqrt(uv_area / grid_area)
    else:
        scale = uv_total / world_total if world_total > EPSILON and uv_total > EPSILON else 1.0
    mirror = -1.0 if sum(mesh.winding(face) for face in faces) < 0 else 1.0  # a flipped shell stays flipped
    flat = {node: Vector((xs[i] * mirror, ys[j])) * scale for node, (i, j) in lattice.items()}
    middle = midpoint(list(flat.values()))
    current = {node: mesh.coords(node) for node in flat}
    centre = midpoint(list(current.values()))
    # Keep the shell the way it lies now: the quarter turn that moves its UVs least.
    turns = ((1, 0, 0, 1), (0, -1, 1, 0), (-1, 0, 0, -1), (0, 1, -1, 0))

    def turned(point, turn):
        x, y = point - middle
        return centre + Vector((turn[0] * x + turn[1] * y, turn[2] * x + turn[3] * y))

    best = min(turns, key=lambda turn: sum((turned(flat[n], turn) - current[n]).length_squared for n in flat))
    for node, point in flat.items():
        mesh.set_coords(node, turned(point, best), pins=False)


def relax(mesh, nodes, iterations, strength=0.5, axis=None, boundary=True):
    selected = set(nodes)
    if boundary:
        selected -= {n for edge in mesh.edges if mesh.boundary(edge) for n in edge}
    selected = {n for n in selected if not mesh.pinned(n) and mesh.adj[n]}
    values = {n: mesh.coords(n) for n in mesh.nodes}
    for _ in range(iterations):
        changes = {}
        for n in selected:
            weighted = [(m, 1 / max(EPSILON, (mesh.world_position(m) - mesh.world_position(n)).length))
                        for m in mesh.adj[n]]
            center = sum((values[m] * w for m, w in weighted), Vector((0, 0))) / sum(w for _, w in weighted)
            target = values[n].lerp(center, strength)
            if axis is not None:
                target[1 - axis] = values[n][1 - axis]
            changes[n] = target
        values.update(changes)
    for n in selected:
        mesh.set_coords(n, values[n])


def straighten(mesh, nodes, settings, shell=False):
    nodes = set(nodes)
    if len(nodes) < 2:
        return
    by_axis = defaultdict(set)
    for a, b in mesh.edges:
        if a not in nodes or b not in nodes:
            continue
        delta = mesh.coords(b) - mesh.coords(a)
        angle = degrees(atan2(abs(delta.y), abs(delta.x)))
        if settings.straight_u and angle <= settings.straight_angle:
            by_axis[1].add((a, b))
        if settings.straight_v and 90 - angle <= settings.straight_angle:
            by_axis[0].add((a, b))
    island_ids = [i for i, (_, ns) in enumerate(mesh.islands) if ns & nodes]
    if shell and len(island_ids) != 1:
        raise ValueError("Straighten Shell needs UVs on a single shell")
    if shell:
        shell_nodes = mesh.islands[island_ids[0]][1]
        border = {n for edge in mesh.edges if mesh.boundary(edge) for n in edge}
        if nodes != shell_nodes and nodes & border and nodes - border:
            raise ValueError("Select a border chain or an internal chain")
        if nodes != shell_nodes and not by_axis:
            center, direction = principal_line(mesh.coords(n) for n in nodes)
            for n in nodes:
                mesh.set_coords(n, center + direction * (mesh.coords(n) - center).dot(direction))
    for index, edges in by_axis.items():
        links = defaultdict(list)
        for a, b in edges:
            links[a].append(b)
            links[b].append(a)
        for chain in connected(links, links.__getitem__):
            use = [n for n in chain if mesh.pinned(n)] or chain
            average = sum(mesh.coords(n)[index] for n in use) / len(use)
            for n in chain:
                co = mesh.coords(n)
                co[index] = average
                mesh.set_coords(n, co)
    if shell and nodes != shell_nodes:
        relax(mesh, shell_nodes - nodes, min(20, settings.iterations), boundary=True)


def straighten_chains(mesh, edges, direction=0):
    """RizomUV's horizontal / vertical edge constraint: every chain of the given edges becomes a straight line
    along U or V. direction: 0 the axis the chain is closest to, 1 horizontal, 2 vertical. The UVs keep their
    order and the spacing of the model, the chain keeps its length. Returns the UVs that were placed."""
    links = defaultdict(set)
    for a, b in edges:
        links[a].add(b)
        links[b].add(a)
    placed = set()
    for chain in connected(list(links), links.__getitem__):
        points = [mesh.coords(n) for n in chain]
        ends = [n for n in chain if len(links[n]) == 1]
        if len(ends) != 2 or any(len(links[n]) > 2 for n in chain):
            continue  # a closed loop or branching edges cannot become one straight line
        order, previous = [ends[0]], None
        while order[-1] != ends[1]:
            following = next(n for n in links[order[-1]] if n != previous)
            previous = order[-1]
            order.append(following)
        delta = mesh.coords(order[-1]) - mesh.coords(order[0])
        along = int(abs(delta.y) > abs(delta.x)) if direction == 0 else direction - 1
        sign = -1.0 if delta[along] < 0 else 1.0
        steps = [(mesh.world_position(a) - mesh.world_position(b)).length for a, b in zip(order, order[1:])]
        length = sum((mesh.coords(a) - mesh.coords(b)).length for a, b in zip(order, order[1:]))
        scale = length / sum(steps) if sum(steps) > EPSILON else 0.0
        centre = midpoint(points)
        offset = -sum(steps) * scale * .5
        for index, n in enumerate(order):
            point = centre.copy()
            point[along] = centre[along] + sign * offset
            mesh.set_coords(n, point, pins=False)
            if index < len(steps):
                offset += steps[index] * scale
        placed.update(order)
    return placed


def carry_back(mesh, nodes, targets):
    """After a solve that let held UVs drift (Blender's Minimum Stretch treats pins as a strong wish, and the
    result is fitted to the old bounds): turn, scale and move the shell so the held UVs are back on their
    places as well as a rigid motion allows, then put them there exactly."""
    held = [n for n in targets if n in nodes]
    if len(held) < 2:
        return
    now = [complex(*mesh.coords(n)) for n in held]
    want = [complex(*targets[n]) for n in held]
    now_mid, want_mid = sum(now) / len(now), sum(want) / len(want)
    spread = sum(abs(p - now_mid) ** 2 for p in now)
    if spread <= EPSILON ** 2:
        return
    turn = sum((w - want_mid) * (p - now_mid).conjugate() for p, w in zip(now, want)) / spread
    for n in nodes:
        point = (complex(*mesh.coords(n)) - now_mid) * turn + want_mid
        mesh.set_coords(n, Vector((point.real, point.imag)), pins=False)
    for n in held:
        mesh.set_coords(n, targets[n], pins=False)


def flat_region(mesh, faces, angle):
    """RizomUV's magic wand: the faces reached from the given ones across edges that bend less than the angle."""
    visible = set(mesh.faces)
    limit = cos(radians(angle))
    region, queue = set(faces), list(faces)
    for face in queue:
        for edge in face.edges:
            for other in edge.link_faces:
                if other not in region and other in visible and face.normal.dot(other.normal) >= limit:
                    region.add(other)
                    queue.append(other)
    return region


def orientation(mesh, nodes, edges=None):
    if edges:
        vectors = [mesh.coords(b) - mesh.coords(a) for a, b in edges]
        x = sum(v.length * cos(4 * atan2(v.y, v.x)) for v in vectors)
        y = sum(v.length * sin(4 * atan2(v.y, v.x)) for v in vectors)
        return -atan2(y, x) / 4
    points = [mesh.coords(n) for n in nodes]
    hull = convex_hull_2d(points)
    best = (float('inf'), 0.0)
    for a, b in zip(hull, hull[1:] + hull[:1]):
        edge = points[b] - points[a]
        angle = (-atan2(edge.y, edge.x) + pi / 4) % (pi / 2) - pi / 4
        box = bounds(rotated(v, Vector((0, 0)), angle) for v in (points[n] for n in hull))
        area = (box[0][1] - box[0][0]) * (box[1][1] - box[1][0])
        if area < best[0]:
            best = area, angle
    return best[1]


def shape_signature(mesh, index, tolerance):
    faces, nodes = mesh.islands[index]
    edges = {e for f in faces for e in mesh.face_edges[f]}
    scale = max((mesh.coords(a) - mesh.coords(b)).length for a, b in edges) if edges else 1.0
    ratio = max(scale * tolerance, EPSILON)
    return (len(nodes), tuple(sorted(len(f.loops) for f in faces)),
            tuple(sorted(round((mesh.coords(a) - mesh.coords(b)).length / ratio) for a, b in edges)))


def snap_area(mesh, nodes, s, index):
    x, y = (index % 3) / 2, (index // 3) / 2
    start = box_point(bounds(mesh.coords(n) for n in nodes), x, y)
    target = box_point(s.snap_box, x, y)
    apply_island(mesh, nodes, lambda co: co + target - start)


def arrange(context, data, mode, action, arg, order_rank):
    s = context.scene.uv_workbench
    shells = [(m, i, m.islands[i][1]) for m in data for i in m.selected_islands(mode)]
    if not shells:
        raise ValueError("Select a UV shell or components on it")
    shells.sort(key=lambda item: order_rank(item[0], item[2]))
    if action == 'SNAP_AREA':
        for mesh, _, nodes in shells:
            snap_area(mesh, nodes, s, arg)
    elif action in {'SNAP_TOGETHER', 'SNAP_STACK'}:
        points = [(m, ns, sorted(m.chosen_nodes(mode) & ns)) for m, _, ns in shells]
        if len(points) < 2 or (action == 'SNAP_TOGETHER' and len(points) != 2):
            raise ValueError("Select an anchor UV on each shell. Snap Together uses two shells")
        anchor = lambda mesh, nodes: mesh.coords(max(nodes, key=lambda n: order_rank(mesh, {n})))
        if action == 'SNAP_TOGETHER' and s.snap_reverse:
            points.reverse()
        ref, _, selected = points.pop()
        target = anchor(ref, selected)
        for mesh, nodes, selected in points:
            offset = target - anchor(mesh, selected)
            apply_island(mesh, nodes, lambda co: co + offset)
    elif action in {'DISTRIBUTE_SHELLS', 'TARGET', 'LAYOUT_ALONG', 'UNSTACK'}:
        axis = (int(s.layout_axis == 'V') if action == 'LAYOUT_ALONG' else arg // 2)
        sign = -1 if arg % 2 and action == 'DISTRIBUTE_SHELLS' else 1
        boxes = [(m, nodes, bounds(m.coords(n) for n in nodes)) for m, _, nodes in shells]
        if action == 'TARGET' and len(boxes) >= 2:
            first, last = boxes[0][2], boxes[-1][2]
            delta = box_point(last, .5, .5) - box_point(first, .5, .5)
            axis = int(abs(delta.y) > abs(delta.x))
            ordered = sorted(boxes, key=lambda item: sum(item[2][axis]))
            span = ordered[-1][2][axis][1] - ordered[0][2][axis][0]
            padding = max(0.0, (span - sum(b[axis][1] - b[axis][0] for _, _, b in ordered)) /
                          (len(ordered) - 1))
        else:
            padding = s.shell_padding
        boxes.sort(key=lambda item: sign * sum(item[2][axis]))
        head = 0.0 if action == 'LAYOUT_ALONG' else boxes[0][2][axis][int(sign < 0)]
        placed = []
        for mesh, nodes, box in boxes:
            start, end = box[axis][::sign]
            if action == 'UNSTACK':
                collides = lambda a, b: all(max(x[0], y[0]) < min(x[1], y[1]) - EPSILON for x, y in zip(a, b))
                offset = 0.0
                candidate = box
                while any(collides(candidate, other) for other in placed):
                    offset = max(other[axis][1] + max(padding, EPSILON) - box[axis][0]
                                 for other in placed if collides(candidate, other))
                    moved = tuple(v + offset for v in box[axis])
                    candidate = tuple(moved if i == axis else b for i, b in enumerate(box))
                placed.append(candidate)
            else:
                offset = head - start
                head += end - start + sign * padding
            move = Vector((offset, 0) if axis == 0 else (0, offset))
            apply_island(mesh, nodes, lambda co: co + move)
    elif action == 'STACK_SIMILAR':
        signatures = defaultdict(list)
        for mesh, index, nodes in shells:
            signatures[shape_signature(mesh, index, s.stack_tolerance)].append((mesh, nodes))
        for cluster in signatures.values():
            if len(cluster) < 2:
                continue
            ref, nodes = cluster[0]
            center = box_point(bounds(ref.coords(n) for n in nodes), 0.5, 0.5)
            ref_angle = orientation(ref, nodes)
            reference = [rotated(ref.coords(n), center, ref_angle) for n in sorted(nodes)]
            tree = KDTree(len(reference))
            for i, point in enumerate(reference):
                tree.insert(point.to_3d(), i)
            tree.balance()
            for mesh, nodes in cluster[1:]:
                own = box_point(bounds(mesh.coords(n) for n in nodes), 0.5, 0.5)
                angle = orientation(mesh, nodes)
                candidates = [angle + i * pi / 2 for i in range(4)]
                angle = min(candidates, key=lambda a: sum(tree.find(
                    (rotated(mesh.coords(n), own, a) - own + center).to_3d())[2] ** 2 for n in nodes))
                apply_island(mesh, nodes, lambda co: rotated(co, own, angle - ref_angle) - own + center)
    else:
        rng = Random(s.random_seed)
        for mesh, _, nodes in shells:
            center = box_point(bounds(mesh.coords(n) for n in nodes), 0.5, 0.5)
            target, angle, scale = center, 0.0, 1.0
            if action in {'ORIENT', 'ORIENT_EDGE', 'STACK_ORIENT'}:
                edges = mesh.chosen_edges(mode) if action == 'ORIENT_EDGE' else ()
                if action == 'ORIENT_EDGE' and not edges:
                    raise ValueError("Select one or more UV edges")
                angle = orientation(mesh, nodes, [e for e in edges if set(e) <= nodes])
            if action in {'STACK', 'STACK_ORIENT'}:
                target = Vector((0.5, 0.5))
            if action == 'GATHER':
                target = center - Vector((floor(center.x), floor(center.y)))
            if action == 'RANDOM':
                target = center + Vector((rng.uniform(-s.random_u, s.random_u), rng.uniform(-s.random_v, s.random_v)))
                angle = radians(rng.uniform(-s.random_rotate, s.random_rotate))
                scale = max(EPSILON, 1.0 + rng.uniform(-s.random_scale, s.random_scale))
            apply_island(mesh, nodes, lambda co: rotated(co, center, angle, scale) - center + target)
    for mesh in data:
        mesh.flush()


def measure(data, mode, s):
    selected = [m.coords(n) for m in data for n in m.chosen_nodes(mode)]
    if len(selected) < 2:
        raise ValueError("Select at least two UVs")
    if len(selected) == 2:
        a, b = selected
    else:
        hull = convex_hull_2d(selected)
        points = [selected[i] for i in hull] or selected
        a = b = points[0]
        if len(points) >= 2:
            a, b = max(((a, b) for i, a in enumerate(points) for b in points[i + 1:]),
                       key=lambda pair: (pair[0] - pair[1]).length_squared)
    d = b - a
    if d.x < 0:
        d = -d
    return {'U': lambda: abs(d.x), 'V': lambda: abs(d.y), 'PIXEL': lambda: d.length * s.map_size,
            'ANGLE': lambda: degrees(atan2(d.y, d.x))}[s.measure_mode]()

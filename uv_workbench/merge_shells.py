"""Merge Shells: turn overlapping / touching pieces of a mesh into one clean, welded shell.

The pieces of the mesh (connected parts, e.g. the boxes of a window frame or wall segments) are classified as
closed (watertight, outward facing) or open. The closed pieces that overlap or touch are combined with a Boolean
union (Manifold solver, Exact solver as fallback), which deletes every face or part of a face inside another
piece and the faces where two pieces touch back to back, and cuts the remaining faces along the intersection
lines. Open pieces near closed ones are cut by them (Exact solver) and keep only what lies outside; the closed
surface is cut along the open pieces (by subtracting them made double-sided, which only cuts) so the two can be
welded; open pieces crossing each other are cut the same way. Duplicate pieces and coincident faces left after
that (duplicates, back-to-back contact faces) are removed and all coincident vertices are welded.

Face data (material, smooth, custom face attributes) is copied back from the face each output face came from;
edge data (seams, sharp edges, creases, ...) from the original edge an output edge lies on, so new cut edges stay
clean; point data from the original vertex or interpolated in the original face; UVs and other corner data are
interpolated by the Boolean solver.
"""

from collections import defaultdict

import bmesh
import bpy
from mathutils import Vector
from mathutils.geometry import intersect_point_line
from mathutils.interpolate import poly_3d_calc
from mathutils.kdtree import KDTree
import numpy as np

TAG = "_uvw_merge_src"          # face attribute: index + 1 of the input face an output face comes from
OPEN, CLOSED = 0, 1
DISSOLVE_ANGLE = 0.0175         # ~1 degree: "coplanar" for the optional limited dissolve

_ATTRIBUTE_ACCESS = {
    'FLOAT': ('value', 1, np.float32), 'INT': ('value', 1, np.int32), 'INT8': ('value', 1, np.int32),
    'BOOLEAN': ('value', 1, bool), 'FLOAT_VECTOR': ('vector', 3, np.float32), 'FLOAT2': ('vector', 2, np.float32),
    'FLOAT_COLOR': ('color', 4, np.float32), 'BYTE_COLOR': ('color', 4, np.float32),
    'INT32_2D': ('value', 2, np.int32), 'INT16_2D': ('value', 2, np.int32), 'QUATERNION': ('value', 4, np.float32),
    'FLOAT4X4': ('value', 16, np.float32),
}


# --------------------------------------------------------------------------- public API

def merge_shells(context, objects=None, *, distance=1e-4, dissolve=False):
    """Delete the faces where the pieces of the mesh overlap or touch and weld them into one shell.

    objects: meshes to process (default: the selected editable meshes, in Edit Mode the edited ones; always their
    whole mesh). Several objects are combined into the active one first (like Join). Returns
    {"pieces_before", "pieces_after", "faces_removed", "verts_welded"}; raises ValueError (mesh unchanged)
    when there is nothing to do or the input cannot be processed.
    """
    distance = max(float(distance), 0.0)
    editing = context.mode == 'EDIT_MESH'
    if objects is None:
        candidates = context.objects_in_mode_unique_data if editing else context.selected_editable_objects
        objects = [o for o in candidates if o.type == 'MESH']
    else:
        objects = list(dict.fromkeys(objects))
        if any(o is None or o.type != 'MESH' for o in objects):
            raise ValueError("Merge Shells works on mesh objects only")
    if not objects:
        raise ValueError("Select a mesh")
    for obj in objects:
        if obj.data.shape_keys:
            raise ValueError(f"{obj.name} has shape keys: apply or remove them first")
        if obj.library or obj.data.library or getattr(obj.data, "override_library", None):
            raise ValueError(f"{obj.name} is linked from a library and cannot be edited")
    active = context.view_layer.objects.active
    in_mode = list(context.objects_in_mode) if editing else []
    if editing:
        for obj in in_mode:
            obj.update_from_editmode()
    target = active if active in objects else objects[0]
    others = [o for o in objects if o is not target]
    materials = [slot.material for slot in target.material_slots]
    group_names = list(dict.fromkeys(group.name for obj in (target, *others) for group in obj.vertex_groups))
    groups = {name: index for index, name in enumerate(group_names)}
    if others and not materials and any(obj.material_slots for obj in others):
        materials.append(None)
    scratch = []
    output = bmesh.new()
    try:
        if others:
            source = combined_mesh(target, others, materials, groups)
            scratch.append(source)
        elif editing:
            # In Edit Mode the attributes of the mesh itself are the edit-mesh layers: work on a synced copy.
            source = target.data.copy()
            scratch.append(source)
        else:
            source = target.data
        try:
            result, stats = compute(source, distance, dissolve)
        except NothingToDo as error:
            raise ValueError(str(error)) from None
        scratch.append(result)
        output.from_mesh(result)
        # No temporary data should be included in the undo snapshot.
        for mesh in scratch:
            bpy.data.meshes.remove(mesh)
        scratch.clear()
        # Decide what stays before the combined objects are deleted (a deleted object cannot be asked anything).
        removed = {o.name for o in others}
        survivors = [o for o in in_mode if o.name not in removed]
        if editing:
            # Blender's mesh and object undo stacks both need a snapshot around the mode change.
            bpy.ops.ed.undo_push(message="Before Merge Shells")
            if 'FINISHED' not in bpy.ops.object.mode_set(mode='OBJECT'):
                raise ValueError("Could not leave Edit Mode")
        try:
            commit(target, others, materials, group_names, output)
        finally:
            if editing:
                members = set(survivors) | {target}
                changed = set(context.selected_objects) ^ members
                for obj in changed:
                    obj.select_set(obj in members)
                context.view_layer.objects.active = target
                try:
                    bpy.ops.object.mode_set(mode='EDIT')
                finally:
                    for obj in changed:
                        obj.select_set(obj not in members)
    finally:
        output.free()
        for mesh in scratch:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
    return stats


class NothingToDo(ValueError):
    pass


# --------------------------------------------------------------------------- combine / commit

def combined_mesh(target, others, materials, groups):
    """Copy the operands into the target's space, with matching UV maps, materials and vertex groups."""
    to_local = target.matrix_world.inverted_safe()
    bm = bmesh.new()
    target_uvs = [uv.name for uv in target.data.uv_layers]
    try:
        bm.from_mesh(target.data)
        for obj in others:
            mesh = obj.data.copy()
            try:
                matrix = to_local @ obj.matrix_world
                mesh.transform(matrix)
                if matrix.determinant() < 0:
                    mesh.flip_normals()
                names = {uv.name for uv in mesh.uv_layers}
                for i, uv in enumerate(mesh.uv_layers):
                    if uv.name not in target_uvs and i < len(target_uvs) and target_uvs[i] not in names:
                        uv.name = target_uvs[i]
                remap = []
                for material in [slot.material for slot in obj.material_slots] or [None]:
                    if material not in materials and (materials or material is not None):
                        materials.append(material)
                    remap.append(materials.index(material) if materials else 0)
                if mesh.polygons:
                    indices = np.zeros(len(mesh.polygons), np.int32)
                    mesh.polygons.foreach_get("material_index", indices)
                    indices = np.array(remap, np.int32)[np.clip(indices, 0, len(remap) - 1)]
                    mesh.polygons.foreach_set("material_index", indices)
                bm.verts.index_update()
                first = len(bm.verts)
                bm.from_mesh(mesh)
                deform = bm.verts.layers.deform.active
                if deform is not None:
                    bm.verts.ensure_lookup_table()
                    lookup = [groups[group.name] for group in obj.vertex_groups]
                    for vertex in bm.verts[first:]:
                        weights = vertex[deform]
                        mapped = [(lookup[i], weight) for i, weight in weights.items() if i < len(lookup)]
                        weights.clear()
                        for index, weight in mapped:
                            weights[index] = weight
            finally:
                bpy.data.meshes.remove(mesh)
        result = bpy.data.meshes.new("Merge Shells combined")
        bm.to_mesh(result)
        return result
    finally:
        bm.free()


def commit(target, others, materials, group_names, result):
    mesh = target.data
    if mesh.users > 1:
        mesh = mesh.copy()
        target.data = mesh
    active_uv = mesh.uv_layers.active.name if mesh.uv_layers.active else None
    render_uv = next((uv.name for uv in mesh.uv_layers if uv.active_render), None)
    color = mesh.color_attributes.active_color_name if mesh.color_attributes else None
    render_color = mesh.color_attributes.render_color_index if mesh.color_attributes else -1
    render_color = mesh.color_attributes[render_color].name if render_color >= 0 else None
    for material in materials[len(mesh.materials):]:
        mesh.materials.append(material)
    for name in group_names[len(target.vertex_groups):]:
        target.vertex_groups.new(name=name)
    result.to_mesh(mesh)
    if active_uv and active_uv in mesh.uv_layers:
        mesh.uv_layers.active = mesh.uv_layers[active_uv]
    if render_uv and render_uv in mesh.uv_layers:
        mesh.uv_layers[render_uv].active_render = True
    if color and color in mesh.color_attributes:
        mesh.color_attributes.active_color_name = color
    if render_color and render_color in mesh.color_attributes:
        mesh.color_attributes.render_color_index = list(mesh.color_attributes).index(
            mesh.color_attributes[render_color])
    mesh.update()
    consumed = set(others)
    # Keep the pose of any child that remains in the scene when its parent is absorbed.
    children = {child: child.matrix_world.copy() for obj in others for child in obj.children
                if child not in consumed}
    for child, matrix in children.items():
        child.parent = None
        child.matrix_world = matrix
    for obj in others:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        if data.users == 0:
            bpy.data.meshes.remove(data)


# --------------------------------------------------------------------------- the merge

def compute(source, distance, dissolve):
    """A new mesh with the merged shell of `source` (not modified) and the statistics."""
    bm = bmesh.new()
    bm.from_mesh(source)
    try:
        return _compute(bm, source, distance, dissolve)
    finally:
        bm.free()


def _compute(bm, source, distance, dissolve):
    if not bm.faces:
        raise NothingToDo("The mesh has no faces")
    tolerance = max(distance, 1e-6)
    n_faces = len(bm.faces)
    tag = bm.faces.layers.int.new(TAG)
    for i, f in enumerate(bm.faces):
        f[tag] = i + 1
    input_kd = kd_tree([v.co for v in bm.verts])
    pieces = components(bm)
    pieces_before = len(pieces)

    # Weld inside each piece (a box exported with split vertices is still one closed box), then the open pieces
    # among themselves (six separate quads may form a box).
    for piece in pieces:
        bmesh.ops.remove_doubles(bm, verts=list({v for f in piece for v in f.verts}), dist=distance)
    pieces = [(p, is_closed(p)) for p in components(bm)]
    loose = [p for p, closed in pieces if not closed]
    if len(loose) > 1:
        before = len(bm.verts)
        bmesh.ops.remove_doubles(bm, verts=list({v for p in loose for f in p for v in f.verts}), dist=distance)
        if len(bm.verts) != before:
            pieces = [(p, is_closed(p)) for p in components(bm)]

    # Identical copies of a piece (pasted twice): keep one.
    unique = []
    seen = {}
    for piece, closed in pieces:
        lo, hi = bounds(piece)
        rough = (len(piece), tuple(round(c / tolerance) for c in (*lo, *hi)))
        if rough in seen:
            key = frozenset(face_key(f, tolerance) for f in piece)
            if key in seen[rough]:
                bmesh.ops.delete(bm, geom=piece, context='FACES')
                continue
            seen[rough].add(key)
        else:
            # The key of the first piece with this size is only needed once a second one turns up.
            seen[rough] = LazyKeys(piece, tolerance)
        unique.append((piece, closed))

    temp = []           # every temporary mesh; all are removed except the returned result
    out = bmesh.new()
    try:
        # The welded input, before any cut: where the output edges, vertices and faces take their data from.
        base = new_mesh(temp, "Merge Shells base")
        bm.to_mesh(base)
        base_edges = face_edges(bm, tag)
        bm.verts.index_update()
        base_kd = kd_tree([v.co for v in bm.verts])
        base_corners = {f[tag]: [(v.index, v.co.copy()) for v in f.verts] for f in bm.faces}

        info = describe(unique, tolerance)
        if cut_open_crossings(bm, info, temp):
            info = describe([(p, is_closed(p)) for p in components(bm)], tolerance)
        kind = np.full(n_faces + 1, OPEN, np.int8)
        piece_of = np.zeros(n_faces + 1, np.int32)
        for index, (piece, closed, _, _) in enumerate(info):
            for f in piece:
                kind[f[tag]] = CLOSED if closed else OPEN
                piece_of[f[tag]] = index
        closed = [i for i, p in enumerate(info) if p[1]]
        opened = [i for i, p in enumerate(info) if not p[1]]
        touching = overlapping(info, closed, closed)
        union = sorted({i for pair in touching for i in pair})
        near = overlapping(info, closed, opened)
        near_open = sorted({j for _, j in near})
        near_closed = sorted({i for i, _ in near} - set(union))
        untouched = sorted(set(range(len(info))) - set(union) - set(near_open) - set(near_closed))
        faces_of = lambda indices: [f for i in indices for f in info[i][0]]
        parts = [piece_mesh(bm, faces_of(untouched), temp, keep_loose=True)]
        closed_part = None
        if union:
            # Pieces that do not touch can share one operand mesh: few operands, few mesh copies.
            layers = colour(union, touching)
            meshes = [piece_mesh(bm, faces_of(layer), temp) for layer in layers]
            closed_part = union_meshes(meshes, temp) if len(meshes) > 1 else meshes[0]
        if near_closed:
            closed_part = join_meshes([m for m in (closed_part, piece_mesh(bm, faces_of(near_closed), temp)) if m],
                                      temp)
        if near_open:
            open_mesh = piece_mesh(bm, faces_of(near_open), temp)
            parts += cut_open(open_mesh, closed_part, temp)
        elif closed_part is not None:
            parts.append(closed_part)
        for mesh in parts:
            out.from_mesh(mesh)
        out_tag = out.faces.layers.int.get(TAG)
        if out_tag is None or any(not 1 <= f[out_tag] <= n_faces for f in out.faces):
            raise ValueError("Merge Shells could not identify the original faces")
        remove_coincident(out, out_tag, kind, tolerance)
        bmesh.ops.remove_doubles(out, verts=out.verts, dist=distance)
        if split_t_junctions(out, tolerance):
            bmesh.ops.remove_doubles(out, verts=out.verts, dist=distance)
        # Face material and shading from the input face (the Manifold solver does not keep material indices);
        # the other face attributes are copied on the final mesh.
        materials = np.zeros(len(source.polygons), np.int32)
        source.polygons.foreach_get("material_index", materials)
        smooth = np.zeros(len(source.polygons), bool)
        source.polygons.foreach_get("use_smooth", smooth)
        for f in out.faces:
            f.material_index = int(materials[f[out_tag] - 1])
            f.smooth = bool(smooth[f[out_tag] - 1])
        src_edge = edge_sources(out, out_tag, base_edges, tolerance)
        if dissolve:
            layer = out.edges.layers.int.new("_uvw_merge_edge")
            for e, index in zip(out.edges, src_edge):
                e[layer] = index
                if index < 0:   # a cut edge: no seam or sharp flag interpolated by the solver
                    e.seam, e.smooth = False, True
            # Only where the merge made edges: cut edges and edges between faces of different pieces.
            joints = [e for e in out.edges if e.link_faces and (
                e[layer] < 0 or len({piece_of[f[out_tag]] for f in e.link_faces}) > 1)]
            if joints:
                bmesh.ops.dissolve_limit(out, angle_limit=DISSOLVE_ANGLE, use_dissolve_boundaries=False,
                                         verts=list({v for e in joints for v in e.verts}), edges=joints,
                                         delimit={'MATERIAL', 'SEAM', 'SHARP'})
            src_edge = [e[layer] for e in out.edges]
            out.edges.layers.int.remove(layer)
        tags = [f[out_tag] for f in out.faces]
        point_src = point_sources(out, out_tag, base_kd, base_corners, tolerance)
        pieces_after = len(components(out))
        welded = sum(max(0, len(input_kd.find_range(v.co, tolerance)) - 1) for v in out.verts)
        result = new_mesh(temp, "Merge Shells result")
        deform = out.verts.layers.deform.active
        if deform is not None:
            # The temporary mesh has no vertex group names. Rebuild weights after validation.
            out.verts.layers.deform.remove(deform)
        out.to_mesh(result)
        if result.validate(clean_customdata=False):
            raise ValueError("Merge Shells could not produce a valid mesh")
        faces_removed = n_faces - len(set(tags))
        if (not faces_removed and not welded and len(result.polygons) == n_faces
                and len(result.vertices) == len(source.vertices)):
            raise NothingToDo("Nothing to merge: the pieces do not overlap or touch")
        restore_attributes(result, source, base, np.array(tags, np.int64) - 1, np.array(src_edge, np.int64),
                           point_src)
        result.attributes.remove(result.attributes[TAG])
        restore_deform(result, base, point_src)
        temp.remove(result)
        return result, {"pieces_before": pieces_before, "pieces_after": pieces_after,
                        "faces_removed": faces_removed, "verts_welded": welded}
    finally:
        out.free()
        for mesh in temp:
            bpy.data.meshes.remove(mesh)


# --------------------------------------------------------------------------- helpers: topology

def components(bm):
    """Face lists of the connected pieces (faces sharing a vertex)."""
    seen = set()
    result = []
    for start in bm.faces:
        if start in seen:
            continue
        seen.add(start)
        piece, stack = [start], [start]
        while stack:
            for v in stack.pop().verts:
                for f in v.link_faces:
                    if f not in seen:
                        seen.add(f)
                        piece.append(f)
                        stack.append(f)
        result.append(piece)
    return result


def is_closed(piece):
    """Watertight, consistently wound, outward facing (positive volume). `piece` is a whole connected part."""
    edges = {e for f in piece for e in f.edges}
    if not all(e.is_contiguous for e in edges):
        return False
    verts = {v for e in edges for v in e.verts}
    if not all(v.is_manifold for v in verts):
        return False
    lo, hi = bounds(piece)
    centre = (lo + hi) / 2
    volume = 0.0
    for f in piece:
        cos = [v.co - centre for v in f.verts]
        a = cos[0]
        for b, c in zip(cos[1:], cos[2:]):
            volume += a.dot(b.cross(c))
    size = max((hi - lo).length, 1e-12)
    return volume / 6 > 1e-9 * size ** 3


def bounds(faces):
    xs, ys, zs = zip(*(v.co for f in faces for v in f.verts))
    return Vector((min(xs), min(ys), min(zs))), Vector((max(xs), max(ys), max(zs)))


def overlapping(info, first, second):
    """Index pairs (i in first, j in second, i != j) whose bounding boxes overlap (sweep along x)."""
    events = sorted([(info[i][2].x, 0, i) for i in first] + [(info[j][2].x, 1, j) for j in second])
    active_a, active_b, pairs = [], [], set()
    for x, side, k in events:
        active_a = [i for i in active_a if info[i][3].x >= x]
        active_b = [j for j in active_b if info[j][3].x >= x]
        lo, hi = info[k][2], info[k][3]
        against = active_b if side == 0 else active_a
        for other in against:
            olo, ohi = info[other][2], info[other][3]
            if other != k and lo.y <= ohi.y and olo.y <= hi.y and lo.z <= ohi.z and olo.z <= hi.z:
                pairs.add((k, other) if side == 0 else (other, k))
        (active_a if side == 0 else active_b).append(k)
    if first is second or set(first) == set(second):
        pairs |= {(j, i) for i, j in pairs}
    return sorted(pairs)


class LazyKeys:
    """A set of piece keys that computes the key of its first piece only when asked."""

    def __init__(self, piece, tolerance):
        self.piece, self.tolerance, self.keys = piece, tolerance, None

    def _fill(self):
        if self.keys is None:
            self.keys = {frozenset(face_key(f, self.tolerance) for f in self.piece)}

    def __contains__(self, key):
        self._fill()
        return key in self.keys

    def add(self, key):
        self._fill()
        self.keys.add(key)


def describe(pieces, tolerance):
    """(faces, closed, low corner, high corner) per piece, the box grown by the tolerance."""
    grow = Vector((tolerance,) * 3)
    return [(piece, closed, *(lambda lo, hi: (lo - grow, hi + grow))(*bounds(piece))) for piece, closed in pieces]


def colour(nodes, pairs):
    """Groups of nodes without a pair inside a group (greedy graph colouring, most connected first)."""
    links = defaultdict(set)
    for i, j in pairs:
        links[i].add(j)
        links[j].add(i)
    colours = {}
    for node in sorted(nodes, key=lambda n: -len(links[n])):
        used = {colours[n] for n in links[node] if n in colours}
        colours[node] = next(c for c in range(len(used) + 1) if c not in used)
    groups = defaultdict(list)
    for node in nodes:
        groups[colours[node]].append(node)
    return [groups[c] for c in sorted(groups)]


def face_key(face, tolerance):
    return frozenset(tuple(round(c / tolerance) for c in v.co) for v in face.verts)


def kd_tree(points):
    points = list(points)
    tree = KDTree(max(len(points), 1))
    for i, co in enumerate(points):
        tree.insert(co, i)
    tree.balance()
    return tree


def face_edges(bm, tag):
    """For each input face (by tag): its edges as (edge index, start, end) of the welded input; under the key
    None the loose edges by their end points."""
    bm.edges.index_update()
    result = {None: {}}
    for f in bm.faces:
        result[f[tag]] = [(e.index, e.verts[0].co.copy(), e.verts[1].co.copy()) for e in f.edges]
    for e in bm.edges:
        if not e.link_faces:
            result[None][frozenset(tuple(v.co) for v in e.verts)] = e.index
    return result


def on_segment(point, a, b, tolerance):
    closest, t = intersect_point_line(point, a, b)
    return -1e-6 <= t <= 1 + 1e-6 and (closest - point).length <= tolerance


def edge_sources(bm, tag, base_edges, tolerance):
    """Per output edge: the index of the input edge it lies on (it is that edge or a piece of it), else -1."""
    result = []
    for e in bm.edges:
        a, b = e.verts[0].co, e.verts[1].co
        found = -1 if e.link_faces else base_edges[None].get(frozenset((tuple(a), tuple(b))), -1)
        for f in e.link_faces:
            for index, p, q in base_edges.get(f[tag], ()):
                if on_segment(a, p, q, tolerance) and on_segment(b, p, q, tolerance):
                    found = index
                    break
            if found >= 0:
                break
        result.append(found)
    return result


def split_t_junctions(bm, tolerance):
    """Split open edges that have another vertex lying on them (an open piece ending on a cut whose edge the
    solver split once more), so the following weld connects them by edges. Returns whether anything was split."""
    border = [e for e in bm.edges if len(e.link_faces) == 1]
    if not border:
        return False
    tree = kd_tree([v.co for v in bm.verts])
    bm.verts.ensure_lookup_table()
    splits = []
    for e in border:
        a, b = e.verts[0].co, e.verts[1].co
        length = (b - a).length
        if length <= tolerance:
            continue
        params = []
        for co, index, _ in tree.find_range((a + b) / 2, length / 2 + tolerance):
            closest, t = intersect_point_line(co, a, b)
            if tolerance / length < t < 1 - tolerance / length and (closest - co).length <= tolerance:
                params.append(t)
        if params:
            splits.append((e, sorted(params)))
    for e, params in splits:
        start, far = e.verts
        done = 0.0
        for t in params:
            # Each split shortens the remaining edge from `start` to `far`: convert to its own parameter.
            edge = bm.edges.get((start, far))
            if edge is None:
                break
            _, start = bmesh.utils.edge_split(edge, start, (t - done) / (1 - done))
            done = t
    return bool(splits)


def remove_coincident(bm, tag, kind, tolerance):
    """Delete duplicate faces and back-to-back contact faces (same vertex positions). Faces of closed pieces win
    over faces of open pieces."""
    tree = kd_tree([v.co for v in bm.verts])
    bm.verts.index_update()
    parent = list(range(len(bm.verts)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for v in bm.verts:
        for _, j, _ in tree.find_range(v.co, tolerance):
            a, b = root(v.index), root(j)
            if a != b:
                parent[max(a, b)] = min(a, b)
    groups = defaultdict(list)
    for f in bm.faces:
        key = frozenset(root(v.index) for v in f.verts)
        if len(key) == len(f.verts) >= 3:
            groups[key].append(f)
    doomed = []
    for faces in groups.values():
        if len(faces) < 2:
            continue
        closed = [f for f in faces if kind[f[tag]] == CLOSED]
        if closed:
            doomed += [f for f in faces if kind[f[tag]] != CLOSED]
            faces = closed
        normal = faces[0].normal
        same = [f for f in faces if f.normal.dot(normal) >= 0]
        opposite = [f for f in faces if f.normal.dot(normal) < 0]
        pairs = min(len(same), len(opposite))
        doomed += same[:pairs] + opposite[:pairs]
        rest = same[pairs:] or opposite[pairs:]
        doomed += rest[1:]
    if doomed:
        bmesh.ops.delete(bm, geom=doomed, context='FACES')


# --------------------------------------------------------------------------- helpers: booleans

def new_mesh(temp, name):
    mesh = bpy.data.meshes.new(name)
    temp.append(mesh)
    return mesh


def piece_mesh(bm, faces, temp, keep_loose=False):
    """A temporary mesh with only `faces` of `bm` (all data layers); loose vertices and edges only on request."""
    work = bm.copy()
    keep = set(faces)
    work.faces.ensure_lookup_table()
    doomed = [work.faces[i] for i, f in enumerate(bm.faces) if f not in keep]
    bmesh.ops.delete(work, geom=doomed, context='FACES')
    if not keep_loose:
        bmesh.ops.delete(work, geom=[e for e in work.edges if not e.link_faces], context='EDGES')
        bmesh.ops.delete(work, geom=[v for v in work.verts if not v.link_edges], context='VERTS')
    mesh = new_mesh(temp, "Merge Shells piece")
    work.to_mesh(mesh)
    work.free()
    return mesh


def boolean(host, operands, operation, solver, temp, use_self=False):
    """New mesh: `host` <operation> `operands` (all in the same space). Temporary data is always removed."""
    scene = bpy.context.scene
    objects, collection = [], None
    try:
        host_object = bpy.data.objects.new("Merge Shells host", host)
        objects.append(host_object)
        scene.collection.objects.link(host_object)
        collection = bpy.data.collections.new("Merge Shells operands")
        for mesh in operands:
            obj = bpy.data.objects.new("Merge Shells operand", mesh)
            objects.append(obj)
            collection.objects.link(obj)
        modifier = host_object.modifiers.new("Merge Shells", 'BOOLEAN')
        modifier.operation, modifier.solver = operation, solver
        modifier.operand_type, modifier.collection = 'COLLECTION', collection
        modifier.material_mode = 'INDEX'
        if solver == 'EXACT':
            modifier.use_self = use_self
        graph = bpy.context.evaluated_depsgraph_get()
        graph.update()
        result = bpy.data.meshes.new_from_object(host_object.evaluated_get(graph), preserve_all_data_layers=True,
                                                 depsgraph=graph)
        temp.append(result)
        return result
    finally:
        for obj in objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        if collection is not None:
            bpy.data.collections.remove(collection)


def mesh_volume(mesh):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    try:
        closed = all(e.is_contiguous for e in bm.edges)
        return bm.calc_volume(signed=True), closed
    finally:
        bm.free()


def union_meshes(meshes, temp):
    """Union of closed piece meshes: Manifold solver (fast), Exact solver when Manifold gives a broken result."""
    volumes = [mesh_volume(m)[0] for m in meshes]
    result = boolean(meshes[0], meshes[1:], 'UNION', 'MANIFOLD', temp)
    volume, closed = mesh_volume(result)
    # A failed solver returns the first operand or nothing: every operand must have faces in the result (one fully
    # inside the others is left to the Exact solver too).
    kept = face_tags(result)
    if (closed and result.polygons and max(volumes) * (1 - 1e-4) <= volume <= sum(volumes) * (1 + 1e-4)
            and all(face_tags(m) & kept for m in meshes)):
        return result
    return boolean(join_meshes(meshes, temp), [], 'UNION', 'EXACT', temp, use_self=True)


def face_tags(mesh):
    attribute = mesh.attributes.get(TAG)
    if attribute is None or not mesh.polygons:
        return set()
    values = np.zeros(len(mesh.polygons), np.int32)
    attribute.data.foreach_get("value", values)
    return set(values.tolist())


def sheet_mesh(mesh, temp):
    """`mesh` and a reversed copy: a closed shell without volume (subtracting it only cuts)."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    count = len(bm.faces)
    bm.from_mesh(mesh)
    bm.faces.ensure_lookup_table()
    bmesh.ops.reverse_faces(bm, faces=bm.faces[count:])
    sheet = new_mesh(temp, "Merge Shells sheet")
    bm.to_mesh(sheet)
    bm.free()
    return sheet


def cut_open_crossings(bm, info, temp):
    """Cut open pieces that cross other open pieces along the crossing lines (nothing is removed: an open piece
    has no inside). Changes `bm`; returns whether anything was cut."""
    opened = [i for i, p in enumerate(info) if not p[1]]
    pairs = overlapping(info, opened, opened)
    if not pairs:
        return False
    links = defaultdict(set)
    for i, j in pairs:
        links[i].add(j)
    faces_of = lambda indices: [f for i in indices for f in info[i][0]]
    replaced = []
    for layer in colour(sorted(links), pairs):
        target = piece_mesh(bm, faces_of(layer), temp)
        others = sheet_mesh(piece_mesh(bm, faces_of(sorted({j for i in layer for j in links[i]})), temp), temp)
        cut = boolean_faces(target, others, 'DIFFERENCE', temp)
        if len(cut.polygons) > len(target.polygons) and same_face_areas(target, cut):
            replaced.append((faces_of(layer), cut))
    if not replaced:
        return False
    bmesh.ops.delete(bm, geom=[f for faces, _ in replaced for f in faces], context='FACES')
    for _, cut in replaced:
        bm.from_mesh(cut)
    return True


def cut_open(open_mesh, closed_mesh, temp):
    """Cut open pieces by the closed surface (keep what is outside) and the closed surface along the open pieces,
    so they can be welded. Returns the two new meshes."""
    outside = boolean_faces(open_mesh, closed_mesh, 'DIFFERENCE', temp)
    # The closed surface cut along the open pieces: subtract the open pieces made double-sided (a closed shell
    # without volume, so nothing is inside it and only the cut remains).
    sheet = sheet_mesh(open_mesh, temp)
    cut = boolean_faces(closed_mesh, sheet, 'DIFFERENCE', temp)
    if not same_face_areas(closed_mesh, cut):
        cut = closed_mesh   # the solver lost a part of the closed surface: keep it uncut
    return [outside, cut]


def boolean_faces(target, cutter, operation, temp):
    """Faces of the target after an Exact boolean, preserving their original winding."""
    normals = {value.value: polygon.normal for value, polygon in
               zip(target.attributes[TAG].data, target.polygons)}
    result = boolean(target, [cutter], operation, 'EXACT', temp)
    if not result.polygons:
        return result
    bm = bmesh.new()
    try:
        bm.from_mesh(result)
        tag = bm.faces.layers.int.get(TAG)
        if tag is None or any(f[tag] == 0 for f in bm.faces):
            raise ValueError("Merge Shells could not identify the original faces after cutting")
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if f[tag] not in normals], context='FACES')
        # Exact can reverse inward-wound operands. Keep surviving faces oriented as before
        # so a cut cannot turn an open operand into an outward-facing solid.
        bmesh.ops.reverse_faces(bm, faces=[f for f in bm.faces if f.normal.dot(normals[f[tag]]) < 0])
        bm.to_mesh(result)
        return result
    finally:
        bm.free()


def join_meshes(meshes, temp):
    bm = bmesh.new()
    for mesh in meshes:
        bm.from_mesh(mesh)
    result = new_mesh(temp, "Merge Shells joined")
    bm.to_mesh(result)
    bm.free()
    return result


def same_face_areas(original, cut):
    def by_source(mesh):
        areas = defaultdict(float)
        if mesh.polygons:
            for value, face in zip(mesh.attributes[TAG].data, mesh.polygons):
                areas[value.value] += face.area
        return areas

    before, after = by_source(original), by_source(cut)
    return before.keys() == after.keys() and all(abs(after[tag] - area) <= 1e-4 * max(area, 1e-12)
                                                 for tag, area in before.items())


# --------------------------------------------------------------------------- helpers: attributes

def point_sources(bm, tag, base_kd, base_corners, tolerance):
    """Per output vertex: (input vertex index, None) when it is an input vertex, else (-1, [(input vertex, weight)])
    interpolating it inside the input face it was cut from."""
    result = []
    for v in bm.verts:
        co, index, dist = base_kd.find(v.co)
        if index is not None and dist <= tolerance:
            result.append((index, None))
            continue
        face = next(iter(v.link_faces), None)
        corners = base_corners.get(face[tag]) if face is not None else None
        if not corners:
            result.append((index if index is not None else -1, None))
            continue
        weights = poly_3d_calc([c for _, c in corners], v.co)
        result.append((-1, [(i, w) for (i, _), w in zip(corners, weights)]))
    return result


def restore_deform(mesh, source, point_src):
    if not any(vertex.groups for vertex in source.vertices):
        return
    out = bmesh.new()
    try:
        out.from_mesh(mesh)
        destination = out.verts.layers.deform.verify()
        for vertex, (index, weights) in zip(out.verts, point_src):
            values = vertex[destination]
            values.clear()
            if weights:
                blended = defaultdict(float)
                for i, factor in weights:
                    for element in source.vertices[i].groups:
                        blended[element.group] += element.weight * factor
                for group, weight in blended.items():
                    if weight > 0:
                        values[group] = min(weight, 1.0)
            elif index >= 0:
                for element in source.vertices[index].groups:
                    values[element.group] = element.weight
        out.to_mesh(mesh)
    finally:
        out.free()


def restore_attributes(out, source, base, face_src, edge_src, point_src):
    """Face attributes from the input face each output face comes from, edge attributes from the input edge each
    output edge lies on (new cut edges get the default value), point attributes from the input vertex or
    interpolated in the input face (the solvers leave new intersection vertices at zero)."""
    point_index = np.array([max(i, 0) for i, _ in point_src], np.int64)
    blended = [(k, weights) for k, (_, weights) in enumerate(point_src) if weights]
    for domain, src_mesh, mapping in (('FACE', source, face_src), ('EDGE', base, edge_src),
                                      ('POINT', base, point_index)):
        size = {'FACE': len(out.polygons), 'EDGE': len(out.edges), 'POINT': len(out.vertices)}[domain]
        src_size = {'FACE': len(src_mesh.polygons), 'EDGE': len(src_mesh.edges),
                    'POINT': len(src_mesh.vertices)}[domain]
        if not size or not src_size:
            continue
        valid = mapping >= 0
        index = np.where(valid, mapping, 0)
        for attribute in list(src_mesh.attributes):
            if (attribute.domain != domain or attribute.name.startswith('.') or attribute.name in (TAG, 'position')):
                continue
            if attribute.data_type == 'STRING':
                target = out.attributes.get(attribute.name) or out.attributes.new(attribute.name, 'STRING', domain)
                for item, i, keep in zip(target.data, index, valid):
                    item.value = attribute.data[i].value if keep else b""
                if domain == 'POINT':
                    for k, weights in blended:
                        i, _ = max(weights, key=lambda entry: entry[1])
                        target.data[k].value = attribute.data[i].value
                continue
            access = _ATTRIBUTE_ACCESS.get(attribute.data_type)
            if access is None:
                continue
            prop, width, dtype = access
            values = np.zeros(src_size * width, dtype)
            attribute.data.foreach_get(prop, values)
            values = values.reshape(src_size, width)
            new = values[index]
            new[~valid] = 0
            if domain == 'POINT':
                for k, weights in blended:
                    if dtype is np.float32:
                        new[k] = sum(values[i] * w for i, w in weights)
                    else:   # integers and booleans: the value of the closest corner
                        new[k] = values[max(weights, key=lambda iw: iw[1])[0]]
            target = out.attributes.get(attribute.name)
            if target is not None and (target.domain != domain or target.data_type != attribute.data_type):
                out.attributes.remove(target)
                target = None
            if target is None:
                target = out.attributes.new(attribute.name, attribute.data_type, domain)
            target.data.foreach_set(prop, new.ravel())

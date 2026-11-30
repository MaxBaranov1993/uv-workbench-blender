"""Merge Shells: turn overlapping / touching pieces of a mesh into one clean, welded shell.

Shells are separated at non-manifold joints and classified by their winding and enclosed volume. Inconsistent
winding is repaired on the working copy. Overlapping open volumes with one planar hole can be temporarily
capped and unioned, with only authored exterior surfaces kept. The closed pieces that overlap or touch are combined with a Boolean
union (Manifold solver, Exact solver as fallback), which deletes every face or part of a face inside another
piece and the faces where two pieces touch back to back, and cuts the remaining faces along the intersection
lines. Open pieces near closed ones are cut by them (Exact solver) and keep only what lies outside; the closed
surface is cut along the open pieces (by subtracting them made double-sided, which only cuts) so the two can be
welded; open pieces crossing each other are cut the same way. Duplicate pieces and coincident faces left after
that (duplicates, back-to-back contact faces) are removed and all coincident vertices are welded.

Face data (material, smooth, custom face attributes) is copied back from the face each output face came from;
edge data (seams, sharp edges, creases, ...) from the original edge an output edge lies on, so new cut edges stay
clean; point data from the original vertex or interpolated in the original face; UVs and other corner data are
interpolated by the Boolean solver. String corner values come from the nearest corner of the source face.
"""

from collections import defaultdict
from uuid import uuid4

import bmesh
import bpy
from mathutils import Vector
from mathutils.geometry import delaunay_2d_cdt, intersect_point_line
from mathutils.interpolate import poly_3d_calc
from mathutils.kdtree import KDTree
import numpy as np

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
    if others:
        validate_attribute_types([target, *others])
    edit_states = {obj: edit_selection(obj) for obj in in_mode if obj not in others}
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
            tag_name = "_uvw_merge_src_" + uuid4().hex
            result, stats = compute(source, distance, dissolve, tag_name)
        except NothingToDo as error:
            raise ValueError(str(error)) from None
        scratch.append(result)
        provenance = result.attributes.get(tag_name)
        if target in edit_states:
            edit_states[target] = remap_edit_faces(result, provenance, *edit_states[target])
        if provenance is not None:
            result.attributes.remove(provenance)
        output.from_mesh(result)
        # No temporary data should be included in the undo snapshot.
        for mesh in scratch:
            bpy.data.meshes.remove(mesh)
        scratch.clear()
        # Decide what stays before the combined objects are deleted (a deleted object cannot be asked anything).
        removed = {o.name for o in others}
        survivors = [o for o in in_mode if o.name not in removed]
        if editing:
            if 'FINISHED' not in bpy.ops.object.mode_set(mode='OBJECT'):
                raise ValueError("Could not leave Edit Mode")
        try:
            commit(context.scene, target, others, materials, group_names, output)
        finally:
            if editing:
                members = set(survivors) | {target}
                changed = set(context.selected_objects) ^ members
                for obj in changed:
                    obj.select_set(obj in members)
                context.view_layer.objects.active = target
                try:
                    bpy.ops.object.mode_set(mode='EDIT')
                    for obj, state in edit_states.items():
                        restore_edit_selection(obj, *state)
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

def validate_attribute_types(objects):
    schema = {}
    for obj in objects:
        for attr in obj.data.attributes:
            layout = (attr.domain, attr.data_type)
            if schema.setdefault(attr.name, layout) != layout:
                raise ValueError(f"Attribute '{attr.name}' has incompatible types or domains")


def selection_key(element):
    if isinstance(element, bmesh.types.BMFace):
        return element.index
    if isinstance(element, bmesh.types.BMVert):
        return tuple(element.co)
    return frozenset(tuple(v.co) for v in element.verts)


def edit_selection(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.index_update()
    active = bm.faces.active.index if bm.faces.active else None
    return active, [(type(e), selection_key(e)) for e in bm.select_history]


def remap_edit_faces(mesh, provenance, active, history):
    # Target faces come first in the combined mesh. If a selected face was
    # split, keep the largest surviving fragment active.
    wanted = {index for cls, index in history if cls == bmesh.types.BMFace}
    wanted.add(active)
    mapped, areas = {}, {}
    if provenance is not None and wanted != {None}:
        for face, item in zip(mesh.polygons, provenance.data):
            src = item.value - 1
            if src in wanted and face.area > areas.get(src, -1):
                areas[src] = face.area
                mapped[src] = face.index
    history = [(cls, mapped[key] if cls == bmesh.types.BMFace else key) for cls, key in history
               if cls != bmesh.types.BMFace or key in mapped]
    return mapped.get(active), history


def restore_edit_selection(obj, active, history):
    bm = bmesh.from_edit_mesh(obj.data)
    wanted = set(history)
    if active is not None:
        wanted.add((bmesh.types.BMFace, active))
    found = {}
    classes = {cls for cls, _ in wanted}
    bm.faces.index_update()
    for cls, elements in ((bmesh.types.BMVert, bm.verts), (bmesh.types.BMEdge, bm.edges),
                          (bmesh.types.BMFace, bm.faces)):
        if cls not in classes:
            continue
        for element in elements:
            key = (cls, selection_key(element))
            if key in wanted:
                found[key] = element
    bm.faces.active = found.get((bmesh.types.BMFace, active))
    bm.select_history.clear()
    for key in history:
        if key in found:
            found[key].select_set(True)
            bm.select_history.add(found[key])
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)


def combined_mesh(target, others, materials, groups):
    """Copy the operands into the target's space, with matching UV maps, materials and vertex groups."""
    to_local = target.matrix_world.inverted_safe()
    bm = bmesh.new()
    try:
        bm.from_mesh(target.data)
        for obj in others:
            mesh = obj.data.copy()
            try:
                matrix = to_local @ obj.matrix_world
                mesh.transform(matrix)
                if matrix.determinant() < 0:
                    mesh.flip_normals()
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


def commit(scene, target, others, materials, group_names, result):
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
    children = [(child, child.matrix_world.copy()) for obj in others for child in obj.children
                if child not in consumed and child.name in scene.objects]
    for child, world in children:
        # The world transform can contain shear. Keep the local basis and put
        # the full affine parent change in matrix_parent_inverse.
        ancestor = target
        while ancestor is not None and ancestor != child:
            ancestor = ancestor.parent
        if ancestor == child:
            child.parent = None
            child.matrix_world = world
            continue
        if child.parent_type == 'OBJECT':
            parent_space = child.parent.matrix_world @ child.matrix_parent_inverse
        else:
            parent_space = world @ child.matrix_basis.inverted_safe()
        inverse = target.matrix_world.inverted_safe() @ parent_space
        child.parent = target
        child.parent_type = 'OBJECT'
        child.matrix_parent_inverse = inverse
    if others:
        unlink_consumed(scene, consumed)
    for obj in others:
        if obj.users == 0:
            data = obj.data
            bpy.data.objects.remove(obj)
            if data.users == 0:
                bpy.data.meshes.remove(data)


def unlink_consumed(scene, objects):
    # A collection can itself be linked into multiple scenes. Copy the affected
    # path in this scene before removing an object from such a collection.
    shared = {c for other in bpy.data.scenes if other != scene for c in other.collection.children_recursive}
    copies = {}
    visited = set()

    def visit(collection):
        if collection in visited:
            return
        visited.add(collection)
        for child in list(collection.children):
            if child in shared:
                if not any(obj.name in child.all_objects for obj in objects):
                    continue
                if child not in copies:
                    copies[child] = child.copy()
                collection.children.unlink(child)
                child = copies[child]
                collection.children.link(child)
            visit(child)
        for obj in objects:
            if obj.name in collection.objects:
                collection.objects.unlink(obj)

    visit(scene.collection)


# --------------------------------------------------------------------------- the merge

def compute(source, distance, dissolve, tag_name):
    """A new mesh with the merged shell of `source` (not modified) and the statistics."""
    bm = bmesh.new()
    bm.from_mesh(source)
    try:
        return _compute(bm, source, distance, dissolve, tag_name)
    finally:
        bm.free()


def _compute(bm, source, distance, dissolve, tag_name):
    if not bm.faces:
        raise NothingToDo("The mesh has no faces")
    n_faces = len(bm.faces)
    tag = bm.faces.layers.int.new(tag_name)
    for i, f in enumerate(bm.faces):
        f[tag] = i + 1
    pieces = separate_shells(bm)
    pieces_before = len(pieces)
    pieces = [(p, is_closed(p, repair=bm)) for p in pieces]
    kind = np.full(n_faces + 1, OPEN, np.int8)
    piece_of = np.zeros(n_faces + 1, np.int32)
    for index, (piece, closed) in enumerate(pieces):
        for f in piece:
            kind[f[tag]] = CLOSED if closed else OPEN
            piece_of[f[tag]] = index

    temp = []           # every temporary mesh; all are removed except the returned result
    out = bmesh.new()
    try:
        # Keep the original edges and corners, including those on subsequently deleted faces.
        base = new_mesh(temp, "Merge Shells base")
        bm.to_mesh(base)
        base_edges = face_edges(bm, tag)
        bm.verts.index_update()
        base_kd = kd_tree([v.co for v in bm.verts])
        base_corners = {f[tag]: [(v.index, v.co.copy()) for v in f.verts] for f in bm.faces}

        info = describe(pieces, distance)
        if merge_perforated(bm, info, tag, temp):
            pieces = [(p, is_closed(p)) for p in components(bm)]
        pieces = weld_input_sheets(bm, pieces, tag, kind, distance)
        info = describe(unique_solids(bm, pieces), distance)
        if cut_open_crossings(bm, info, temp, tag_name):
            info = describe([(p, is_closed(p)) for p in components(bm)], distance)
        for piece, closed, _, _ in info:
            for f in piece:
                kind[f[tag]] = CLOSED if closed else OPEN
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
            closed_part = union_meshes(meshes, temp, tag_name) if len(meshes) > 1 else meshes[0]
        if near_closed:
            closed_part = join_meshes([m for m in (closed_part, piece_mesh(bm, faces_of(near_closed), temp)) if m],
                                      temp)
        if near_open:
            open_mesh = piece_mesh(bm, faces_of(near_open), temp)
            parts += cut_open(open_mesh, closed_part, temp, tag_name)
        elif closed_part is not None:
            parts.append(closed_part)
        for mesh in parts:
            out.from_mesh(mesh)
        out_tag = out.faces.layers.int.get(tag_name)
        if out.faces and (out_tag is None or any(not 1 <= f[out_tag] <= n_faces for f in out.faces)):
            raise ValueError("Merge Shells could not identify the original faces")
        # The solid solver already returns a welded surface. Even neighboring
        # vertices of the same closed shell can be closer than the weld distance.
        if union and not opened:
            clean = weld_closed(out, distance)
            if clean is not None:
                out.free()
                out = clean
                out_tag = out.faces.layers.int.get(tag_name)
        if opened:
            remove_coincident(out, out_tag, kind, distance)
            weld_sheets(out, out_tag, kind, distance)
            if split_t_junctions(out, distance):
                weld_sheets(out, out_tag, kind, distance)
        # Face material and shading from the input face (the Manifold solver does not keep material indices);
        # the other face attributes are copied on the final mesh.
        materials = np.zeros(len(source.polygons), np.int32)
        source.polygons.foreach_get("material_index", materials)
        smooth = np.zeros(len(source.polygons), bool)
        source.polygons.foreach_get("use_smooth", smooth)
        for f in out.faces:
            f.material_index = int(materials[f[out_tag] - 1])
            f.smooth = bool(smooth[f[out_tag] - 1])
        src_edge = edge_sources(out, out_tag, base_edges, distance)
        restore_edge_flags(out, base, distance)
        restore_corner_strings(out, out_tag, source)
        if dissolve:
            layer = out.edges.layers.int.new("_uvw_merge_" + uuid4().hex)
            for e, index in zip(out.edges, src_edge):
                e[layer] = index
            # Only where the merge made edges: cut edges and edges between faces of different pieces.
            compatible = dissolve_compatible(out, out_tag, source)
            joints = [e for e in out.edges if e.is_manifold and
                      (e[layer] < 0 or len({piece_of[f[out_tag]] for f in e.link_faces}) > 1)
                      and compatible(e)]
            if joints:
                bmesh.ops.dissolve_limit(out, angle_limit=DISSOLVE_ANGLE, use_dissolve_boundaries=False,
                                         verts=list({v for e in joints for v in e.verts}), edges=joints,
                                         delimit={'MATERIAL', 'SEAM', 'SHARP'})
            src_edge = [e[layer] for e in out.edges]
            out.edges.layers.int.remove(layer)
        tags = [f[out_tag] for f in out.faces]
        point_src = point_sources(out, out_tag, base_kd, base_corners, distance)
        pieces_after = len(components(out))
        # Count distinct input vertices that actually ended up at one output vertex.
        tree = kd_tree(v.co for v in out.verts)
        counts = defaultdict(int)
        if out.verts:
            for v in source.vertices:
                _, index, gap = tree.find(v.co)
                if gap <= distance:
                    counts[index] += 1
        welded = sum(n - 1 for n in counts.values())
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
        restore_deform(result, base, point_src)
        temp.remove(result)
        return result, {"pieces_before": pieces_before, "pieces_after": pieces_after,
                        "faces_removed": faces_removed, "verts_welded": welded}
    finally:
        out.free()
        for mesh in temp:
            bpy.data.meshes.remove(mesh)


# --------------------------------------------------------------------------- helpers: topology

def components(bm, manifold_edges=False):
    """Group faces through vertices for connectivity or manifold edges for volume classification."""
    seen = set()
    result = []
    for start in bm.faces:
        if start in seen:
            continue
        seen.add(start)
        piece, stack = [start], [start]
        while stack:
            face = stack.pop()
            links = (e for e in face.edges if e.is_manifold) if manifold_edges else face.verts
            for link in links:
                for f in link.link_faces:
                    if f not in seen:
                        seen.add(f)
                        piece.append(f)
                        stack.append(f)
        result.append(piece)
    return result


def weld_input_sheets(bm, pieces, tag, kind, distance):
    # Resolve opposite-facing sheets before remove_doubles can discard their winding.
    loose = [p for p, closed in pieces if not closed]
    if loose:
        before = len(bm.faces), len(bm.verts)
        if len(loose) > 1:
            remove_coincident(bm, tag, kind, distance, [f for p in loose for f in p])
        # Join split face exports along their borders. Keep enclosed volumes independent.
        borders = {v for p in loose for f in p if f.is_valid for e in f.edges if e.is_boundary for v in e.verts}
        if borders:
            bmesh.ops.remove_doubles(bm, verts=list(borders), dist=distance)
        if (len(bm.faces), len(bm.verts)) != before:
            return [(p, is_closed(p, repair=bm)) for p in separate_shells(bm)]
    return pieces


def unique_solids(bm, pieces):
    # Identical solids can be removed without a Boolean. Keys use the actual
    # coordinates. Near-coincident geometry still goes through the solid union.
    unique = []
    seen = defaultdict(list)
    for piece, closed in pieces:
        if closed:
            key = (len(piece), *(tuple(co) for co in bounds(piece)))
            candidates = seen[key]
            if candidates:
                geometry = piece_key(piece)
                if any(geometry == piece_key(candidate) for candidate in candidates):
                    bmesh.ops.delete(bm, geom=piece, context='FACES')
                    continue
            candidates.append(piece)
        unique.append((piece, closed))

    return unique


def separate_shells(bm):
    """Detach sheets that meet only at a non-manifold edge or a bow-tie vertex."""
    pieces = components(bm, manifold_edges=True)
    seen = set()
    for i, faces in enumerate(pieces):
        vertices = {v for f in faces for v in f.verts}
        if not vertices.isdisjoint(seen):
            split = bmesh.ops.split(bm, geom=faces)
            pieces[i] = [f for f in split['geom'] if isinstance(f, bmesh.types.BMFace)]
        seen.update(vertices)
    return pieces


def is_closed(piece, repair=None):
    """Watertight, consistently wound, outward facing (positive volume). `piece` is a whole connected part."""
    edges = {e for f in piece for e in f.edges}
    if repair is not None and any(e.is_manifold and not e.is_contiguous for e in edges):
        bmesh.ops.recalc_face_normals(repair, faces=piece)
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


def piece_key(piece):
    return frozenset(frozenset(tuple(v.co) for v in face.verts) for face in piece)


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
    """Per output edge: input edge it lies on (including subsegments), or -1 for a new cut."""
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


def restore_edge_flags(bm, base, distance):
    # Source edges may belong to a discarded duplicate or contact face. Look
    # them up geometrically so the choice of Boolean face owner is immaterial.
    marked = [(base.vertices[e.vertices[0]].co.copy(), base.vertices[e.vertices[1]].co.copy(),
               e.use_seam, e.use_edge_sharp) for e in base.edges if e.use_seam or e.use_edge_sharp]
    if marked:
        tree = kd_tree((p + q) / 2 for p, q, _, _ in marked)
        radius = max((q - p).length for p, q, _, _ in marked) / 2 + distance
    for e in bm.edges:
        e.seam, e.smooth = False, True
        if marked:
            a, b = (v.co for v in e.verts)
            for _, i, _ in tree.find_range((a + b) / 2, radius):
                p, q, seam, sharp = marked[i]
                if on_segment(a, p, q, distance) and on_segment(b, p, q, distance):
                    e.seam |= seam
                    e.smooth &= not sharp


def weld_closed(bm, distance):
    """Accept a post-Boolean weld only if every closed face and its area survive."""
    if not bmesh.ops.find_doubles(bm, verts=bm.verts, dist=distance)['targetmap']:
        return None
    clean = bm.copy()
    areas = [(f, f.calc_area()) for f in clean.faces]
    bmesh.ops.remove_doubles(clean, verts=clean.verts, dist=distance)
    if (len(clean.faces) == len(areas) and all(e.is_contiguous for e in clean.edges)
            and all(v.is_manifold for v in clean.verts)
            and all(f.is_valid and abs(f.calc_area() - a) <= 1e-6 * a for f, a in areas)):
        return clean
    clean.free()
    return None


def weld_sheets(bm, tag, kind, distance):
    fixed = {v for f in bm.faces if kind[f[tag]] == CLOSED for v in f.verts}
    movable = [v for v in bm.verts if v not in fixed]
    if not movable:
        return
    bmesh.ops.remove_doubles(bm, verts=movable, dist=distance)
    # Attach sheets to a solid without ever merging two vertices of that solid.
    if fixed:
        fixed = list(fixed)
        tree = kd_tree(v.co for v in fixed)
        targets = {}
        for v in movable:
            if v.is_valid:
                _, i, gap = tree.find(v.co)
                if gap <= distance:
                    targets[v] = fixed[i]
        if targets:
            bmesh.ops.weld_verts(bm, targetmap=targets)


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


def remove_coincident(bm, tag, kind, tolerance, faces=None):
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
    for f in bm.faces if faces is None else faces:
        key = frozenset(root(v.index) for v in f.verts)
        if len(key) == len(f.verts) >= 3:
            groups[key].append(f)
    # The spatial groups are broad-phase only. A chain of near vertices
    # can span more than the requested Euclidean distance.
    candidates = []
    for group in groups.values():
        while len(group) > 1:
            first, *rest = group
            matches, group = [first], []
            for face in rest:
                if all(any((v.co - w.co).length <= tolerance for w in face.verts) for v in first.verts):
                    matches.append(face)
                else:
                    group.append(face)
            candidates.append(matches)
    doomed = []
    for faces in candidates:
        if len(faces) < 2:
            continue
        closed = [f for f in faces if kind[f[tag]] == CLOSED]
        if closed:
            doomed += [f for f in faces if kind[f[tag]] != CLOSED]
            continue  # the Boolean owns the topology of closed surfaces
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


def union_meshes(meshes, temp, tag_name):
    """Union of closed piece meshes: Manifold solver (fast), Exact solver when Manifold gives a broken result."""
    volumes = [mesh_volume(m)[0] for m in meshes]
    result = boolean(meshes[0], meshes[1:], 'UNION', 'MANIFOLD', temp)
    volume, closed = mesh_volume(result)
    # A failed solver returns the first operand or nothing: every operand must have faces in the result (one fully
    # inside the others is left to the Exact solver too).
    kept = face_tags(result, tag_name)
    if (closed and result.polygons and max(volumes) * (1 - 1e-4) <= volume <= sum(volumes) * (1 + 1e-4)
            and all(face_tags(m, tag_name) & kept for m in meshes)):
        return result
    return boolean(join_meshes(meshes, temp), [], 'UNION', 'EXACT', temp, use_self=True)


def face_tags(mesh, tag_name):
    attribute = mesh.attributes.get(tag_name)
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


def merge_perforated(bm, info, tag, temp):
    """Union overlapping open volumes with one planar hole, then discard the caps.
    Sheets and inward shells have no positive enclosed volume and stay on the sheet path.
    Closed solids are processed separately so an open box cannot eat their exterior.
    """
    opened = [i for i, p in enumerate(info) if not p[1]]
    pairs = overlapping(info, opened, opened)
    caps = {}
    for i in sorted({a for a, _ in pairs}):
        faces = info[i][0]
        if len(faces) < 3:
            continue
        border = {e for f in faces for e in f.edges if e.is_boundary}
        # Boundary loops must be simple and planar. holes_fill can also fill
        # multiple loops, which would turn through-openings into solid cutters.
        if not border or any(sum(e in border for e in v.link_edges) != 2
                             for v in {v for e in border for v in e.verts}):
            continue
        filled = bmesh.ops.holes_fill(bm, edges=list(border))['faces']
        if len(filled) == 1:
            cap = filled[0]
            centre = cap.calc_center_median()
            radius = max((v.co - centre).length for v in cap.verts)
            if (all(abs((v.co - centre).dot(cap.normal)) <= radius * 1e-6 for v in cap.verts)
                    and is_closed([*faces, cap])):
                cap[tag] = -i - 1
                caps[i] = cap
                continue
        bmesh.ops.delete(bm, geom=filled, context='FACES_ONLY')

    pairs = [(i, j) for i, j in pairs if i in caps and j in caps]
    members = sorted({i for i, _ in pairs})
    if members:
        operands = [piece_mesh(bm, [f for i in layer for f in (*info[i][0], caps[i])], temp)
                    for layer in colour(members, pairs)]
        result = union_meshes(operands, temp, tag.name)
        originals = [f for i in members for f in info[i][0]]
        first = len(bm.faces)
        bm.from_mesh(result)
        bm.faces.ensure_lookup_table()
        cap_parts = [f for f in bm.faces[first:] if f[tag] < 0]
        # On an exactly coplanar overlap, the solver can assign exterior area to
        # a cap even though a real face covers it. Recover only that intersection.
        neighbors = defaultdict(list)
        for i, j in pairs:
            neighbors[i].extend(info[j][0])
        for face in cap_parts:
            recover_cap_surface(bm, face, neighbors[-face[tag] - 1])
        bmesh.ops.delete(bm, geom=originals + cap_parts, context='FACES')
    if caps:
        bmesh.ops.delete(bm, geom=list(caps.values()), context='FACES')
    return bool(members)


def recover_cap_surface(bm, patch, candidates):
    normal = patch.normal
    origin = patch.verts[0].co
    axis = normal.orthogonal().normalized()
    across = normal.cross(axis)

    def project(face):
        return [Vector(((v.co - origin).dot(axis), (v.co - origin).dot(across))) for v in face.verts]

    boundary = project(patch)
    low = [min(p[k] for p in boundary) for k in (0, 1)]
    high = [max(p[k] for p in boundary) for k in (0, 1)]
    epsilon = max(high[k] - low[k] for k in (0, 1)) * 1e-7
    coordinates, polygons, sources = list(boundary), [list(range(len(boundary)))], [patch]
    for face in candidates:
        if normal.dot(face.normal) < .999999 or any(abs((v.co - origin).dot(normal)) > epsilon for v in face.verts):
            continue
        projected = project(face)
        if any(max(p[k] for p in projected) <= low[k] or min(p[k] for p in projected) >= high[k]
               for k in (0, 1)):
            continue
        polygons.append(list(range(len(coordinates), len(coordinates) + len(projected))))
        coordinates.extend(projected)
        sources.append(face)
    if len(sources) == 1:
        return
    points, _, cells, origins, _, owners = delaunay_2d_cdt(coordinates, [], polygons, 4, epsilon, True)
    originals = [v for f in sources for v in f.verts]
    vertices = {}
    for cell, ids in zip(cells, owners):
        if 0 not in ids or len(ids) < 2:
            continue
        source = sources[next(i for i in ids if i)]
        for i in cell:
            if i not in vertices:
                # Keep exact input coordinates wherever the planar overlay reused a corner.
                if origins[i]:
                    co = originals[origins[i][0]].co
                else:
                    co = origin + axis * points[i].x + across * points[i].y
                vertices[i] = bm.verts.new(co)
        face = bm.faces.new([vertices[i] for i in cell], source)
        for loop in face.loops:
            loop.copy_from_face_interp(source)


def cut_open_crossings(bm, info, temp, tag_name):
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
        cut = boolean_faces(target, others, 'DIFFERENCE', temp, tag_name)
        if len(cut.polygons) > len(target.polygons) and same_face_areas(target, cut, tag_name):
            replaced.append((faces_of(layer), cut))
    if not replaced:
        return False
    bmesh.ops.delete(bm, geom=[f for faces, _ in replaced for f in faces], context='FACES')
    for _, cut in replaced:
        bm.from_mesh(cut)
    return True


def cut_open(open_mesh, closed_mesh, temp, tag_name):
    """Cut open pieces by the closed surface (keep what is outside) and the closed surface along the open pieces,
    so they can be welded. Returns the two new meshes."""
    outside = boolean_faces(open_mesh, closed_mesh, 'DIFFERENCE', temp, tag_name)
    # The closed surface cut along the open pieces: subtract the open pieces made double-sided (a closed shell
    # without volume, so nothing is inside it and only the cut remains).
    sheet = sheet_mesh(open_mesh, temp)
    cut = boolean_faces(closed_mesh, sheet, 'DIFFERENCE', temp, tag_name)
    if not same_face_areas(closed_mesh, cut, tag_name):
        cut = closed_mesh   # the solver lost a part of the closed surface: keep it uncut
    return [outside, cut]


def boolean_faces(target, cutter, operation, temp, tag_name):
    """Faces of the target after an Exact boolean, preserving their original winding."""
    normals = {value.value: polygon.normal for value, polygon in
               zip(target.attributes[tag_name].data, target.polygons)}
    result = boolean(target, [cutter], operation, 'EXACT', temp)
    if not result.polygons:
        return result
    bm = bmesh.new()
    try:
        bm.from_mesh(result)
        tag = bm.faces.layers.int.get(tag_name)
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


def same_face_areas(original, cut, tag_name):
    def by_source(mesh):
        areas = defaultdict(float)
        if mesh.polygons:
            for value, face in zip(mesh.attributes[tag_name].data, mesh.polygons):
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


def restore_corner_strings(bm, tag, source):
    """Boolean interpolation has no meaning for strings. Use the nearest source
    corner on the originating face, including exact matches on untouched faces."""
    for attr in source.attributes:
        if (attr.domain, attr.data_type) != ('CORNER', 'STRING'):
            continue
        layer = bm.loops.layers.string.get(attr.name) or bm.loops.layers.string.new(attr.name)
        for face in bm.faces:
            poly = source.polygons[face[tag] - 1]
            corners = [(source.vertices[i].co, attr.data[j].value)
                       for i, j in zip(poly.vertices, poly.loop_indices)]
            for loop in face.loops:
                loop[layer] = min(corners, key=lambda c: (c[0] - loop.vert.co).length_squared)[1]


def dissolve_compatible(bm, tag, source):
    """Check authored face values and both sides of every UV island before dissolving a joint."""
    columns = []
    for attr in source.attributes:
        if attr.domain != 'FACE' or attr.name.startswith('.') or attr.name in ('material_index', 'sharp_face'):
            continue
        if attr.data_type == 'STRING':
            columns.append([item.value for item in attr.data])
        elif attr.data_type in _ATTRIBUTE_ACCESS:
            prop, width, dtype = _ATTRIBUTE_ACCESS[attr.data_type]
            values = np.empty((len(attr.data), width), dtype)
            attr.data.foreach_get(prop, values.ravel())
            columns.append([row.tobytes() for row in values])
    uvs = list(bm.loops.layers.uv.values())
    strings = list(bm.loops.layers.string.values())

    def compatible(edge):
        a, b = edge.link_faces
        if (edge.seam or not edge.smooth or a.smooth != b.smooth or a.material_index != b.material_index
                or any(col[a[tag] - 1] != col[b[tag] - 1] for col in columns)):
            return False
        left, right = edge.link_loops
        for loop in (left, left.link_loop_next):
            other = right if right.vert == loop.vert else right.link_loop_next
            if any((loop[uv].uv - other[uv].uv).length > 1e-6 for uv in uvs):
                return False
            if any(loop[layer] != other[layer] for layer in strings):
                return False
        return True

    return compatible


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
            if (attribute.domain != domain or attribute.name.startswith('.') or attribute.name == 'position'):
                continue
            if domain == 'EDGE' and attribute.name in ('uv_seam', 'sharp_edge'):
                continue  # already combined from both sides of each surviving edge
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

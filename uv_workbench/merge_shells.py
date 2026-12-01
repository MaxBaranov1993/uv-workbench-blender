"""Merge Shells: turn overlapping / touching pieces of a mesh into one clean, welded shell.

All contact and weld decisions use one tolerance: 0.5 mm in the world by default, converted into the object's
space through its largest scale and never below the float32 resolution of its coordinates (exports far from the
origin). Faces of different pieces that face each other across a gap within it (back-to-back contact, also only
partly overlapping, also with open pieces such as exports missing an end cap) lose their overlapping area on both
sides and the cut borders are welded, before any Boolean runs.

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
from mathutils.bvhtree import BVHTree
from mathutils.geometry import area_tri, delaunay_2d_cdt, intersect_point_line, tessellate_polygon
from mathutils.interpolate import poly_3d_calc
from mathutils.kdtree import KDTree
import numpy as np

OPEN, CLOSED = 0, 1
DISSOLVE_ANGLE = 0.0175         # ~1 degree: "coplanar" for the optional limited dissolve
DEFAULT_TOLERANCE = 0.0005      # contact / weld tolerance in world units (0.5 mm)
FLOOR_STEPS = 4                 # the tolerance never goes below 4 float32 steps of the largest coordinate
NOISE_STEPS = 2                 # coordinates are trusted to 2 float32 steps (no slack beyond that)
OPPOSITE = 1 - 1e-5            # faces this close to antiparallel can face each other across a gap
CONTACT_OPPOSITE = 0.9995       # back-to-back contact faces: antiparallel within ~1.8 degrees

_ATTRIBUTE_ACCESS = {
    'FLOAT': ('value', 1, np.float32), 'INT': ('value', 1, np.int32), 'INT8': ('value', 1, np.int32),
    'BOOLEAN': ('value', 1, bool), 'FLOAT_VECTOR': ('vector', 3, np.float32), 'FLOAT2': ('vector', 2, np.float32),
    'FLOAT_COLOR': ('color', 4, np.float32), 'BYTE_COLOR': ('color', 4, np.float32),
    'INT32_2D': ('value', 2, np.int32), 'INT16_2D': ('value', 2, np.int32), 'QUATERNION': ('value', 4, np.float32),
    'FLOAT4X4': ('value', 16, np.float32),
}


# --------------------------------------------------------------------------- public API

def merge_shells(context, objects=None, *, distance=None, tolerance=DEFAULT_TOLERANCE, dissolve=False):
    """Delete the faces where the pieces of the mesh overlap or touch and weld them into one shell.

    objects: meshes to process (default: the selected editable meshes, in Edit Mode the edited ones; always their
    whole mesh). Several objects are combined into the active one first (like Join). Returns
    {"pieces_before", "pieces_after", "faces_removed", "verts_welded"}; raises ValueError (mesh unchanged)
    when there is nothing to do or the input cannot be processed.

    tolerance: contact / weld tolerance in world units (default 0.5 mm), converted to the object's space through
    its scale and never below the float32 resolution of the coordinates. distance: the same tolerance given
    directly in object space (used as is when given).
    """
    explicit = distance is not None
    distance = max(float(distance), 0.0) if explicit else 0.0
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
    # World matrices drive the tolerance and the combine: make sure they follow the latest transform edits.
    context.view_layer.update()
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
        if not explicit:
            distance = local_tolerance(target.matrix_world, source, tolerance)
        try:
            tag_name = "_uvw_merge_src_" + uuid4().hex
            moves = {}
            result, stats = compute(source, distance, dissolve, tag_name, moves)
        except NothingToDo as error:
            raise ValueError(str(error)) from None
        scratch.append(result)
        provenance = result.attributes.get(tag_name)
        if target in edit_states:
            edit_states[target] = moved_keys(*edit_states[target], moves)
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


def local_tolerance(matrix_world, mesh, tolerance=DEFAULT_TOLERANCE):
    """A world-space tolerance in the object's space: divided by the largest scale of the object (so no direction
    exceeds it in the world), and never below the float32 resolution of the mesh coordinates."""
    basis = np.array(matrix_world.to_3x3(), np.float64)
    scale = float(np.linalg.svd(basis, compute_uv=False).max()) if np.isfinite(basis).all() else 0.0
    local = max(float(tolerance), 0.0) / scale if scale > 1e-30 else max(float(tolerance), 0.0)
    cos = np.zeros(len(mesh.vertices) * 3, np.float32)
    mesh.vertices.foreach_get("co", cos)
    largest = float(np.abs(cos).max()) if len(cos) else 0.0
    return max(local, FLOOR_STEPS * float_step(largest))


def float_step(value):
    """The spacing of float32 numbers around `value` (one unit in the last place)."""
    value = abs(float(value))
    if not value or not np.isfinite(value):
        return 0.0
    return float(np.spacing(np.float32(value)))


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


def moved_keys(active, history, moves):
    """Selection history keyed by the positions vertices have after the gaps were closed."""
    def key(cls, value):
        if cls == bmesh.types.BMVert:
            return moves.get(value, value)
        if cls == bmesh.types.BMEdge:
            return frozenset(moves.get(co, co) for co in value)
        return value
    return active, [(cls, key(cls, value)) for cls, value in history]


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

def compute(source, distance, dissolve, tag_name, moves=None):
    """A new mesh with the merged shell of `source` (not modified) and the statistics."""
    bm = bmesh.new()
    bm.from_mesh(source)
    try:
        return _compute(bm, source, distance, dissolve, tag_name, moves)
    finally:
        bm.free()


def _compute(bm, source, distance, dissolve, tag_name, moves=None):
    moves = {} if moves is None else moves
    if not bm.faces:
        raise NothingToDo("The mesh has no faces")
    n_faces = len(bm.faces)
    tag = bm.faces.layers.int.new(tag_name)
    for i, f in enumerate(bm.faces):
        f[tag] = i + 1
    pieces = separate_shells(bm)
    pieces_before = len(pieces)
    pieces = [(p, is_closed(p, repair=bm)) for p in pieces]
    close_gaps(pieces, distance, moves)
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

        if remove_contacts(bm, pieces, distance):
            pieces = [(p, is_closed(p, repair=bm)) for p in separate_shells(bm)]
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
        near = engaged(info, overlapping(info, closed, opened), distance)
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
            remove_coincident(out, out_tag, kind, distance, materials=source_materials(source))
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
        restore_corner_strings(out, out_tag, source, base)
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
        # Two faces on the very same vertices are not a valid mesh: keep one of them.
        seen, twins = set(), []
        for f in out.faces:
            key = frozenset(f.verts)
            if key in seen:
                twins.append(f)
            seen.add(key)
        if twins:
            bmesh.ops.delete(out, geom=twins, context='FACES_ONLY')
        tags = [f[out_tag] for f in out.faces]
        point_src = point_sources(out, out_tag, base_kd, base_corners, distance)
        pieces_after = len(components(out))
        welded = count_welded(source, out, moves, distance)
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
                and len(result.vertices) == len(source.vertices) and len(result.edges) == len(source.edges)
                and len(result.loops) == len(source.loops)):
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
            weld(bm, borders, distance)
        if (len(bm.faces), len(bm.verts)) != before:
            return [(p, is_closed(p, repair=bm)) for p in separate_shells(bm)]
    return pieces


def close_gaps(pieces, distance, moves=None):
    """Close hairline gaps between solids that were meant to touch (exports often leave about 0.1 mm), so they
    merge instead of being left apart.

    `pieces`: (faces, closed) per piece; only closed pieces take part. Solids are handled from the largest volume
    down, so a solid only moves onto larger ones that are already final. A flat region of a solid moves straight
    along its outward normal onto the surface of a larger solid facing it, when the two overlap by real area (a
    face centre of one sees the other across the gap), every vertex of the region finds that surface at about the
    same distance, nothing is already penetrating, the region would not pass through its own solid, and the gap
    is within the tolerance `distance`. A vertex never moves twice along
    the same direction. `moves` (optional dict) receives original -> new position of every moved vertex.
    Returns the number of moved vertices."""
    solids = [piece for piece, closed in pieces if closed]
    if len(solids) < 2:
        return 0
    boxes = [bounds(piece) for piece in solids]
    limits = [distance] * len(solids)
    # Float noise of the coordinates (a few units in the last place), per solid.
    noise = [NOISE_STEPS * float_step(max(abs(c) for c in (*lo, *hi))) for lo, hi in boxes]
    info = [(piece, False, lo - Vector((t + e,) * 3), hi + Vector((t + e,) * 3))
            for piece, (lo, hi), t, e in zip(solids, boxes, limits, noise)]
    index = list(range(len(solids)))
    pairs = overlapping(info, index, index)
    if not pairs:
        return 0
    volumes = [abs(signed_volume(piece)) for piece in solids]
    rank = sorted(index, key=lambda i: (-volumes[i], i))
    place = {i: n for n, i in enumerate(rank)}
    anchors_of, near_of = defaultdict(set), defaultdict(set)
    for i, j in pairs:
        near_of[j].add(i)
        if place[i] < place[j]:
            anchors_of[j].add(i)
    original, applied = {}, defaultdict(list)
    for follower in rank:
        anchors = sorted(anchors_of.get(follower, ()))
        if not anchors:
            continue
        own = solids[follower]
        others = [(f, a) for a in anchors for f in solids[a] if f.normal.length_squared > .5]
        if not others:
            continue
        slack = max(noise[follower], *(noise[a] for a in anchors))
        reach = max(limits[a] for a in anchors) + slack
        tree, corners = surface_tree([f for f, _ in others])
        own_tree, _ = surface_tree(own)
        # Smaller solids nearby are not moved onto, but a region never moves through one of them.
        blockers = [f for b in sorted(near_of[follower] - set(anchors)) for f in solids[b] if f.normal.length_squared > .5]
        block_tree = surface_tree(blockers)[0] if blockers else None
        regions = flat_regions(own, slack)
        region_of = {f: k for k, region in enumerate(regions) for f in region}

        def allowed(a, gap):
            return 0 < gap <= min(limits[a], limits[follower]) + slack

        # Real overlap: a face centre of one side sees an opposite face of the other across the gap.
        contact = defaultdict(list)
        for f in own:
            if f.normal.length_squared > .5:
                hit, normal, k, gap = tree.ray_cast(f.calc_center_median(), f.normal, reach)
                if hit is not None and normal.dot(f.normal) < -OPPOSITE and allowed(others[k][1], gap):
                    contact[region_of[f]].append(gap)
        for f, a in others:
            hit, normal, k, gap = own_tree.ray_cast(f.calc_center_median(), f.normal, reach)
            if hit is not None and normal.dot(f.normal) < -OPPOSITE and allowed(a, gap):
                contact[region_of[own[k]]].append(gap)
        for k in sorted(contact):
            region = regions[k]
            normal = sum((f.normal * f.calc_area() for f in region), Vector())
            if normal.length_squared == 0:
                continue
            normal.normalize()
            region_verts = list(dict.fromkeys(v for f in region for v in f.verts))
            inside = set(region)
            shifts, penetrating = {}, False
            for v in region_verts:
                # A corner often lies exactly on an edge of the other solid: aim slightly inside its own face.
                face = next(f for f in v.link_faces if f in inside)
                aim = v.co.lerp(face.calc_center_median(), 1e-3)
                hit, facing, j, travel = tree.ray_cast(aim - normal * reach, normal, 2 * reach)
                if hit is None or facing.dot(normal) > -OPPOSITE:
                    continue
                t = travel - reach
                if t < -slack:
                    penetrating = True      # already inside: the Boolean handles it
                    break
                if t <= min(limits[others[j][1]], limits[follower]) + slack:
                    shifts[v] = max(t, 0.0)
            if penetrating:
                continue
            steps = sorted([*shifts.values(), *contact[k]])
            if steps[-1] - steps[0] > distance + 2 * slack:
                continue                    # uneven support: moving would tilt the region
            step = steps[len(steps) // 2]
            if step <= 0:
                continue
            if block_tree is not None and any(
                    block_tree.ray_cast(p - normal * 2 * slack, normal, step + 4 * slack)[0] is not None
                    for p in [*(v.co.lerp(next(f for f in v.link_faces if f in inside).calc_center_median(), 1e-3)
                                for v in region_verts), *(f.calc_center_median() for f in region)]):
                continue                    # another solid lies in the gap (a thin panel between two walls)
            for v in region_verts:
                shifts.setdefault(v, step)  # vertices beyond the larger solid come along flat
            if any(abs(t) > slack * 1e-3 and any(abs(d.dot(normal)) > 1e-3 for d in applied[v])
                   for v, t in shifts.items()):
                continue                    # it already moved along this direction for another contact
            if passes_itself(own, region, normal, max(shifts.values()), slack):
                continue
            claimed = set()
            for v in region_verts:
                t = shifts[v]
                if not t:
                    continue
                original.setdefault(v, v.co.copy())
                co = v.co + normal * t
                # Land exactly on a matching corner: a slightly uneven input face would leave a hairline.
                near, n, gap = corners.find(co)
                if near is not None and gap <= slack and n not in claimed:
                    claimed.add(n)
                    co = near
                v.co = co
                applied[v].append(normal)
    if moves is not None:
        moves.update({tuple(co): tuple(v.co) for v, co in original.items()})
    return len(original)


def remove_contacts(bm, pieces, tolerance):
    """Remove back-to-back contact between pieces: faces facing each other across a gap within `tolerance`
    (antiparallel, every corner of each within the tolerance of the other's plane) lose the area where they
    overlap, on both sides, possibly only partially; the cut borders are then welded, so touching pieces become
    one shell without a Boolean (the solvers leave partly overlapping coplanar contact in place, and cannot take
    open pieces at all: an export with a missing cap, an inner double wall). A face only takes part when it is
    backed by its own piece (a ray into it meets its own surface from the inside): lone sheets lying on a solid
    are left to the coincident-face rules. Two closed pieces that also cross each other are left to the Boolean.
    Changes `bm`; returns whether anything changed."""
    if not pieces:
        return False
    noise = NOISE_STEPS * float_step(max((abs(c) for piece, _ in pieces for f in piece for v in f.verts
                                          for c in v.co), default=0.0))
    tol = tolerance + noise
    info = describe(pieces, tol)
    index = list(range(len(pieces)))
    pairs = [(i, j) for i, j in overlapping(info, index, index) if i < j]
    pairs += [(i, i) for i, (_, closed) in enumerate(pieces) if not closed]
    if not pairs:
        return False
    piece_of = {f: i for i, (piece, _) in enumerate(pieces) for f in piece}
    trees, backing = {}, {}

    def tree_of(i):
        if i not in trees:
            faces = [f for f in pieces[i][0] if f.normal.length_squared > .5]
            trees[i] = (surface_tree(faces)[0] if faces else None), faces
        return trees[i]

    def backed(face):
        i = piece_of[face]
        if pieces[i][1]:
            return True
        if face not in backing:
            # Straight back and tilted 45 degrees four ways: a body with a hole elsewhere (a missing cap) still
            # surrounds the space behind the face; a lone sheet has nothing behind it.
            tree, _ = tree_of(i)
            back = -face.normal
            side = back.orthogonal().normalized()
            directions = [back] + [(back + d).normalized() for d in (side, -side, back.cross(side), -back.cross(side))]
            start = face.calc_center_median() + back * (2 * tol)
            backing[face] = False
            for direction in directions:
                hit, normal, _, _ = tree.ray_cast(start, direction)
                if hit is not None and normal.dot(direction) > 0:
                    backing[face] = True
                    break
        return backing[face]

    contacts, linked = set(), set()
    for i, j in pairs:
        tree, others = tree_of(j)
        if tree is None:
            continue
        for fa in pieces[i][0]:
            if fa.normal.length_squared < .5:
                continue
            centre = fa.calc_center_median()
            radius = max((v.co - centre).length for v in fa.verts) + tol
            for _, _, k, _ in tree.find_nearest_range(centre, radius):
                fb = others[k]
                if fb is fa or frozenset((fa, fb)) in contacts:
                    continue
                if facing(fa, fb, tol, noise) and backed(fa) and backed(fb):
                    contacts.add(frozenset((fa, fb)))
                    linked.add((i, j))
    if not contacts:
        return False
    # Only neighbours touch: two walls with a thin panel between them are each in contact with the panel only.
    every = [f for piece, _ in pieces for f in piece if f.normal.length_squared > .5]
    every_tree = surface_tree(every)[0]
    contacts = {pair for pair in contacts if not separated(*pair, every_tree, every, tol, noise)}
    linked = {link for link in linked
              if any(tuple(sorted(piece_of[f] for f in pair)) == link for pair in contacts)}
    if not contacts:
        return False
    # Solids that also cross each other need the Boolean for the crossing: leave their contact to it as well.
    crossing = {(i, j) for i, j in linked if i != j and pieces[i][1] and pieces[j][1]
                and crosses(tree_of(i), tree_of(j), tol)}
    if crossing:
        contacts = {pair for pair in contacts
                    if tuple(sorted(piece_of[f] for f in pair)) not in crossing}
        if not contacts:
            return False

    # Clusters of faces in one contact plane.
    faces = list(dict.fromkeys(f for pair in contacts for f in pair))
    slot = {f: n for n, f in enumerate(faces)}
    cluster = list(range(len(faces)))

    def top(n):
        while cluster[n] != n:
            cluster[n] = cluster[cluster[n]]
            n = cluster[n]
        return n

    for pair in contacts:
        a, b = (slot[f] for f in pair)
        cluster[top(a)] = top(b)
    clusters = defaultdict(list)
    for f in faces:
        clusters[top(slot[f])].append(f)
    doomed, created, fresh = set(), {}, []
    changed = False
    for members in clusters.values():
        changed |= overlay_contact(bm, members, contacts, tol, doomed, created, fresh)
    if not changed:
        for v in fresh:
            bm.verts.remove(v)
        return False
    affected = {piece_of[f] for f in doomed}
    bmesh.ops.delete(bm, geom=list(doomed), context='FACES')
    bmesh.ops.delete(bm, geom=[v for v in fresh if v.is_valid and not v.link_edges], context='VERTS')
    region = [f for f in created if f.is_valid]
    region += [f for i in affected for f in pieces[i][0] if f.is_valid]
    owner = {**piece_of, **{f: piece_of[source] for f, source in created.items()}}
    touching = {(i, j) for i, j in linked} | {(j, i) for i, j in linked}

    def allowed(u, v):
        # Only pieces that touch (or one piece with itself): never across a gap that something else fills.
        a = {owner[f] for f in u.link_faces if f in owner}
        b = {owner[f] for f in v.link_faces if f in owner}
        return bool(a & b) or any((i, j) in touching for i in a for j in b)

    weld_borders(bm, region, tolerance, allowed)
    return True


def crosses(first, second, tol):
    """Whether two surfaces (surface_tree, faces) properly cross: some face of each has corners farther than `tol`
    on both sides of the other's plane (touching faces and faces in contact do not count)."""
    (tree_a, faces_a), (tree_b, faces_b) = first, second
    if tree_a is None or tree_b is None:
        return False

    def spans(face, other):
        centre, normal = face.calc_center_median(), face.normal
        heights = [(v.co - centre).dot(normal) for v in other.verts]
        return min(heights) < -tol and max(heights) > tol

    return any(spans(faces_a[a], faces_b[b]) and spans(faces_b[b], faces_a[a]) for a, b in tree_a.overlap(tree_b))


def in_front(f, g, noise):
    """Every corner of `g` lies on or in front of the plane of `f` (up to float noise)."""
    centre, normal = f.calc_center_median(), f.normal
    return all((v.co - centre).dot(normal) >= -noise for v in g.verts)


def outlines_overlap(fa, fb, normal, margin):
    """The outlines of two (near) parallel faces overlap by more than `margin` across `normal` (separating axes
    of their edges: exact for convex faces, a broad test otherwise)."""
    for f in (fa, fb):
        for e in f.edges:
            direction = normal.cross(e.verts[1].co - e.verts[0].co)
            if direction.length_squared == 0:
                continue
            direction.normalize()
            a = [v.co.dot(direction) for v in fa.verts]
            b = [v.co.dot(direction) for v in fb.verts]
            if min(max(a), max(b)) - max(min(a), min(b)) <= margin:
                return False
    return True


def facing(fa, fb, tol, noise=0.0):
    """Two faces facing each other: antiparallel, each in front of the other (never two faces turned away from
    each other) by at most `tol`, with outlines overlapping by more than `tol` (the exact overlap is cut later)."""
    if fa.normal.dot(fb.normal) > -CONTACT_OPPOSITE:
        return False
    for f, g in ((fa, fb), (fb, fa)):
        centre, normal = f.calc_center_median(), f.normal
        if any(not -noise <= (v.co - centre).dot(normal) <= tol for v in g.verts):
            return False
    return outlines_overlap(fa, fb, fa.normal, tol)


def separated(fa, fb, tree, faces, tol, noise):
    """Another parallel face lies between two faces facing each other (a thin part between two others: those two
    are not in contact with each other)."""
    centre, normal = fa.calc_center_median(), fa.normal
    gap = max((v.co - centre).dot(normal) for v in fb.verts)
    if gap <= noise:
        return False
    radius = max((v.co - centre).length for v in fa.verts) + gap + tol
    for _, _, k, _ in tree.find_nearest_range(centre, radius):
        fc = faces[k]
        if fc is fa or fc is fb or abs(fc.normal.dot(normal)) < CONTACT_OPPOSITE:
            continue
        heights = [(v.co - centre).dot(normal) for v in fc.verts]
        if (min(heights) >= -noise and max(heights) <= gap + noise and outlines_overlap(fa, fc, normal, tol)
                and outlines_overlap(fb, fc, normal, tol)):
            return True
    return False


def overlay_contact(bm, members, contacts, tol, doomed, created, fresh):
    """Cut the area where faces of one contact plane overlap back to back out of all of them. Faces wholly in
    contact go to `doomed`, partly covered ones are rebuilt from their uncovered part (new faces go to `created`,
    the originals to `doomed`). Returns whether anything changes."""
    reference = max(members, key=lambda f: f.calc_area())
    normal = reference.normal.copy()
    origin = reference.calc_center_median()
    # Axes along the longest edge: for the usual axis-aligned parts, corners lying on an edge stay exactly on it.
    longest = max(reference.edges, key=lambda e: e.calc_length())
    axis = longest.verts[1].co - longest.verts[0].co
    axis -= normal * axis.dot(normal)
    axis = axis.normalized() if axis.length_squared > 0 else normal.orthogonal().normalized()
    across = normal.cross(axis)
    coordinates, polygons, owners_of = [], [], []
    for f in members:
        loop = list(range(len(coordinates), len(coordinates) + len(f.verts)))
        for v in f.verts:
            d = v.co - origin
            coordinates.append(Vector((d.dot(axis), d.dot(across))))
            owners_of.append((f, v))
        # The solver takes clockwise outlines for holes: give it every face counter-clockwise.
        twice_area = sum(coordinates[i].cross(coordinates[j]) for i, j in zip(loop, loop[1:] + loop[:1]))
        polygons.append(loop if twice_area >= 0 else loop[::-1])
    side = {f: f.normal.dot(normal) > 0 for f in members}
    try:
        points, _, cells, origins, _, _ = delaunay_2d_cdt(coordinates, [], polygons, 5, tol, True)
    except (ValueError, RuntimeError):
        return False
    # The solver's face ids drop exact duplicates (two faces with the same corners): find the faces covering each
    # cell from a point well inside it.
    flat = [Vector((c.x, c.y, 0.0)) for c in coordinates]
    tree = BVHTree.FromPolygons(flat, polygons, epsilon=0.0)
    covered, removed = defaultdict(list), defaultdict(list)
    for c, cell in enumerate(cells):
        corners = [Vector((points[i].x, points[i].y, 0.0)) for i in cell]
        triangles = tessellate_polygon([corners]) if len(corners) > 3 else [(0, 1, 2)]
        if not triangles:
            continue
        triangle = max(triangles, key=lambda t: area_tri(*(corners[i] for i in t)))
        inner = sum((corners[i] for i in triangle), Vector()) / 3
        sources = list(dict.fromkeys(members[k] for _, _, k, d in tree.find_nearest_range(inner, tol * .5)))
        plus = [f for f in sources if side[f]]
        minus = [f for f in sources if not side[f]]
        if plus and minus and any(frozenset((p, m)) in contacts for p in plus for m in minus):
            for f in sources:
                removed[f].append(c)
        else:
            for f in sources:
                covered[f].append(c)
    if not removed:
        return False
    cache = {}

    def vertex(point, face):
        candidates = [owners_of[k][1] for k in origins[point]]
        own = [v for v in candidates if v in set(face.verts)]
        if own:
            return own[0]
        same = [v for k, v in zip(origins[point], candidates) if side[owners_of[k][0]] == side[face]]
        if same:
            return same[0]
        key = (point, side[face])
        if key not in cache:
            co = origin + axis * points[point].x + across * points[point].y
            co -= face.normal * (co - face.calc_center_median()).dot(face.normal)
            # A cut point on an edge of the face splits that edge, so the neighbouring face shares the vertex (a
            # thin part's side keeps both of its corners apart instead of relying on a weld).
            for edge in face.edges:
                p, q = edge.verts[0].co, edge.verts[1].co
                closest, t = intersect_point_line(co, p, q)
                length = (q - p).length
                if length > 2 * tol and tol / length < t < 1 - tol / length and (closest - co).length <= tol:
                    cache[key] = bmesh.utils.edge_split(edge, edge.verts[0], t)[1]
                    cache[key].co = closest
                    break
            else:
                cache[key] = bm.verts.new(co)
                fresh.append(cache[key])
        return cache[key]

    for f in members:
        if f not in removed:
            continue
        doomed.add(f)
        for c in covered.get(f, ()):
            verts = [vertex(p, f) for p in unfold(cells[c], points, tol)]
            verts = [v for n, v in enumerate(verts) if v is not verts[n - 1]]
            if len(verts) < 3 or len(set(verts)) != len(verts):
                continue
            if not side[f]:
                verts.reverse()
            try:
                new = bm.faces.new(verts, f)
            except ValueError:
                continue
            new.normal_update()
            if new.normal.dot(f.normal) < 0:
                new.normal_flip()
            for loop in new.loops:
                loop.copy_from_face_interp(f)
            created[new] = f
    return True


def unfold(cell, points, tol):
    """The cell without spikes: corners where its outline doubles back along itself."""
    cell = list(cell)
    changed = True
    while changed and len(cell) > 3:
        changed = False
        for n in range(len(cell)):
            a, b, c = (points[cell[n - 1]], points[cell[n]], points[cell[(n + 1) % len(cell)]])
            ab, bc = b - a, c - b
            if ab.length_squared == 0 or (ab.dot(bc) < 0 and abs(ab.cross(bc)) <= tol * max(ab.length, bc.length)):
                del cell[n]
                changed = True
                break
    return cell


def weld_borders(bm, faces, tolerance, allowed=None):
    """Weld the open borders of `faces` within the tolerance, splitting border edges that another border vertex
    lies on, so cut contact borders join their partners by edges (only where `allowed(u, v)`)."""
    for _ in range(2):
        border = {e for f in faces if f.is_valid for e in f.edges if e.is_boundary}
        verts = list({v for e in border for v in e.verts})
        if not verts:
            return
        weld(bm, verts, tolerance, allowed=allowed)
        border = [e for e in border if e.is_valid and e.is_boundary]
        if not split_t_junctions(bm, tolerance, border, [v for v in verts if v.is_valid], allowed):
            break


def surface_tree(faces):
    """BVH over the faces (polygon index = position in `faces`) and a KD tree of their corners."""
    verts = list(dict.fromkeys(v for f in faces for v in f.verts))
    slot = {v: n for n, v in enumerate(verts)}
    cos = [v.co.copy() for v in verts]
    return BVHTree.FromPolygons(cos, [[slot[v] for v in f.verts] for f in faces], epsilon=0.0), kd_tree(cos)


def passes_itself(faces, region, normal, step, slack):
    """Whether moving the region by `step` along `normal` would push it through another part of its own solid."""
    inside = set(region)
    rest = [f for f in faces if f not in inside]
    if not rest:
        return False
    tree, _ = surface_tree(rest)
    for f in region:
        for v in f.verts:
            # From inside the face (its own edges and neighbours are not obstacles) and from its centre.
            for start in (v.co.lerp(f.calc_center_median(), 1e-3), f.calc_center_median()):
                hit, facing, _, gap = tree.ray_cast(start, normal, step + slack)
                if hit is not None and gap > slack * 1e-3:
                    return True
    return False


def signed_volume(piece):
    lo, hi = bounds(piece)
    centre = (lo + hi) / 2
    volume = 0.0
    for f in piece:
        cos = [v.co - centre for v in f.verts]
        a = cos[0]
        for b, c in zip(cos[1:], cos[2:]):
            volume += a.dot(b.cross(c))
    return volume / 6


def solid_thickness(piece, samples=256):
    """Smallest extent of the piece along one of its face normals (the normals with the most area and the axes)."""
    area = defaultdict(float)
    for f in piece:
        if f.normal.length_squared > .5:
            area[tuple(round(c, 4) for c in f.normal)] += f.calc_area()
    normals = sorted(area, key=lambda n: -area[n])[:samples] + [(1, 0, 0), (0, 1, 0), (0, 0, 1)]
    cos = np.array([tuple(v.co) for v in {v for f in piece for v in f.verts}], np.float64)
    heights = np.array(normals, np.float64) @ cos.T
    return float((heights.max(axis=1) - heights.min(axis=1)).min())


def flat_regions(piece, tolerance):
    """Groups of edge-connected faces lying in one plane."""
    region_of, result = {}, []
    for start in piece:
        if start in region_of or start.normal.length_squared < .5:
            continue
        normal, origin = start.normal, start.verts[0].co
        region, stack = [start], [start]
        region_of[start] = len(result)
        while stack:
            face = stack.pop()
            for e in face.edges:
                for other in e.link_faces:
                    if (other not in region_of and other.normal.dot(normal) > 1 - 1e-6
                            and all(abs(normal.dot(v.co - origin)) <= tolerance for v in other.verts)):
                        region_of[other] = len(result)
                        region.append(other)
                        stack.append(other)
        result.append(region)
    return result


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
    # Attach sheets to a solid without ever merging two vertices of that solid.
    weld(bm, movable + list(fixed), distance, fixed)


def weld(bm, verts, distance, fixed=(), allowed=None):
    """Merge vertices within `distance` of each other (every pair in a group, closest pairs first), except
    that two corners of one face are never merged (a part thinner than the distance keeps its thickness), a group
    holds at most one `fixed` vertex (which stays in place), and no two faces are welded into one (a double-sided
    card, a decal on a wall). `allowed(u, v)`: whether two vertices may join at all. Returns the number of merged
    vertices."""
    verts = [v for v in dict.fromkeys(verts) if v.is_valid]
    if len(verts) < 2:
        return 0
    fixed = set(fixed)
    tree = kd_tree(v.co for v in verts)
    pairs = sorted((gap, i, j) for i, v in enumerate(verts) for _, j, gap in tree.find_range(v.co, distance)
                   if j > i and (allowed is None or allowed(v, verts[j])))
    if not pairs:
        return 0
    group = list(range(len(verts)))
    members = [[i] for i in range(len(verts))]
    faces = [set(v.link_faces) for v in verts]
    anchored = [v in fixed for v in verts]

    def root(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    for _, i, j in pairs:
        a, b = root(i), root(j)
        if (a == b or (anchored[a] and anchored[b]) or not faces[a].isdisjoint(faces[b])
                or any((verts[m].co - verts[n].co).length > distance for m in members[a] for n in members[b])):
            continue
        group[b] = a
        members[a] += members[b]
        faces[a] |= faces[b]
        anchored[a] = anchored[a] or anchored[b]
    clusters = [members[r] for r in range(len(verts)) if root(r) == r and len(members[r]) > 1]
    while clusters:
        target_of = {}
        for cluster in clusters:
            target = next((m for m in cluster if verts[m] in fixed), cluster[0])
            for m in cluster:
                target_of[verts[m]] = verts[target]
        touched = {f for v in target_of for f in v.link_faces}
        seen, broken = {}, set()
        for f in touched:
            key = frozenset(target_of.get(v, v) for v in f.verts)
            other = seen.setdefault(key, f)
            if other is not f and frozenset(other.verts) != frozenset(f.verts):
                broken.update(other.verts)
                broken.update(f.verts)
        if not broken:
            break
        clusters = [c for c in clusters if not any(verts[m] in broken for m in c)]
    else:
        return 0
    targets = {v: t for v, t in target_of.items() if v is not t}
    if targets:
        bmesh.ops.weld_verts(bm, targetmap=targets)
    return len(targets)


def split_t_junctions(bm, tolerance, border=None, verts=None, allowed=None):
    """Split open edges that have another vertex lying on them (an open piece ending on a cut whose edge the
    solver split once more), so the following weld connects them by edges. `border`/`verts` limit the edges split
    and the vertices looked for (default: every open edge, every vertex); `allowed(u, v)` whether an edge of `u`
    may take vertex `v`. Returns whether anything was split."""
    if border is None:
        border = [e for e in bm.edges if len(e.link_faces) == 1]
    if not border:
        return False
    verts = list(bm.verts) if verts is None else list(verts)
    tree = kd_tree([v.co for v in verts])
    splits = []
    for e in border:
        a, b = e.verts[0].co, e.verts[1].co
        length = (b - a).length
        if length <= tolerance:
            continue
        params = []
        for co, index, _ in tree.find_range((a + b) / 2, length / 2 + tolerance):
            if allowed is not None and not allowed(e.verts[0], verts[index]):
                continue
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


def count_welded(source, out, moves, distance):
    """Input vertices that really became one: per cluster of input and output vertices within `distance` of
    each other, the inputs minus the outputs (coincident inputs that stay separate are not welded; clusters
    without an output were removed, not welded)."""
    inputs = [Vector(moves.get(tuple(v.co), v.co)) for v in source.vertices]
    outputs = [v.co.copy() for v in out.verts]
    if not inputs or not outputs:
        return 0
    points = inputs + outputs
    tree = kd_tree(points)
    group = list(range(len(points)))

    def root(i):
        while group[i] != i:
            group[i] = group[group[i]]
            i = group[i]
        return i

    for i, co in enumerate(inputs):
        for _, j, _ in tree.find_range(co, distance):
            group[root(i)] = root(j)
    ins, outs = defaultdict(int), defaultdict(int)
    for i in range(len(points)):
        (ins if i < len(inputs) else outs)[root(i)] += 1
    # Inputs with no output left nearby were removed (inside another piece), not welded.
    return sum(max(ins[r] - outs[r], 0) for r in outs)


def engaged(info, pairs, distance):
    """The (closed, open) pairs where the open piece crosses the solid's surface or lies inside it. An open
    piece only lying on the surface (a decal, a tray open towards a wall) is not cut into it: the solid would be
    imprinted with its outline for nothing."""
    trees = {}

    def tree_of(i):
        if i not in trees:
            faces = [f for f in info[i][0] if f.normal.length_squared > .5]
            trees[i] = (surface_tree(faces)[0] if faces else None), faces
        return trees[i]

    def inside(j, i):
        tree, _ = tree_of(i)
        if tree is None:
            return False
        deepest = 0.0
        for f in info[j][0]:
            centre = f.calc_center_median()
            hit, normal, _, gap = tree.find_nearest(centre)
            if hit is not None and (centre - hit).dot(normal) < 0:
                deepest = max(deepest, gap)
        return deepest > distance

    return [(i, j) for i, j in pairs if crosses(tree_of(i), tree_of(j), distance) or inside(j, i)]


def source_materials(source):
    materials = np.zeros(len(source.polygons), np.int32)
    source.polygons.foreach_get("material_index", materials)
    return materials


def remove_coincident(bm, tag, kind, tolerance, faces=None, materials=None):
    """Delete duplicate faces and back-to-back contact faces (same vertex positions within the tolerance).
    Duplicates: facing the same way with the same material (a decal of another material stays). Contact: facing
    each other (each in front of the other; two faces facing away, a double-sided sheet, stay, and so do the two
    sides of a card folded along a shared edge). Faces of closed pieces win over faces of open pieces."""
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
    noise = NOISE_STEPS * float_step(max((abs(c) for v in bm.verts for c in v.co), default=0.0))

    def material(f):
        # After a Boolean the face material comes from the source face.
        return f.material_index if materials is None else int(materials[f[tag] - 1])

    def duplicate(f, g):
        # An exact copy only (up to float noise): a face lying a little in front of another one of the same
        # material (the back of a thin tray on a wall) is still its own surface.
        return (f.normal.dot(g.normal) > 0 and material(f) == material(g)
                and all(any((v.co - w.co).length <= noise for w in g.verts) for v in f.verts))

    def back_to_back(f, g):
        return (f.normal.dot(g.normal) < 0 and in_front(f, g, noise) and in_front(g, f, noise)
                and not set(f.edges) & set(g.edges))

    doomed = []
    for faces in candidates:
        if len(faces) < 2:
            continue
        closed = [f for f in faces if kind[f[tag]] == CLOSED]
        opened = [f for f in faces if kind[f[tag]] != CLOSED]
        if closed:
            # The Boolean owns the topology of closed surfaces.
            doomed += [f for f in opened if any(duplicate(f, c) or back_to_back(f, c) for c in closed)]
            continue
        gone = set()
        for n, f in enumerate(opened):
            for g in opened[n + 1:]:
                if f not in gone and g not in gone and duplicate(f, g):
                    gone.add(g)
        for n, f in enumerate(opened):
            for g in opened[n + 1:]:
                if f not in gone and g not in gone and back_to_back(f, g):
                    gone.update((f, g))
        doomed += gone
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
        existing = set(bm.faces)
        bm.from_mesh(result)
        # New faces can take the slots of deleted ones: find them by identity, not by position.
        cap_parts = [f for f in bm.faces if f not in existing and f[tag] < 0]
        # On an exactly coplanar overlap, the solver can assign exterior area to
        # a cap even though a real face covers it. Recover only that intersection.
        neighbors = defaultdict(list)
        for i, j in pairs:
            neighbors[i].extend(info[j][0])
        for face in cap_parts:
            recover_cap_surface(bm, face, neighbors[-face[tag] - 1])
        bmesh.ops.delete(bm, geom=originals + cap_parts, context='FACES')
    # Deleting the originals can already take a cap with them (it shares every edge with them).
    caps = [cap for cap in caps.values() if cap.is_valid]
    if caps:
        bmesh.ops.delete(bm, geom=caps, context='FACES')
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
    span = max(high[k] - low[k] for k in (0, 1))
    if span <= 1e-12:
        return
    epsilon = span * 1e-7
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
    try:
        points, _, cells, origins, _, owners = delaunay_2d_cdt(coordinates, [], polygons, 4, epsilon, True)
    except (ValueError, RuntimeError):
        return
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
        verts = [vertices[i] for i in cell]
        verts = [v for n, v in enumerate(verts) if v is not verts[n - 1]]
        if len(verts) < 3 or len(set(verts)) != len(verts):
            continue
        try:
            face = bm.faces.new(verts, source)
        except ValueError:
            continue
        face.normal_update()
        if face.normal.dot(source.normal) < 0:
            face.normal_flip()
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


def restore_corner_strings(bm, tag, source, base):
    """Boolean interpolation has no meaning for strings. Use the nearest source
    corner on the originating face, including exact matches on untouched faces."""
    for attr in source.attributes:
        if (attr.domain, attr.data_type) != ('CORNER', 'STRING'):
            continue
        layer = bm.loops.layers.string.get(attr.name) or bm.loops.layers.string.new(attr.name)
        for face in bm.faces:
            poly = source.polygons[face[tag] - 1]
            corners = [(base.vertices[i].co, attr.data[j].value)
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

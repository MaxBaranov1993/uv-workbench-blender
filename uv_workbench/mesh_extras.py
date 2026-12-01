"""Blender versions of Maya modeling commands that Blender has no single operator for.

Edit Edge Flow, Merge Edge Tool, Reorder Vertices, Transfer Vertex Order, Hole Punch / Cut Out / Slice
booleans, Project Curve on Mesh, Assign Invisible Faces, Apply Color and the extra polygon primitives
(Pipe, Helix, Gear, Soccer Ball, Super Ellipse, Type) from the Maya 2026 marking menus.
"""

from collections import deque
from math import ceil, cos, pi, sin, tau
from uuid import uuid4

import bmesh
import bpy
from bpy.props import EnumProperty, FloatVectorProperty, StringProperty
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ACTIONS = (
    ('EDGE_FLOW', "Edit Edge Flow", "Move the selected edges so they follow the surrounding curvature"),
    ('MERGE_EDGES', "Merge Edge Tool", "Merge the two selected border edges"),
    ('REORDER', "Reorder Vertices", "Renumber the vertices from three adjacent vertices picked on one face"),
    ('TRANSFER_ORDER', "Transfer Vertex Order",
     "Give the other mesh in Edit Mode the vertex order of the active mesh (pick the same three vertices on both)"),
    ('HOLE_PUNCH', "Hole Punch", "Delete the surface of the active mesh inside the other selected meshes"),
    ('CUT_OUT', "Cut Out", "Delete the surface of the active mesh outside the other selected meshes"),
    ('SLICE', "Slice", "Split the active mesh into separate shells where the other selected meshes cut it"),
    ('PROJECT_CURVE', "Project Curve on Mesh", "Create curves that lie on the selected mesh from the selected curves"),
    ('INVISIBLE', "Assign Invisible Faces",
     "Make the selected faces invisible outside Edit Mode and in renders; again on invisible faces shows them"),
    ('DUPLICATE_EDGES', "Duplicate Edges", "Copy the selected edges as loose edges and move the copy"),
    ('DELETE_UVS', "Delete UVs", "Collapse the UVs of the faces touched by the 3D selection to 0, 0 (unmapped)"),
)
LABELS = {key: (label, text) for key, label, text in ACTIONS}


def edit_meshes(context):
    return [(obj, bmesh.from_edit_mesh(obj.data)) for obj in context.objects_in_mode_unique_data
            if obj.type == 'MESH']


def straight_on(edge, vert):
    """The edge leaving `vert` opposite `edge` (shares no face with it); None at poles and borders."""
    if len(vert.link_edges) != 4:
        return None
    faces = set(edge.link_faces)
    others = [e for e in vert.link_edges if e is not edge and not faces & set(e.link_faces)]
    return others[0] if len(others) == 1 else None


# --------------------------------------------------------------------------- edge flow

def edge_flow(context, amount=1.0):
    """Maya Edit Edge Flow: put each vertex of the selected loops on the smooth curve through the two loops
    on either side, keeping its relative position between them."""
    moved = 0
    for obj, bm in edit_meshes(context):
        selected = {e for e in bm.edges if e.select and not e.hide}
        targets = {}
        for vert in {v for e in selected for v in e.verts}:
            across = [e for e in vert.link_edges if e not in selected]
            if len(across) != 2 or len([e for e in vert.link_edges if e in selected]) != 2:
                continue
            ends = []
            for edge in across:
                near = edge.other_vert(vert)
                further = straight_on(edge, near)
                far = further.other_vert(near).co if further else near.co * 2 - vert.co
                ends.append((near.co, far))
            (a, a2), (b, b2) = ends
            da, db = (vert.co - a).length, (vert.co - b).length
            if da + db < 1e-12:
                continue
            t = da / (da + db)
            # Catmull-Rom segment a → b with tangents from the loops beyond.
            ta, tb = (b - a2) * .5, (b2 - a) * .5
            h00, h10 = 2 * t ** 3 - 3 * t ** 2 + 1, t ** 3 - 2 * t ** 2 + t
            h01, h11 = -2 * t ** 3 + 3 * t ** 2, t ** 3 - t ** 2
            point = a * h00 + ta * h10 + b * h01 + tb * h11
            targets[vert] = vert.co.lerp(point, amount)
        for vert, co in targets.items():
            vert.co = co
        moved += len(targets)
        bmesh.update_edit_mesh(obj.data)
    if not moved:
        raise ValueError("Select edge loops with a loop on each side")
    return f"Edge flow on {moved} vertices"


# --------------------------------------------------------------------------- merge edges

def merge_edges(context):
    plans = []
    for obj, bm in edit_meshes(context):
        edges = [e for e in bm.edges if e.select and not e.hide]
        if not edges:
            continue
        if len(edges) != 2 or not all(e.is_boundary for e in edges):
            raise ValueError("Select exactly two border edges")
        if set(edges[0].link_faces) & set(edges[1].link_faces):
            raise ValueError("Select two border edges of different faces: merging these would collapse the face")
        (a1, a2), (b1, b2) = (tuple(e.verts) for e in edges)
        shared = set(edges[0].verts) & set(edges[1].verts)
        if shared:
            pivot = shared.pop()
            pairs = [(edges[0].other_vert(pivot), edges[1].other_vert(pivot))]
        elif (a1.co - b1.co).length + (a2.co - b2.co).length <= (a1.co - b2.co).length + (a2.co - b1.co).length:
            pairs = [(a1, b1), (a2, b2)]
        else:
            pairs = [(a1, b2), (a2, b1)]
        plans.append((obj, bm, pairs))
    if not plans:
        raise ValueError("Select exactly two border edges")
    # Change nothing until every mesh in Edit Mode passed the checks.
    for obj, bm, pairs in plans:
        for keep, other in pairs:
            keep.co = (keep.co + other.co) / 2
        bmesh.ops.weld_verts(bm, targetmap={other: keep for keep, other in pairs})
        bmesh.update_edit_mesh(obj.data)
    return "Merged edges"


# --------------------------------------------------------------------------- vertex order

def walk_order(bm, picked):
    """Vertices in a topological order that depends only on the mesh and the three picked vertices
    (adjacent, on one face, in that order), so meshes with the same topology get the same order."""
    v0, v1, v2 = picked
    start = None
    for face in set(v0.link_faces) & set(v1.link_faces) & set(v2.link_faces):
        for loop in face.loops:
            if loop.vert is v0 and loop.link_loop_next.vert is v1 and loop.link_loop_next.link_loop_next.vert is v2:
                start = (loop, False)
            elif loop.vert is v0 and loop.link_loop_prev.vert is v1 and loop.link_loop_prev.link_loop_prev.vert is v2:
                start = (loop, True)
    if start is None:
        raise ValueError("Select three adjacent vertices of one face, in order")
    order, seen_verts, seen_faces = [], set(), set()
    queue = deque([start])
    while queue:
        loop, backwards = queue.popleft()
        if loop.face in seen_faces:
            continue
        seen_faces.add(loop.face)
        loops = [loop]
        for _ in range(len(loop.face.loops) - 1):
            loops.append(loops[-1].link_loop_prev if backwards else loops[-1].link_loop_next)
        for current in loops:
            if current.vert not in seen_verts:
                seen_verts.add(current.vert)
                order.append(current.vert)
        for current in loops:
            owner = current.link_loop_prev if backwards else current  # the loop that owns the next edge
            for other in owner.edge.link_loops:
                if other.face in seen_faces:
                    continue
                entry = next(l for l in other.face.loops if l.vert is current.vert)
                queue.append((entry, backwards))
    return order, seen_faces


def picked_triple(bm):
    picked = [e for e in bm.select_history if isinstance(e, bmesh.types.BMVert)]
    if len(picked) < 3:
        raise ValueError("Select three adjacent vertices of one face, in order (Shift-click)")
    return picked[-3:]


def apply_order(bm, order):
    rank = {v: i for i, v in enumerate(order)}
    tail = len(rank)
    bm.verts.sort(key=lambda v: rank.get(v, tail + v.index))
    bm.verts.index_update()


def reorder_vertices(context):
    obj = context.edit_object
    if obj is None or obj.type != 'MESH':
        raise ValueError("Select three vertices of one face in Edit Mode")
    bm = bmesh.from_edit_mesh(obj.data)
    bm.verts.index_update()
    order, _ = walk_order(bm, picked_triple(bm))
    apply_order(bm, order)
    bmesh.update_edit_mesh(obj.data, loop_triangles=True, destructive=True)
    return f"Reordered {len(order)} vertices"


def same_topology(src_order, src_faces, dst_order, dst_faces):
    """Faces and edges match when written with walk positions instead of vertex IDs."""
    def signature(order, faces):
        position = {v: i for i, v in enumerate(order)}
        return ({frozenset(position[v] for v in f.verts) for f in faces},
                {frozenset(position[v] for v in e.verts) for f in faces for e in f.edges})
    return len(src_order) == len(dst_order) and signature(src_order, src_faces) == signature(dst_order, dst_faces)


def transfer_order(context):
    source = context.edit_object
    if source is None or source.type != 'MESH':
        raise ValueError("Select two meshes in Edit Mode: the active one gives its order to the other")
    targets = [o for o in context.objects_in_mode_unique_data if o.type == 'MESH' and o.data is not source.data]
    if len(targets) != 1:
        raise ValueError("Select two meshes in Edit Mode: the active one gives its order to the other")
    target = targets[0]
    src_bm, dst_bm = bmesh.from_edit_mesh(source.data), bmesh.from_edit_mesh(target.data)
    src_bm.verts.index_update()
    dst_bm.verts.index_update()
    src_order, src_faces = walk_order(src_bm, picked_triple(src_bm))
    dst_order, dst_faces = walk_order(dst_bm, picked_triple(dst_bm))
    if (len(src_bm.verts) != len(dst_bm.verts) or len(src_bm.faces) != len(dst_bm.faces)
            or len(src_bm.edges) != len(dst_bm.edges)
            or not same_topology(src_order, src_faces, dst_order, dst_faces)):
        raise ValueError("The meshes do not have the same topology from the picked vertices")
    rank = {dst: src.index for src, dst in zip(src_order, dst_order)}
    # Vertices the walk does not reach (other pieces, loose vertices) take the remaining IDs in order.
    spare = iter(sorted(set(range(len(src_bm.verts))) - set(rank.values())))
    for v in sorted((v for v in dst_bm.verts if v not in rank), key=lambda v: v.index):
        rank[v] = next(spare)
    dst_bm.verts.sort(key=lambda v: rank[v])
    dst_bm.verts.index_update()
    bmesh.update_edit_mesh(target.data, loop_triangles=True, destructive=True)
    return f"Transferred the order of {len(rank)} vertices to {target.name}"


# --------------------------------------------------------------------------- booleans

KEEP = "uvw_boolean_source"


def boolean_piece(context, target, cutter, operation):
    """Faces of `target` after a boolean with `cutter`, without the faces the cutter adds."""
    data = target.data.copy()
    # A name no mesh can already use, so neither the target's nor a cutter's attribute is mistaken for it.
    name = f"{KEEP}_{uuid4().hex}"
    attribute = data.attributes.new(name, 'BOOLEAN', 'FACE')
    name = attribute.name
    attribute.data.foreach_set("value", [True] * len(data.polygons))
    scratch = bpy.data.objects.new("Boolean scratch", data)
    context.scene.collection.objects.link(scratch)
    # Same parent chain as the target: a plain world matrix cannot hold a sheared (non-uniformly scaled) parent.
    scratch.parent, scratch.parent_type = target.parent, target.parent_type
    scratch.parent_bone = target.parent_bone
    scratch.matrix_parent_inverse = target.matrix_parent_inverse
    scratch.matrix_basis = target.matrix_basis
    try:
        modifier = scratch.modifiers.new("Boolean", 'BOOLEAN')
        modifier.operation, modifier.object, modifier.solver = operation, cutter, 'EXACT'
        graph = context.evaluated_depsgraph_get()
        mesh = bpy.data.meshes.new_from_object(scratch.evaluated_get(graph), preserve_all_data_layers=True,
                                               depsgraph=graph)
    finally:
        bpy.data.objects.remove(scratch, do_unlink=True)
        bpy.data.meshes.remove(data)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    layer = bm.faces.layers.bool.get(name)
    if layer is not None:
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if not f[layer]], context='FACES')
        bm.faces.layers.bool.remove(layer)
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def joined_cutter(context, cutters):
    if len(cutters) == 1:
        return cutters[0], None
    mesh = bpy.data.meshes.new("Boolean cutters")
    bm = bmesh.new()
    for obj in cutters:
        part = bpy.data.meshes.new_from_object(obj.evaluated_get(context.evaluated_depsgraph_get()))
        part.transform(obj.matrix_world)
        if obj.matrix_world.determinant() < 0:  # a mirrored cutter would turn inside out
            piece = bmesh.new()
            piece.from_mesh(part)
            bmesh.ops.reverse_faces(piece, faces=piece.faces)
            piece.to_mesh(part)
            piece.free()
        bm.from_mesh(part)
        bpy.data.meshes.remove(part)
    bm.to_mesh(mesh)
    bm.free()
    scratch = bpy.data.objects.new("Boolean cutters", mesh)
    context.scene.collection.objects.link(scratch)
    return scratch, scratch


def destructive_boolean(context, kind):
    target = context.active_object
    cutters = [o for o in context.selected_objects if o.type == 'MESH' and o is not target]
    if (context.mode != 'OBJECT' or target is None or target.type != 'MESH' or not target.select_get()
            or not cutters):
        raise ValueError("In Object Mode select the cutters, then the mesh to cut last (active)")
    if target.data.users > 1:
        raise ValueError(f"{target.name} shares its mesh with {target.data.users - 1} other objects: "
                         "make it single user first (Object → Relations)")
    if target.data.shape_keys:
        raise ValueError(f"{target.name} has shape keys: apply or remove them first")
    if any(m.show_viewport for m in target.modifiers):
        raise ValueError(f"Apply or disable the modifiers of {target.name} first")
    cutter, scratch = joined_cutter(context, cutters)
    try:
        if kind == 'HOLE_PUNCH':
            result = boolean_piece(context, target, cutter, 'DIFFERENCE')
        elif kind == 'CUT_OUT':
            result = boolean_piece(context, target, cutter, 'INTERSECT')
        else:
            outside = boolean_piece(context, target, cutter, 'DIFFERENCE')
            inside = boolean_piece(context, target, cutter, 'INTERSECT')
            bm = bmesh.new()
            bm.from_mesh(outside)
            bm.from_mesh(inside)
            result = outside
            bm.to_mesh(result)
            bm.free()
            bpy.data.meshes.remove(inside)
    finally:
        if scratch is not None:
            mesh = scratch.data
            bpy.data.objects.remove(scratch, do_unlink=True)
            bpy.data.meshes.remove(mesh)
    old = target.data
    name = old.name
    for key in old.keys():
        result[key] = old[key]
        try:
            result.id_properties_ui(key).update(**old.id_properties_ui(key).as_dict())
        except TypeError:
            pass  # not a property with UI data (e.g. a group)
    for material in old.materials:
        if material is not None and material.name not in result.materials:
            result.materials.append(material)
    target.data = result
    if not old.users:
        bpy.data.meshes.remove(old)
    result.name = name  # after the old mesh is gone, so the name stays without a .001 suffix
    for obj in cutters:
        obj.hide_set(True)  # Maya hides the input meshes
        obj.hide_render = True
    return f"{LABELS[kind][0]}: {len(result.polygons)} faces"


# --------------------------------------------------------------------------- curves

def sampled_splines(context, curve, step):
    """World-space polylines along the evaluated curve (Bezier and NURBS shapes as Blender draws them),
    split so no piece is longer than `step`, and whether each is closed."""
    # The centre line only: a copy without bevel, extrusion or fill (to_mesh would give that surface).
    data = curve.data.copy()
    data.bevel_depth = data.extrude = data.offset = 0
    data.bevel_mode = 'ROUND'
    data.bevel_object = data.taper_object = None
    if data.dimensions == '2D':
        data.fill_mode = 'NONE'
    scratch = bpy.data.objects.new("Curve scratch", data)
    context.scene.collection.objects.link(scratch)
    scratch.matrix_world = curve.matrix_world
    graph = context.evaluated_depsgraph_get()
    evaluated = scratch.evaluated_get(graph)
    mesh = evaluated.to_mesh()
    try:
        world = curve.matrix_world
        points = [world @ v.co for v in mesh.vertices]
        links = {i: [] for i in range(len(points))}
        for e in mesh.edges:
            a, b = e.vertices
            links[a].append(b)
            links[b].append(a)
        seen = set()
        chains = []
        for start in sorted(links, key=lambda i: (len(links[i]) != 1, i)):
            if start in seen or not links[start]:
                continue
            chain, previous, current = [start], None, start
            seen.add(start)
            while True:
                nxt = next((n for n in links[current] if n != previous and n not in seen), None)
                if nxt is None:
                    break
                chain.append(nxt)
                seen.add(nxt)
                previous, current = current, nxt
            closed = len(chain) > 2 and start in links[current]
            chains.append(([points[i] for i in chain], closed))
    finally:
        evaluated.to_mesh_clear()
        bpy.data.objects.remove(scratch, do_unlink=True)
        bpy.data.curves.remove(data)
    for line, closed in chains:
        ends = list(zip(line, line[1:])) + ([(line[-1], line[0])] if closed else [])
        dense = [line[0]]
        for a, b in ends:
            pieces = max(1, ceil((b - a).length / step))
            dense += [a.lerp(b, i / pieces) for i in range(1, pieces + 1)]
        if closed:
            dense.pop()
        yield dense, closed


def project_curves(context):
    active = context.active_object
    surface = active if active and active.type == 'MESH' and active.select_get() else next(
        (o for o in context.selected_objects if o.type == 'MESH'), None)
    curves = [o for o in context.selected_objects if o.type == 'CURVE']
    if context.mode != 'OBJECT' or surface is None or not curves:
        raise ValueError("In Object Mode select curves and the mesh to project them on")
    graph = context.evaluated_depsgraph_get()
    evaluated = surface.evaluated_get(graph)
    if not evaluated.data.polygons or abs(surface.matrix_world.determinant()) < 1e-12:
        raise ValueError(f"{surface.name} has no surface to project on")
    tree = BVHTree.FromObject(surface, graph)
    to_local = surface.matrix_world.inverted()
    view = None
    region = context.region_data if context.area and context.area.type == 'VIEW_3D' else None
    if region is not None:
        view = (to_local.to_3x3() @ (region.view_rotation @ Vector((0, 0, -1)))).normalized()

    reach_base = 2 * max(Vector(corner).length for corner in surface.bound_box) + 1e-3

    def onto(world):
        local = to_local @ world
        hit = None
        if view is not None:
            # Start just outside the mesh: a far start loses float precision in the hit point.
            reach = reach_base + local.length
            hits = [tree.ray_cast(local - view * reach, view), tree.ray_cast(local + view * reach, -view)]
            hits = [h[0] for h in hits if h[0] is not None]
            hit = min(hits, key=lambda p: (p - local).length) if hits else None
        if hit is None:
            hit = tree.find_nearest(local)[0]
        return surface.matrix_world @ hit if hit is not None else world
    size = max(evaluated.dimensions) or 1.0  # dimensions already include the object's scale
    lines = [(curve, [(list(map(onto, line)), closed) for line, closed in sampled_splines(context, curve, size / 128)
                      if len(line) > 1])
             for curve in curves]
    lines = [(curve, projected) for curve, projected in lines if projected]
    if not lines:
        raise ValueError("Select curves with at least one segment")
    created = []
    for curve, projected in lines:
        # Maya makes a curve on the surface: here a poly curve through the projected samples, in world space.
        data = bpy.data.curves.new(f"{curve.name} on {surface.name}", 'CURVE')
        data.dimensions = '3D'
        for line, closed in projected:
            spline = data.splines.new('POLY')
            spline.points.add(len(line) - 1)
            for point, co in zip(spline.points, line):
                point.co = (*co, 1.0)
            spline.use_cyclic_u = closed
        obj = bpy.data.objects.new(data.name, data)
        for collection in curve.users_collection:
            collection.objects.link(obj)
        created.append(obj)
    for obj in context.selected_objects:
        obj.select_set(False)
    for obj in created:
        obj.select_set(True)
    context.view_layer.objects.active = created[-1]
    return f"Projected {len(created)} curves"


# --------------------------------------------------------------------------- faces

INVISIBLE = "uvw_invisible"
INVISIBLE_GROUP = "UVW Invisible Faces"
INVISIBLE_MODIFIER = "Invisible Faces"


def invisible_group():
    """Geometry Nodes group that deletes the faces flagged invisible (Object Mode and render)."""
    group = bpy.data.node_groups.get(INVISIBLE_GROUP)
    if group is not None and group.bl_idname == 'GeometryNodeTree':
        return group
    group = bpy.data.node_groups.new(INVISIBLE_GROUP, 'GeometryNodeTree')
    group.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    group.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    nodes, links = group.nodes, group.links
    source, result = nodes.new('NodeGroupInput'), nodes.new('NodeGroupOutput')
    flag = nodes.new('GeometryNodeInputNamedAttribute')
    flag.data_type = 'BOOLEAN'
    flag.inputs["Name"].default_value = INVISIBLE
    delete = nodes.new('GeometryNodeDeleteGeometry')
    delete.domain = 'FACE'
    links.new(source.outputs[0], delete.inputs["Geometry"])
    links.new(flag.outputs["Attribute"], delete.inputs["Selection"])
    links.new(delete.outputs[0], result.inputs[0])
    source.location, flag.location, delete.location, result.location = (-400, 0), (-400, -150), (-150, 0), (100, 0)
    return group


def invisible_faces(context):
    """Maya Assign Invisible Faces: the selected faces disappear outside Edit Mode and in renders; assigning
    already invisible faces again makes them visible."""
    if context.mode != 'EDIT_MESH':
        raise ValueError("Select faces in Edit Mode")
    changed = 0
    for obj, bm in edit_meshes(context):
        if not any(f.select and not f.hide for f in bm.faces):
            continue
        # Adding the layer rebuilds the face data: collect the faces afterwards.
        layer = bm.faces.layers.bool.get(INVISIBLE) or bm.faces.layers.bool.new(INVISIBLE)
        faces = [f for f in bm.faces if f.select and not f.hide]
        value = not all(f[layer] for f in faces)
        for f in faces:
            f[layer] = value
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        modifier = obj.modifiers.get(INVISIBLE_MODIFIER)
        if modifier is None or modifier.type != 'NODES':
            modifier = obj.modifiers.new(INVISIBLE_MODIFIER, 'NODES')
        modifier.node_group = invisible_group()
        modifier.show_in_editmode = False  # keep them editable, like Maya's component display
        changed += len(faces)
    if not changed:
        raise ValueError("Select faces to make invisible or visible again")
    return f"Toggled {changed} invisible faces"


def duplicate_edges(context):
    if context.mode != 'EDIT_MESH':
        raise ValueError("Select edges in Edit Mode")
    copies = 0
    for obj, bm in edit_meshes(context):
        edges = [e for e in bm.edges if e.select and not e.hide]
        if not edges:
            continue
        verts = list({v for e in edges for v in e.verts})
        made = bmesh.ops.duplicate(bm, geom=verts + edges)["geom"]
        for elem in (*bm.verts, *bm.edges, *bm.faces):
            elem.select_set(False)
        for elem in made:
            if isinstance(elem, bmesh.types.BMEdge):
                elem.select_set(True)
        bmesh.update_edit_mesh(obj.data)
        copies += len(edges)
    if not copies:
        raise ValueError("Select edges to duplicate")
    context.tool_settings.mesh_select_mode = (False, True, False)
    return copies


def delete_uvs_3d(context):
    from .projection import viewport_faces
    if context.mode != 'EDIT_MESH':
        raise ValueError("Select components in Edit Mode")
    done = 0
    for obj, bm in edit_meshes(context):
        faces = viewport_faces(context, bm)
        layer = bm.loops.layers.uv.active
        if not faces or layer is None:
            continue
        for f in faces:
            for loop in f.loops:
                loop[layer].uv = (0.0, 0.0)
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        done += len(faces)
    if not done:
        raise ValueError("Select faces, or components of the faces whose UVs to delete")
    return f"Deleted the UVs of {done} faces"


def run(context, action):
    if action == 'EDGE_FLOW':
        return edge_flow(context)
    if action == 'MERGE_EDGES':
        return merge_edges(context)
    if action == 'REORDER':
        return reorder_vertices(context)
    if action == 'TRANSFER_ORDER':
        return transfer_order(context)
    if action in {'HOLE_PUNCH', 'CUT_OUT', 'SLICE'}:
        return destructive_boolean(context, action)
    if action == 'PROJECT_CURVE':
        return project_curves(context)
    if action == 'INVISIBLE':
        return invisible_faces(context)
    if action == 'DUPLICATE_EDGES':
        duplicate_edges(context)
        if context.area and context.area.type == 'VIEW_3D' and context.window:
            bpy.ops.transform.translate('INVOKE_DEFAULT')
        return None
    if action == 'DELETE_UVS':
        return delete_uvs_3d(context)
    raise ValueError("Unknown command")


class UVW_OT_mesh_extra(bpy.types.Operator):
    bl_idname = "uv_workbench.mesh_extra"
    bl_label = "Maya Modeling Command"
    bl_options = {'REGISTER', 'UNDO'}
    action: EnumProperty(items=ACTIONS, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.area is not None and context.area.type == 'VIEW_3D' and context.mode in {'OBJECT', 'EDIT_MESH'}

    @classmethod
    def description(cls, context, properties):
        return LABELS[properties.action][1]

    def execute(self, context):
        try:
            result = run(context, self.action)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        if isinstance(result, str):
            self.report({'INFO'}, result)
        return {'FINISHED'}


# --------------------------------------------------------------------------- vertex color

class UVW_OT_apply_color(bpy.types.Operator):
    """Maya Apply Color: paint the selected vertices or faces with one color"""
    bl_idname = "uv_workbench.apply_color"
    bl_label = "Apply Color"
    bl_options = {'REGISTER', 'UNDO'}
    color: FloatVectorProperty(name="Color", subtype='COLOR', size=4, min=0, max=1, default=(1, 1, 1, 1))

    @classmethod
    def poll(cls, context):
        return context.mode == 'EDIT_MESH'

    def invoke(self, context, _event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        changed = 0
        face_mode = context.tool_settings.mesh_select_mode[2]
        for obj in context.objects_in_mode_unique_data:
            if obj.type != 'MESH':
                continue
            mesh = obj.data
            bm = bmesh.from_edit_mesh(mesh)
            if face_mode:
                corners = [loop for f in bm.faces if f.select and not f.hide for loop in f.loops]
            else:
                corners = [loop for f in bm.faces if not f.hide for loop in f.loops if loop.vert.select]
            verts = {loop.vert for loop in corners} | {v for v in bm.verts if v.select and not v.hide and not face_mode}
            if not verts:
                continue
            if mesh.color_attributes.active_color is None:
                if not corners:
                    continue  # only loose vertices: a new face-corner color would stay empty
                mesh.color_attributes.new("Color", 'BYTE_COLOR', 'CORNER')
                mesh.color_attributes.active_color_index = len(mesh.color_attributes) - 1
                bm = bmesh.from_edit_mesh(mesh)
                corners = [l for f in bm.faces for l in f.loops if not f.hide
                           and (f.select if face_mode else l.vert.select)]
                verts = {l.vert for l in corners} | {v for v in bm.verts if v.select and not v.hide and not face_mode}
            attribute = mesh.color_attributes.active_color
            name, domain, kind = attribute.name, attribute.domain, attribute.data_type
            # Byte colors are stored in sRGB; the color picker gives scene-linear values.
            color = tuple(self.color)
            if kind == 'BYTE_COLOR':
                color = tuple(c * 12.92 if c <= .0031308 else 1.055 * c ** (1 / 2.4) - .055 for c in color[:3]) + color[3:]
            if domain == 'POINT':
                layers = bm.verts.layers.color if kind == 'BYTE_COLOR' else bm.verts.layers.float_color
                layer = layers.get(name)
                if layer is None:
                    continue
                for v in verts:
                    v[layer] = color
                    changed += 1
            else:
                layers = bm.loops.layers.color if kind == 'BYTE_COLOR' else bm.loops.layers.float_color
                layer = layers.get(name)
                if layer is None:
                    continue
                for loop in corners:
                    loop[layer] = color
                    changed += 1
            bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
        if not changed:
            self.report({'WARNING'}, "Select vertices or faces to color")
            return {'CANCELLED'}
        return {'FINISHED'}


# --------------------------------------------------------------------------- primitives

def add_mesh(context, name, bm):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    context.collection.objects.link(obj)
    obj.location = context.scene.cursor.location
    for other in context.selected_objects:
        other.select_set(False)
    obj.select_set(True)
    context.view_layer.objects.active = obj
    return obj


def ring(bm, radius, z, sides, phase=0.0):
    return [bm.verts.new((radius * cos(tau * i / sides + phase), radius * sin(tau * i / sides + phase), z))
            for i in range(sides)]


def bridge(bm, a, b, flip=False):
    n = len(a)
    for i in range(n):
        quad = (a[i], a[(i + 1) % n], b[(i + 1) % n], b[i])
        bm.faces.new(quad[::-1] if flip else quad)


def pipe(sides=20, radius=1.0, thickness=.25, height=2.0):
    bm = bmesh.new()
    inner = radius - thickness
    outer_bottom, outer_top = ring(bm, radius, -height / 2, sides), ring(bm, radius, height / 2, sides)
    inner_bottom, inner_top = ring(bm, inner, -height / 2, sides), ring(bm, inner, height / 2, sides)
    bridge(bm, outer_bottom, outer_top)
    bridge(bm, inner_bottom, inner_top, flip=True)
    bridge(bm, outer_top, inner_top)
    bridge(bm, inner_bottom, outer_bottom)
    return bm


def helix(coils=3, radius=1.0, width=.25, height=2.0, sides=8, segments=60):
    bm = bmesh.new()
    rings = []
    steps = coils * segments
    for i in range(steps + 1):
        angle = tau * i / segments
        centre = Vector((radius * cos(angle), radius * sin(angle), -height / 2 + height * i / steps))
        outward = Vector((cos(angle), sin(angle), 0))
        up = Vector((0, 0, 1))
        rings.append([bm.verts.new(centre + (outward * cos(tau * j / sides) + up * sin(tau * j / sides)) * width / 2)
                      for j in range(sides)])
    for a, b in zip(rings, rings[1:]):
        bridge(bm, a, b, flip=True)
    bm.faces.new(rings[0])
    bm.faces.new(rings[-1][::-1])
    bm.normal_update()
    return bm


def gear(teeth=12, radius=1.0, depth=.25, height=.4):
    bm = bmesh.new()
    profile = []
    for i in range(teeth):
        base = tau * i / teeth
        for offset, r in ((0, radius - depth), (.2, radius - depth), (.3, radius), (.7, radius), (.8, radius - depth)):
            angle = base + tau / teeth * offset
            profile.append((r * cos(angle), r * sin(angle)))
    bottom = [bm.verts.new((x, y, -height / 2)) for x, y in profile]
    top = [bm.verts.new((x, y, height / 2)) for x, y in profile]
    bridge(bm, bottom, top)
    bm.faces.new(top)
    bm.faces.new(bottom[::-1])
    return bm


def soccer_ball(radius=1.0):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=1, radius=radius)
    bmesh.ops.bevel(bm, geom=list(bm.verts), offset=100 / 3, offset_type='PERCENT', affect='VERTICES', segments=1)
    for v in bm.verts:
        v.co = v.co.normalized() * radius
    return bm


def super_ellipse(exponent=4.0, radius=1.0, rings=16, segments=32):
    bm = bmesh.new()

    def spow(value, power):
        return (abs(value) ** power) * (1 if value >= 0 else -1)
    e = 2 / exponent
    grid = []
    for i in range(1, rings):
        theta = pi * i / rings - pi / 2
        grid.append([bm.verts.new((radius * spow(cos(theta), e) * spow(cos(phi), e),
                                   radius * spow(cos(theta), e) * spow(sin(phi), e),
                                   radius * spow(sin(theta), e)))
                     for phi in (tau * j / segments for j in range(segments))])
    for a, b in zip(grid, grid[1:]):
        bridge(bm, a, b)
    south, north = bm.verts.new((0, 0, -radius)), bm.verts.new((0, 0, radius))
    for j in range(segments):
        bm.faces.new((grid[0][(j + 1) % segments], grid[0][j], south))
        bm.faces.new((grid[-1][j], grid[-1][(j + 1) % segments], north))
    return bm


PRIMITIVES = {'PIPE': ("Pipe", pipe), 'HELIX': ("Helix", helix), 'GEAR': ("Gear", gear),
              'SOCCER': ("Soccer Ball", soccer_ball), 'SUPER_ELLIPSE': ("Super Ellipse", super_ellipse)}


class UVW_OT_primitive(bpy.types.Operator):
    """Maya polygon primitives that Blender does not ship"""
    bl_idname = "uv_workbench.primitive"
    bl_label = "Add Polygon Primitive"
    bl_options = {'REGISTER', 'UNDO'}
    kind: EnumProperty(items=[(key, label, "") for key, (label, _) in PRIMITIVES.items()] + [('TYPE', "Type", "")])
    text: StringProperty(name="Text", default="Type")

    def execute(self, context):
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        if self.kind == 'TYPE':
            # Maya Type: polygon text. Blender builds it from a text object converted to a mesh.
            bpy.ops.object.text_add()
            text = context.active_object
            text.data.body = self.text
            text.data.extrude = .1
            font = text.data
            bpy.ops.object.convert(target='MESH')
            if not font.users:
                bpy.data.curves.remove(font)
            context.active_object.name = self.text
            return {'FINISHED'}
        label, build = PRIMITIVES[self.kind]
        add_mesh(context, label, build())
        return {'FINISHED'}


classes = (UVW_OT_mesh_extra, UVW_OT_apply_color, UVW_OT_primitive)

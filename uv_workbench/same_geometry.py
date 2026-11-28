"""Select congruent base meshes or disconnected Edit Mode pieces."""

from collections import Counter
from functools import cached_property
from math import fsum

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.kdtree import KDTree

from .topology import connected


def face_cycle(vertices):
    """Compare polygon boundaries independently of corner order and winding."""
    start = vertices.index(min(vertices))
    cycle = vertices[start:] + vertices[:start]
    return min(cycle, cycle[:1] + cycle[:0:-1])


def basis(axis, across):
    side = across - axis * across.dot(axis)
    side = side.normalized() if side.length else axis.orthogonal().normalized()
    return Matrix((axis, side, axis.cross(side)))


class Shape:
    def __init__(self, vertices, edges, faces, linear):
        # Center in double precision before mathutils converts back to float32.
        # Imported meshes often store placement directly in their vertex coordinates.
        coords = [tuple(co) for co in vertices]
        axes = list(zip(*coords))
        center = tuple(fsum(axis) / len(coords) for axis in axes)
        self.points = [linear @ Vector(tuple(value - origin for value, origin in zip(co, center))) for co in coords]
        self.radii = [point.length for point in self.points]
        self.sorted_radii = sorted(self.radii)
        # Imported float32 coordinates have already lost precision before centering.
        # Estimate that loss before applying the object's scale, without counting its translation.
        extent_from_origin = sum(max(map(abs, axis)) * col.length for axis, col in zip(axes, linear.col))
        self.roundoff = min(extent_from_origin * 6e-7, self.sorted_radii[-1] * 1e-3)
        self.edges = Counter(tuple(sorted(edge)) for edge in edges)
        self.faces = Counter(face_cycle(face) for face in faces)
        self.face_sizes = sorted(map(len, self.faces.elements()))
        degrees = Counter(index for edge in self.edges.elements() for index in edge)
        self.degrees = [degrees[i] for i in range(len(coords))]
        self.degree_counts = Counter(self.degrees)

    @cached_property
    def edge_lengths(self):
        return sorted((self.points[a] - self.points[b]).length for a, b in self.edges.elements())

    def matches(self, other):
        if self.face_sizes != other.face_sizes or self.degree_counts != other.degree_counts:
            return False
        radius = self.sorted_radii[-1]
        tolerance = max(1e-8, max(radius, other.sorted_radii[-1]) * 2e-5, self.roundoff, other.roundoff)
        if any(abs(a - b) > tolerance for a, b in zip(self.sorted_radii, other.sorted_radii)):
            return False
        if (self.edges == other.edges and self.faces == other.faces
                and all((a - b).length <= tolerance for a, b in zip(self.points, other.points))):
            return True
        if any(abs(a - b) > tolerance * 2 for a, b in zip(self.edge_lengths, other.edge_lengths)):
            return False

        tree = KDTree(len(other.points))
        for index, point in enumerate(other.points):
            tree.insert(point, index)
        tree.balance()

        if radius <= tolerance:
            return self.matches_at(other, tree, self.points, tolerance)

        # A well-spaced pair of centered vertices determines a rotation. Try all
        # compatible anchors on the other mesh so symmetric meshes need no fixed vertex order.
        first = self.radii.index(radius)
        axis = self.points[first].normalized()
        side_lengths = [axis.cross(point).length for point in self.points]
        second = side_lengths.index(max(side_lengths))
        across = self.points[second]
        collinear = side_lengths[second] <= tolerance * .25
        source = basis(axis, Vector((0, 0, 0)) if collinear else across)
        projected = [source @ point for point in self.points]
        for index, point in enumerate(other.points):
            if abs(other.radii[index] - radius) > tolerance or self.degrees[first] != other.degrees[index]:
                continue
            target_axis = point.normalized()
            if collinear:
                sides = (Vector((0, 0, 0)),)
            else:
                sides = (side for j, side in enumerate(other.points)
                         if self.degrees[second] == other.degrees[j]
                         and abs(other.radii[j] - self.radii[second]) <= tolerance
                         and abs(target_axis.dot(side) - projected[second].x) <= tolerance * 3
                         and abs(target_axis.cross(side).length - side_lengths[second]) <= tolerance * 3)
            for side in sides:
                target = basis(target_axis, side).transposed()
                if self.matches_at(other, tree, (target @ point for point in projected), tolerance):
                    return True
        return False

    def matches_at(self, other, tree, points, tolerance):
        choices = []
        for index, point in enumerate(points):
            nearby = [i for _, i, _ in tree.find_range(point, tolerance) if self.degrees[index] == other.degrees[i]]
            if not nearby:
                return False
            choices.append(nearby)
        indices = [nearby[0] for nearby in choices]
        if len(set(indices)) == len(indices) and self.matches_topology(other, indices):
            return True
        if any(len(nearby) > 1 for nearby in choices):
            return self.match_coincident_vertices(other, choices)
        return False

    def matches_topology(self, other, indices):
        return (other.edges == Counter(tuple(sorted(indices[i] for i in edge)) for edge in self.edges.elements())
                and other.faces == Counter(face_cycle(tuple(indices[i] for i in face)) for face in self.faces.elements()))

    def match_coincident_vertices(self, other, choices):
        # At a split seam several distinct vertices can occupy the same position.
        # Resolve those ties by checking which neighboring vertices are connected.
        def neighbors(shape):
            adjacent = [set() for _ in shape.points]
            for a, b in shape.edges:
                adjacent[a].add(b)
                adjacent[b].add(a)
            return adjacent

        source_edges, target_edges = neighbors(self), neighbors(other)
        assignment, inverse = {}, {}
        pending = []
        for index, options in enumerate(choices):
            if len(options) > 1:
                pending.append(index)
            elif options[0] in inverse:
                return False
            else:
                assignment[index] = options[0]
                inverse[options[0]] = index
        order = sorted(pending, key=lambda i: (len(choices[i]), -self.degrees[i]))
        trials = [iter(choices[i]) for i in order]
        depth, backtracks = 0, 0
        while depth >= 0:
            index = order[depth]
            if index in assignment:
                del inverse[assignment.pop(index)]
            for target in trials[depth]:
                if (target not in inverse
                        and all(assignment[i] in target_edges[target] for i in source_edges[index] if i in assignment)
                        and all(inverse[i] in source_edges[index] for i in target_edges[target] if i in inverse)):
                    assignment[index] = target
                    inverse[target] = index
                    break
            else:
                trials[depth] = iter(choices[index])
                depth -= 1
                backtracks += 1
                # Highly degenerate overlapping meshes can have factorially many permutations.
                if backtracks >= 1024:
                    return False
                continue
            if depth + 1 < len(order):
                depth += 1
            elif self.matches_topology(other, assignment):
                return True
        return False


def mesh_counts(mesh):
    return len(mesh.vertices), len(mesh.edges), len(mesh.polygons)


def mesh_shape(obj):
    mesh = obj.data
    return Shape((v.co for v in mesh.vertices), (e.vertices for e in mesh.edges),
                 (tuple(f.vertices) for f in mesh.polygons), obj.matrix_world.to_3x3())


def select_objects(context):
    view_layer = context.view_layer
    viewport = context.space_data
    candidates = [obj for obj in context.selectable_objects if obj.visible_get(view_layer=view_layer, viewport=viewport)]
    reference = context.active_object
    if reference not in candidates or reference.type != 'MESH' or not reference.select_get(view_layer=view_layer):
        raise ValueError("Select a mesh object as the reference")
    counts = mesh_counts(reference.data)
    if not counts[0]:
        raise ValueError("Select a reference mesh with geometry")
    shape = mesh_shape(reference)
    matches = {reference}
    matches.update(obj for obj in candidates if obj != reference and obj.type == 'MESH'
                   and mesh_counts(obj.data) == counts and shape.matches(mesh_shape(obj)))
    for obj in candidates:
        selected = obj in matches
        if obj.select_get(view_layer=view_layer) != selected:
            obj.select_set(selected, view_layer=view_layer)
    return f"Matching mesh objects: {len(matches)}"


class Piece:
    def __init__(self, obj, vertices):
        self.obj = obj
        self.vertices = vertices
        self.edges = {edge for vert in vertices for edge in vert.link_edges}
        self.faces = {face for vert in vertices for face in vert.link_faces}
        self.domains = self.vertices, self.edges, self.faces
        self.counts = tuple(map(len, self.domains))

    def shape(self):
        index = {vert: i for i, vert in enumerate(self.vertices)}
        return Shape((vert.co for vert in self.vertices), (tuple(index[v] for v in e.verts) for e in self.edges),
                     (tuple(index[v] for v in f.verts) for f in self.faces), self.obj.matrix_world.to_3x3())


def linked_vertices(vert):
    return (edge.other_vert(vert) for edge in vert.link_edges)


def select_pieces(context):
    active = context.active_object
    meshes = {obj.data: obj for obj in context.objects_in_mode_unique_data}
    meshes[active.data] = active
    edit_meshes = {obj: bmesh.from_edit_mesh(mesh) for mesh, obj in meshes.items()}
    select_mode = context.tool_settings.mesh_select_mode[:]
    pieces = []
    seeds = []
    for obj, bm in edit_meshes.items():
        component = bm.select_history.active or bm.faces.active
        for vertices in connected(bm.verts, linked_vertices):
            piece = Piece(obj, vertices)
            if any(elem.hide for domain in piece.domains for elem in domain):
                continue
            pieces.append(piece)
            selected_domains = [domain for enabled, domain in zip(select_mode, piece.domains) if enabled]
            if any(elem.select for domain in selected_domains for elem in domain):
                priority = component and component.select and any(component in domain for domain in selected_domains)
                seeds.append((obj == active, bool(priority), piece))
    if not seeds:
        raise ValueError("Select a component on a fully visible piece; reveal any hidden parts of the sample")

    reference = max(seeds, key=lambda seed: seed[:2])[-1]
    shape = reference.shape()
    matches = [piece for piece in pieces if piece.counts == reference.counts
               and (piece is reference or shape.matches(piece.shape()))]
    bm = edit_meshes[reference.obj]
    seed = bm.select_history.active or bm.faces.active
    bpy.ops.mesh.select_all('EXEC_DEFAULT', False, action='DESELECT')
    for piece in matches:
        for enabled, domain in zip(select_mode, piece.domains):
            if enabled:
                for elem in domain:
                    elem.select_set(True)
    if seed and seed.select:
        bm.select_history.add(seed)
    for obj, bm in edit_meshes.items():
        bm.select_flush_mode()
        if context.tool_settings.use_uv_select_sync and bm.loops.layers.uv.active is not None:
            bm.uv_select_sync_from_mesh()
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    return f"Matching mesh pieces: {len(matches)}"

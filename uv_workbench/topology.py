"""Edit-mode UV topology and selection. A UV vertex is a connected corner fan."""

from collections import defaultdict
from contextlib import contextmanager
from mathutils import Vector
from mathutils.kdtree import KDTree

import bmesh
import bpy


EPSILON = 0.0000001


def midpoint(values):
    return sum(values, Vector((0.0, 0.0))) / len(values)


def bounds(values):
    points = tuple(values)
    return tuple((min(v[i] for v in points), max(v[i] for v in points)) for i in range(2))


def connected(items, neighbors):
    remaining = set(items)
    for root in items:
        if root not in remaining:
            continue
        remaining.remove(root)
        group = [root]
        for item in group:
            for other in neighbors(item):
                if other in remaining:
                    remaining.remove(other)
                    group.append(other)
        yield group


def signed_area(points):
    if len(points) < 3:
        return 0.0
    origin = points[0]
    return sum((a - origin).cross(b - origin) for a, b in zip(points[1:], points[2:])) * 0.5


def edit_objects(context):
    return tuple(obj for obj in context.objects_in_mode_unique_data if obj.type == 'MESH')


def selection_mode(context):
    settings = context.scene.uv_workbench
    tools = context.tool_settings
    if tools.use_uv_select_island:
        return 'ISLAND'
    if tools.use_uv_select_sync:
        mode = next((mode for mode, enabled in zip(
            ('FACE', 'EDGE', 'VERTEX'), reversed(tools.mesh_select_mode)) if enabled), 'VERTEX')
    else:
        mode = tools.uv_select_mode
    return 'MESH_VERTEX' if mode == 'VERTEX' and settings.mesh_vertex else mode


def leave_corner_selection(context):
    settings = context.scene.uv_workbench
    if settings.uv_corner_mode:
        settings.uv_corner_mode = False
        tools = context.tool_settings
        tools.use_uv_select_sync = settings.corner_saved_sync
        tools.uv_sticky_select_mode = settings.corner_saved_sticky


def set_mode(context, mode):
    tools = context.tool_settings
    target = 'VERTEX' if mode in {'MESH_VERTEX', 'ISLAND'} else mode
    if tools.use_uv_select_sync:
        if mode == 'ISLAND':
            target = 'FACE'
        tools.mesh_select_mode = tuple(target == item for item in ('VERTEX', 'EDGE', 'FACE'))
    else:
        tools.uv_select_mode = target
    tools.use_uv_select_island = mode == 'ISLAND'
    context.scene.uv_workbench.mesh_vertex = mode == 'MESH_VERTEX'


class UVTopology:
    def __init__(self, context, obj, create=False, include_unselected=False):
        self.obj = obj
        self.bm = bmesh.from_edit_mesh(obj.data)
        self.layer = self.bm.loops.layers.uv.active
        self.sync = context.tool_settings.use_uv_select_sync
        self.all_faces = tuple(f for f in self.bm.faces if not f.hide)
        self.faces = tuple(f for f in self.all_faces if self.sync or include_unselected or f.select)
        if not self.layer and create and self.faces:
            self.layer = self.bm.loops.layers.uv.new("UVMap")  # verify() would name it "Float2"
        self.nodes = {}
        self.node = {}
        self.edges = defaultdict(list)
        self.adj = defaultdict(set)
        self.vertex_nodes = defaultdict(list)
        self.face_edges = {}
        self.node_faces = defaultdict(set)
        self.loop = {}
        self.islands = []
        self.face_island = {}
        self.anchors = {}
        if self.layer is None:
            return
        # include_unselected is also used by viewport projections that must not mutate bm.uv_select_sync_valid.
        if self.sync and not include_unselected and not self.bm.uv_select_sync_valid:
            self.bm.uv_select_sync_from_mesh()
        corners = [l for f in self.faces for l in f.loops]
        links = defaultdict(list)
        by_mesh_edge = defaultdict(list)
        for loop in corners:
            by_mesh_edge[loop.edge].append(loop)
        for loops in by_mesh_edge.values():
            for i, a in enumerate(loops):
                a_next = a.link_loop_next
                for b in loops[i + 1:]:
                    b_next = b.link_loop_next
                    if a.vert != b.vert:
                        b, b_next = b_next, b
                    if self.same_corner(a, b) and self.same_corner(a_next, b_next):
                        links[a].append(b)
                        links[b].append(a)
                        links[a_next].append(b_next)
                        links[b_next].append(a_next)
        for index, group in enumerate(connected(corners, links.__getitem__)):
            self.nodes[index] = group
            for loop in group:
                self.node[loop] = index
                self.node_faces[index].add(loop.face)
            self.vertex_nodes[group[0].vert].append(index)
        for face in self.faces:
            self.face_edges[face] = []
            for loop in face.loops:
                a, b = self.node[loop], self.node[loop.link_loop_next]
                edge = self.edge_key(a, b)
                self.edges[edge].append(loop)
                self.loop[loop] = edge
                self.face_edges[face].append(edge)
                self.adj[a].add(b)
                self.adj[b].add(a)
        face_neighbors = lambda f: (
            l.face for e in self.face_edges[f] for l in self.edges[e] if l.face != f)
        for index, faces in enumerate(connected(self.faces, face_neighbors)):
            group = {self.node[l] for f in faces for l in f.loops}
            self.islands.append((tuple(faces), group))
            for face in faces:
                self.face_island[face] = index

    def same_corner(self, a, b):
        return a.vert == b.vert and (a[self.layer].uv - b[self.layer].uv).length <= EPSILON

    @staticmethod
    def edge_key(a, b):
        return (a, b) if a <= b else (b, a)

    def coords(self, node):
        return self.nodes[node][0][self.layer].uv.copy()

    def set_coords(self, node, point, pins=True):
        if pins and self.pinned(node):
            return
        for loop in self.nodes[node]:
            loop[self.layer].uv = point

    def pinned(self, node):
        return any(l[self.layer].pin_uv for l in self.nodes[node])

    def flush(self, selection=False):
        if selection and self.sync:
            self.bm.uv_select_sync_to_mesh()
        bmesh.update_edit_mesh(self.obj.data, loop_triangles=False, destructive=False)

    def items(self, mode):
        return {
            'VERTEX': self.nodes, 'MESH_VERTEX': self.vertex_nodes, 'EDGE': self.edges,
            'FACE': self.face_edges, 'ISLAND': range(len(self.islands)),
        }[mode]

    def item_nodes(self, mode, item):
        if mode == 'VERTEX':
            return (item,)
        if mode == 'MESH_VERTEX':
            return self.vertex_nodes[item]
        if mode == 'EDGE':
            return item
        if mode == 'FACE':
            return tuple(self.node[l] for l in item.loops)
        return self.islands[item][1]

    def item_faces(self, mode, item):
        if mode == 'FACE':
            return (item,)
        if mode == 'ISLAND':
            return self.islands[item][0]
        if mode == 'EDGE':
            return tuple(l.face for l in self.edges[item])
        return set(f for n in self.item_nodes(mode, item) for f in self.node_faces[n])

    def selected(self, mode):
        if mode == 'FACE':
            return {f for f in self.faces if f.uv_select}
        if mode == 'EDGE':
            return {e for e, loops in self.edges.items() if any(l.uv_select_edge for l in loops)}
        if mode == 'ISLAND':
            return {i for i, (_, nodes) in enumerate(self.islands)
                    if any(self.selected_node(n) for n in nodes)}
        if mode == 'MESH_VERTEX':
            return {v for v, nodes in self.vertex_nodes.items() if any(self.selected_node(n) for n in nodes)}
        return {n for n in self.nodes if self.selected_node(n)}

    def selected_node(self, node):
        return any(loop.uv_select_vert for loop in self.nodes[node])

    def chosen_nodes(self, mode):
        return {node for item in self.selected(mode) for node in self.item_nodes(mode, item)}

    def chosen_faces(self, mode):
        return {face for item in self.selected(mode) for face in self.item_faces(mode, item)}

    def chosen_edges(self, mode):
        if mode == 'EDGE':
            return self.selected(mode)
        if mode in {'FACE', 'ISLAND'}:
            return {edge for f in self.chosen_faces(mode) for edge in self.face_edges[f]}
        nodes = self.chosen_nodes(mode)
        return {e for e in self.edges if all(node in nodes for node in e)}

    def write_selection(self, mode, items, flush=True):
        if self.sync and not self.bm.uv_select_sync_valid:
            self.bm.uv_select_sync_from_mesh()
        items = set(items)
        nodes = {node for i in items for node in self.item_nodes(mode, i)}
        if mode == 'ISLAND':
            faces = {face for i in items for face in self.islands[i][0]}
            edges = {edge for face in faces for edge in self.face_edges[face]}
        else:
            if mode == 'EDGE':
                edges = items
            elif mode == 'FACE':
                edges = {e for f in items for e in self.face_edges[f]}
            else:
                edges = {e for e in self.edges if all(n in nodes for n in e)}
            faces = items if mode == 'FACE' else {
                f for f in self.faces if all(e in edges for e in self.face_edges[f])}
        for face in self.faces:
            face.uv_select_set(face in faces)
            for loop in face.loops:
                loop.uv_select_edge_set(self.loop[loop] in edges)
        for node, loops in self.nodes.items():
            for loop in loops:
                loop.uv_select_vert_set(node in nodes)
        if flush:
            self.flush(selection=True)

    def boundary(self, edge, geometry=False):
        loops = self.edges[edge]
        return len(loops[0].edge.link_faces) != 2 if geometry else len(loops) != 2

    def winding(self, face):
        return signed_area([loop[self.layer].uv for loop in face.loops])

    def edges_for_vertices(self, nodes):
        return {self.edge_key(n, m) for n in nodes for m in self.adj[n]}

    def edge_neighbors(self, edge, ring=False):
        if ring:
            return {edges[(edges.index(edge) + 2) % 4] for loop in self.edges[edge]
                    if len(edges := self.face_edges[loop.face]) == 4}
        result = set()
        for node in edge:
            candidates = self.edges_for_vertices((node,)) - {edge}
            face_edges = {e for l in self.edges[edge] for e in self.face_edges[l.face]}
            opposite = candidates - face_edges
            if len(opposite) == 1:
                result.update(opposite)
            elif len(candidates) == 1:
                result.update(candidates)
            elif self.boundary(edge):
                border = {e for e in candidates if self.boundary(e)}
                if len(border) == 1:
                    result.update(border)
        return result

    def neighbors(self, mode, item, along=False):
        if mode == 'EDGE':
            if along:
                return self.edge_neighbors(item)
            return {edge for face in self.item_faces(mode, item) for edge in self.face_edges[face]} - {item}
        if mode == 'FACE':
            return {loop.face for e in self.face_edges[item] for loop in self.edges[e]} - {item}
        if mode == 'ISLAND':
            return set()
        nodes = self.item_nodes(mode, item)
        nearby = {m for n in nodes for m in self.adj[n]}
        if not along:
            nearby.update(self.node[l] for n in nodes for f in self.node_faces[n] for l in f.loops)
        if mode == 'MESH_VERTEX':
            return {self.nodes[n][0].vert for n in nearby} - {item}
        return nearby - {item}

    def perimeter(self, mode, selected):
        faces = {f for item in selected for f in self.item_faces(mode, item)} if mode in {'FACE', 'ISLAND'} else set()
        nodes = {n for item in selected for n in self.item_nodes(mode, item)}
        if faces:
            return {e for f in faces for e in self.face_edges[f]
                    if self.boundary(e) or any(l.face not in faces for l in self.edges[e])}
        return {e for e in self.edges_for_vertices(nodes) if any(n not in nodes for n in e) or self.boundary(e)}

    def convert(self, source, target, items, perimeter=False):
        nodes = {n for item in items for n in self.item_nodes(source, item)}
        faces = {f for item in items for f in self.item_faces(source, item)}
        if perimeter:
            edges = self.perimeter(source, items)
            nodes = {n for e in edges for n in e} & nodes
            if target == 'FACE':
                return {l.face for e in edges for l in self.edges[e] if l.face in faces}
            if target == 'EDGE':
                return edges
        if target == 'VERTEX':
            return nodes
        if target == 'MESH_VERTEX':
            return {self.nodes[n][0].vert for n in nodes}
        if target == 'EDGE':
            return self.edges_for_vertices(nodes) if source in {'VERTEX', 'MESH_VERTEX'} else {
                e for f in faces for e in self.face_edges[f]}
        if target == 'FACE':
            return faces
        return {self.face_island[f] for f in faces}

    def extend_constraint(self, mode, items, constraint):
        if constraint == 'OFF':
            return items
        if constraint in {'BACK', 'FRONT'}:
            sign = -1 if constraint == 'BACK' else 1
            return {i for i in items if any(sign * self.winding(f) > EPSILON for f in self.item_faces(mode, i))}
        if constraint in {'GEOMETRY', 'TEXTURE'}:
            return {i for i in items if any(self.boundary(e, constraint == 'GEOMETRY')
                                          for e in ((i,) if mode == 'EDGE' else self.edges_for_vertices(self.item_nodes(mode, i))))}
        if mode == 'EDGE' and constraint in {'LOOP', 'RING'}:
            result = set(items)
            queue = list(result)
            for e in queue:
                for other in self.edge_neighbors(e, constraint == 'RING') - result:
                    result.add(other)
                    queue.append(other)
            return result
        if constraint == 'SHELL':
            shells = self.convert(mode, 'ISLAND', items)
            return self.convert('ISLAND', mode, shells)
        return items

    def world_position(self, node):
        return self.obj.matrix_world @ self.nodes[node][0].vert.co

    def topology_symmetry(self, axis, tolerance):
        plane_edges = [e for e in self.bm.edges if e.is_manifold and
                       all(abs(v.co[axis]) <= tolerance for v in e.verts)]
        face_pairs = {}
        vertex_pairs = {}
        pending = [(edge.link_faces[0], edge.link_faces[1], *edge.verts, *edge.verts)
                   for edge in plane_edges]
        while pending:
            face, mirror, a, b, ma, mb = pending.pop()
            if face in face_pairs or mirror in face_pairs or len(face.loops) != len(mirror.loops):
                continue
            left = tuple(face.verts)
            right = tuple(mirror.verts)
            li, ri = left.index(a), right.index(ma)
            ld = 1 if left[(li + 1) % len(left)] == b else -1
            rd = 1 if right[(ri + 1) % len(right)] == mb else -1
            pairs = [(left[(li + i * ld) % len(left)], right[(ri + i * rd) % len(right)])
                     for i in range(len(left))]
            if any((v in vertex_pairs and vertex_pairs[v] != mv) or
                   (mv in vertex_pairs and vertex_pairs[mv] != v) for v, mv in pairs):
                continue
            face_pairs[face], face_pairs[mirror] = mirror, face
            for v, mv in pairs:
                vertex_pairs[v], vertex_pairs[mv] = mv, v
            mirror_edges = {frozenset(edge.verts): edge for edge in mirror.edges}
            for edge in face.edges:
                v, w = edge.verts
                mv, mw = vertex_pairs[v], vertex_pairs[w]
                other_edge = mirror_edges.get(frozenset((mv, mw)))
                if not edge.is_manifold or other_edge is None or not other_edge.is_manifold:
                    continue
                other = next(f for f in edge.link_faces if f != face)
                other_mirror = next(f for f in other_edge.link_faces if f != mirror)
                if other not in face_pairs and other_mirror not in face_pairs:
                    pending.append((other, other_mirror, v, w, mv, mw))

        result = {}
        for n, corners in self.nodes.items():
            choices = set()
            for corner in corners:
                other = face_pairs.get(corner.face)
                if other is None:
                    continue
                vertex = vertex_pairs[corner.vert]
                choices.update(self.node[l] for l in other.loops if l.vert == vertex and l in self.node)
            if choices:
                result[n] = min(choices, key=lambda other: (self.coords(n) - self.coords(other)).length_squared)
        return result

    def symmetry_pairs(self, mode, axis='X', center=0.5, tolerance=0.001):
        if mode in {'UV_U', 'UV_V'}:
            axis = 0 if mode == 'UV_U' else 1
            positions = {n: self.coords(n).to_3d() for n in self.nodes}
        else:
            axis = 'XYZ'.index(mode[-1]) if mode != 'TOPO' else 'XYZ'.index(axis)
            positions = {n: self.world_position(n) if mode.startswith('WORLD') else self.nodes[n][0].vert.co.copy()
                         for n in self.nodes}
            center = 0.0
        if not positions:
            return {}
        tree = KDTree(len(positions))
        for n, co in positions.items():
            tree.insert(co, n)
        tree.balance()
        result = {}
        for n, co in positions.items():
            reflected = co.copy()
            reflected[axis] = 2 * center - reflected[axis]
            choices = tree.find_range(reflected, tolerance)
            if mode == 'TOPO':
                def signature(node):
                    vert = self.nodes[node][0].vert
                    return (len(vert.link_edges), sorted(len(f.verts) for f in vert.link_faces))
                choices = [(point, m, d) for point, m, d in choices if signature(n) == signature(m)]
            if choices:
                result[n] = min(choices, key=lambda value: (value[2], (self.coords(n) - self.coords(value[1])).length_squared))[1]
        if mode == 'TOPO':
            result.update(self.topology_symmetry(axis, tolerance))
        return result

    def mirror_items(self, mode, items, settings):
        if settings.symmetry == 'OFF':
            return items
        pairs = self.symmetry_pairs(settings.symmetry, settings.topo_axis,
                                    settings.sym_center, settings.sym_tolerance)
        mirrored = {pairs[n] for item in items for n in self.item_nodes(mode, item) if n in pairs}
        return items | {i for i in self.items(mode) if all(n in mirrored for n in self.item_nodes(mode, i))}

    def selected_islands(self, mode):
        nodes = self.chosen_nodes(mode)
        return [i for i, (_, group) in enumerate(self.islands) if nodes & group]


def meshes(context, create=False, *, include_unselected=False):
    return [mesh for obj in edit_objects(context)
            if (mesh := UVTopology(context, obj, create, include_unselected)).layer]


@contextmanager
def projection_edit_mode(context):
    if context.mode != 'OBJECT':
        yield
        return

    # Entering Edit Mode can flush stored component flags to its current select mode.
    mode = tuple(context.tool_settings.mesh_select_mode)
    previous_active = context.view_layer.objects.active
    objects = {*context.selected_editable_objects, previous_active}
    data = {obj.data for obj in objects if obj and obj.type == 'MESH'}
    saved = []
    for mesh in data:
        for domain in ('vertices', 'edges', 'polygons'):
            elements = getattr(mesh, domain)
            flags = bytearray(len(elements))
            elements.foreach_get('select', flags)
            saved.append((mesh, domain, flags))
    switched_active = False
    if previous_active is None or previous_active.type != 'MESH':
        first_mesh = next((o for o in context.selected_editable_objects if o.type == 'MESH'), None)
        if first_mesh is not None:
            context.view_layer.objects.active = first_mesh
            switched_active = True
    try:
        bpy.ops.object.mode_set(mode='EDIT')
        yield
    finally:
        if context.mode == 'EDIT_MESH':
            bpy.ops.object.mode_set(mode='OBJECT')
        if switched_active:
            context.view_layer.objects.active = previous_active
        if tuple(context.tool_settings.mesh_select_mode) != mode:
            context.tool_settings.mesh_select_mode = mode
        for mesh, domain, flags in saved:
            elements = getattr(mesh, domain)
            current = bytearray(len(elements))
            elements.foreach_get('select', current)
            if current != flags:
                elements.foreach_set('select', flags)


@contextmanager
def temporary_mesh_faces(targets):
    """Set the mesh face flags expected by native projections, then restore component selection."""
    saved = []
    try:
        for mesh, faces in targets.items():
            bm = mesh.bm
            picked = set(faces)
            original = {face for face in bm.faces if face.select}
            if picked == original:
                continue
            domains = ((bm.faces, original),
                       (bm.edges, {edge for edge in bm.edges if edge.select}),
                       (bm.verts, {vert for vert in bm.verts if vert.select}))
            saved.append((mesh, domains, tuple(bm.select_history), bm.uv_select_sync_valid))
            for face in original - picked:
                face.select = False
            for face in picked - original:
                face.select = True
            mesh.flush()
        yield
    finally:
        for mesh, domains, history, sync_valid in saved:
            for elements, selected in domains:
                for element in elements:
                    value = element in selected
                    if element.select != value:
                        element.select = value
            mesh.bm.select_history.clear()
            for element in history:
                mesh.bm.select_history.add(element)
            mesh.bm.uv_select_sync_valid = sync_valid
            mesh.flush()


def window_region(area):
    return next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None


def uv_area(context):
    return context.area if context.area and context.area.ui_type == 'UV' else next(
        (a for a in context.screen.areas if a.ui_type == 'UV'), None) if context.screen else None


def native_uv(context, name, *, viewport=False, **kwargs):
    area = uv_area(context) if not viewport else (
        context.area if context.area and context.area.type == 'VIEW_3D' else None)
    op = getattr(bpy.ops.uv, name)
    if area is None and not viewport:
        if not op.poll():
            raise ValueError("Open a UV Editor to run this command")
        result = op(**kwargs)
    else:
        with context.temp_override(area=area, region=window_region(area)):
            if not op.poll():
                raise ValueError("Select visible UVs in Mesh Edit Mode")
            result = op(**kwargs)
    if 'CANCELLED' in result:
        raise ValueError("The Blender UV operation could not use this selection")
    return result

"""Black-box Blender tests. Run from the repository root with:

/Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python-exit-code 1 --python tests/test_merge_shells.py
"""

import sys
sys.dont_write_bytecode = True

from dataclasses import dataclass
from itertools import product
from math import isclose, radians
from pathlib import Path
from time import perf_counter
import traceback

import bmesh
import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
CTX = bpy.context
EPS = 1e-5
WELD = 1e-4
SHOULDER = 2**-14  # Smaller than the default weld distance, exactly representable.
IDENTITY = Matrix.Identity(4)
L_WALL = [((0, 0, 0), (5, 1, 3)), ((0, 0, 0), (1, 4, 3))]
T_WALL = [((-3, 0, 0), (3, 1, 3)), ((-.5, -3, 0), (.5, .5, 3))]
FRAME = [((0, 0, 0), (6, .5, 1)), ((0, 0, 4), (6, .5, 5)),
         ((0, 0, .5), (1, .5, 4.5)), ((5, 0, .5), (6, .5, 4.5))]
CONTACT = [((0, 0, 0), (2, 1, 3)), ((2, 0, 0), (5, 1, 3))]
STEPPED = [((0, 0, 0), (4, 2, 2)), ((3, .5, .5), (6, 1.5, 1.5))]
BOX = ((0, 0, 0), (3, 2, 1))
CUBE = ((0, 0, 0), (2, 2, 2))
# Outward cycles on a unit cube. Integer grid keys share edges within each box only.
SIDES = (
    ((0,0,0), (0,0,1), (0,1,1), (0,1,0)),
    ((1,0,0), (1,1,0), (1,1,1), (1,0,1)),
    ((0,0,0), (1,0,0), (1,0,1), (0,0,1)),
    ((0,1,0), (0,1,1), (1,1,1), (1,1,0)),
    ((0,0,0), (0,1,0), (1,1,0), (1,0,0)),
    ((0,0,1), (1,0,1), (1,1,1), (0,1,1)),
)


def near(actual, expected, label, *, rel=1e-6, tol=EPS):
    assert isclose(actual, expected, rel_tol=rel, abs_tol=tol), (
        f'{label}: got {actual:.9g}, expected {expected:.9g}')


def reset():
    if CTX.object and CTX.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    # Every case owns its factory-startup scene, including any debris from a failure.
    bpy.ops.wm.read_factory_settings(use_empty=True)


@dataclass
class Fixture:
    obj: object
    # Face index ranges of the closed components, before the call.
    boxes: list


def fixture(name, boxes, *, divisions=1, relative=IDENTITY, frame=IDENTITY,
            plane=False, end_diagonal=False):
    vertices, polygons, parts = [], [], []
    inverse = relative.inverted()
    for lo, hi in boxes:
        start = len(polygons)
        indices = {}
        for side, (a, b, _, d) in enumerate(SIDES):
            grid = {}
            for u, v in product(range(divisions + 1), repeat=2):
                key = tuple(a[k]*divisions + (b[k]-a[k])*u + (d[k]-a[k])*v for k in range(3))
                if key not in indices:
                    indices[key] = len(vertices)
                    point = Vector([lo[k] + (hi[k]-lo[k])*key[k]/divisions for k in range(3)])
                    vertices.append(inverse @ point)
                grid[u, v] = indices[key]
            for u, v in product(range(divisions), repeat=2):
                q = (grid[u,v], grid[u+1,v], grid[u+1,v+1], grid[u,v+1])
                if end_diagonal and start == 0 and side == 0:
                    polygons.extend([(q[0], q[1], q[2]), (q[0], q[2], q[3])])
                else:
                    polygons.append(q)
        parts.append(((lo, hi), range(start, len(polygons))))
    if plane:
        # Four units of sheet, two of which are strictly inside CUBE.
        offset = len(vertices)
        vertices.extend(inverse @ Vector(p) for p in
                        [(-1,.5,1), (3,.5,1), (3,1.5,1), (-1,1.5,1)])
        polygons.append(tuple(range(offset, offset + 4)))
    if relative.to_3x3().determinant() < 0:
        polygons = [tuple(reversed(p)) for p in polygons]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], polygons)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    CTX.collection.objects.link(obj)
    obj.matrix_world = frame @ relative
    CTX.view_layer.update()
    return Fixture(obj, parts)


def select(objects):
    for other in CTX.selected_objects:
        other.select_set(False)
    for obj in objects:
        obj.select_set(True)
    CTX.view_layer.objects.active = objects[0]


def exposed_patches(boxes):
    """Exact union integral: each occupied cell contributes only exposed rectangles."""
    cuts = [sorted({corner[k] for box in boxes for corner in box}) for k in range(3)]
    filled = set()
    for lo, hi in boxes:
        filled.update(product(*(range(cuts[k].index(lo[k]), cuts[k].index(hi[k]))
                                for k in range(3))))
    for cell in filled:
        lengths = [cuts[k][i+1] - cuts[k][i] for k, i in enumerate(cell)]
        center = [(cuts[k][i+1] + cuts[k][i]) / 2 for k, i in enumerate(cell)]
        for k, sign in product(range(3), (-1, 1)):
            adjacent = list(cell)
            adjacent[k] += sign
            if tuple(adjacent) not in filled:
                point = Vector(center)
                point[k] += sign * lengths[k] / 2
                yield point, lengths[(k+1) % 3] * lengths[(k+2) % 3]


class OriginalBox:
    def __init__(self, bounds, vertices, faces):
        self.lo, self.hi = map(Vector, bounds)
        self.center = (self.lo + self.hi) * .5
        self.tree = BVHTree.FromPolygons(vertices, faces)

    def contains(self, p):
        # Broad phase only. The signed nearest-surface test uses the original mesh.
        if any(p[k] < self.lo[k]-EPS or p[k] > self.hi[k]+EPS for k in range(3)):
            return False
        hit, normal, _, distance = self.tree.find_nearest(p)
        if distance <= EPS:
            return False
        # Mirroring the object can reverse its tessellated normals in our test frame.
        if (hit - self.center).dot(normal) < 0:
            normal = -normal
        return (p - hit).dot(normal) < 0


def original_trees(fixtures, frame):
    trees = []
    for part in fixtures:
        transform = frame.inverted() @ part.obj.matrix_world
        mesh = part.obj.data
        points = [transform @ v.co for v in mesh.vertices]
        for bounds, faces in part.boxes:
            # Compact each component separately, including coincident duplicate boxes.
            indices = [tuple(mesh.polygons[i].vertices) for i in faces]
            subset = sorted({v for face in indices for v in face})
            remap = {v: i for i, v in enumerate(subset)}
            trees.append(OriginalBox(bounds, [points[i] for i in subset],
                                     [tuple(remap[v] for v in face) for face in indices]))
    return trees


def topology(mesh, closed, distance):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        assert bm.faces, 'empty result'
        face_keys = set()
        for face in bm.faces:
            key = frozenset(v.index for v in face.verts)
            assert key not in face_keys, f'duplicate face {face.index}'
            face_keys.add(key)
        for e in bm.edges:
            n = len(e.link_faces)
            assert n and (not closed or n == 2), f'edge {e.index} has {n} incident faces'
        remaining = set(bm.faces)
        todo = [remaining.pop()]
        while todo:
            for edge in todo.pop().edges:
                for face in edge.link_faces:
                    if face in remaining:
                        remaining.remove(face)
                        todo.append(face)
        assert not remaining, f'{len(remaining)} faces disconnected from the first component'
        assert all(v.link_faces for v in bm.verts), 'loose vertices'
    finally:
        bm.free()
    tree = KDTree(len(mesh.vertices))
    for v in mesh.vertices:
        tree.insert(v.co, v.index)
    tree.balance()
    for v in mesh.vertices:
        for _, i, gap in tree.find_range(v.co, distance):
            assert i == v.index, f'local vertices {v.index}, {i} only {gap:g} apart'


def check_surface(obj, frame, originals, patches, area, sheet):
    mesh = obj.data
    transform = frame.inverted() @ obj.matrix_world
    coords = [transform @ v.co for v in mesh.vertices]
    mesh.calc_loop_triangles()
    triangles = [tuple(t.vertices) for t in mesh.loop_triangles]
    surface = BVHTree.FromPolygons(coords, triangles, all_triangles=True)
    for point, _ in patches:
        _, _, _, gap = surface.find_nearest(point)
        assert gap <= EPS, f'missing exterior at {tuple(point)} (gap {gap:g})'

    def inside(p):
        return any(box.contains(p) for box in originals)

    def check_sample(p, normal, label, *, require_shell=False):
        assert not inside(p), f'{label} inside original solid at {tuple(p)}'
        # A shared contact is on BOTH input boundaries, but is interior to their union.
        step = normal * (8 * EPS)
        plus, minus = inside(p + step), inside(p - step)
        assert not (plus and minus), f'{label} on an internal interface at {tuple(p)}'
        if require_shell:
            # An exterior triangle can straddle the old contact seam. On that
            # line neither offset need be strictly inside a *single* input box.
            assert any(box.tree.find_nearest(p, EPS)[0] is not None for box in originals), (
                f'{label} outside the original shell at {tuple(p)}')

    total = 0.0
    wings = [0., 0.]
    # A concave n-gon's arithmetic center can fall outside the polygon. Use the
    # centroid of every filled triangle; also test polygon centers on their own face.
    for tri, ids in zip(mesh.loop_triangles, triangles):
        a, b, c = (coords[i] for i in ids)
        cross = (b-a).cross(c-a)
        size = cross.length * .5
        if size == 0:  # Blender may tessellate collinear corners of a valid n-gon.
            continue
        center = (a+b+c) / 3
        on_sheet = sheet and all(abs(p.z-1) < EPS for p in (a, b, c))
        check_sample(center, cross.normalized(), f'face {tri.polygon_index} triangle',
                     require_shell=not on_sheet)
        total += size
        if on_sheet:
            side = int(center.x > 1)
            low, high = (2, 3) if side else (-1, 0)
            assert all(low-EPS <= p.x <= high+EPS and .5-EPS <= p.y <= 1.5+EPS
                       for p in (a,b,c)), f'sheet triangle outside its wing at {tuple(center)}'
            wings[side] += size
    normal_matrix = transform.to_3x3().inverted().transposed()
    for poly in mesh.polygons:
        assert poly.area > 0, f'zero-area face {poly.index}'
        p = transform @ poly.center
        _, _, tri_idx, gap = surface.find_nearest(p)
        if gap <= EPS and mesh.loop_triangles[tri_idx].polygon_index == poly.index:
            check_sample(p, (normal_matrix @ poly.normal).normalized(), f'face {poly.index}')
    near(total, area, 'outer surface area')
    if sheet:
        for i, value in enumerate(wings):
            near(value, 1, f'area of sheet wing {i}')
        for x, y in product((-.75, -.25, 2.25, 2.75), (.75, 1.25)):
            _, _, _, gap = surface.find_nearest(Vector((x, y, 1)))
            assert gap <= EPS, f'missing sheet at ({x}, {y}, 1)'


def datablocks():
    return {name: {item.as_pointer() for item in getattr(bpy.data, name)}
            for name in ('objects', 'meshes', 'node_groups')}


def check_data(before, obj=None, consumed=frozenset()):
    after = datablocks()
    assert after['objects'] == before['objects'] - consumed, 'unexpected leftover or missing objects'
    assert after['node_groups'] == before['node_groups'], 'unexpected leftover or missing node groups'
    allowed = {obj.data.as_pointer()} if obj else set()
    assert not (after['meshes'] - before['meshes'] - allowed), 'leftover temporary mesh datablock'


def stats(result, count, min_removed):
    keys = {'pieces_before', 'pieces_after', 'faces_removed', 'verts_welded'}
    assert isinstance(result, dict) and set(result) == keys, f'bad result schema: {result!r}'
    assert all(type(v) is int and v >= 0 for v in result.values()), f'bad counters: {result!r}'
    assert (result['pieces_before'], result['pieces_after']) == (count, 1), result
    # Split-and-rebuild algorithms may never have to weld two output vertices.
    assert result['faces_removed'] >= min_removed, (
        f'expected at least {min_removed} discarded faces: {result!r}')


def exercise(merge, fixtures, area, *, frame=IDENTITY, sheet=False, edit=False,
             explicit=False, selected_extra=(), dissolve=False, budget=None,
             distance=WELD, min_removed=1, allow_modifier_refusal=False):
    objects = [part.obj for part in fixtures]
    active = objects[0]
    select(objects + list(selected_extra))
    active_transform = active.matrix_world.copy()
    uv_names = {layer.name for obj in objects for layer in obj.data.uv_layers}
    materials = {mat for obj in objects for mat in obj.data.materials}
    trees = original_trees(fixtures, frame)
    boxes = [bounds for part in fixtures for bounds, _ in part.boxes]
    patches = list(exposed_patches(boxes))
    near(sum(size for _, size in patches) + (2 if sheet else 0), area, 'analytical fixture area')
    before = datablocks()
    consumed = {o.as_pointer() for o in objects[1:]}
    if edit:
        bpy.ops.object.mode_set(mode='EDIT')
        assert set(CTX.objects_in_mode) == set(objects), 'fixture did not enter Edit Mode on every input'
        bpy.ops.mesh.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(active.data)
        next(iter(bm.faces)).select_set(True)
        bmesh.update_edit_mesh(active.data)
    kwargs = {}
    if explicit:
        kwargs['objects'] = list(reversed(objects))  # active object need not be first
    if dissolve:
        kwargs['dissolve'] = True
    if distance != WELD:
        kwargs['distance'] = distance
    if allow_modifier_refusal:
        original_state = fingerprint(active)
    start = perf_counter()
    try:
        result = merge(CTX, **kwargs)
    except ValueError as exc:
        if not allow_modifier_refusal:
            raise
        assert str(exc).strip(), 'modifier refusal needs a user-facing explanation'
        assert fingerprint(active) == original_state, 'modified input changed on refusal'
        check_data(before)
        return f'unchanged, ValueError({str(exc)!r})'
    elapsed = perf_counter() - start
    assert CTX.view_layer.objects.active == active, 'output must be on the active object'
    assert active.mode == ('EDIT' if edit else 'OBJECT'), f'unexpected final mode {active.mode}'
    if edit:
        active.update_from_editmode()
    for old, new in zip(active_transform, active.matrix_world):
        near((old-new).length, 0, 'active object transform changed')
    check_data(before, active, consumed)
    stats(result, len(boxes) + int(sheet), min_removed)
    topology(active.data, not sheet, distance)
    check_surface(active, frame, trees, patches, area, sheet)
    assert set(active.data.uv_layers.keys()) == uv_names, 'UV layers changed'
    assert set(active.data.materials) == materials, 'material slots lost or added'
    for face in active.data.polygons:
        assert 0 <= face.material_index < max(1, len(active.material_slots)), (
            f'invalid material slot {face.material_index} on face {face.index}')
    if budget is not None:
        assert elapsed < budget, f'API took {elapsed:.3f}s (limit {budget:g}s)'
    return f'area={area:g}, {len(active.data.polygons)} faces, API {elapsed:.3f}s'


def closed(boxes, area, **kwargs):
    return lambda merge: exercise(merge, [fixture('Wall mesh', boxes)], area, **kwargs)


def selected_objects(merge):
    a = fixture('Active rail', L_WALL[:1], relative=Matrix.Translation((2,-1,4)))
    b = fixture('Return', L_WALL[1:], relative=Matrix.Translation((-3,2,1)))
    decoy = fixture('Unselected overlapping prop', [CUBE])
    before = fingerprint(decoy.obj)
    rail, trim = (bpy.data.materials.new(name) for name in ('Rail', 'Return trim'))
    a.obj.data.materials.append(rail)
    b.obj.data.materials.append(trim)
    detail = exercise(merge, [a,b], 70)
    # Both input meshes used slot zero for different materials. Check both far ends.
    mesh = a.obj.data
    for axis, end, material in [(0, 5, rail), (1, 4, trim)]:
        caps = [f for f in mesh.polygons if all(
            abs((a.obj.matrix_world @ mesh.vertices[i].co)[axis]-end) < EPS for i in f.vertices)]
        assert caps and all(mesh.materials[f.material_index] == material for f in caps), (
            f'join lost the material on end cap {material.name}')
    assert fingerprint(decoy.obj) == before, 'unselected prop changed'
    return detail


def transformed(merge):
    # The oracle axes are rigidly rotated in the world. The meshes themselves
    # have different local axes, origins, nonuniform scales and handedness.
    frame = (Matrix.Translation((7,-2,3)) @ Matrix.Rotation(radians(31), 4, 'Z')
             @ Matrix.Rotation(radians(17), 4, 'Y'))
    left = Matrix.Translation((1,2,-1)) @ Matrix.Diagonal(Vector((-2,.5,1.5,1)))
    right = (Matrix.Translation((4,-1,2)) @ Matrix.Rotation(radians(90), 4, 'Z')
             @ Matrix.Diagonal(Vector((.5,1.5,2,1))))
    a = fixture('Mirrored active', L_WALL[:1], relative=left, frame=frame)
    b = fixture('Rotated return', L_WALL[1:], relative=right, frame=frame)
    prop = fixture('Selected but excluded', [CUBE])
    before = fingerprint(prop.obj)
    detail = exercise(merge, [a,b], 70, frame=frame, explicit=True, selected_extra=[prop.obj])
    assert fingerprint(prop.obj) == before, 'selected prop outside explicit object list changed'
    return detail


def edit_mode(merge):
    return exercise(merge, [fixture('Partially selected edit mesh', T_WALL)], 78, edit=True)


def multi_edit(merge):
    a = fixture('Edited rail', L_WALL[:1])
    b = fixture('Edited return', L_WALL[1:])
    return exercise(merge, [a, b], 70, edit=True)


def open_sheet(merge):
    # Clipping the middle of one face need not discard any whole source face.
    return exercise(merge, [fixture('Box and crossing sheet', [CUBE], plane=True)],
                    26, sheet=True, min_removed=0)


def performance(merge):
    boxes = [((i,0,0), (i+1.5,1,3)) for i in range(50)]
    wall = fixture('50 overlapping subdivided walls', boxes, divisions=7)
    assert len(wall.obj.data.polygons) == 50 * 294
    return exercise(merge, [wall], 410, budget=2.0)


def dissolve_wall(merge):
    wall = fixture('Straight wall with authored cap diagonal',
                   [((0,0,0), (3,1,3)), ((2,0,0), (5,1,3))], end_diagonal=True)
    detail = exercise(merge, [wall], 46, dissolve=True)
    mesh = wall.obj.data
    # At most three original spans along each of four long sides and three cap faces.
    assert len(mesh.polygons) <= 4*3 + 3, f'excess coplanar cuts: {len(mesh.polygons)} polygons'
    start, end = Vector((0,0,0)), Vector((0,1,3))
    near(segment_coverage(mesh, start, end), (end-start).length, 'original coplanar cap diagonal')
    return detail


def segment_coverage(mesh, a, b, flags=None):
    direction = (b-a).normalized()
    length = (b-a).length
    total = 0.
    for edge in mesh.edges:
        points = [mesh.vertices[i].co-a for i in edge.vertices]
        if all(p.cross(direction).length < EPS and -EPS <= p.dot(direction) <= length+EPS
               for p in points):
            if flags is not None:
                actual = (edge.use_edge_sharp, edge.use_seam)
                assert actual == flags, f'flags {actual}, expected {flags} on edge {edge.index}'
            total += (points[1]-points[0]).length
    return total


def uv_value(layer, face, p):
    # Affine and face-specific, including across UV seams. A zero/default map fails.
    return (.1 + face*.17 + p.x*.13 + p.y*.29 + layer*.57,
            -.2 + face*.23 + p.y*.19 + p.z*.31 - layer*.41)


def decorate(obj):
    mesh = obj.data
    for name in ('Brick', 'Trim'):
        mesh.materials.append(bpy.data.materials.new(name))
    for name in ('Albedo', 'Lightmap'):
        mesh.uv_layers.new(name=name)
    mesh.attributes.new('panel_id', 'INT', 'FACE')
    mesh.attributes.new('wear', 'FLOAT', 'FACE')
    sources = []
    for f in mesh.polygons:
        i = f.index
        f.material_index = (i // 2 + i // 6) % 2
        f.use_smooth = i % 3 == 0
        mesh.attributes['panel_id'].data[i].value = 101 + i
        mesh.attributes['wear'].data[i].value = (i+1) / 16
        for j, layer in enumerate(mesh.uv_layers):
            for corner in f.loop_indices:
                co = mesh.vertices[mesh.loops[corner].vertex_index].co
                layer.uv[corner].vector = uv_value(j, i, co)
        axis = max(range(3), key=lambda k: abs(f.normal[k]))
        sources.append((axis, f.center[axis], mesh.materials[f.material_index], f.use_smooth))
    marked = []
    for e in mesh.edges:
        a, b = [mesh.vertices[i].co.copy() for i in e.vertices]
        if a.x == b.x and a.x in (0, 6):
            sharp, seam = a.y == b.y, a.z == b.z
            e.use_edge_sharp, e.use_seam = sharp, seam
            marked.append((a, b, (sharp, seam)))
    return sources, marked


def attributes(merge):
    wall = fixture('Attributed stepped joint', STEPPED)
    obj = wall.obj
    sources, marked = decorate(obj)
    detail = exercise(merge, [wall], 48)
    mesh = obj.data
    assert set(mesh.uv_layers.keys()) == {'Albedo','Lightmap'}, mesh.uv_layers.keys()
    assert set(mesh.materials) == {source[2] for source in sources} and len(mesh.materials) == 2
    for name, kind in [('panel_id','INT'), ('wear','FLOAT')]:
        attr = mesh.attributes.get(name)
        assert attr and (attr.domain, attr.data_type) == ('FACE', kind), f'lost {name}'
    for f in mesh.polygons:
        points = [mesh.vertices[i].co for i in f.vertices]
        # Each source face in this stepped fixture has a unique supporting plane.
        candidates = [i for i, (k, v, _, _) in enumerate(sources)
                      if all(abs(p[k]-v) < EPS for p in points)]
        assert len(candidates) == 1, f'face {f.index} has ambiguous source {candidates}'
        i = candidates[0]
        assert mesh.materials[f.material_index] == sources[i][2], f'wrong material from face {i}'
        assert f.use_smooth == sources[i][3], f'wrong smooth flag from face {i}'
        assert mesh.attributes['panel_id'].data[f.index].value == 101+i, f'lost panel_id from face {i}'
        near(mesh.attributes['wear'].data[f.index].value, (i+1)/16, f'wear from face {i}')
        for j, name in enumerate(('Albedo', 'Lightmap')):
            layer = mesh.uv_layers[name]
            for corner in f.loop_indices:
                co = mesh.vertices[mesh.loops[corner].vertex_index].co
                expected = Vector(uv_value(j, i, co))
                near((layer.uv[corner].vector-expected).length, 0, f'{name} UV from face {i}')
    for a, b, flags in marked:
        near(segment_coverage(mesh, a, b, flags), (b-a).length, f'surviving cap edge {tuple(a)}-{tuple(b)}')
    return detail


def fingerprint(obj):
    mesh = obj.data
    return (
        tuple(tuple(row) for row in obj.matrix_world),
        tuple(tuple(v.co) for v in mesh.vertices),
        tuple((tuple(e.vertices), e.use_edge_sharp, e.use_seam) for e in mesh.edges),
        tuple((tuple(f.vertices), f.material_index, f.use_smooth) for f in mesh.polygons),
        tuple(mesh.materials),
        tuple((layer.name, tuple(tuple(v.vector) for v in layer.uv)) for layer in mesh.uv_layers),
        tuple((a.name, a.domain, a.data_type) for a in mesh.attributes),
        tuple((name, tuple(v.value for v in mesh.attributes[name].data))
              for name in ('panel_id','wear') if name in mesh.attributes),
    )


def refusal(merge, objects=None):
    try:
        merge(CTX, objects=objects)
    except ValueError as exc:
        assert str(exc).strip(), 'ValueError needs a user-facing explanation'
        return str(exc)
    raise AssertionError('expected ValueError')


def single(merge):
    obj = fixture('Already one piece', [BOX]).obj
    select([obj])
    decorate(obj)
    data, before = datablocks(), fingerprint(obj)
    why = refusal(merge)
    assert before == fingerprint(obj), 'single-piece mesh changed on refusal'
    check_data(data)
    return f'unchanged, ValueError({why!r})'


def no_mesh(merge):
    prop = fixture('Unselected mesh', [CUBE]).obj
    empty = bpy.data.objects.new('Selected empty', None)
    CTX.collection.objects.link(empty)
    select([empty])
    data, before = datablocks(), fingerprint(prop)
    why = refusal(merge)
    assert fingerprint(prop) == before, 'unselected mesh changed on refusal'
    check_data(data)
    return f'ValueError({why!r})'


def modifier(merge):
    wall = fixture('Wall with an unapplied array', L_WALL)
    obj = wall.obj
    array = obj.modifiers.new('Distant copy', 'ARRAY')
    array.count = 2
    array.relative_offset_displace = (4,0,0)
    select([obj])
    detail = exercise(merge, [wall], 70, allow_modifier_refusal=True)
    assert obj.modifiers.get('Distant copy') == array and array.count == 2, 'changed the input modifier'
    return detail


CASES = [
    ('L corner with penetrating ends', closed(L_WALL, 70)),
    ('T junction with partial penetration', closed(T_WALL, 78)),
    ('four-piece window frame with a through opening', closed(FRAME, 54)),
    ('full face-to-face contact', closed(CONTACT, 46, min_removed=2)),
    ('partial face-to-face contact', closed([STEPPED[0], ((4,.5,.5), (6,1.5,1.5))], 48)),
    ('explicit weld distance preserves a narrow exterior shoulder',
     closed([STEPPED[0], ((3,0,0), (6,2-SHOULDER,2))], 56-4*SHOULDER, distance=1e-6)),
    ('two identical boxes', closed([BOX, BOX], 22, min_removed=6)),
    ('one box enclosed by another', closed([((0,0,0), (4,3,2)), ((1,.5,.5), (3,2.5,1.5))],
                                           52, min_removed=6)),
    ('rotated and mirrored objects with an explicit object list', transformed),
    ('two selected objects combined into the active object', selected_objects),
    ('two UV maps, two materials, smooth/sharp/seam flags and face attributes', attributes),
    ('open plane crossing a closed box', open_sheet),
    ('single piece raises ValueError without mutation', single),
    ('no selected mesh raises ValueError', no_mesh),
    ('Edit Mode processes unselected geometry and restores mode', edit_mode),
    ('multi-object Edit Mode includes a wholly unselected mesh', multi_edit),
    ('dissolve on a straight wall preserves an authored diagonal', dissolve_wall),
    ('unapplied modifier ignored or refused without mutation', modifier),
    ('50 overlapping walls, 294 quads per wall', performance),
]


def main():
    failures = 0
    for name, run in CASES:
        try:
            reset()
            from uv_workbench.merge_shells import merge_shells
            detail = run(merge_shells)
        except Exception as exc:
            failures += 1
            frame, line = list(traceback.walk_tb(exc.__traceback__))[-1]
            location = f'{Path(frame.f_code.co_filename).name}:{line}'
            print(f'FAIL {name}: {type(exc).__name__}: {exc} ({location})', flush=True)
        else:
            print(f'PASS {name}: {detail}', flush=True)
    print(f'RESULT {len(CASES)-failures} passed, {failures} failed', flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == '__main__':
    main()

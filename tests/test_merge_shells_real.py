"""Black-box regressions for the trim-kit beam. Run from the repository root with:

/Applications/Blender.app/Contents/MacOS/Blender --background --factory-startup --python-exit-code 1 --python tests/test_merge_shells_real.py
"""

import sys
sys.dont_write_bytecode = True

from collections import Counter
from dataclasses import dataclass
from functools import partial
from math import radians
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest import SkipTest

import bmesh
import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_merge_shells import CTX, exposed_patches, fingerprint, fixture, refusal, reset, select, topology

MODEL = Path('/Users/max/.bb/thread-storage/thr_ngqcv2hgeq/work/model')
BEAM = MODEL / 'beam_fixture.blend'
SCENE = MODEL / 'bigtrim_copy.blend'
WORLD_CONTACT = 0.0005
TIME_LIMIT = 5.0


def require_file(path):
    if not path.is_file():
        raise SkipTest(f'missing fixture {path}')


def bounds(points):
    points = list(points)
    assert points, 'empty geometry'
    return tuple(tuple(op(p[k] for p in points) for k in range(3)) for op in (min, max))


def bounds_delta(before, after):
    return max(abs(a - b) for old, new in zip(before, after) for a, b in zip(old, new))


def check_bounds(before, after, tol):
    delta = bounds_delta(before, after)
    assert delta <= tol, f'bounding box moved by {delta:g} (limit {tol:g}): {before} -> {after}'


def box_area(box):
    a, b, c = (hi - lo for lo, hi in zip(*box))
    return 2 * (a*b + b*c + c*a)


def triangles(mesh):
    """Triangle centroids stay on the surface even for concave result polygons."""
    mesh.calc_loop_triangles()
    for tri in mesh.loop_triangles:
        a, b, c = (mesh.vertices[i].co for i in tri.vertices)
        cross = (b - a).cross(c - a)
        area = 0.5 * cross.length
        if area:
            yield (a + ((b - a) + (c - a)) / 3, cross.normalized(), area)


@dataclass
class Interface:
    axis: int
    lo: tuple
    hi: tuple

    def contains(self, center, normal, tol):
        k = self.axis
        return (abs(normal[k]) > 0.99 and self.lo[k] - tol <= center[k] <= self.hi[k] + tol
                and all(self.lo[i] < center[i] < self.hi[i] for i in range(3) if i != k))


def check_contacts(samples, interfaces, tol):
    for center, normal, _ in samples:
        for patch in interfaces:
            assert not patch.contains(center, normal, tol), (
                f'interior face at {tuple(round(v, 5) for v in center)} on {"xyz"[patch.axis]} contact')


def check_coverage(mesh, points, tol):
    mesh.calc_loop_triangles()
    tree = BVHTree.FromPolygons([v.co for v in mesh.vertices],
                                [tuple(t.vertices) for t in mesh.loop_triangles], all_triangles=True)
    for point in points:
        hit, _, _, _ = tree.find_nearest(point, tol)
        assert hit is not None, f'lost exterior at {tuple(point)} (tolerance {tol:g})'


def check_area(actual, expected, rel=0.01):
    assert abs(actual - expected) <= rel * expected, (
        f'exterior area {actual:.6f}, expected {expected:.6f} within {rel:.1%}')


def check_closed_end(mesh):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        verts = {v for v in bm.verts if v.co.x > 6000}
        assert verts and all(v.is_manifold for v in verts), 'closed end has a non-manifold vertex'
        edges = {e for v in verts for e in v.link_edges}
        assert all(e.is_manifold and all(v in verts for v in e.verts) for e in edges), (
            'closed end has a boundary, a non-manifold edge, or an edge to the other end')
        faces = {f for e in edges for f in e.link_faces}
        pending = [faces.pop()]
        while pending:
            for edge in pending.pop().edges:
                for face in edge.link_faces:
                    if face in faces:
                        faces.remove(face)
                        pending.append(face)
        assert not faces, 'closed end still consists of multiple shells'
    finally:
        bm.free()


def beam(merge):
    require_file(BEAM)
    with bpy.data.libraries.load(str(BEAM), link=False) as (source, dest):
        assert 'output0.1122' in source.objects, 'expected beam object is missing'
        dest.objects = ['output0.1122']
    obj, = dest.objects
    CTX.collection.objects.link(obj)
    CTX.view_layer.update()
    select([obj])

    # Save each end's actual exterior samples before calling the public entry point.
    # The open top also has back-to-back faces on the middle Y plane above the joint.
    before, contacts, exterior = {}, {}, {}
    transform = obj.matrix_world.copy()
    original = list(triangles(obj.data))
    for closed in (False, True):
        lo, hi = bounds(v.co for v in obj.data.vertices if (v.co.x > 6000) == closed)
        before[closed] = (lo, hi)
        x, y, z = lo
        X, Y, Z = hi
        horizontal = Interface(2, (x, y, 1305.559), (X, Y, 1305.568))
        vertical = Interface(1, (x, -41.763, z), (X, -41.763, 1305.5635))
        contacts[closed] = [horizontal, vertical]
        midplane = Interface(1, (x, -41.763, z), (X, -41.763, Z))
        exterior[closed] = [(p, area) for p, n, area in original if (p.x > 6000) == closed
                            and not any(patch.contains(p, n, 0.05) for patch in (horizontal, midplane))]

    print(f'BEAM closed end: input exterior {sum(a for _, a in exterior[True]):.2f}, '
          f'bounding-box surface {box_area(before[True]):.2f} (local units squared)', flush=True)
    merge(CTX)
    CTX.view_layer.update()
    assert obj.matrix_world == transform, 'beam transform changed'
    samples = list(triangles(obj.data))
    checks, errors = [], []
    for closed in (False, True):
        label = 'closed end' if closed else 'open end'
        current = bounds(v.co for v in obj.data.vertices if (v.co.x > 6000) == closed)
        checks.append((label, check_bounds, (before[closed], current, 0.006)))
        end = [sample for sample in samples if (sample[0].x > 6000) == closed]
        for patch in contacts[closed]:
            checks.append((label, check_contacts, (end, [patch], 0.05)))
        checks.append((label, check_coverage, (obj.data, [p for p, _ in exterior[closed]], 0.05)))
        actual = sum(area for p, n, area in end
                     if not any(patch.contains(p, n, 0.05) for patch in contacts[closed]))
        if closed:
            checks.append((label, check_closed_end, (obj.data,)))
            # The fixture's outer faces are sloped, so its exterior is not its bounding box surface:
            # compare with the exterior measured before the merge (contact faces excluded).
            checks.append((label, check_area, (actual, sum(a for _, a in exterior[closed]))))
        elif actual < 0.99 * sum(a for _, a in exterior[closed]):
            errors.append(f'open end lost exterior area: {actual:.6f}')
    for label, check, args in checks:
        try:
            check(*args)
        except AssertionError as exc:
            errors.append(f'{label}: {exc}')
    assert not errors, '\n  ' + '\n  '.join(errors)


def assembly(scale, gap, *, side_gap=0.0, partial=False, opened=False, at_origin=False):
    """gap and side_gap are local. Template dimensions denote the same physical beam at both scales."""
    unit = 0.01 / scale
    x, y, z = (0., 0., 0.) if at_origin else (6096.654, -63.151, 1285.284)
    w, d, h = 10*unit, 20*unit, 20*unit
    shift = w/2 if partial else 0.
    seam = z + h
    bottom_x = x + shift
    boxes = [
        ((x, y, seam + gap), (x + w, y + 2*d, seam + gap + h)),
        ((bottom_x, y, z), (bottom_x + w, y + d, seam)),
        ((bottom_x, y + d + side_gap, z), (bottom_x + w, y + 2*d + side_gap, seam)),
    ]
    part = fixture('Three beam pieces', boxes)
    obj = part.obj
    obj.scale = (scale,) * 3
    obj.rotation_euler.x = radians(90)
    CTX.view_layer.update()
    select([obj])
    if opened:
        # SIDES[4] of the first lower box is its exposed downward face.
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            bm.faces.ensure_lookup_table()
            bm.faces.remove(bm.faces[part.boxes[1][1][4]])
            bm.to_mesh(obj.data)
        finally:
            bm.free()
        obj.data.update()
    return obj, boxes


def contact(merge, scale, gap_world, *, at_origin=False, partial=False, opened=False):
    gap = gap_world / scale
    obj, boxes = assembly(scale, gap, partial=partial, opened=opened, at_origin=at_origin)
    before = bounds(v.co for v in obj.data.vertices)
    transform = obj.matrix_world.copy()
    top, left, right = boxes
    (x, y, upper), (X, Y, Z) = top
    (bx, _, z), (BX, mid_y, lower) = left
    # Ideal union after snapping the two horizontal planes to their midpoint.
    # The exterior extents stay fixed whichever contact plane an implementation uses.
    mid_z = (lower + upper) / 2
    snapped = [((x, y, mid_z), (X, Y, Z)),
               (left[0], (BX, mid_y, mid_z)), (right[0], (BX, Y, mid_z))]
    patches = list(exposed_patches(snapped))
    tol = WORLD_CONTACT / scale
    if opened:
        patches = [(p, area) for p, area in patches if not (abs(p.z - z) < tol and p.y < mid_y)]
    expected = sum(area for _, area in patches)
    merge(CTX)
    CTX.view_layer.update()
    assert obj.matrix_world == transform, 'synthetic beam transform changed'
    check_bounds(before, bounds(v.co for v in obj.data.vertices), max(1e-6 / scale, abs(X) * 2**-20))
    samples = list(triangles(obj.data))
    check_contacts(samples, [Interface(2, (bx, y, lower), (X, Y, upper)),
                             Interface(1, (bx, mid_y, z), (BX, mid_y, lower))], tol)
    topology(obj.data, closed=not opened, distance=tol)
    check_coverage(obj.data, (p for p, _ in patches), tol)
    actual = sum(area for _, _, area in samples)
    check_area(actual, expected, rel=0.001)
    if partial:
        # Each side has a different exposed half-width wing at the old interface.
        # A total alone could be correct if a retained inner face replaced a lost wing.
        for sign, a, b in [(-1, x, bx), (1, X, BX)]:
            area = sum(size for p, n, size in samples
                       if lower-tol <= p.z <= upper+tol and a < p.x < b and n.z*sign > 0.99)
            check_area(area, (b-a)*(Y-y), rel=0.001)
    return f'exterior area {actual:.6g} (analytic {expected:.6g})'


def separated(merge, scale, gap, *, at_origin=False):
    # Separate BOTH interfaces. Leaving the lower pair touching gives the operator
    # legitimate work even when the upper piece is far away (covered separately).
    obj, _ = assembly(scale, gap, side_gap=gap, at_origin=at_origin)
    before = fingerprint(obj)
    message = refusal(merge)
    assert fingerprint(obj) == before, 'separated mesh changed on ValueError'
    return f'unchanged, ValueError({message!r})'


def mixed(merge):
    obj, boxes = assembly(0.01, 1.0)  # 1 cm above two touching lower boxes
    before = fingerprint(obj)
    try:
        merge(CTX)
    except ValueError:
        assert fingerprint(obj) == before, 'mixed mesh changed on refusal'
        return 'unchanged on refusal'
    top, left, right = boxes
    shell_bounds = []
    for indices in pieces(obj.data):
        shell_bounds.append(bounds(obj.data.vertices[i].co for i in indices))
    assert len(shell_bounds) == 2, f'expected a detached top and joined lower pair, got {len(shell_bounds)} pieces'
    bottom, upper = sorted(shell_bounds, key=lambda box: box[0][2])
    check_bounds(top, upper, 0.006)
    check_bounds((left[0], right[1]), bottom, 0.006)
    check_area(sum(a for _, _, a in triangles(obj.data)), box_area(top) + box_area(bottom), rel=0.001)
    return 'lower pair merged, top stayed detached'


def pieces(mesh):
    """Connected vertex sets, before any positional weld. Include loose edges/vertices."""
    neighbors = [[] for _ in mesh.vertices]
    for edge in mesh.edges:
        a, b = edge.vertices
        neighbors[a].append(b)
        neighbors[b].append(a)
    seen = set()
    for i in range(len(neighbors)):
        if i in seen:
            continue
        component = [i]
        seen.add(i)
        for j in component:
            for k in neighbors[j]:
                if k not in seen:
                    seen.add(k)
                    component.append(k)
        yield component


def validity(mesh, world_points, tol):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        valid = bm.is_valid
        zero = sum(f.calc_area() <= 0 for f in bm.faces)
    finally:
        bm.free()
    tree = KDTree(len(world_points))
    for i, p in enumerate(world_points):
        tree.insert(p, i)
    tree.balance()
    duplicates = sum(j > i for i, p in enumerate(world_points) for _, j, _ in tree.find_range(p, tol))
    return valid, zero, duplicates


def stress_object(merge, obj):
    select([obj])
    CTX.view_layer.update()
    before = bounds(obj.matrix_world @ v.co for v in obj.data.vertices)
    tol = max(WORLD_CONTACT, max(abs(v) for corner in before for v in corner) * 2**-20)
    problems = []
    start = perf_counter()
    try:
        merge(CTX)
        status = 'success'
    except ValueError:
        status = 'ValueError'
    except Exception as exc:
        status = type(exc).__name__
        problems.append(f'{status}: {exc}')
    elapsed = perf_counter() - start
    if elapsed > TIME_LIMIT:
        problems.append(f'runtime {elapsed:.3f}s > {TIME_LIMIT:g}s')
    CTX.view_layer.update()
    points = [obj.matrix_world @ v.co for v in obj.data.vertices]
    delta = bounds_delta(before, bounds(points))
    if delta > tol:
        problems.append(f'bbox delta {delta:g} > {tol:g} world units')
    valid, zero, duplicates = validity(obj.data, points, tol)
    return status, elapsed, valid, zero, duplicates, delta, problems


def stress(merge):
    require_file(SCENE)
    errors, counts = [], Counter()
    with TemporaryDirectory(dir=os.environ['TMPDIR'], prefix='merge-shells-scene-') as directory:
        scratch = Path(directory) / SCENE.name
        copyfile(SCENE, scratch)
        bpy.ops.wm.open_mainfile(filepath=str(scratch), load_ui=False)
        sources = sorted((o for o in bpy.data.objects if o.type == 'MESH'), key=lambda o: o.name)
        transforms = [o.matrix_world.copy() for o in sources]
        CTX.window.scene = bpy.data.scenes.new('Isolated mesh under test')
        print('OBJECT\tPIECES\tRESULT\tSECONDS\tBM_VALID\tZERO_AREA\tDUP_PAIRS\tBBOX_DELTA_WORLD', flush=True)
        for src, transform in zip(sources, transforms):
            count = sum(1 for _ in pieces(src.data))
            if count <= 1:
                continue
            obj = src.copy()
            data = src.data.copy()
            input_mesh_name = data.name
            obj.data = data
            obj.parent = None
            obj.matrix_world = transform
            obj.hide_viewport = obj.hide_select = False
            CTX.collection.objects.link(obj)
            try:
                status, elapsed, valid, zero, duplicates, delta, problems = stress_object(merge, obj)
                counts[status] += 1
                row = (f'{src.name}\t{count}\t{status}\t{elapsed:.4f}\t{valid}\t{zero}\t'
                       f'{duplicates}\t{delta:.7g}')
                print(row, flush=True)
                errors.extend(f'{src.name}: {problem}' for problem in problems)
            except Exception as exc:
                counts['inspection error'] += 1
                errors.append(f'{src.name}: inspection error: {type(exc).__name__}: {exc}')
                print(f'{src.name}\t{count}\t{errors[-1]}', flush=True)
            finally:
                result_data = obj.data
                bpy.data.objects.remove(obj, do_unlink=True)
                if result_data.users == 0:
                    bpy.data.meshes.remove(result_data)
                # The API may already have disposed of the old single-user mesh.
                leftover = bpy.data.meshes.get(input_mesh_name)
                if leftover and leftover.users == 0:
                    bpy.data.meshes.remove(leftover)
        summary = f'{len(sources)} meshes, {sum(counts.values())} multi-piece, {dict(counts)}'
        print(f'STRESS {summary}', flush=True)
    assert counts, 'stress fixture contained no multi-piece meshes'
    assert not errors, '\n'.join(errors)
    return summary


def main():
    from uv_workbench.merge_shells import merge_shells

    cases = [
        ('real beam output0.1122', beam),
        ('far, 0.009 local / 0.09 mm world gap', partial(contact, scale=0.01, gap_world=0.00009)),
        ('far, 0.2 mm world gap', partial(contact, scale=0.01, gap_world=0.0002)),
        ('far, 1 cm gaps, refusal unchanged', partial(separated, scale=0.01, gap=1.0)),
        ('far, 1 cm above touching lower pair', mixed),
        ('origin, scale 1, 0.09 mm world gap', partial(contact, scale=1, gap_world=0.00009, at_origin=True)),
        ('origin, scale 1, 0.2 mm world gap', partial(contact, scale=1, gap_world=0.0002, at_origin=True)),
        ('origin, scale 1, 1 cm gaps', partial(separated, scale=1, gap=0.01, at_origin=True)),
        ('far, partial contact with two exposed wings', partial(contact, scale=0.01, gap_world=0.00009, partial=True)),
        ('far, missing lower exterior face', partial(contact, scale=0.01, gap_world=0.00009, opened=True)),
        ('full trim-kit scene on isolated mesh copies', stress),
    ]
    # At unit scale literal 100x local gaps are much larger than the world tolerance.
    for gap in (0.009, 0.02, 1.0):
        cases.insert(-1, (f'origin, scale 1, literal {gap:g} local x 100',
                          partial(separated, scale=1, gap=gap * 100, at_origin=True)))
    passed = skipped = failed = 0
    for name, run in cases:
        try:
            reset()
            detail = run(merge_shells)
        except SkipTest as exc:
            skipped += 1
            print(f'SKIP {name}: {exc}', flush=True)
        except Exception as exc:
            failed += 1
            print(f'FAIL {name}: {type(exc).__name__}: {exc}', flush=True)
        else:
            passed += 1
            print(f'PASS {name}: {detail or "geometry checks passed"}', flush=True)
    print(f'RESULT {passed} passed, {failed} failed, {skipped} skipped', flush=True)
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()

"""Blender's Maya-style projections against Autodesk Maya 2026 itself.

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_projection_parity.py

The add-on never runs Maya. This test does, through tests/maya_reference.py, to check that the native
Planar X/Y/Z, Planar (Keep Image Ratio), Cylindrical and Spherical results are Maya's, and that
Automatic uses Maya's plane sets with one common scale inside the 0-1 square. Without Maya installed
it only checks the native results for sanity.
"""

from collections import defaultdict
from math import radians
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import uv_workbench
from uv_workbench import projection, topology
import maya_reference

uv_workbench.register()
ctx = bpy.context
view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
s = ctx.scene.uv_workbench
MAYA = maya_reference.find_mayapy()
print("Maya reference:", MAYA or "not installed (native checks only)", flush=True)


def clear():
    if ctx.object and ctx.object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)


def make(kind):
    clear()
    with ctx.temp_override(area=view, region=topology.window_region(view)):
        if kind == 'box':
            bpy.ops.mesh.primitive_cube_add(size=1)
            obj = ctx.object
            obj.scale = (2, 3, 1.5)
            obj.rotation_euler = (radians(20), radians(-35), radians(10))
            obj.location = (1, .5, 2)
        elif kind == 'cylinder':
            bpy.ops.mesh.primitive_cylinder_add(vertices=12, depth=3)
            obj = ctx.object
            obj.rotation_euler = (radians(10), radians(30), 0)
        elif kind == 'sphere':
            bpy.ops.mesh.primitive_uv_sphere_add(segments=12, ring_count=8, radius=1.5)
            obj = ctx.object
            obj.rotation_euler = (radians(40), 0, radians(10))
        else:
            bpy.ops.mesh.primitive_grid_add(x_subdivisions=5, y_subdivisions=4, size=4)
            obj = ctx.object
            for i, v in enumerate(obj.data.vertices):
                v.co.z = ((i * 7919) % 13) / 13 * .6 - .3
            obj.rotation_euler = (radians(30), radians(20), radians(45))
    ctx.view_layer.update()
    return obj


def select(obj, part):
    bpy.ops.object.mode_set(mode='EDIT')
    ctx.tool_settings.mesh_select_mode = (False, False, True)
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    for f in bm.faces:
        f.select_set(part is None or f.index in part)
    bmesh.update_edit_mesh(obj.data)


def rows(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    return {f.index: [tuple(l[layer].uv) for l in f.loops] for f in bm.faces if f.select}


def native(action):
    with ctx.temp_override(area=view, region=topology.window_region(view)):
        assert bpy.ops.uv_workbench.command(action=action) == {'FINISHED'}, action


def maya(action):
    with ctx.temp_override(area=view, region=topology.window_region(view)):
        maya_reference.project(bpy.context, action, MAYA)


def wraps(face_uv):
    return max(u for u, _ in face_uv) - min(u for u, _ in face_uv) > 1


failures = []
CASES = (('box', None), ('box', {0, 1, 4}), ('cylinder', None), ('sphere', None), ('sphere', set(range(40, 70))),
         ('grid', None))
for kind, part in CASES:
    for action, keep in (('PLANAR_X', False), ('PLANAR_Y', False), ('PLANAR_Z', False), ('PLANAR', True),
                         ('CYLINDER', False), ('SPHERE', False)):
        obj = make(kind)
        select(obj, part)
        s.maya_planar_axis = 'Z'
        s.maya_keep_image_ratio = keep
        native(action)
        mine = rows(obj)
        assert mine, (kind, action)
        assert all(all(map(lambda x: x == x, uv)) for face in mine.values() for uv in face)
        if not MAYA:
            continue
        maya(action)
        theirs = rows(obj)
        worst, skipped = 0.0, 0
        for index, face in mine.items():
            if action in {'CYLINDER', 'SPHERE'} and wraps(theirs[index]):
                skipped += 1  # a face around the axis: Maya's split there is arbitrary
                continue
            worst = max(worst, max((Vector(a) - Vector(b)).length for a, b in zip(face, theirs[index])))
        label = f"{kind}{'' if part is None else ' part'} {action}{' keep' if keep else ''}"
        if worst > 1e-4:
            failures.append(f"{label}: off by {worst:.2e}")
        print(f"{'PASS' if worst <= 1e-4 else 'FAIL'} {label} max error {worst:.1e}"
              + (f" ({skipped} faces around the axis skipped)" if skipped else ""), flush=True)


def shells(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    parent = {}

    def find(a):
        while parent.setdefault(a, a) != a:
            a = parent[a]
        return a
    for f in bm.faces:
        if not f.select:
            continue
        for l in f.loops:
            for o in l.edge.link_faces:
                if o is f or not o.select:
                    continue
                a = next(x for x in o.loops if x.vert == l.vert)
                b = next(x for x in o.loops if x.vert == l.link_loop_next.vert)
                if ((a[layer].uv - l[layer].uv).length < 1e-6
                        and (b[layer].uv - l.link_loop_next[layer].uv).length < 1e-6):
                    parent[find(o.index)] = find(f.index)
    groups = defaultdict(list)
    for f in bm.faces:
        if f.select:
            groups[find(f.index)].append(f)
    return list(groups.values())


for kind in ('box', 'cylinder', 'sphere'):
    for planes in ('4', '6', '8', '12'):
        obj = make(kind)
        select(obj, None)
        s.maya_auto_planes = planes
        native('AUTOMATIC')
        mine = rows(obj)
        inside = all(-1e-6 <= c <= 1 + 1e-6 for face in mine.values() for uv in face for c in uv)
        # One scale for every shell: UV area / 3D area is the same everywhere.
        bm = bmesh.from_edit_mesh(obj.data)
        layer = bm.loops.layers.uv.active
        ratios = []
        for f in bm.faces:
            if f.select and f.calc_area() > 1e-9:
                cosine = max(f.normal.dot(Vector(projection.from_maya(d))) for d in projection.PLANE_SETS[int(planes)])
                uv = [l[layer].uv for l in f.loops]
                area = abs(sum(uv[i].x * uv[i - 1].y - uv[i - 1].x * uv[i].y for i in range(len(uv)))) / 2
                ratios.append(area / (f.calc_area() * cosine))
        uniform = max(ratios) / min(ratios) < 1.001
        count = len(shells(obj))
        reference = ""
        if MAYA:
            maya('AUTOMATIC')
            reference = f", Maya {len(shells(obj))} shells"
        ok = inside and uniform
        if not ok:
            failures.append(f"Automatic {kind} {planes}: inside={inside} uniform={uniform}")
        print(f"{'PASS' if ok else 'FAIL'} Automatic {planes} planes on {kind}: {count} shells in 0-1, one scale{reference}",
              flush=True)

clear()
print(f"FAILURES {len(failures)}", flush=True)
for line in failures:
    print("  ", line)
if failures:
    raise SystemExit(1)

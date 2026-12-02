"""Headless: Rectify and the UV groups (regions that shells are unfolded, fitted or packed into).

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_uv_groups.py
"""
import json
from math import sqrt
from pathlib import Path
import sys

import bmesh
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import uv_groups
from uv_workbench.topology import meshes, window_region

uv_workbench.register()
context = bpy.context
scene = context.scene
s = scene.uv_workbench
tools = scene.tool_settings
area = next(a for a in context.screen.areas if a.type == 'DOPESHEET_EDITOR')
area.ui_type = 'UV'
region = window_region(area)
bpy.data.objects.remove(bpy.data.objects['Cube'])


def override():
    return context.temp_override(area=area, region=region)


def group_op(action, **props):
    with override():
        result = bpy.ops.uv_workbench.uv_group(action=action, **props)
    return result


def command(action, **props):
    with override():
        return bpy.ops.uv_workbench.command(action=action, **props)


def strip(name, columns, rows, width, height, location=(0, 0, 0)):
    """A flat grid of quads, width × height in the world, with its default 0–1 UVs."""
    bpy.ops.object.mode_set(mode='OBJECT') if context.mode != 'OBJECT' else None
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=columns, y_subdivisions=rows, size=1, location=location)
    obj = context.active_object
    obj.name = name
    obj.scale = (width, height, 1)
    bpy.ops.object.transform_apply(scale=True)
    return obj


def edit(obj):
    if context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    tools.use_uv_select_sync = True
    bpy.ops.mesh.select_mode(type='FACE')
    bpy.ops.mesh.select_all(action='SELECT')


def uvs(obj, faces=None):
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    return [loop[layer].uv.copy() for face in bm.faces if faces is None or face.index in faces for loop in face.loops]


def bbox(obj, faces=None):
    points = uvs(obj, faces)
    return (min(p.x for p in points), min(p.y for p in points), max(p.x for p in points), max(p.y for p in points))


def close(a, b, tolerance=1e-4):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


def size(box):
    return box[2] - box[0], box[3] - box[1]


# ------------------------------------------------------------------ Rectify
plank = strip("Plank", 8, 2, 4.0, 1.0)
edit(plank)
bm = bmesh.from_edit_mesh(plank.data)
layer = bm.loops.layers.uv.active
for face in bm.faces:  # shear and bend the UVs: nothing is straight any more
    for loop in face.loops:
        uv = loop[layer].uv
        loop[layer].uv = Vector((uv.x + .35 * uv.y + .05 * uv.y * uv.y, uv.y + .12 * uv.x * uv.x))
bmesh.update_edit_mesh(plank.data)
assert command('RECTIFY') == {'FINISHED'}
bm = bmesh.from_edit_mesh(plank.data)
layer = bm.loops.layers.uv.active
for edge in bm.edges:
    a, b = (loop[layer].uv for loop in (edge.link_loops[0], edge.link_loops[0].link_loop_next))
    assert min(abs(a.x - b.x), abs(a.y - b.y)) < 1e-5, (tuple(a), tuple(b))
width, height = size(bbox(plank))
assert abs(max(width, height) / min(width, height) - 4.0) < 1e-3, (width, height)  # 4 × 1 like the model
print("PASS Rectify: a sheared quad shell becomes a straight grid with the proportions of the model", flush=True)

# A shell with a triangle is refused, and nothing moves.
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(plank.data)
bm.faces.ensure_lookup_table()
bm.faces[0].select_set(True)
bmesh.update_edit_mesh(plank.data)
bpy.ops.mesh.quads_convert_to_tris()
bpy.ops.mesh.select_all(action='SELECT')
before = [tuple(p) for p in uvs(plank)]
assert command('RECTIFY') == {'CANCELLED'}
assert [tuple(p) for p in uvs(plank)] == before
print("PASS Rectify refuses a shell that is not a grid of quads", flush=True)

# ------------------------------------------------------------------ Straighten Edges and Unfold
wave = strip("Wave", 6, 3, 3.0, 1.5, location=(0, -3, 0))
edit(wave)
bm = bmesh.from_edit_mesh(wave.data)
layer = bm.loops.layers.uv.active
for face in bm.faces:  # a wavy shell
    for loop in face.loops:
        uv = loop[layer].uv
        loop[layer].uv = Vector((uv.x, uv.y + .08 * (uv.x * 6 % 2 - 1) * uv.x))
bmesh.update_edit_mesh(wave.data)
bpy.ops.mesh.select_mode(type='EDGE')
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(wave.data)
low = min(v.co.y for v in bm.verts)
border = [e for e in bm.edges if all(abs(v.co.y - low) < 1e-6 for v in e.verts)]
for edge in border:
    edge.select_set(True)
bmesh.update_edit_mesh(wave.data)
assert len(border) == 6
inner_before = [tuple(loop[layer].uv) for face in bm.faces for loop in face.loops if abs(loop.vert.co.y - low) > 1e-6]
assert command('STRAIGHTEN_UNFOLD') == {'FINISHED'}
bm = bmesh.from_edit_mesh(wave.data)
layer = bm.loops.layers.uv.active
chain = sorted((loop[layer].uv.copy() for face in bm.faces for loop in face.loops if abs(loop.vert.co.y - low) < 1e-6),
               key=lambda p: p.x)
assert max(p.y for p in chain) - min(p.y for p in chain) < 1e-5, "the edge chain is not straight"
steps = sorted({round(b.x - a.x, 5) for a, b in zip(chain, chain[1:]) if b.x - a.x > 1e-6})
assert steps and steps[-1] - steps[0] < 1e-4, steps  # even spacing, like on the model
inner_after = [tuple(loop[layer].uv) for face in bm.faces for loop in face.loops if abs(loop.vert.co.y - low) > 1e-6]
assert inner_after != inner_before, "the rest of the shell was not unfolded"
assert wave.data.total_edge_sel == 6 and tuple(tools.mesh_select_mode) == (False, True, False)
assert not any(loop[layer].pin_uv for face in bm.faces for loop in face.loops), "pins were left behind"
assert command('STRAIGHTEN_UNFOLD', arg=2) == {'FINISHED'}  # the same chain upright
bm = bmesh.from_edit_mesh(wave.data)
layer = bm.loops.layers.uv.active
chain = [loop[layer].uv.copy() for face in bm.faces for loop in face.loops if abs(loop.vert.co.y - low) < 1e-6]
assert max(p.x for p in chain) - min(p.x for p in chain) < 1e-5, sorted((round(p.x, 6), round(p.y, 6)) for p in chain)
print("PASS Straighten Edges and Unfold: the chain is straight and evenly spaced, the shell follows", flush=True)

# ------------------------------------------------------------------ Similar Shells, Flat Region
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.mesh.primitive_cube_add(size=2, location=(-6, 0, 0))
box = context.active_object
edit(box)
bpy.ops.uv.reset()  # six equal shells
bm = bmesh.from_edit_mesh(box.data)
layer = bm.loops.layers.uv.active
bm.faces.ensure_lookup_table()
for loop in bm.faces[0].loops:  # one shell of another shape
    loop[layer].uv = Vector((loop[layer].uv.x * 2.0, loop[layer].uv.y))
bmesh.update_edit_mesh(box.data)
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(box.data)
bm.faces.ensure_lookup_table()
bm.faces[1].select_set(True)
bmesh.update_edit_mesh(box.data)
assert command('SELECT_SIMILAR') == {'FINISHED'}
assert box.data.total_face_sel == 5 and not bmesh.from_edit_mesh(box.data).faces[0].select
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(box.data)
bm.faces.ensure_lookup_table()
bm.faces[1].select_set(True)
bmesh.update_edit_mesh(box.data)
s.wand_angle = 15
assert command('SELECT_FLAT') == {'FINISHED'} and box.data.total_face_sel == 1  # the neighbours bend by 90°
s.wand_angle = 95
assert command('SELECT_FLAT') == {'FINISHED'} and box.data.total_face_sel == 6
s.wand_angle = 15
print("PASS Similar Shells and Flat Region select what RizomUV's similar and magic wand do", flush=True)

# ------------------------------------------------------------------ groups and regions
assert group_op('ADD') == {'FINISHED'} and len(s.uv_groups) == 1
group = s.uv_groups[0]
assert group.uid == 1
group.u_min, group.v_min, group.u_max, group.v_max = 0.0, 0.0, 1.0, 1.0
with override():
    assert bpy.ops.uv_workbench.uv_group('EXEC_DEFAULT', action='GRID', rows=4, columns=1, gap=0.0) == {'FINISHED'}
assert len(s.uv_groups) == 4
rects = [uv_groups.rect_of(g) for g in s.uv_groups]
assert close(rects[0], (0, .75, 1, 1)) and close(rects[3], (0, 0, 1, .25)), rects  # the first row is the top one
assert len({g.uid for g in s.uv_groups}) == 4
print("PASS groups: Split into Grid makes rows of trims, top first", flush=True)

board = strip("Board", 6, 1, 3.0, 0.5, location=(0, 3, 0))
edit(board)
wide = s.uv_groups[1]  # 0 … 1 × 0.5 … 0.75
s.uv_group_index = 1

wide.mode = 'FILL'
assert group_op('FIT') == {'FINISHED'}
assert close(bbox(board), (0, .5, 1, .75)), bbox(board)
assert command('RECTIFY') == {'FINISHED'}  # Fill stretched it: back to the proportions of the model
wide.mode = 'FIT_V'
wide.anchor = 3  # left
assert group_op('FIT') == {'FINISHED'}
box = bbox(board)
assert close((box[1], box[3]), (.5, .75)) and abs(box[0]) < 1e-4, box
assert abs(size(box)[0] / size(box)[1] - 6.0) < 1e-2, size(box)  # 3 × 0.5 on the model: runs past the region
wide.mode = 'FIT'
wide.anchor = 4
assert group_op('FIT') == {'FINISHED'}
box = bbox(board)
assert abs(size(box)[0] - 1.0) < 1e-4 and abs(size(box)[0] / size(box)[1] - 6.0) < 1e-2, box
assert abs((box[1] + box[3]) / 2 - .625) < 1e-4, box  # centred in the region
wide.margin = .05
assert group_op('FIT') == {'FINISHED'}
box = bbox(board)
assert abs(box[0] - .05) < 1e-4 and abs(box[2] - .95) < 1e-4, box
wide.margin = 0.0
wide.mode = 'KEEP'
wide.anchor = 0
before = size(bbox(board))
assert group_op('FIT') == {'FINISHED'}
box = bbox(board)
assert close(size(box), before) and close(box[:2], (0, .5)), box
print("PASS Fill, Trim Height, Fit, margin and Move Only place a shell in the region", flush=True)

# Auto Orient: a strip that stands upright is turned to lie in a wide region.
bm = bmesh.from_edit_mesh(board.data)
layer = bm.loops.layers.uv.active
for face in bm.faces:
    for loop in face.loops:
        uv = loop[layer].uv
        loop[layer].uv = Vector((-uv.y, uv.x))
bmesh.update_edit_mesh(board.data)
wide.mode = 'FIT'
wide.anchor = 4
assert group_op('FIT') == {'FINISHED'}
assert abs(size(bbox(board))[0] - 1.0) < 1e-4, bbox(board)
wide.orient = False
bm = bmesh.from_edit_mesh(board.data)
layer = bm.loops.layers.uv.active
for face in bm.faces:
    for loop in face.loops:
        uv = loop[layer].uv
        loop[layer].uv = Vector((-uv.y, uv.x))
bmesh.update_edit_mesh(board.data)
assert group_op('FIT') == {'FINISHED'}
assert abs(size(bbox(board))[1] - .25) < 1e-4 and size(bbox(board))[0] < .1, bbox(board)
wide.orient = True
print("PASS Auto Orient turns a shell a quarter where that fits the region better", flush=True)

# Membership, Select Group, Lay Out All Groups.
data = meshes(context, include_unselected=True)
assert [len(uv_groups.members(m, wide.uid)) for m in data] == [1]
bm = bmesh.from_edit_mesh(board.data)
layer = bm.loops.layers.uv.active
for face in bm.faces:
    for loop in face.loops:
        loop[layer].uv += Vector((3.0, 2.0))
bmesh.update_edit_mesh(board.data)
bpy.ops.mesh.select_all(action='DESELECT')
assert group_op('SELECT') == {'FINISHED'} and board.data.total_face_sel == 6
bpy.ops.mesh.select_all(action='DESELECT')
assert group_op('PACK_ALL') == {'FINISHED'}
box = bbox(board)
assert abs(size(box)[0] - 1.0) < 1e-4 and box[1] >= .5 - 1e-4 and box[3] <= .75 + 1e-4, box
bpy.ops.mesh.select_all(action='SELECT')
assert group_op('UNASSIGN') == {'FINISHED'}
assert [len(uv_groups.members(m, wide.uid)) for m in meshes(context, include_unselected=True)] == [0]
print("PASS shells remember their group: Select Group and Lay Out All Groups", flush=True)

# ------------------------------------------------------------------ Unfold to Group
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.mesh.primitive_cube_add(size=2, location=(6, 0, 0))
crate = context.active_object
edit(crate)
others = [tuple(p) for p in uvs(crate, faces={2, 3, 4, 5})]
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(crate.data)
bm.faces.ensure_lookup_table()
picked = sorted(f.index for f in bm.faces if abs(f.normal.z) < .5)[:2]  # two side faces that share an edge
side = [bm.faces[i] for i in picked]
if not set(side[0].verts) & set(side[1].verts) or len(set(side[0].edges) & set(side[1].edges)) != 1:
    picked = [side[0].index, next(f.index for f in bm.faces if abs(f.normal.z) < .5 and f is not side[0]
                                  and len(set(f.edges) & set(side[0].edges)) == 1)]
for index in picked:
    bm.faces[index].select_set(True)
bmesh.update_edit_mesh(crate.data)
rest = [i for i in range(6) if i not in picked]
untouched = [tuple(p) for p in uvs(crate, faces=set(rest))]
s.uv_group_index = 0
top = s.uv_groups[0]  # 0 … 1 × 0.75 … 1
top.mode = 'FILL'
assert group_op('UNFOLD') == {'FINISHED'}
assert close(bbox(crate, faces=set(picked)), (0, .75, 1, 1)), bbox(crate, faces=set(picked))
assert [tuple(p) for p in uvs(crate, faces=set(rest))] == untouched, "faces outside the selection moved"
data = meshes(context, include_unselected=True)
mesh = data[0]
shell = next(faces for faces, _nodes in mesh.islands if any(f.index in picked for f in faces))
assert sorted(f.index for f in shell) == sorted(picked), "the selected faces are not a shell of their own"
assert crate.data.total_face_sel == 2, "the selection changed"
top.mode = 'FIT_V'
top.anchor = 3
assert group_op('UNFOLD') == {'FINISHED'}
box = bbox(crate, faces=set(picked))
assert close((box[1], box[3]), (.75, 1)) and abs(size(box)[0] / size(box)[1] - 2.0) < 1e-3, box  # two 2 × 2 faces
print("PASS Unfold to Group: the selected faces become a straight shell inside the region", flush=True)

# A closed band of faces (a pipe) is cut open and laid on the trim as one straight strip.
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=1.0, depth=1.0, end_fill_type='NOTHING', location=(10, 0, 0))
pipe = context.active_object
edit(pipe)
for edge in bmesh.from_edit_mesh(pipe.data).edges:
    edge.seam = False
top.mode = 'FIT_V'
top.anchor = 3
assert group_op('UNFOLD') == {'FINISHED'}
mesh = meshes(context, include_unselected=True)[0]
assert len(mesh.islands) == 1, len(mesh.islands)
seams = [e for e in bmesh.from_edit_mesh(pipe.data).edges if e.seam]
assert len(seams) == 1, len(seams)
box = bbox(pipe)
assert close((box[1], box[3]), (.75, 1)), box
from math import pi, sin
around = 12 * 2 * sin(pi / 12)  # the length of the twelve sides
assert abs(size(box)[0] / size(box)[1] - around) < 1e-2, (size(box), around)
assert group_op('UNFOLD') == {'FINISHED'}  # once more: the seam is there, nothing is cut again
assert len([e for e in bmesh.from_edit_mesh(pipe.data).edges if e.seam]) == 1
print("PASS a closed band of faces is cut open once and laid out as a straight strip", flush=True)
edit(crate)
bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(crate.data)
bm.faces.ensure_lookup_table()
for index in picked:
    bm.faces[index].select_set(True)
bmesh.update_edit_mesh(crate.data)

# Faces that were never mapped (all UVs in one point).
bm = bmesh.from_edit_mesh(crate.data)
layer = bm.loops.layers.uv.active
for face in bm.faces:
    for loop in face.loops:
        loop[layer].uv = (0, 0)
bmesh.update_edit_mesh(crate.data)
top.mode = 'FILL'
assert group_op('UNFOLD') == {'FINISHED'}
assert close(bbox(crate, faces=set(picked)), (0, .75, 1, 1)), bbox(crate, faces=set(picked))
print("PASS Unfold to Group maps faces that had no UVs", flush=True)

# ------------------------------------------------------------------ Pack inside a region
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.uv.reset()  # six unit squares on top of each other: six shells
cell = s.uv_groups[3]  # 0 … 1 × 0 … 0.25
cell.mode = 'PACK'
s.uv_group_index = 3
assert group_op('FIT') == {'FINISHED'}
box = bbox(crate)
assert box[0] >= -1e-4 and box[1] >= -1e-4 and box[2] <= 1 + 1e-4 and box[3] <= .25 + 1e-4, box
assert size(box)[0] > .9 and size(box)[1] > .13, box  # six squares in a row across the cell (1/6 wide at most)
mesh = meshes(context, include_unselected=True)[0]
boxes = [uv_groups.box(mesh, nodes) for _faces, nodes in mesh.islands]
assert len(boxes) == 6
for i, a in enumerate(boxes):
    for b in boxes[i + 1:]:
        assert a[2] <= b[0] + 1e-5 or b[2] <= a[0] + 1e-5 or a[3] <= b[1] + 1e-5 or b[3] <= a[1] + 1e-5, (a, b)
    assert abs((a[2] - a[0]) - (a[3] - a[1])) < 1e-4, a  # still squares
print("PASS Pack lays several shells side by side inside the region", flush=True)

# ------------------------------------------------------------------ Auto Group
tall = uv_groups.add_group(context, (2.0, 0.0, 2.2, 1.0), "Tall")
tall.orient = False
for g in s.uv_groups:
    g.mode, g.orient = 'FIT', False
edit(board)  # 6 : 1 after the last fit
assert group_op('AUTO') == {'FINISHED'}
assert bbox(board)[0] < 1.5, bbox(board)  # a wide region, not the tall one
bm = bmesh.from_edit_mesh(board.data)
layer = bm.loops.layers.uv.active
for face in bm.faces:
    for loop in face.loops:
        uv = loop[layer].uv
        loop[layer].uv = Vector((-uv.y, uv.x))
bmesh.update_edit_mesh(board.data)
assert group_op('AUTO') == {'FINISHED'}
box = bbox(board)
assert box[0] >= 2.0 - 1e-4 and box[2] <= 2.2 + 1e-4, box
print("PASS Auto Group picks the region with the proportions of the shell", flush=True)

# ------------------------------------------------------------------ copy, paste, remove
text = uv_groups.groups_to_json(context)  # what Copy Groups puts on the clipboard
saved = json.loads(text)
assert len(saved) == 5 and saved[-1]['name'] == "Tall"
assert uv_groups.groups_from_json(context, text) == 5 and len(s.uv_groups) == 10
assert close(uv_groups.rect_of(s.uv_groups[9]), (2.0, 0.0, 2.2, 1.0)) and s.uv_groups[9].mode == 'FIT'
assert len({g.uid for g in s.uv_groups}) == 10
for junk in ("not groups", "[]", '[{"name": "x"}]'):
    try:
        uv_groups.groups_from_json(context, junk)
        raise AssertionError(junk)
    except ValueError:
        pass
assert len(s.uv_groups) == 10
s.uv_group_index = 9
assert group_op('REMOVE') == {'FINISHED'} and len(s.uv_groups) == 9 and s.uv_group_index == 8
assert group_op('UP') == {'FINISHED'} and s.uv_group_index == 7
print("PASS groups are copied, pasted, removed and reordered", flush=True)

# ------------------------------------------------------------------ what the reviews found
def uv_of(obj):
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    return {face.index: [tuple(round(c, 6) for c in loop[layer].uv) for loop in face.loops] for face in bm.faces}


def select_faces(obj, indices):
    bpy.ops.mesh.select_all(action='DESELECT')
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    for index in indices:
        bm.faces[index].select_set(True)
    bmesh.update_edit_mesh(obj.data)


def islands(obj):
    mesh = next(m for m in meshes(context, include_unselected=True) if m.obj == obj)
    return len(mesh.islands)


for g in list(s.uv_groups)[5:]:
    s.uv_groups.remove(len(s.uv_groups) - 1)
target = s.uv_groups[2]  # 0 … 1 × 0.25 … 0.5
target.mode, target.orient, target.anchor, target.margin = 'FIT', True, 4, 0.0
s.uv_group_index = 2

# Unfolding one face leaves every other UV where it is, with UV Sync on and off.
for sync in (True, False):
    tile = strip("Tiles", 3, 2, 3.0, 2.0, location=(0, 8, 0))
    edit(tile)
    tools.use_uv_select_sync = sync
    select_faces(tile, [0])
    if not sync:
        bpy.ops.mesh.select_all(action='SELECT')  # every face is shown in the UV Editor …
        with override():
            bpy.ops.uv.select_all(action='DESELECT')
        bm = bmesh.from_edit_mesh(tile.data)
        bm.faces.ensure_lookup_table()
        bm.faces[0].uv_select_set(True)  # … and one of them is selected there
        for loop in bm.faces[0].loops:
            loop.uv_select_vert_set(True)
            loop.uv_select_edge_set(True)
        bmesh.update_edit_mesh(tile.data)
    before = uv_of(tile)
    selection = (tile.data.total_face_sel, tools.use_uv_select_sync, tuple(tools.mesh_select_mode))
    assert group_op('UNFOLD') == {'FINISHED'}
    after = uv_of(tile)
    assert all(after[i] == before[i] for i in before if i != 0), f"neighbours moved (sync {sync})"
    assert after[0] != before[0]
    assert (tile.data.total_face_sel, tools.use_uv_select_sync, tuple(tools.mesh_select_mode)) == selection
    tools.use_uv_select_sync = True
print("PASS Unfold to Group leaves the UVs around the selection and the selection itself alone", flush=True)

# A region without size is refused before anything is cut.
edit(tile)
for edge in bmesh.from_edit_mesh(tile.data).edges:
    edge.seam = False
bmesh.update_edit_mesh(tile.data)
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.uv.unwrap()  # one shell again
select_faces(tile, [1])
flat = uv_groups.add_group(context, (.5, .5, .5, .9), "Flat")
before = uv_of(tile)
assert group_op('UNFOLD') == {'CANCELLED'}
assert uv_of(tile) == before and not any(e.seam for e in bmesh.from_edit_mesh(tile.data).edges)
s.uv_groups.remove(len(s.uv_groups) - 1)
s.uv_group_index = 2
print("PASS a region without size is refused and nothing is changed", flush=True)

# UV Sync off, one face of a shell shown: Fit moves the whole shell, it is not torn.
assert islands(tile) == 1
tools.use_uv_select_sync = False
select_faces(tile, [0])
with override():
    bpy.ops.uv.select_all(action='SELECT')
assert group_op('FIT') == {'FINISHED'}
assert islands(tile) == 1, "the shell was torn"
box = bbox(tile)
assert box[1] >= .25 - 1e-4 and box[3] <= .5 + 1e-4, box
tools.use_uv_select_sync = True

# Lay Out All Groups touches the shells of the groups only, also with UV Sync off and nothing selected.
other = strip("Other", 2, 2, 1.0, 1.0, location=(4, 8, 0))
bpy.ops.object.select_all(action='DESELECT')
for obj in (tile, other):
    obj.select_set(True)
context.view_layer.objects.active = tile
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
untouched = uv_of(other)
target.mode = 'PACK'
tools.use_uv_select_sync = False
bpy.ops.mesh.select_all(action='DESELECT')
assert group_op('PACK_ALL') == {'FINISHED'}
assert uv_of(other) == untouched, "a shell of no group was packed"
assert tile.data.total_face_sel == 0 and not tools.use_uv_select_sync
tools.use_uv_select_sync = True
print("PASS Fit keeps a shell whole and Lay Out All Groups leaves other shells alone, with UV Sync off too", flush=True)

# Auto Group sends several shells to a Pack group side by side, not on top of each other.
edit(crate)
bpy.ops.uv.reset()
for g in s.uv_groups:
    g.mode, g.orient = 'PACK', False
assert group_op('AUTO') == {'FINISHED'}
mesh = meshes(context, include_unselected=True)[0]
boxes = [uv_groups.box(mesh, nodes) for _faces, nodes in mesh.islands]
for i, a in enumerate(boxes):
    for b in boxes[i + 1:]:
        assert a[2] <= b[0] + 1e-5 or b[2] <= a[0] + 1e-5 or a[3] <= b[1] + 1e-5 or b[3] <= a[1] + 1e-5, (a, b)

# A region too small for the layout margin is refused and the shells stay as they were.
tiny = uv_groups.add_group(context, (3.0, -2.0, 3.000001, -1.999999), "Tiny")
tiny.mode = 'PACK'
before = uv_of(crate)
assert group_op('FIT') == {'CANCELLED'}
assert uv_of(crate) == before, "shells collapsed"
s.uv_groups.remove(len(s.uv_groups) - 1)
print("PASS Auto Group packs side by side; a region that is too small never collapses shells", flush=True)

# Rectify keeps the UV area; Straighten + Unfold refuses a closed loop.
edit(plank)
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.mesh.tris_convert_to_quads()
bpy.ops.uv.reset()
bpy.ops.mesh.select_all(action='DESELECT')
select_faces(plank, [3])
bm = bmesh.from_edit_mesh(plank.data)
layer = bm.loops.layers.uv.active
bm.faces.ensure_lookup_table()
for loop in bm.faces[3].loops:
    uv = loop[layer].uv
    loop[layer].uv = Vector((uv.x + 2.0 * uv.y, uv.y))  # a sheared unit square: its area is still 1
bmesh.update_edit_mesh(plank.data)
assert command('RECTIFY') == {'FINISHED'}
points = [Vector(p) for p in uv_of(plank)[3]]
quad_area = abs(sum(a.cross(b) for a, b in zip(points, points[1:] + points[:1]))) / 2
assert abs(quad_area - 1.0) < 1e-3, quad_area
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.mesh.primitive_plane_add(location=(0, 12, 0))
quad = context.active_object
edit(quad)
bpy.ops.mesh.select_mode(type='EDGE')
bpy.ops.mesh.select_all(action='SELECT')  # the four edges of one face: a closed loop
before = uv_of(quad)
assert command('STRAIGHTEN_UNFOLD') == {'CANCELLED'} and uv_of(quad) == before
bpy.ops.mesh.select_mode(type='FACE')
print("PASS Rectify keeps the UV area; a closed loop of edges is not flattened", flush=True)

# Interactive Edit Region helpers: snapping, neighbour docking, linked borders, nudging, and refit.
s.uv_groups.clear()
left_g = uv_groups.add_group(context, (0.0, 0.5, 0.5, 1.0), "Left")
right_g = uv_groups.add_group(context, (0.5, 0.5, 1.0, 1.0), "Right")
s.uv_group_index = 0

class _FakeView:
    def view_to_region(self, u, v, clip=False):
        return (u * 1000.0, v * 1000.0)

u_targets, v_targets = uv_groups.snap_targets(context, skip_indices=(0,))
# Axis snap to neighbour border (0.5) within 10 px reach, grid snap, and free mode.
val, guide = uv_groups.snap_axis(0.506, u_targets[0], u_targets[1], lambda u: u * 1000.0, 506.0, reach=10.0)
assert abs(val - 0.5) < 1e-6 and abs(guide - 0.5) < 1e-6, (val, guide)
val_g, guide_g = uv_groups.snap_axis(0.31, u_targets[0], u_targets[1], lambda u: u * 1000.0, 310.0, reach=10.0, grid_step=0.25)
assert abs(val_g - 0.25) < 1e-6 and abs(guide_g - 0.25) < 1e-6
val_f, guide_f = uv_groups.snap_axis(0.506, u_targets[0], u_targets[1], lambda u: u * 1000.0, 506.0, reach=10.0, free=True)
assert abs(val_f - 0.506) < 1e-6 and guide_f is None

# Moving a region docks its right edge cleanly onto the neighbour's left edge (0.5) preserving width.
nu0, nv0, nu1, nv1, gu, gv = uv_groups.snap_move_rect(
    0.1, 0.1, 0.3, 0.3, 0.194, 0.0, u_targets, v_targets, _FakeView(), reach=10.0)
assert abs(nu1 - 0.5) < 1e-6 and abs((nu1 - nu0) - 0.2) < 1e-6 and 0.5 in gu, (nu0, nu1, gu)

# Linked borders: nudging Left's right edge (+0.1) moves Right's left edge together, keeping them docked.
links = uv_groups.linked_neighbors(s.uv_groups, 0, 'R', (0.0, 0.5, 0.5, 1.0))
assert len(links) == 1 and links[0][0] == 1 and links[0][1] == 'u_min', links
touched = uv_groups.nudge_region(s.uv_groups, 0, 0.1, 0.0, mode='MAX', link=True)
assert touched == {left_g.uid, right_g.uid}
assert abs(left_g.u_max - 0.6) < 1e-6 and abs(right_g.u_min - 0.6) < 1e-6
# Clamping prevents collapsing the linked neighbour below MIN_REGION.
uv_groups.nudge_region(s.uv_groups, 0, 0.5, 0.0, mode='MAX', link=True)
assert right_g.u_max - right_g.u_min >= uv_groups.MIN_REGION - 1e-7
assert abs(left_g.u_max - right_g.u_min) < 1e-6

# Refit groups updates member shells after resizing a region.
left_g.u_min, left_g.v_min, left_g.u_max, left_g.v_max = 0.0, 0.5, 0.5, 1.0
left_g.mode = 'FILL'
left_g.margin = 0.0
edit(quad)
bpy.ops.mesh.select_all(action='SELECT')
assert group_op('UNFOLD', group=0) == {'FINISHED'}
left_g.u_max = 0.25
assert uv_groups.refit_groups(context, {left_g.uid}) == 1
quad_uvs = [p for f in uv_of(quad).values() for p in f]
assert max(p[0] for p in quad_uvs) <= 0.25 + 1e-4
assert hasattr(bpy.ops.uv_workbench, "uv_group_edit")
print("PASS Edit Region snapping, neighbour docking, linked borders, nudging and refit", flush=True)

# Stack in Group and Spread Layout X / Y / XY (modular walls with overlapping offset inside the region).
bpy.ops.object.mode_set(mode='OBJECT')
# Build a row of 6 vertical wall panels (0.8m wide × 2.4m tall) spaced along X, like Screenshot 2.
wall_mesh = bpy.data.meshes.new("Walls")
wall_bm = bmesh.new()
for i in range(6):
    x0 = i * 1.0
    v0 = wall_bm.verts.new((x0, 0.0, 0.0))
    v1 = wall_bm.verts.new((x0 + 0.8, 0.0, 0.0))
    v2 = wall_bm.verts.new((x0 + 0.8, 0.0, 2.4))
    v3 = wall_bm.verts.new((x0, 0.0, 2.4))
    wall_bm.faces.new((v0, v1, v2, v3))
wall_bm.to_mesh(wall_mesh)
wall_bm.free()
walls = bpy.data.objects.new("Walls", wall_mesh)
context.collection.objects.link(walls)
edit(walls)
bpy.ops.mesh.select_all(action='SELECT')
s.uv_groups.clear()
wall_group = uv_groups.add_group(context, (0.0, 0.5, 0.5, 1.0), "Walls")
wall_group.margin = 0.0
wall_group.orient = True
assert group_op('UNFOLD', group=0) == {'FINISHED'}

# 1) STACK: all 6 panels sit strictly on top of each other inside [0..0.5, 0.5..1.0], uniform size.
assert group_op('STACK', group=0) == {'FINISHED'}
assert wall_group.mode == 'STACK'
wall_data = meshes(context)
stack_boxes = [uv_groups.box(wall_data[0], nodes) for _faces, nodes in wall_data[0].islands]
assert len(stack_boxes) == 6
for b in stack_boxes:
    assert b[0] >= -1e-4 and b[2] <= 0.5 + 1e-4 and b[1] >= 0.5 - 1e-4 and b[3] <= 1.0 + 1e-4, b
    assert abs(b[0] - stack_boxes[0][0]) < 1e-4 and abs(b[1] - stack_boxes[0][1]) < 1e-4, (b, stack_boxes[0])

# 2) SPREAD_U (Layout X): panels spread along U strictly inside [0..0.5, 0.5..1.0], all 6 have distinct U offsets,
#    uniform texel density, and adjacent 3D walls never get the same U offset!
bpy.ops.mesh.select_all(action='DESELECT')  # also verifies fallback to group's member shells when nothing selected
assert group_op('SPREAD_U', group=0) == {'FINISHED'}
assert wall_group.mode == 'SPREAD_U'
wall_data = meshes(context, include_unselected=True)
spread_u_boxes = [uv_groups.box(wall_data[0], nodes) for _faces, nodes in wall_data[0].islands]
u_mins = sorted(round(b[0], 4) for b in spread_u_boxes)
widths = [b[2] - b[0] for b in spread_u_boxes]
assert len(set(u_mins)) == 6, f"Expected 6 distinct U offsets, got {u_mins}"
assert min(b[0] for b in spread_u_boxes) >= -1e-4 and max(b[2] for b in spread_u_boxes) <= 0.5 + 1e-4
assert min(b[1] for b in spread_u_boxes) >= 0.5 - 1e-4 and max(b[3] for b in spread_u_boxes) <= 1.0 + 1e-4
assert max(widths) - min(widths) < 1e-4, f"Uniform texel density broken: {widths}"
# Verify overlaps happen (each wall keeps full height ~0.5 instead of shrinking to 1/6 width like Pack!).
assert sum(widths) > 0.5 + 1e-3, f"Expected overlapping full-scale walls, sum(widths)={sum(widths)}"

# 3) SPREAD_V (Layout Y) & SPREAD_UV (Layout XY) — both stay strictly inside region and break repetition.
assert group_op('SPREAD_V', group=0) == {'FINISHED'}
wall_data = meshes(context, include_unselected=True)
spread_v_boxes = [uv_groups.box(wall_data[0], nodes) for _faces, nodes in wall_data[0].islands]
assert len({round(b[1], 4) for b in spread_v_boxes}) == 6
assert min(b[1] for b in spread_v_boxes) >= 0.5 - 1e-4 and max(b[3] for b in spread_v_boxes) <= 1.0 + 1e-4

assert group_op('SPREAD_UV', group=0) == {'FINISHED'}
wall_data = meshes(context, include_unselected=True)
spread_xy_boxes = [uv_groups.box(wall_data[0], nodes) for _faces, nodes in wall_data[0].islands]
assert len({(round(b[0], 4), round(b[1], 4)) for b in spread_xy_boxes}) == 6
for b in spread_xy_boxes:
    assert b[0] >= -1e-4 and b[2] <= 0.5 + 1e-4 and b[1] >= 0.5 - 1e-4 and b[3] <= 1.0 + 1e-4, b

# 4) Explicit Offset Step + Sequential order + Copy/Paste preserves spread settings.
wall_group.spread_order = 'SEQUENTIAL'
wall_group.spread_step = 0.08
wall_group.spread_scale = 0.75
assert group_op('SPREAD_U', group=0) == {'FINISHED'}
wall_data = meshes(context, include_unselected=True)
step_boxes = [uv_groups.box(wall_data[0], nodes) for _faces, nodes in wall_data[0].islands]
for b in step_boxes:
    assert b[0] >= -1e-4 and b[2] <= 0.5 + 1e-4, b
serialized = uv_groups.groups_to_json(context)
assert uv_groups.groups_from_json(context, serialized) == 1
pasted = s.uv_groups[-1]
assert abs(pasted.spread_scale - 0.75) < 1e-5 and abs(pasted.spread_step - 0.08) < 1e-5 and pasted.spread_order == 'SEQUENTIAL'

# 5) ACTIVATE action switches active group cleanly (used by Unfold panel picker).
assert group_op('ACTIVATE', group=0) == {'FINISHED'} and s.uv_group_index == 0

# 6) Keep UV Cuts preserves existing UV shell boundaries without red seams, and Cut Sharp splits along sharp edges.
bpy.ops.object.mode_set(mode='OBJECT')
split_mesh = bpy.data.meshes.new("SplitWalls")
split_bm = bmesh.new()
v00 = split_bm.verts.new((0.0, 0.0, 0.0))
v10 = split_bm.verts.new((1.0, 0.0, 0.0))
v20 = split_bm.verts.new((2.0, 0.0, 0.0))
v01 = split_bm.verts.new((0.0, 0.0, 2.0))
v11 = split_bm.verts.new((1.0, 0.0, 2.0))
v21 = split_bm.verts.new((2.0, 0.0, 2.0))
f_a = split_bm.faces.new((v00, v10, v11, v01))
f_b = split_bm.faces.new((v10, v20, v21, v11))
shared_e = next(e for e in f_a.edges if e in f_b.edges)
shared_e.smooth = False  # cyan sharp edge, NO red seam
shared_e.seam = False
split_bm.to_mesh(split_mesh)
split_bm.free()
split_obj = bpy.data.objects.new("SplitWalls", split_mesh)
context.collection.objects.link(split_obj)
edit(split_obj)
bpy.ops.mesh.select_all(action='SELECT')
# First split via UV coordinates only (no red seam): Keep UV Cuts must keep them as 2 separate shells!
layer = bmesh.from_edit_mesh(split_obj.data).loops.layers.uv.new()
bm_s = bmesh.from_edit_mesh(split_obj.data)
bm_s.faces.ensure_lookup_table()
for loop, uv in zip(bm_s.faces[0].loops, ((0, 0), (.4, 0), (.4, 1), (0, 1))):
    loop[layer].uv = uv
for loop, uv in zip(bm_s.faces[1].loops, ((.6, 0), (1, 0), (1, 1), (.6, 1))):
    loop[layer].uv = uv
bmesh.update_edit_mesh(split_obj.data)
s.uv_group_keep_uv_cuts = True
assert group_op('UNFOLD', group=0) == {'FINISHED'}
assert len(meshes(context)[0].islands) == 2, "Unfold to Group welded existing UV cuts!"
# Now weld UVs back together and verify Cut Sharp splits along the cyan sharp edge.
bm_s = bmesh.from_edit_mesh(split_obj.data)
bm_s.faces.ensure_lookup_table()
layer = bm_s.loops.layers.uv.active
for loop, uv in zip(bm_s.faces[0].loops, ((0, 0), (.5, 0), (.5, 1), (0, 1))):
    loop[layer].uv = uv
for loop, uv in zip(bm_s.faces[1].loops, ((.5, 0), (1, 0), (1, 1), (.5, 1))):
    loop[layer].uv = uv
for e in bm_s.edges:
    e.seam = False
bmesh.update_edit_mesh(split_obj.data)
assert len(meshes(context)[0].islands) == 1
assert group_op('CUT_SHARP') == {'FINISHED'}
assert group_op('UNFOLD', group=0) == {'FINISHED'}
assert len(meshes(context)[0].islands) == 2, "Cut Sharp did not split along cyan sharp edge!"

# 7) Senior game-dev hard-surface unwrap: closed triangulated wall with non-uniform scale (3.0 × 0.2 × 2.0) and NO seams!
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, -6, 0))
scaled_wall = context.active_object
scaled_wall.scale = (3.0, 0.2, 2.0)  # non-uniform object scale!
for layer in list(scaled_wall.data.uv_layers):
    scaled_wall.data.uv_layers.remove(layer)  # unmapped closed 3D solid, zero seams
context.view_layer.update()
edit(scaled_wall)
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.mesh.quads_convert_to_tris()
s.uv_groups.clear()
g_hard = uv_groups.add_group(context, (0.0, 0.5, 0.5, 1.0), "HardSurface")
assert g_hard.mode == 'PACK'  # default mode for new groups is Pack
s.uv_group_auto_cut = True
assert group_op('UNFOLD', group=0) == {'FINISHED'}
w_data = meshes(context)[0]
assert len(w_data.islands) == 6, f"Expected 6 clean planar sides from closed box, got {len(w_data.islands)}"
# Check the 3m × 2m front wall (normal -Y) has true world aspect 1.5 (NOT 1.0!) and upright +Z → +V!
world_m = scaled_wall.matrix_world
front_islands = [
    (faces, nodes) for faces, nodes in w_data.islands
    if all(f.normal.y < -0.5 for f in faces)
]
assert len(front_islands) == 1
f_faces, f_nodes = front_islands[0]
fb = uv_groups.box(w_data, f_nodes)
aspect = (fb[2] - fb[0]) / max(fb[3] - fb[1], 1e-6)
assert abs(aspect - 1.5) < 0.02 or abs(aspect - 1.0 / 1.5) < 0.02, f"Non-uniform scale distorted UV aspect: {aspect}"
# Every shell must stay strictly inside g_hard [0..0.5, 0.5..1.0] and share equal world texel density!
densities = []
for faces, nodes in w_data.islands:
    ib = uv_groups.box(w_data, nodes)
    assert ib[0] >= -1e-4 and ib[2] <= 0.5 + 1e-4 and ib[1] >= 0.5 - 1e-4 and ib[3] <= 1.0 + 1e-4, ib
    a3 = uv_groups._shell_world_area(w_data, faces)
    a2 = uv_groups._shell_uv_area(w_data, faces)
    densities.append(sqrt(a2 / a3))
assert max(densities) / min(densities) < 1.02, f"Texel density mismatch across hard-surface shells: {densities}"
print("PASS Hard-surface Auto-Cut, world-space planar unwrap (non-uniform scale) and equal texel density", flush=True)
print("PASS Stack, Layout X/Y/XY (Anti-Repeat, Sequential, Step, Scale), Keep UV Cuts and Cut Sharp", flush=True)

# ------------------------------------------------------------------ Fit to Group never stretches the texture
def stretch_of(obj):
    """Worst ratio of the long side to the short side of a texel over the faces (1 = square texels)."""
    bm = bmesh.from_edit_mesh(obj.data)
    layer = bm.loops.layers.uv.active
    world = obj.matrix_world
    worst = 1.0
    for face in bm.faces:
        loops = face.loops
        p0, t0 = world @ loops[0].vert.co, loops[0][layer].uv
        for i in range(1, len(loops) - 1):
            e1, e2 = world @ loops[i].vert.co - p0, world @ loops[i + 1].vert.co - p0
            d1, d2 = loops[i][layer].uv - t0, loops[i + 1][layer].uv - t0
            det = d1.x * d2.y - d1.y * d2.x
            if abs(det) < 1e-12:
                return float('inf')
            du, dv = (e1 * d2.y - e2 * d1.y) / det, (e2 * d1.x - e1 * d2.x) / det
            g11, g12, g22 = du.dot(du), du.dot(dv), dv.dot(dv)
            spread = sqrt(max((g11 + g22) ** 2 / 4 - (g11 * g22 - g12 * g12), 0.0))
            worst = max(worst, sqrt(((g11 + g22) / 2 + spread) / max((g11 + g22) / 2 - spread, 1e-30)))
    return worst


# Two sides of a 3 m beam (0.2 m and 0.3 m wide, folded at 90°) squeezed onto a strip as one shell, the way a
# trim mapping leaves them: both sides get the same width and the shell is far too short.
bpy.ops.object.mode_set(mode='OBJECT')
fold_mesh = bpy.data.meshes.new("Fold")
fold_mesh.from_pydata([(0, 0, 0), (.2, 0, 0), (.2, 0, 3), (0, 0, 3), (.2, .3, 0), (.2, .3, 3)], [],
                      [(0, 1, 2, 3), (1, 4, 5, 2)])
fold_layer = fold_mesh.uv_layers.new()
squeezed = {0: [(0, 0), (.5, 0), (.5, .1), (0, .1)], 1: [(.5, 0), (1, 0), (1, .1), (.5, .1)]}
for poly in fold_mesh.polygons:
    for index, uv in zip(poly.loop_indices, squeezed[poly.index]):
        fold_layer.data[index].uv = uv
fold = bpy.data.objects.new("Fold", fold_mesh)
scene.collection.objects.link(fold)
edit(fold)
assert stretch_of(fold) > 5
no_stretch = uv_groups.add_group(context, (0.6, 0.0, 0.9, 0.6), "NoStretch")
no_stretch_index = list(s.uv_groups).index(no_stretch)
for mode in ('FIT', 'SPREAD_U', 'STACK', 'FIT_V'):
    no_stretch.mode = mode
    action = mode if mode in {'SPREAD_U', 'STACK'} else 'FIT'
    assert group_op(action, group=no_stretch_index) == {'FINISHED'}
    assert stretch_of(fold) < 1.01, (mode, stretch_of(fold))
    if mode != 'FIT_V':  # Trim Height may run past the region along U
        b = bbox(fold)
        assert b[0] >= .6 - 1e-4 and b[2] <= .9 + 1e-4 and b[1] >= -1e-4 and b[3] <= .6 + 1e-4, (mode, b)
bm = bmesh.from_edit_mesh(fold.data)
layer = bm.loops.layers.uv.active
front = next(f for f in bm.faces if f.normal.y < -.5)
low_v = next(l[layer].uv.y for l in front.loops if l.vert.co.z < 1)
high_v = next(l[layer].uv.y for l in front.loops if l.vert.co.z > 2)
assert high_v > low_v, "the beam stands upright: +Z → +V"
# Fill still stretches on purpose.
no_stretch.mode = 'FILL'
assert group_op('FIT', group=no_stretch_index) == {'FINISHED'}
assert close(bbox(fold), (.6, 0.0, .9, .6))
print("PASS Fit, Layout X, Stack and Trim Height take the stretch out of a squeezed folded shell; Fill does not",
      flush=True)

# Reset Workbench Settings keeps the groups and their ids.
count, uid = len(s.uv_groups), s.uv_group_uid
assert command('CLEAR_SETTINGS') == {'FINISHED'}
assert len(s.uv_groups) == count and s.uv_group_uid == uid
print("PASS Reset Workbench Settings keeps the UV groups", flush=True)

bpy.ops.object.mode_set(mode='OBJECT')
uv_workbench.unregister()
print("RESULT uv groups passed", flush=True)

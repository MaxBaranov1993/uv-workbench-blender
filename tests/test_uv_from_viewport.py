"""UV commands from the 3D View marking menu act on the viewport selection (Flip one shell, Cut from 3D).

Run: Blender --background --factory-startup --python-exit-code 1 --python tests/test_uv_from_viewport.py
"""
import bpy, bmesh, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench; uv_workbench.register()
from uv_workbench import topology, mm_menus
ctx = bpy.context
view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
uvarea = next(a for a in ctx.screen.areas if a.type == 'DOPESHEET_EDITOR'); uvarea.ui_type = 'UV'
for o in list(bpy.data.objects): bpy.data.objects.remove(o)
with ctx.temp_override(area=view, region=topology.window_region(view)):
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=2, y_subdivisions=1)
ob = ctx.object
bpy.ops.object.mode_set(mode='EDIT')
bm = bmesh.from_edit_mesh(ob.data); layer = bm.loops.layers.uv.active
for i, f in enumerate(bm.faces):
    for l in f.loops:
        l[layer].uv = (0.6*f.index + 0.4*((l.vert.co.x + 1) - f.index), (l.vert.co.y + 1) / 2)
bmesh.update_edit_mesh(ob.data)
def uvs():
    bm = bmesh.from_edit_mesh(ob.data); layer = bm.loops.layers.uv.active; bm.faces.ensure_lookup_table()
    return [[tuple(round(c,3) for c in l[layer].uv) for l in f.loops] for f in bm.faces]
ctx.tool_settings.use_uv_select_sync = False
# UV editor: everything UV-selected; 3D: only face 0 selected
with ctx.temp_override(area=view, region=topology.window_region(view)):
    bpy.ops.mesh.select_mode(type='FACE'); bpy.ops.mesh.select_all(action='SELECT')
with ctx.temp_override(area=uvarea, region=topology.window_region(uvarea)):
    bpy.ops.uv.select_all(action='SELECT')
bm = bmesh.from_edit_mesh(ob.data); bm.faces.ensure_lookup_table()
bm.faces[1].select_set(False); bmesh.update_edit_mesh(ob.data)
item = mm_menus.uv("Flip", 'FLIP')
before = uvs()
with ctx.temp_override(area=view, region=topology.window_region(view)):
    item.run(bpy.context)
after = uvs()
assert before[0] != after[0] and before[1] == after[1], (before, after)
assert ctx.tool_settings.use_uv_select_sync is False
print("PASS Flip from the 3D View flips only the shell selected in the viewport, UV Sync restored", flush=True)
# CUT from 3D, edge mode, no UV editor
with ctx.temp_override(area=view, region=topology.window_region(view)):
    bpy.ops.mesh.select_mode(type='EDGE'); bpy.ops.mesh.select_all(action='DESELECT')
bm = bmesh.from_edit_mesh(ob.data); bm.edges.ensure_lookup_table()
mid = [e for e in bm.edges if len(e.link_faces) == 2][0]; mid.select_set(True); bmesh.update_edit_mesh(ob.data)
# make the UV continuous across the middle edge first
bm = bmesh.from_edit_mesh(ob.data); layer = bm.loops.layers.uv.active
for f in bm.faces:
    for l in f.loops: l[layer].uv = ((l.vert.co.x + 1) / 2, (l.vert.co.y + 1) / 2)
bmesh.update_edit_mesh(ob.data)
for area_ui in ('UV', 'DOPESHEET'):
    uvarea.ui_type = area_ui
    cut = mm_menus.uv("Cut UVs", 'CUT')
    with ctx.temp_override(area=view, region=topology.window_region(view)):
        try:
            cut.run(bpy.context); ok = True
        except Exception as e:
            ok = repr(e)
    bm = bmesh.from_edit_mesh(ob.data); layer = bm.loops.layers.uv.active
    seam_split = any((l[layer].uv - l.link_loop_radial_next.link_loop_next[layer].uv).length > 1e-6 for e in [mid] for l in e.link_loops[:1])
    pts = {tuple(round(c,4) for c in l[layer].uv) for f in bm.faces for l in f.loops}
    assert ok is True, ok
    print("PASS Cut UVs from the 3D View runs (UV Editor", "open)" if area_ui == 'UV' else "closed)", flush=True)
print("RESULT uv from viewport passed", flush=True)

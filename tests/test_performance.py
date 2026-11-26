"""Interactive actions must stay fast on a 160k-face mesh (run like the other tests)."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bpy, bmesh
from bpy_extras.view3d_utils import location_3d_to_region_2d
from mathutils import Vector
import uv_workbench
from uv_workbench import viewport_shells, navigation, interaction
from uv_workbench.topology import window_region
uv_workbench.register()
ctx = bpy.context
bpy.ops.mesh.primitive_grid_add(x_subdivisions=400, y_subdivisions=400, size=10)
obj = ctx.active_object
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.uv.smart_project(angle_limit=0.3)
view = next(a for a in ctx.screen.areas if a.type == 'VIEW_3D')
uva = next(a for a in ctx.screen.areas if a.type == 'DOPESHEET_EDITOR'); uva.ui_type = 'UV'
r = window_region(view)
LIMIT = 1.0
SLOW = []


def T(label, fn):
    t = time.perf_counter(); res = fn(); took = time.perf_counter() - t
    print('%-34s %.3fs %s' % (label, took, res if res is not None else ''), flush=True)
    if took > LIMIT:
        SLOW.append(label)
with ctx.temp_override(area=view, region=r):
    ctx.tool_settings.use_uv_select_sync = True
    rv = view.spaces.active.region_3d
    p = location_3d_to_region_2d(r, rv, Vector((0.1, 0.1, 0)))
    T('mode ISLAND (plain switch)', lambda: bpy.ops.uv_workbench.mode(mode='ISLAND'))
    T('viewport shell click REPLACE', lambda: viewport_shells.select_at(ctx, p, 'REPLACE'))
    bm = bmesh.from_edit_mesh(obj.data); print('   selected faces', sum(f.select for f in bm.faces))
    T('viewport shell click ADD', lambda: viewport_shells.select_at(ctx, p + Vector((200, 0)), 'ADD'))
    T('viewport shell click TOGGLE', lambda: viewport_shells.select_at(ctx, p, 'TOGGLE'))
    bm = bmesh.from_edit_mesh(obj.data); print('   selected faces', sum(f.select for f in bm.faces))
    bpy.ops.mesh.select_all(action='SELECT')
    T('enter shell from selection', lambda: viewport_shells.enter(ctx, p, False))
    T('visible_faces()', lambda: interaction.visible_faces(ctx))
with ctx.temp_override(area=uva, region=window_region(uva)):
    T('UV frame all (A)', lambda: navigation.frame_uv_all(ctx))
print('SLOW', SLOW, flush=True)
if SLOW:
    raise SystemExit(1)

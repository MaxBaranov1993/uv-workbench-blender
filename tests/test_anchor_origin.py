"""Anchor Point and Origin: place one shell's corner exactly on another shell's corner.

Run with: Blender --background --factory-startup --python-exit-code 1 --python tests/test_anchor_origin.py
"""

from pathlib import Path
import json
import sys

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uv_workbench
from uv_workbench import command, mm_menus
from uv_workbench.topology import meshes, window_region


def fixture():
    for other in list(bpy.data.objects):
        bpy.data.objects.remove(other)
    # Two separate quads, each its own UV shell at different places in UV space.
    vertices = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (3, 0, 0), (4, 0, 0), (4, 2, 0), (3, 2, 0)]
    mesh = bpy.data.meshes.new("Two shells")
    mesh.from_pydata(vertices, [], [(0, 1, 2, 3), (4, 5, 6, 7)])
    layer = mesh.uv_layers.new()
    corners = [(.1, .2), (.3, .2), (.3, .4), (.1, .4), (.6, .5), (.9, .5), (.9, .8), (.6, .8)]
    for loop in mesh.loops:
        layer.uv[loop.index].vector = corners[loop.vertex_index]
    obj = bpy.data.objects.new(mesh.name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def shell_bounds(mesh, island):
    points = [mesh.coords(n) for n in mesh.islands[island][1]]
    return Vector((min(p.x for p in points), min(p.y for p in points))), \
        Vector((max(p.x for p in points), max(p.y for p in points)))


def run():
    uv_workbench.register()
    context = bpy.context
    obj = fixture()
    context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    area = next(a for a in context.screen.areas if a.type == 'DOPESHEET_EDITOR')
    area.ui_type = 'UV'
    with context.temp_override(area=area, region=window_region(area)):
        context.tool_settings.use_uv_select_sync = True
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv_workbench.mode(mode='ISLAND')
        mesh, = meshes(context)
        a = next(i for i in range(2) if shell_bounds(mesh, i)[0].x < .5)
        b = 1 - a

        mesh.write_selection('ISLAND', {a})
        command.run(context, 'PIVOT', 0)                 # Anchor: Bottom Left
        command.run(context, 'ORIGIN_ANCHOR')            # Origin = A's bottom-left corner
        assert (Vector(context.scene.uv_workbench.origin_uv) - Vector((.1, .2))).length < 1e-6
        print("PASS origin from anchor", tuple(context.scene.uv_workbench.origin_uv), flush=True)

        mesh, = meshes(context)
        mesh.write_selection('ISLAND', {b})
        command.run(context, 'ANCHOR_TO_ORIGIN', 0 + 1)  # B's bottom-left → origin
        mesh, = meshes(context)
        low, high = shell_bounds(mesh, b)
        assert (low - Vector((.1, .2))).length < 1e-6, low
        assert (high - low - Vector((.3, .3))).length < 1e-6, "the shell must move, not scale"
        print("PASS bottom-left of B placed on bottom-left of A", tuple(low), flush=True)

        command.run(context, 'ANCHOR_TO_ORIGIN', 8 + 1)  # B's top-right → origin
        mesh, = meshes(context)
        assert (shell_bounds(mesh, b)[1] - Vector((.1, .2))).length < 1e-6
        print("PASS top-right placed on origin", flush=True)

        command.run(context, 'ORIGIN_SET', x=.5, y=.5)
        command.run(context, 'ANCHOR_TO_ORIGIN', 4 + 1)  # centre → tile centre
        mesh, = meshes(context)
        low, high = shell_bounds(mesh, b)
        assert ((low + high) / 2 - Vector((.5, .5))).length < 1e-6
        print("PASS centre placed on tile centre", flush=True)

        command.run(context, 'CURSOR_TO_ORIGIN')
        space = area.spaces.active
        assert space.pivot_point == 'CURSOR' and (Vector(space.cursor_location) - Vector((.5, .5))).length < 1e-6
        print("PASS rotate/scale pivot at origin", flush=True)

        # Origin / Anchor at the centre of the selection's bounding box (one click)
        mesh, = meshes(context)
        mesh.write_selection('ISLAND', {a})
        command.run(context, 'ORIGIN_SET', x=0.0, y=0.0)
        command.run(context, 'PIVOT', 0)
        command.run(context, 'ORIGIN_CENTER')
        s = context.scene.uv_workbench
        assert (Vector(s.origin_uv) - Vector((.2, .3))).length < 1e-6, tuple(s.origin_uv)
        assert s.pivot_anchor == 0, "Origin to Selection Center must not change the anchor"
        print("PASS origin to selection center", tuple(s.origin_uv), flush=True)
        mesh, = meshes(context)
        mesh.write_selection('ISLAND', {b})
        low, high = shell_bounds(mesh, b)
        command.run(context, 'CENTER_ALL')
        center = (low + high) / 2
        assert (Vector(s.origin_uv) - center).length < 1e-6
        assert s.pivot_anchor == 4 and s.pivot_manual and (Vector(s.pivot_uv) - center).length < 1e-6
        assert space.pivot_point == 'CURSOR' and (Vector(space.cursor_location) - center).length < 1e-6
        print("PASS anchor + origin + pivot to selection center", tuple(center), flush=True)

        class Event:
            mouse_region_x, mouse_region_y = 100, 120
        menu = mm_menus.build(context, Event(), 'MAIN')
        labels = [i.label for i in menu.linear if i]
        assert "Anchor Point" in labels and "Origin" in labels, labels
        origin = next(i for i in menu.linear if i and i.label == "Origin").submenu(context)
        assert origin.radial['N'].label == "Set Origin Here" and origin.radial['E'].sub
        anchor = next(i for i in menu.linear if i and i.label == "Anchor Point").submenu(context)
        assert anchor.radial['SW'].label.endswith("Bottom Left") and anchor.radial['NE'].label.endswith("Top Right")
        assert any(i and i.label == "Anchor + Origin to Selection Center" for i in anchor.linear)
        assert origin.radial['NW'].label == "Origin to Selection Center"
        print("PASS UV RMB menu has Anchor Point ▸ and Origin ▸", flush=True)

    kc = context.window_manager.keyconfigs.addon
    for name, op in (("Object Mode", "object.select_all"), ("Mesh", "mesh.select_all"), ("UV Editor", "uv.select_all")):
        assert any(k.idname == 'uv_workbench.maya_key' and k.type == 'A' and k.oskey
                   and k.properties.op == op and json.loads(k.properties.props) == {'action': 'SELECT'}
                   for k in kc.keymaps[name].keymap_items), name
    print("PASS Cmd+A selects all in Object Mode, Edit Mode and the UV Editor", flush=True)


if __name__ == '__main__':
    run()

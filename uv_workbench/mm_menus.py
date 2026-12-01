"""Marking menu contents, mirrored from the Maya 2026 MEL definitions.

Sources (Maya 2026, scripts/others): dagMenuProc.mel (RMB on objects), buildObjectMenuItemsNow.mel
(RMB on empty space), contextPolyTools*MM.mel (Shift+RMB), polyConvertMM.mel (Ctrl+RMB),
texturePanelMenus.mel and texturePanelCreatePopupContextMenu.mel (UV Editor).
Radial positions and item order follow those files; each command maps to its Blender equivalent.
"""

import bmesh
import bpy

from . import command, marking, pivot, viewport_shells
from . import selection_path
from .mm_engine import DIVIDER, Item, Menu, skip_undo
from .topology import selection_mode, uv_area, window_region


# --------------------------------------------------------------------------- item helpers

def call(idname, invoke=False, **props):
    module, name = idname.split('.')
    fn = getattr(getattr(bpy.ops, module), name)
    return fn('INVOKE_DEFAULT', **props) if invoke else fn(**props)


def op(label, idname, invoke=False, option=None, **props):
    return Item(label, lambda c: call(idname, invoke, **props), option=option)


def act(label, action, mode='', name='', **kw):
    return Item(label, lambda c: call('uv_workbench.marking_action', action=action, mode=mode, name=name), **kw)


def in_uv_editor(fn):
    """Run UV commands in the UV Editor when one is open, so they see the same UVs as the toolkit.

    From the 3D View the command must act on what is selected in the 3D View (Maya: the UV marking menu in the
    viewport works on the viewport selection), not on the UV Editor's own UV selection: UV Sync Selection is on
    for the duration of the command, so components and shells come from the mesh selection."""
    def run(context):
        tools = context.tool_settings
        from_viewport = context.area is not None and context.area.type == 'VIEW_3D' and context.mode == 'EDIT_MESH'
        synced = tools.use_uv_select_sync
        if from_viewport and not synced:
            tools.use_uv_select_sync = True
        try:
            area = uv_area(context)
            if area is None or area == context.area:
                return fn(context)
            with context.temp_override(area=area, region=window_region(area)):
                return fn(bpy.context)
        finally:
            if from_viewport and not synced:
                tools.use_uv_select_sync = False
    return run


def uv(label, action, arg=0, settings=None, option=True, x=0.0, y=0.0):
    settings = settings or {}

    def apply(context, invoke):
        s = context.scene.uv_workbench
        old = {key: getattr(s, key) for key in settings}
        for key, value in settings.items():
            setattr(s, key, value)
        try:
            if invoke:
                return call('uv_workbench.command', True, action=action, arg=arg, x=x, y=y, options=True)
            return call('uv_workbench.command', action=action, arg=arg, x=x, y=y)
        finally:
            if not invoke:
                for key, value in old.items():
                    setattr(s, key, value)

    has_options = option and action in command.ACTION_OPTIONS
    return Item(label, in_uv_editor(lambda c: apply(c, False)),
                option=in_uv_editor(lambda c: apply(c, True)) if has_options else None)


def uv_native(label, name, **props):
    return Item(label, in_uv_editor(lambda c: command.native_uv(c, name, **props)))


def uv_tool(label, tool):
    return Item(label, in_uv_editor(lambda c: call('uv_workbench.tool', True, tool=tool)))


def mode(label, target, variant=''):
    return Item(label, in_uv_editor(lambda c: call('uv_workbench.mode', mode=target, variant=variant,
                                                  convert=1 if variant else 0)))


def tool(label, identifier, edit=True):
    def run(context):
        if edit and context.mode == 'OBJECT':
            call('object.mode_set', mode='EDIT')
        call('wm.tool_set_by_id', name=identifier)
    return Item(label, run)


def model(label, action, **kw):
    return Item(label, lambda c: call('uv_workbench.model', True, action=action), **kw)


def poly(label, action):
    return Item(label, lambda c: call('uv_workbench.polygon_tool', action=action))


def edit_op(label, idname, invoke=False, select_all=False, **props):
    """Mesh operator that enters Edit Mode from Object Mode like Maya applies to the whole object."""
    def run(context):
        was_object = context.mode == 'OBJECT'
        if was_object:
            call('object.mode_set', mode='EDIT')
            if select_all:
                call('mesh.select_all', action='SELECT')
        call(idname, invoke, **props)
    return Item(label, run)


def object_op(label, idname, **props):
    """Object-level operator; leaves Edit Mode for the call and returns to it, as Maya applies it to the object."""
    def run(context):
        was_edit = context.mode == 'EDIT_MESH'
        if was_edit:
            call('object.mode_set', mode='OBJECT')
        try:
            call(idname, **props)
        finally:
            if was_edit:
                call('object.mode_set', mode='EDIT')
    return Item(label, run)


def toggle(label, owner, prop):
    def run(context):
        target = owner(context)
        setattr(target, prop, not getattr(target, prop))
    try:
        checked = bool(getattr(owner(bpy.context), prop))
    except (AttributeError, TypeError):
        checked = None
    return Item(label, run, checked=checked)


def overlay(context):
    return context.space_data.overlay


def shading(context):
    return context.space_data.shading


def sub(label, builder, **kw):
    return Item(label, sub=builder, **kw)


def extra(label, action):
    """Maya command implemented in mesh_extras (no single Blender operator)."""
    return Item(label, c('uv_workbench.mesh_extra', action=action))


def edit_mesh_items(context):
    return [(obj, bmesh.from_edit_mesh(obj.data)) for obj in context.objects_in_mode_unique_data
            if obj.type == 'MESH']


# --------------------------------------------------------------------------- mesh selection helpers

def to_mode(kind, expand=True):
    def run(context):
        call('mesh.select_mode', type=kind, use_expand=expand, use_extend=False)
    return run


def contained(kind):
    def run(context):
        for obj, bm in edit_mesh_items(context):
            verts = {v for v in bm.verts if v.select and not v.hide}
            for e in bm.edges:
                e.select_set(False)
            for f in bm.faces:
                f.select_set(False)
            for v in bm.verts:
                v.select_set(v in verts)
            if kind == 'EDGE':
                for e in bm.edges:
                    e.select_set(not e.hide and all(v in verts for v in e.verts))
            else:
                for f in bm.faces:
                    f.select_set(not f.hide and all(v in verts for v in f.verts))
            bm.select_mode = {kind}
            bm.select_flush_mode()
            bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        context.tool_settings.mesh_select_mode = tuple(k == kind for k in ('VERT', 'EDGE', 'FACE'))
    return run


def perimeter(kind):
    def run(context):
        tools = context.tool_settings
        if not tools.mesh_select_mode[2]:
            call('mesh.select_mode', type='FACE', use_expand=True)
        if kind == 'FACE':
            for obj, bm in edit_mesh_items(context):
                faces = {f for f in bm.faces if f.select and not f.hide}
                border = {f for f in faces if any(o not in faces for e in f.edges for o in e.link_faces)
                          or any(len(e.link_faces) < 2 for e in f.edges)}
                for f in bm.faces:
                    f.select_set(f in border)
                bm.select_flush_mode()
                bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
            return
        call('mesh.region_to_loop')
        if kind == 'VERT':
            call('mesh.select_mode', type='VERT', use_expand=False)
    return run


def along_loop(grow):
    """Grow or shrink an edge selection along its loops (Maya Grow/Shrink Along Loop)."""
    def run(context):
        for obj, bm in edit_mesh_items(context):
            edges = {e for e in bm.edges if e.select and not e.hide}
            if not edges:
                continue

            def nexts(edge, vert):
                if len(vert.link_edges) != 4:
                    return None
                faces = set(edge.link_faces)
                for other in vert.link_edges:
                    if other is not edge and not other.hide and not faces & set(other.link_faces):
                        return other
                return None
            ends = {}
            for e in edges:
                for v in e.verts:
                    n = nexts(e, v)
                    if n is None or n not in edges:
                        ends.setdefault(e, []).append((v, n))
            if grow:
                for e, sides in ends.items():
                    for _, n in sides:
                        if n is not None and not n.hide:
                            n.select_set(True)
            else:
                for e in ends:
                    e.select_set(False)
                for e in edges - set(ends):
                    e.select_set(True)
            bm.select_flush_mode()
            bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    return run


def then(*fns):
    def run(context):
        for fn in fns:
            fn(context)
    return run


def c(idname, invoke=False, **props):
    return lambda context: call(idname, invoke, **props)


def reset_transforms(context):
    was_edit = context.mode == 'EDIT_MESH'
    if was_edit:
        call('object.mode_set', mode='OBJECT')
    try:
        call('object.location_clear')
        call('object.rotation_clear')
        call('object.scale_clear')
    finally:
        if was_edit:
            call('object.mode_set', mode='EDIT')


def to_contiguous_edges(context):
    from . import shelf
    if not context.tool_settings.mesh_select_mode[1]:
        call('mesh.select_mode', type='EDGE', use_expand=True, use_extend=False)
    try:
        shelf.local_shelf_edges(context, 'CONTIGUOUS')
    except ValueError:
        call('mesh.select_edge_loop_multi')


# --------------------------------------------------------------------------- object (RMB) menu

def object_context_items(context, obj, section):
    items = []
    if section in {'TRAVERSAL', 'INPUTS', 'OUTPUTS'}:
        if section != 'OUTPUTS':
            for mod in obj.modifiers:
                items.append(act(mod.name, 'MODIFIER', name=mod.name))
            if obj.constraints:
                items.append(act("Constraints", 'PROPERTIES', 'CONSTRAINT'))
            incoming = sorted(marking.related_inputs(obj), key=lambda o: o.name)
            items += [act(f"Select {o.name}", 'SELECT_RELATION', name=o.name) for o in incoming]
            if incoming:
                items.append(act("Select All Inputs", 'RELATED_IN'))
        if section != 'INPUTS':
            outgoing = sorted(marking.related_outputs(context, obj), key=lambda o: o.name)
            items += [act(f"Select {o.name}", 'SELECT_RELATION', name=o.name) for o in outgoing]
            if outgoing:
                items.append(act("Select All Outputs", 'RELATED_OUT'))
        if section == 'TRAVERSAL':
            if obj.parent:
                items.append(act(f"Parent: {obj.parent.name}", 'SELECT_RELATION', name=obj.parent.name))
            items += [act(f"Child: {child.name}", 'SELECT_RELATION', name=child.name) for child in obj.children]
        items += [DIVIDER, act("Object Relations", 'PROPERTIES', 'OBJECT')]
    elif section == 'PAINT':
        items = [act("Paint Select", 'PAINT', 'SELECTION'), act("3D Paint (Texture Paint)", 'PAINT', 'TEXTURE_PAINT'),
                 act("Sculpt", 'PAINT', 'SCULPT'), act("Paint Vertex Color", 'PAINT', 'VERTEX_PAINT'),
                 act("Paint Weights", 'PAINT', 'WEIGHT_PAINT')]
    elif section == 'METADATA':
        items = [act("Object Custom Properties", 'PROPERTIES', 'OBJECT'), act("Mesh Attributes", 'PROPERTIES', 'DATA')]
        if obj.type == 'MESH':
            items += [act(f"{a.name}  ·  {a.domain.title()}", 'ATTRIBUTE', name=a.name)
                      for a in obj.data.attributes if not a.name.startswith('.')]
    elif section == 'ACTIONS':
        items = [act("Unlock Selection" if obj.hide_select else "Template (Lock Selection)", 'TEMPLATE'),
                 act("Unparent", 'UNPARENT'),
                 act("Bounding Box", 'BOUNDS', checked=obj.display_type == 'BOUNDS'),
                 object_op("Freeze Transformations", 'object.transform_apply', location=True, rotation=True, scale=True),
                 Item("Reset Transformations", reset_transforms),
                 pivot_command("Center Pivot", 'CENTER'),
                 Item("Display Local Axis", lambda c: setattr(obj, 'show_axis', not obj.show_axis),
                      checked=obj.show_axis)]
    elif section == 'UV_SETS':
        layers = obj.data.uv_layers
        items = [act(layer.name, 'ACTIVE_UV', name=layer.name, checked=layer.active) for layer in layers]
        items += [DIVIDER] + [act(label, 'UV_SET', mode=key) for key, label in (
            ('NEW', "Create Empty UV Set"), ('DUPLICATE', "Copy UVs to UV Set"), ('COPY', "Copy UVs"),
            ('PASTE', "Paste UVs"), ('LINK', "Link Material to UV Set"))]
        items += [DIVIDER, act("UV Set Editor", 'PROPERTIES', 'DATA'), act("UV Editor", 'EDITOR', 'UV')]
    elif section == 'COLOR_SETS':
        attrs = obj.data.color_attributes
        items = [act(a.name, 'ACTIVE_COLOR', name=a.name, checked=attrs.active_color == a) for a in attrs]
        items += [DIVIDER, act("Create Empty Color Set", 'COLOR_NEW'), act("Color Set Editor", 'PROPERTIES', 'DATA'),
                  act("Paint Vertex Color", 'PAINT', 'VERTEX_PAINT')]
    elif section == 'TIME':
        items = [sub("Select Clips", Menu(linear=[act("Object Only", 'CLIPS', 'EXACT'),
                                                  act("Include Children", 'CLIPS', 'HIERARCHY'),
                                                  act("Other Objects", 'CLIPS', 'OTHER')])),
                 act("Open NLA Editor", 'EDITOR', 'NLA_EDITOR'), act("Open Dope Sheet", 'EDITOR', 'DOPESHEET')]
    elif section == 'ASSEMBLY':
        items = [act(f"Select {col.name}", 'COLLECTION', name=col.name) for col in obj.users_collection]
        items.append(Item("Collection Actions", lambda c: call('wm.call_menu', name="VIEW3D_MT_object_collection")))
    elif section == 'MATERIALS':
        items = [act(m.name, 'MATERIAL_ASSIGN', name=m.name) for m in bpy.data.materials] or [
            Item("No materials in this file", enabled=False)]
    return items


def object_menu(context, obj):
    radial = {}
    if obj.type == 'MESH':
        radial = {
            'N': act("Edge", 'MODE', 'EDGE'), 'W': act("Vertex", 'MODE', 'VERTEX'), 'S': act("Face", 'MODE', 'FACE'),
            'E': sub("UV", Menu({'E': act("UV", 'MODE', 'UV'), 'S': act("UV Shell", 'MODE', 'SHELL')})),
            'SW': act("Vertex Face", 'MODE', 'CORNER'), 'SE': act("Multi", 'MODE', 'MULTI'),
            'NE': act("Object Mode", 'MODE', 'OBJECT'),
            'NW': sub("Navigate Graph", lambda c: Menu(linear=object_context_items(c, obj, 'TRAVERSAL'))),
        }
    elif obj.mode != 'OBJECT' or context.mode != 'OBJECT':
        radial = {'NE': act("Object Mode", 'MODE', 'OBJECT')}
    tools = context.tool_settings
    similar_option = (lambda c: call('mesh.select_similar', True)) if context.mode == 'EDIT_MESH' else (
        lambda c: call('object.select_grouped', True))
    section = lambda key: (lambda c: Menu(linear=object_context_items(c, obj, key)))
    linear = [
        act(f"{obj.name}...", 'PROPERTIES', 'OBJECT'), DIVIDER,
        act("Select", 'SELECT'), act("Select All", 'ALL'), act("Deselect All", 'DESELECT'),
        act("Select Hierarchy", 'HIERARCHY'), act("Invert Selection", 'INVERT'),
        Item("Isolate Select", c('uv_workbench.isolate')), DIVIDER,
        act("Select Similar", 'SIMILAR', option=similar_option), DIVIDER,
        act("Make Live", 'SNAP', checked=tools.use_snap and 'FACE_PROJECT' in tools.snap_elements), DIVIDER,
        pivot_command("Center Pivot", 'CENTER'), sub("Pivot", pivot_menu),
        toggle("Camera-Based Selection", lambda c: c.scene.uv_workbench, 'camera_based_selection'), DIVIDER,
        sub("DG Traversal", section('TRAVERSAL')), sub("Inputs", section('INPUTS')),
        sub("Outputs", section('OUTPUTS')),
    ]
    if obj.type == 'MESH':
        linear.append(sub("Paint", section('PAINT')))
    linear += [sub("Metadata", section('METADATA')), sub("Actions", section('ACTIONS'))]
    if obj.type == 'MESH':
        linear += [sub("UV Sets", section('UV_SETS')), sub("Color Sets", section('COLOR_SETS'))]
    linear += [sub("Time Editor", section('TIME')), DIVIDER, sub("Scene Assembly", section('ASSEMBLY')), DIVIDER,
               act("Material Attributes...", 'PROPERTIES', 'MATERIAL'), DIVIDER]
    if obj.type == 'MESH':
        linear += [sub("Assign New Material", Menu(linear=[act("Principled BSDF", 'MATERIAL_NEW')])),
                   sub("Assign Existing Material", section('MATERIALS'))]
        if context.mode == 'EDIT_MESH':
            linear += [op("Select Faces with Active Material", 'object.material_slot_select')]
    native = "VIEW3D_MT_edit_mesh_context_menu" if context.mode == 'EDIT_MESH' else "VIEW3D_MT_object_context_menu"
    linear += [DIVIDER, Item("Blender Context Menu", c('wm.call_menu', name=native))]
    return Menu(radial, linear)


def pivot_command(label, action):
    def run(context):
        # In Edit Mode the command records its own undo step (see pivot.set_origins) or only changes tool state.
        if 'CANCELLED' in call('uv_workbench.pivot', action=action):
            skip_undo()
    return Item(label, run)


def pivot_menu(context):
    """Pivot commands: RMB while D is held, and RMB → Pivot.

    The directions follow Maya's Edit Pivot marking menu (buildObjectMenuItemsNow.mel). Maya's Exit (E) and
    Show Orientation Handle (W) have no meaning here (releasing D leaves the mode, Blender's manipulator has no
    such handle): Center Pivot and Bake Pivot take their places."""
    owner = lambda c: c.scene.uv_workbench
    run = pivot_command
    s = owner(context)
    # Radial items have no check box: the state is part of the label.
    switch = lambda label, prop: toggle(("✓ " if getattr(s, prop) else "") + label, owner, prop)
    radial = {'N': switch("Pin Component Pivot", 'pivot_pin'),
              'S': run("Reset Pivot", 'RESET'),
              'NE': switch("Snap Pivot Position", 'pivot_snap_position'),
              'NW': switch("Snap Pivot Orientation", 'pivot_snap_orientation'),
              'SE': run("Reset Pivot Position", 'RESET_POSITION'),
              'SW': run("Reset Pivot Orientation", 'RESET_ORIENTATION'),
              'E': run("Center Pivot", 'CENTER'),
              'W': run("Bake Pivot (Origin to Pivot)", 'BAKE')}
    return Menu(radial, [toggle("D Also Moves the Origin (Edit Mode)", owner, 'pivot_origin')])


def empty_menu(context):
    # buildObjectMenuItemsNow.mel: nothing under the pointer and nothing hilited.
    return Menu({'S': op("Select All", 'object.select_all', action='SELECT'),
                 'N': Item("Complete Tool", c('wm.tool_set_by_id', name='builtin.select_box'))})


# --------------------------------------------------------------------------- Shift+RMB (contextPolyTools*MM)

def polygon_display(kind):
    items = [toggle("Toggle Backface Culling", shading, 'show_backface_culling'), DIVIDER]
    if kind in {'OBJECT', 'EDGE'}:
        items += [toggle("Toggle Sharp Edges", overlay, 'show_edge_sharp'),
                  toggle("Toggle Seams (Texture Borders)", overlay, 'show_edge_seams'), DIVIDER]
    if kind in {'OBJECT', 'FACE'}:
        items += [toggle("Toggle Face Normals", overlay, 'show_face_normals')]
    if kind in {'OBJECT', 'VERTEX'}:
        items += [toggle("Toggle Vertex Normals", overlay, 'show_vertex_normals')]
    if kind in {'OBJECT', 'FACE'}:
        items += [toggle("Toggle Face Centers", overlay, 'show_face_center')]
    items += [toggle("Toggle Component Numbers", overlay, 'show_extra_indices'), DIVIDER,
              Item("Reset Polygon Display", reset_display)]
    return Menu(linear=items)


def reset_display(context):
    o = context.space_data.overlay
    for prop in ('show_face_normals', 'show_vertex_normals', 'show_split_normals', 'show_face_center',
                 'show_extra_indices'):
        setattr(o, prop, False)
    context.space_data.shading.show_backface_culling = False


def soften_harden(object_mode):
    if object_mode:
        return Menu({'SE': op("Harden Edge", 'object.shade_flat'),
                     'E': op("Soften/Harden", 'object.shade_smooth_by_angle', invoke=True),
                     'NE': op("Soften Edge", 'object.shade_smooth')},
                    [toggle("Toggle Soft Edge Display", overlay, 'show_edge_sharp')])
    return Menu({'SE': op("Harden Edge", 'mesh.mark_sharp'),
                 'E': op("Soften/Harden", 'mesh.set_sharpness_by_angle', invoke=True),
                 'NE': op("Soften Edge", 'mesh.mark_sharp', clear=True)},
                [toggle("Toggle Soft Edge Display", overlay, 'show_edge_sharp')])


def circularize():
    return op("Circularize Components", 'transform.tosphere', invoke=True)


def object_tools(context):
    return Menu({
        'S': model("Extrude", 'EXTRUDE'),
        'SW': tool("Insert Edge Loop Tool", 'builtin.loop_cut'),
        'E': tool("Append to Polygon Tool", 'builtin.poly_build'),
        'NE': edit_op("Fill Holes", 'mesh.fill_holes', select_all=True, sides=0),
        'N': model("Target Weld Tool", 'TARGET_WELD'),
        'W': model("Multi-Cut", 'MULTI_CUT'),
        'NW': act("Sculpt Tool", 'PAINT', 'SCULPT'),
        'SE': sub("Soften/Harden Edges", soften_harden(True)),
    }, [
        edit_op("Offset Edge Loop Tool", 'mesh.offset_edge_loops_slide', invoke=True),
        model("Smooth", 'SMOOTH'), poly("Unsmooth", 'UNSUBDIVIDE'), poly("Subdiv Proxy", 'SUBSURF'),
        edit_op("Crease Tool", 'transform.edge_crease', invoke=True), DIVIDER,
        extra("Project Curve on Mesh", 'PROJECT_CURVE'),
        edit_op("Split Mesh with Projected Curve", 'mesh.knife_project'), DIVIDER,
        poly("Mirror", 'MIRROR'), DIVIDER,
        poly("Triangulate", 'TRIANGULATE'), poly("Quadrangulate", 'QUADRANGULATE'), poly("Reduce", 'DECIMATE'),
        poly("Remesh", 'REMESH'), poly("Retopologize", 'RETOPOLOGY'), DIVIDER,
        model("Separate", 'SEPARATE'), model("Combine", 'COMBINE'),
        Item("Merge Shells (remove inner faces, weld)", c('uv_workbench.shelf_action', action='MERGE_SHELLS')),
        sub("Booleans", Menu(linear=[
            Item("Union", c('uv_workbench.model', action='BOOLEAN', operation='UNION')),
            Item("Difference (A - B)", c('uv_workbench.model', action='BOOLEAN', operation='DIFFERENCE')),
            Item("Intersection", c('uv_workbench.model', action='BOOLEAN', operation='INTERSECT')), DIVIDER,
            extra("Slice", 'SLICE'), extra("Hole Punch", 'HOLE_PUNCH'), extra("Cut Out", 'CUT_OUT')])), DIVIDER,
        edit_op("Cleanup...", 'mesh.delete_loose', select_all=True), tool("Connect Tool", 'builtin.loop_cut'),
        model("Quad Draw Tool", 'QUAD_DRAW'), DIVIDER,
        sub("Mapping", mapping_3d),
        sub("Polygon Display", polygon_display('OBJECT')),
    ])


def face_tools(context):
    return Menu({
        'N': op("Merge Faces To Center", 'mesh.merge', type='CENTER'),
        'S': model("Extrude Face", 'EXTRUDE'),
        'SW': tool("Wedge Face", 'builtin.spin'),
        'NE': op("Poke Face", 'mesh.poke'),
        'E': model("Bevel Face", 'BEVEL'),
        'SE': sub("Face Normals", Menu({
            'S': toggle("Toggle Face Normal Display", overlay, 'show_face_normals'),
            'NE': Item("Reverse Propagate", then(c('mesh.select_linked'), c('mesh.flip_normals'))),
            'SE': op("Conform Normals", 'mesh.normals_make_consistent', inside=False),
            'E': op("Reverse Normals", 'mesh.flip_normals')})),
        'W': model("Multi-Cut", 'MULTI_CUT'),
        'NW': tool("Paint Select Faces", 'builtin.select_circle'),
    }, [
        model("Smart Extrude", 'SMART_EXTRUDE'), model("Smooth Faces", 'SMOOTH'),
        extra("Assign Invisible Faces", 'INVISIBLE'),
        op("Add Divisions To Faces", 'mesh.subdivide', invoke=True), circularize(),
        model("Connect Components", 'CONNECT'), op("Detach Components", 'mesh.split'),
        op("Triangulate Faces", 'mesh.quads_convert_to_tris'), op("Quadrangulate Faces", 'mesh.tris_convert_to_quads'),
        op("Reduce Faces", 'mesh.decimate', invoke=True), op("Bridge Faces", 'mesh.bridge_edge_loops'), DIVIDER,
        op("Mirror", 'mesh.symmetrize', invoke=True), op("Extract Faces", 'mesh.separate', type='SELECTED'),
        op("Duplicate Face", 'mesh.duplicate_move', invoke=True),
        op("Transform Component", 'transform.translate', invoke=True),
        tool("Connect Tool", 'builtin.loop_cut'), model("Target Weld Tool", 'TARGET_WELD'), DIVIDER,
        sub("Mapping", mapping_3d), sub("UV Groups", uv_groups_menu),
        sub("Polygon Display", polygon_display('FACE')),
    ])


def edge_tools(context):
    return Menu({
        'S': model("Extrude Edge", 'EXTRUDE'),
        'SW': op("Delete Edge", 'mesh.dissolve_edges'),
        'E': model("Bevel Edge", 'BEVEL'),
        'SE': sub("Soften/Harden Edges", soften_harden(False)),
        'N': sub("Merge/Collapse Edges", Menu({
            'NE': op("Merge Border Edges", 'mesh.remove_doubles'),
            'S': model("Target Weld Tool", 'TARGET_WELD'),
            'NW': extra("Merge Edge Tool", 'MERGE_EDGES'),
            'E': op("Collapse Edge", 'mesh.edge_collapse')},
            [op("Merge Edges To Center", 'mesh.merge', type='CENTER')])),
        'NE': sub("Flip/Spin Edge", Menu({
            'N': op("Flip Triangle Edge", 'mesh.edge_rotate', use_ccw=False),
            'E': op("Spin Forward", 'mesh.edge_rotate', use_ccw=False),
            'W': op("Spin Backward", 'mesh.edge_rotate', use_ccw=True)})),
        'W': model("Multi-Cut", 'MULTI_CUT'),
        'NW': tool("Paint Select Edges", 'builtin.select_circle'),
    }, [
        op("Crease Tool", 'transform.edge_crease', invoke=True), extra("Duplicate Edges", 'DUPLICATE_EDGES'),
        op("Offset Edge Loop Tool", 'mesh.offset_edge_loops_slide', invoke=True),
        tool("Insert Edge Loop Tool", 'builtin.loop_cut'), op("Slide Edge Tool", 'transform.edge_slide', invoke=True),
        circularize(), extra("Edit Edge Flow", 'EDGE_FLOW'), DIVIDER,
        op("Add Divisions To Edge", 'mesh.subdivide', invoke=True), op("Bridge", 'mesh.bridge_edge_loops'),
        op("Fill Hole", 'mesh.fill_holes', sides=0), DIVIDER,
        model("Connect Components", 'CONNECT'), op("Detach Components", 'mesh.edge_split', type='EDGE'),
        op("Transform Component", 'transform.translate', invoke=True), tool("Connect Tool", 'builtin.loop_cut'), DIVIDER,
        # UV cut and sew on the edges selected in the viewport (Maya: Cut UVs / Sew UVs on edge components).
        uv("Cut UVs", 'CUT'), uv("Sew UVs", 'SEW'), uv("Move and Sew UVs", 'STITCH'),
        uv_tool("3D Cut and Sew UV Tool", 'CUT'), DIVIDER,
        sub("Mapping", mapping_3d),
        sub("Polygon Display", polygon_display('EDGE')),
    ])


def vertex_tools(context):
    return Menu({
        'S': model("Extrude Vertex", 'EXTRUDE'),
        'E': model("Chamfer Vertex", 'BEVEL'),
        'SW': op("Delete Vertex", 'mesh.dissolve_verts'),
        'SE': sub("Vertex Normals", Menu({
            'S': toggle("Toggle Vertex Normal Display", overlay, 'show_vertex_normals'),
            'NE': op("Average Normals", 'mesh.average_normals', average_type='CUSTOM_NORMAL'),
            'E': op("Vertex Normal Edit Tool", 'transform.rotate_normal', invoke=True),
            'SE': op("Set Normals to Face", 'mesh.set_normals_from_faces')})),
        'N': sub("Merge Vertices", Menu({
            'NE': op("Merge Vertices", 'mesh.remove_doubles'),
            'N': op("Merge Vertices To Center", 'mesh.merge', type='CENTER'),
            'S': model("Target Weld Tool", 'TARGET_WELD')})),
        'NE': op("Average Vertices", 'mesh.vertices_smooth'),
        'W': model("Multi-Cut", 'MULTI_CUT'),
        'NW': tool("Paint Select Vertices", 'builtin.select_circle'),
    }, [
        op("Crease Tool", 'transform.vert_crease', invoke=True),
        model("Connect Components", 'CONNECT'), op("Detach Components", 'mesh.edge_split', type='VERT'),
        op("Transform Component", 'transform.translate', invoke=True), tool("Connect Tool", 'builtin.loop_cut'), DIVIDER,
        circularize(), extra("Reorder Vertices", 'REORDER'), extra("Transfer Vertex Order", 'TRANSFER_ORDER'),
        Item("Apply Color", c('uv_workbench.apply_color', True)), DIVIDER,
        sub("Mapping", mapping_3d),
        sub("Polygon Display", polygon_display('VERTEX')),
    ])


def mapping_3d(_context):
    def projection(label, action, options=True):
        return Item(label, run=lambda c: call('uv_workbench.command', action=action),
                    option=(lambda c: call('uv_workbench.command', True, action=action, options=True))
                    if options else None)

    return Menu(linear=[
        projection("Planar Map X", 'PLANAR_X', False),
        projection("Planar Map Y", 'PLANAR_Y', False),
        projection("Planar Map Z", 'PLANAR_Z', False),
        projection("Planar Map", 'PLANAR'), DIVIDER,
        projection("Cylindrical Map", 'CYLINDER'), projection("Spherical Map", 'SPHERE'), DIVIDER,
        projection("Automatic Map", 'AUTOMATIC'),
        projection("Camera-Based Map", 'CAMERA'), projection("Normal-Based Map", 'NORMAL'), DIVIDER,
        projection("Best Plane", 'BEST_PLANE'), projection("Contour Stretch", 'CONTOUR'),
    ])


def mapping_radial(_context):
    # contextPolyToolsUVMappingMM.mel
    def projection(label, action):
        return Item(label, run=lambda c: call('uv_workbench.command', action=action),
                    option=(lambda c: call('uv_workbench.command', True, action=action, options=True))
                    if action in command.ACTION_OPTIONS else None)
    return Menu({'N': projection("Planar", 'PLANAR'), 'NE': projection("Normal-Based", 'NORMAL'),
                 'E': projection("Camera-Based", 'CAMERA'), 'SE': projection("Cylindrical", 'CYLINDER'),
                 'S': projection("Best Plane", 'BEST_PLANE'), 'SW': projection("Spherical", 'SPHERE'),
                 'W': projection("Contour Stretch", 'CONTOUR'), 'NW': projection("Automatic", 'AUTOMATIC')},
                [projection("Planar Map X", 'PLANAR_X'), projection("Planar Map Y", 'PLANAR_Y'),
                 projection("Planar Map Z", 'PLANAR_Z')])


def uv_3d_tail():
    return [DIVIDER, toggle("Texture Borders", overlay, 'show_edge_seams'), DIVIDER,
            act("UV Editor", 'EDITOR', 'UV'), act("UV Set Editor", 'PROPERTIES', 'DATA')]


def uv_tools_3d(context):
    return Menu({
        'N': sub("Mapping", mapping_radial), 'NE': uv_tool("3D Grab UV Tool", 'GRAB'),
        'E': uv("Sew UVs", 'SEW'), 'SE': uv("Create UV Shell", 'SHELL'),
        'S': uv_native("Merge UVs", 'remove_doubles'), 'SW': extra("Delete UVs", 'DELETE_UVS'), 'W': uv("Cut UVs", 'CUT'),
        'NW': uv_tool("3D Cut and Sew UV Tool", 'CUT'),
    }, [uv("Auto Seams", 'AUTO_SEAMS'), uv("Rectify", 'RECTIFY'), sub("UV Groups", uv_groups_menu)] + uv_3d_tail())


def shell_tools_3d(context):
    return Menu({
        'N': sub("Mapping", mapping_radial), 'NE': uv_tool("3D Grab UV Tool", 'GRAB'),
        'E': uv("Optimize", 'OPTIMIZE'), 'SE': uv("Flip", 'FLIP'), 'S': uv("Auto Seams", 'AUTO_SEAMS'),
        'SW': uv("Layout", 'LAYOUT'), 'W': uv("Unfold", 'UNFOLD'), 'NW': uv_tool("3D Cut and Sew UV Tool", 'CUT'),
    }, [uv("Rectify", 'RECTIFY'), sub("UV Groups", uv_groups_menu)] + uv_3d_tail())


def create_tools(context):
    # contextPolyToolsDefaultMM.mel
    def prim(label, name, **props):
        return Item(label, c(f'mesh.primitive_{name}_add', True, **props))
    return Menu({
        'N': tool("Create Polygon Tool", 'builtin.poly_build'),
        'NE': prim("Disc", 'circle', fill_type='NGON'), 'E': prim("Sphere", 'uv_sphere'),
        'SE': prim("Torus", 'torus'), 'S': prim("Cube", 'cube'), 'SW': prim("Cone", 'cone'),
        'W': prim("Cylinder", 'cylinder'), 'NW': prim("Plane", 'plane'),
    }, [prim("Platonic Solid", 'ico_sphere', subdivisions=1), prim("Pyramid", 'cone', vertices=4),
        prim("Prism", 'cylinder', vertices=3)] + [
        Item(label, c('uv_workbench.primitive', kind=kind)) for kind, label in (
            ('PIPE', "Pipe"), ('HELIX', "Helix"), ('GEAR', "Gear"), ('SOCCER', "Soccer Ball"),
            ('SUPER_ELLIPSE', "Super Ellipse"), ('TYPE', "Type"))] + [
        Item("SVG", import_svg), prim("Grid", 'grid'), prim("Monkey", 'monkey'), DIVIDER,
        Item("More Primitives", c('wm.call_menu', name="VIEW3D_MT_mesh_add"))])


def import_svg(context):
    # Maya SVG: polygons from an SVG file. Blender imports the curves; convert them with Object → Convert.
    try:
        return call('import_curve.svg', True)
    except (AttributeError, RuntimeError):  # the SVG importer add-on is off
        return call('wm.grease_pencil_import_svg', True)


def component_kind(context):
    """contextPolyToolsMM.mel: choose the Shift+RMB menu from the current selection."""
    if context.mode != 'EDIT_MESH':
        return 'OBJECT' if any(o.type == 'MESH' for o in context.selected_objects) else 'DEFAULT'
    s = context.scene.uv_workbench
    objs = [o for o in context.objects_in_mode_unique_data if o.type == 'MESH']
    verts = sum(o.data.total_vert_sel for o in objs)
    edges = sum(o.data.total_edge_sel for o in objs)
    faces = sum(o.data.total_face_sel for o in objs)
    if not verts:
        return 'DEFAULT'
    if viewport_shells.enabled(context):
        return 'SHELL' if faces else 'DEFAULT'
    if s.marking_component in {'UV', 'CORNER'}:
        return 'UV'
    vertex, edge, face = context.tool_settings.mesh_select_mode
    if vertex:
        return 'VERTEX'
    if face and faces:
        return 'FACE'
    if edge and edges:
        return 'EDGE'
    return 'VERTEX'


TOOL_MENUS = {'OBJECT': object_tools, 'FACE': face_tools, 'EDGE': edge_tools, 'VERTEX': vertex_tools,
              'UV': uv_tools_3d, 'SHELL': shell_tools_3d, 'DEFAULT': create_tools}


# --------------------------------------------------------------------------- Ctrl+RMB (polyConvertMM.mel)

def convert_3d(context):
    to_uv = act("To UVs", 'CONVERT', 'UV')
    return Menu({
        'N': sub("To Edges", Menu({'N': Item("To Edges", to_mode('EDGE')),
                                   'S': Item("To Contained Edges", contained('EDGE')),
                                   'NW': Item("To Contiguous Edges", to_contiguous_edges),
                                   'NE': Item("To Edge Perimeter", perimeter('EDGE'))})),
        'NW': sub("Shrink Selection", Menu({'NW': op("Shrink", 'mesh.select_less'),
                                            'N': Item("Shrink Selection Along Loop", along_loop(False))})),
        'E': sub("To UVs", Menu({'E': to_uv, 'NE': Item("To UV Perimeter", then(
            c('uv_workbench.marking_action', action='CONVERT', mode='UV'),
            in_uv_editor(c('uv_workbench.mode', mode='VERTEX', variant='PERIMETER', convert=1))))})),
        'SE': sub("Edge Loop Utilities", Menu({
            'SE': op("To Edge Loop", 'mesh.select_edge_loop_multi'),
            'S': Item("To Edge Loop and Delete", then(c('mesh.select_edge_loop_multi'), c('mesh.dissolve_edges'))),
            'SW': Item("To Edge Loop and Duplicate", then(c('mesh.select_edge_loop_multi'),
                                                         c('mesh.duplicate_move', True)))})),
        'SW': sub("Edge Ring Utilities", Menu({
            'SW': op("To Edge Ring", 'mesh.select_edge_ring_multi'),
            'SE': Item("To Edge Ring and Split", then(c('mesh.select_edge_ring_multi'),
                                                      c('mesh.subdivide_edgering', number_cuts=1))),
            'S': Item("To Edge Ring and Collapse", then(c('mesh.select_edge_ring_multi'),
                                                        c('mesh.edge_collapse')))})),
        'S': sub("To Faces", Menu({'S': Item("To Faces", to_mode('FACE')),
                                   'N': Item("To Contained Faces", contained('FACE')),
                                   'SE': Item("To Face Perimeter", perimeter('FACE'))})),
        'W': sub("To Vertices", Menu({'W': Item("To Vertices", to_mode('VERT')),
                                      'NW': Item("To Vertex Perimeter", perimeter('VERT'))})),
        'NE': sub("Grow Selection", Menu({'NE': op("Grow", 'mesh.select_more'),
                                          'N': Item("Grow Along Loop", along_loop(True))})),
    }, [
        Item("Select Between", selection_path.between_selected),
        op("To Face Path", 'mesh.shortest_path_select', use_face_step=True),
        act("To UV Shell", 'CONVERT', 'SHELL'),
        op("To Shell", 'mesh.select_linked', delimit=set()),
        Item("To Shell Border", then(c('mesh.select_linked', delimit=set()), c('mesh.region_to_loop'))), DIVIDER,
        Item("Select Border Edge Tool", c('mesh.select_non_manifold', extend=False, use_wire=False, use_boundary=True,
                                          use_multi_face=False, use_non_contiguous=False, use_verts=False)), DIVIDER,
        op("Selection Boundary", 'mesh.region_to_loop'),
        Item("Selection Constraints...", c('wm.call_menu', name="VIEW3D_MT_select_edit_mesh")),
    ])


# --------------------------------------------------------------------------- UV Editor

def uv_create_items():
    return [uv(label, key) for key, label in (
        ('AUTOMATIC', "Automatic"), ('BEST_PLANE', "Best Plane"), ('CAMERA', "Camera-Based"),
        ('CONTOUR', "Contour Stretch"), ('CYLINDER', "Cylindrical"), ('NORMAL', "Normal-Based"),
        ('PLANAR', "Planar"), ('SPHERE', "Spherical"))]


def uv_select_items():
    return [uv("Select All", 'ALL'), uv("Clear Selection", 'CLEAR'), uv("Inverse Selection", 'INVERSE'), DIVIDER,
            uv("Grow Selection", 'GROW'), uv("Grow Along Loop", 'GROW_LOOP'), uv("Shrink Selection", 'SHRINK'),
            uv("Shrink Along Loop", 'SHRINK_LOOP'), DIVIDER,
            uv("Select Back-Facing", 'BACK'), uv("Select Front-Facing", 'FRONT'), uv("Select Overlapping", 'OVERLAP'),
            uv("Select Non-Overlapping", 'NON_OVERLAP'), uv("Select Texture Borders", 'BORDER'),
            uv("Select Unmapped Faces", 'UNMAPPED'), DIVIDER,
            uv("Select Similar Shells", 'SELECT_SIMILAR'), uv("Select Flat Region", 'SELECT_FLAT')]


def uv_cut_items():
    return [uv("Auto Seams", 'AUTO_SEAMS'), DIVIDER, uv("Cut", 'CUT'), uv("Create UV Shell", 'SHELL'),
            uv("Create UV Shell (Grid)", 'SHELL_GRID'), uv("Sew", 'SEW'), uv("Move and Sew", 'STITCH'),
            uv("Stitch Together", 'STITCH'), uv_native("Merge UVs", 'remove_doubles'), DIVIDER,
            uv_tool("Cut Tool", 'CUT'), uv_tool("Sew Tool", 'SEW')]


def uv_modify_items():
    return [sub("Align", align_menu(False)), uv("Flip", 'FLIP'), sub("Rotate", rotate_menu()),
            uv("Normalize", 'NORMALIZE'), uv("Unitize", 'UNITIZE'), uv("Cycle", 'CYCLE'), uv("Symmetrize", 'SYMMETRIZE'),
            DIVIDER, uv("Optimize", 'OPTIMIZE'), uv("Unfold", 'UNFOLD'),
            uv("Unfold Along U", 'UNFOLD_ALONG', settings={'unfold_axis': 'U'}),
            uv("Unfold Along V", 'UNFOLD_ALONG', settings={'unfold_axis': 'V'}),
            uv("Straighten UVs", 'STRAIGHTEN'), uv("Straighten Border", 'STRAIGHTEN_BORDER'),
            uv("Straighten Shell", 'STRAIGHTEN_SHELL'), DIVIDER,
            uv("Layout", 'LAYOUT'), uv("Distribute", 'DISTRIBUTE'), uv("Match Grid", 'GRID'), uv("Match UVs", 'MATCH'),
            uv("Snap Together", 'SNAP_TOGETHER'), uv("Snap and Stack", 'SNAP_STACK'), DIVIDER,
            uv("Gather Shells", 'GATHER'), uv("Orient Shells", 'ORIENT'), uv("Orient to Edges", 'ORIENT_EDGE'),
            uv("Randomize Shells", 'RANDOM'), uv("Stack Shells", 'STACK'), uv("Stack and Orient", 'STACK_ORIENT'),
            uv("Stack Similar", 'STACK_SIMILAR'), uv("Unstack Shells", 'UNSTACK')]


def uv_tool_items():
    return [uv_tool("Cut Tool", 'CUT'), uv_tool("Sew Tool", 'SEW'), DIVIDER, uv_tool("Optimize Tool", 'OPTIMIZE'),
            uv_tool("Unfold Tool", 'UNFOLD'), DIVIDER, uv_tool("Grab Tool", 'GRAB'), uv_tool("Lattice Tool", 'LATTICE'),
            uv_tool("Pin Tool", 'PIN'), uv_tool("Pinch Tool", 'PINCH'), uv_tool("Smear Tool", 'SMEAR'),
            uv_tool("Symmetrize Tool", 'MIRROR')]


def uv_view_items(context):
    space = context.space_data
    uv_editor = space.uv_editor if space and space.type == 'IMAGE_EDITOR' else None
    items = [op("Frame Selection", 'image.view_selected'), op("Frame All", 'image.view_all'),
             Item("Isolate Select", c('uv_workbench.isolate')), DIVIDER]
    if uv_editor:
        items += [toggle("Shaded", lambda c: c.space_data.uv_editor, 'show_faces'),
                  toggle("Distortion", lambda c: c.space_data.uv_editor, 'show_stretch'),
                  toggle("Grid", lambda c: c.space_data.uv_editor, 'show_grid_over_image')]
    return items


def uv_set_items(context):
    obj = context.edit_object
    items = []
    if obj and obj.type == 'MESH':
        items = [act(layer.name, 'ACTIVE_UV', name=layer.name, checked=layer.active) for layer in obj.data.uv_layers]
        items.append(DIVIDER)
    items += [Item(label, c('uv_workbench.uv_set', True, action=key)) for key, label in (
        ('NEW', "Create Empty UV Set"), ('DUPLICATE', "Copy UVs to UV Set"), ('COPY', "Copy UVs"),
        ('PASTE', "Paste UVs"), ('DELETE', "Delete UV Set"), ('PROPAGATE', "Propagate UVs"),
        ('LINK', "Link Material"), ('TEXTURE', "Auto-load Texture"))]
    items += [DIVIDER, op("UV Snapshot...", 'uv.export_layout', invoke=True)]
    return items


ANCHOR_DIRS = {'SW': 0, 'S': 1, 'SE': 2, 'W': 3, 'E': 5, 'NW': 6, 'N': 7, 'NE': 8}
_UV_POINT = [0.0, 0.0]


def anchor_menu(context):
    """Anchor Point: the gesture direction is the bounding-box point of the selection."""
    s = context.scene.uv_workbench

    def label(index):
        return ("● " if s.pivot_anchor == index else "") + command.ANCHOR_NAMES[index]
    return Menu({key: uv(label(index), 'PIVOT', index, option=False) for key, index in ANCHOR_DIRS.items()},
                [uv(label(4), 'PIVOT', 4, option=False),
                 uv("Anchor + Origin to Selection Center", 'CENTER_ALL', option=False),
                 DIVIDER, uv("Reset Anchor (Median)", 'PIVOT_RESET')])


def move_to_origin_menu(context):
    # 'ANCHOR_TO_ORIGIN' takes anchor index + 1; 0 keeps the current anchor.
    return Menu({key: uv(f"{command.ANCHOR_NAMES[index]} → Origin", 'ANCHOR_TO_ORIGIN', index + 1, option=False)
                 for key, index in ANCHOR_DIRS.items()},
                [uv("Center → Origin", 'ANCHOR_TO_ORIGIN', 5, option=False),
                 uv("Current Anchor → Origin", 'ANCHOR_TO_ORIGIN', 0, option=False)])


def origin_menu(context):
    s = context.scene.uv_workbench
    u, v = _UV_POINT
    return Menu({
        'N': uv("Set Origin Here", 'ORIGIN_SET', option=False, x=u, y=v),
        'W': uv("Origin to Anchor", 'ORIGIN_ANCHOR', option=False),
        'E': sub("Move to Origin", move_to_origin_menu),
        'S': uv("Rotate/Scale around Origin", 'CURSOR_TO_ORIGIN', option=False),
        'NE': uv("Origin to 2D Cursor", 'ORIGIN_CURSOR', option=False),
        'SW': uv("Origin to 0, 0", 'ORIGIN_SET', option=False, x=0.0, y=0.0),
        'SE': uv("Origin to Tile Center", 'ORIGIN_SET', option=False, x=0.5, y=0.5),
        'NW': uv("Origin to Selection Center", 'ORIGIN_CENTER', option=False),
    }, [uv("Anchor + Origin to Selection Center", 'CENTER_ALL', option=False), DIVIDER, Item(f"Origin  {s.origin_uv[0]:.4f}, {s.origin_uv[1]:.4f}", enabled=False),
        toggle("Show Origin", lambda c: c.scene.uv_workbench, 'show_origin')])


def uv_groups_menu(context):
    """UV groups (uv_groups.py): send the selection to a region of the trim sheet."""
    groups = context.scene.uv_workbench.uv_groups

    def command_item(label, action, index=-1):
        return Item(label, in_uv_editor(lambda c: call('uv_workbench.uv_group', action=action, group=index)))
    if not len(groups):
        return Menu(linear=[Item("No UV groups yet: UV Editor → N → UV Groups", enabled=False),
                            command_item("New UV Group", 'ADD')])
    listed = lambda action: Menu(linear=[command_item(group.name, action, index) for index, group in enumerate(groups)])
    in_uv = bool(context.area and context.area.ui_type == 'UV')
    edit_items = ([DIVIDER,
                   Item("Edit Regions (Arrows)", lambda c: call('uv_workbench.uv_group_edit', True)),
                   Item("Draw New Region", lambda c: call('uv_workbench.uv_group_draw', True, replace=False))]
                  if in_uv else [])
    return Menu(linear=[command_item(f"→ {group.name}", 'UNFOLD', index) for index, group in enumerate(groups)] + [
        DIVIDER, command_item("Auto Group (Best Proportions)", 'AUTO'),
        sub("Fit Without Unfolding", listed('FIT')),
        sub("Stack in Group", listed('STACK')),
        sub("Layout X in Group (Overlap)", listed('SPREAD_U')),
        sub("Layout Y in Group (Overlap)", listed('SPREAD_V')),
        sub("Layout XY in Group (Overlap)", listed('SPREAD_UV')),
        sub("Assign Without Moving", listed('ASSIGN')),
        sub("Select Shells of", listed('SELECT')), DIVIDER,
        command_item("Lay Out All Groups", 'PACK_ALL'), command_item("Remove from Groups", 'UNASSIGN')] + edit_items)


def uv_main(context):
    # texturePanelMenus.mel textureWindowCreatePopupRadialMenu: S Face, N Edge, E UV, W Vertex, NW UV Shell;
    # the linear part is the popup version of the UV Editor menu bar.
    return Menu({'S': mode("Face", 'FACE'), 'N': mode("Edge", 'EDGE'), 'E': mode("UV", 'VERTEX'),
                 'W': mode("Vertex", 'MESH_VERTEX'), 'NW': mode("UV Shell", 'ISLAND')}, [
        sub("Create", lambda c: Menu(linear=uv_create_items())),
        sub("Select", lambda c: Menu(linear=uv_select_items())),
        sub("Cut/Sew", lambda c: Menu(linear=uv_cut_items())),
        sub("Modify", lambda c: Menu(linear=uv_modify_items())),
        sub("Tools", lambda c: Menu(linear=uv_tool_items())),
        sub("View", lambda c: Menu(linear=uv_view_items(c))),
        sub("Image", lambda c: Menu(linear=[uv("Checker Map", 'CHECKER'),
                                            op("Open Image...", 'image.open', invoke=True),
                                            op("Reload Image", 'image.reload')])),
        sub("UV Sets", lambda c: Menu(linear=uv_set_items(c))),
        DIVIDER,
        sub("UV Groups", uv_groups_menu),
        sub("Anchor Point", anchor_menu),
        sub("Origin", origin_menu),
        DIVIDER,
        Item("Blender Context Menu", c('wm.call_menu', name="IMAGE_MT_uvs_context_menu")),
    ])


def align_menu(shells):
    # createAlignPopupSubMenu
    return Menu({'NE': uv("Max V", 'ALIGN', 5), 'E': uv("Center V", 'ALIGN', 4), 'SE': uv("Min V", 'ALIGN', 3),
                 'S': uv("Linear Align", 'LINEAR'), 'SW': uv("Min U", 'ALIGN', 0), 'W': uv("Center U", 'ALIGN', 1),
                 'NW': uv("Max U", 'ALIGN', 2)})


def rotate_menu():
    return Menu({'E': uv("Rotate Clockwise", 'ROTATE', -1), 'W': uv("Rotate Counterclockwise", 'ROTATE', 1)})


def layout_menu(context=None):
    radial = {'SW': uv("Layout UV", 'LAYOUT'), 'W': uv("Layout Along U", 'LAYOUT_ALONG', settings={'layout_axis': 'U'}),
              'NW': uv("Layout Along V", 'LAYOUT_ALONG', settings={'layout_axis': 'V'})}
    linear = []
    groups = context.scene.uv_workbench.uv_groups if context and getattr(context.scene, "uv_workbench", None) else ()
    if len(groups):
        idx = max(0, min(context.scene.uv_workbench.uv_group_index, len(groups) - 1))
        name = groups[idx].name
        def g_item(label, action):
            return Item(label, in_uv_editor(lambda c: call('uv_workbench.uv_group', action=action, group=idx)))
        radial['S'] = g_item(f"Stack in {name}", 'STACK')
        radial['E'] = g_item(f"Layout X ({name})", 'SPREAD_U')
        radial['N'] = g_item(f"Layout Y ({name})", 'SPREAD_V')
        radial['NE'] = g_item(f"Layout XY ({name})", 'SPREAD_UV')
        linear = [
            Item("Lay Out All Groups", in_uv_editor(lambda c: call('uv_workbench.uv_group', action='PACK_ALL'))),
        ]
    return Menu(radial, linear)


def unfold_menu(context=None):
    radial = {'W': uv("Unfold", 'UNFOLD'), 'NW': uv("Unfold Along U", 'UNFOLD_ALONG', settings={'unfold_axis': 'U'}),
              'SW': uv("Unfold Along V", 'UNFOLD_ALONG', settings={'unfold_axis': 'V'})}
    linear = [uv("Rectify", 'RECTIFY'), uv("Straighten Edges and Unfold", 'STRAIGHTEN_UNFOLD'),
              uv("Straighten Horizontal and Unfold", 'STRAIGHTEN_UNFOLD', 1),
              uv("Straighten Vertical and Unfold", 'STRAIGHTEN_UNFOLD', 2)]
    groups = context.scene.uv_workbench.uv_groups if context and getattr(context.scene, "uv_workbench", None) else ()
    if len(groups):
        idx = max(0, min(context.scene.uv_workbench.uv_group_index, len(groups) - 1))
        active = groups[idx]
        radial['N'] = Item(f"Unfold → {active.name}",
                           in_uv_editor(lambda c: call('uv_workbench.uv_group', action='UNFOLD', group=idx)))
        if len(groups) > 1:
            linear.append(DIVIDER)
            linear.append(sub("Unfold to Group", Menu(linear=[
                Item(f"→ {g.name}", in_uv_editor(
                    (lambda i: lambda c: call('uv_workbench.uv_group', action='UNFOLD', group=i))(i)))
                for i, g in enumerate(groups)
            ])))
    return Menu(radial, linear)


def mapping_uv():
    return Menu({'N': uv("Planar Mapping", 'PLANAR'), 'NE': uv("Normal-Based Mapping", 'NORMAL'),
                 'NW': uv("Automatic Mapping", 'AUTOMATIC')})


def uv_tools(context):
    """texturePanelCreatePopupContextMenu.mel, chosen by the component mask."""
    mask = selection_mode(context)
    s = context.scene.uv_workbench
    if mask == 'VERTEX':
        radial = {'N': sub("Snap", Menu({'NE': uv("Snap Together", 'SNAP_TOGETHER'), 'SE': uv("Match UVs", 'MATCH'),
                                         'SW': uv("Match Grid", 'GRID'), 'NW': uv("Snap and Stack", 'SNAP_STACK')})),
                  'NE': sub("Straighten", Menu({'N': uv("Straighten UVs", 'STRAIGHTEN'),
                                                'NE': uv("Straighten Border", 'STRAIGHTEN_BORDER'),
                                                'NW': uv("Straighten Shell", 'STRAIGHTEN_SHELL')})),
                  'E': uv("Optimize", 'OPTIMIZE'), 'SE': sub("Align UVs", align_menu(False)),
                  'S': sub("Rotate UVs", rotate_menu()), 'SW': sub("Layout", layout_menu(context)),
                  'W': sub("Unfold", unfold_menu(context)), 'NW': uv("Normalize", 'NORMALIZE')}
        linear = [uv("Distribute", 'DISTRIBUTE'), uv("Flip", 'FLIP'), uv("Map UV Border", 'MAP_BORDER'),
                  uv("Symmetrize", 'SYMMETRIZE'),
                  uv("Unitize", 'UNITIZE'), DIVIDER, uv("Auto Seams", 'AUTO_SEAMS'), DIVIDER,
                  uv("Create UV Shell", 'SHELL'), DIVIDER, uv("Cut UVs", 'CUT'), uv("Delete UVs", 'DELETE_UVS'),
                  uv_native("Merge UVs", 'remove_doubles'),
                  uv("Sew UVs", 'SEW'), DIVIDER,
                  uv("Measure Pixel Distance", 'MEASURE', settings={'measure_mode': 'PIXEL'}), DIVIDER]
    elif mask == 'ISLAND':
        radial = {'N': sub("Mapping", mapping_uv()),
                  'NE': uv("Flip Along V", 'FLIP', settings={'flip_u': False, 'flip_v': True}, option=False),
                  'E': uv("Optimize", 'OPTIMIZE'), 'SE': sub("Align Shells", align_menu(True)),
                  'S': sub("Rotate Shell", rotate_menu()), 'SW': sub("Layout", layout_menu(context)),
                  'W': sub("Unfold", unfold_menu(context)),
                  'NW': uv("Flip Along U", 'FLIP', settings={'flip_u': True, 'flip_v': False}, option=False)}
        linear = [uv("Auto Seams", 'AUTO_SEAMS'), DIVIDER, uv("Match Grid", 'GRID'), uv("Match UVs", 'MATCH'),
                  uv("Normalize", 'NORMALIZE'), uv("Straighten Border", 'STRAIGHTEN_BORDER'),
                  uv("Straighten UVs", 'STRAIGHTEN'), uv("Unitize", 'UNITIZE'), DIVIDER,
                  sub("Distribute Shells", Menu(linear=[
                      uv("Right", 'DISTRIBUTE_SHELLS', 0), uv("Left", 'DISTRIBUTE_SHELLS', 1),
                      uv("Up", 'DISTRIBUTE_SHELLS', 2), uv("Down", 'DISTRIBUTE_SHELLS', 3), DIVIDER,
                      uv("Towards Target", 'TARGET')])),
                  uv("Gather Shells", 'GATHER'), uv("Orient Shells", 'ORIENT'), uv("Randomize Shells", 'RANDOM'),
                  uv("Snap and Stack Shells", 'SNAP_STACK'), uv("Stack Shells", 'STACK'),
                  uv("Stack and Orient Shells", 'STACK_ORIENT'), uv("Stack Similar Shells", 'STACK_SIMILAR'),
                  uv("Unstack Shells", 'UNSTACK'), DIVIDER]
    elif mask == 'MESH_VERTEX':
        radial = {'E': uv("Optimize", 'OPTIMIZE'), 'SE': uv("Create UV Shell", 'SHELL'),
                  'SW': sub("Layout", layout_menu(context)), 'W': sub("Unfold", unfold_menu(context)),
                  'NW': uv("Normalize", 'NORMALIZE')}
        linear = []
    elif mask == 'EDGE':
        radial = {'N': uv("Move and Sew Edges", 'STITCH'), 'NE': uv("Straighten Shell", 'STRAIGHTEN_SHELL'),
                  'E': uv("Optimize", 'OPTIMIZE'), 'SE': uv("Sew", 'SEW'), 'S': uv("Stitch Together", 'STITCH'),
                  'SW': uv("Cut", 'CUT'), 'W': sub("Unfold", unfold_menu(context)),
                  'NW': uv("Orient Shell to Edges", 'ORIENT_EDGE')}
        linear = []
    else:
        radial = {'N': sub("Mapping", mapping_uv()), 'NE': uv("Straighten UVs", 'STRAIGHTEN'),
                  'E': uv("Optimize", 'OPTIMIZE'), 'SE': uv("Create UV Shell", 'SHELL'),
                  'S': sub("Rotate Faces", rotate_menu()), 'SW': sub("Layout", layout_menu(context)),
                  'W': sub("Unfold", unfold_menu(context)), 'NW': uv("Normalize", 'NORMALIZE')}
        linear = [uv("Cycle", 'CYCLE'), uv("Flip", 'FLIP'), uv("Match Grid", 'GRID'), uv("Match UVs", 'MATCH'),
                  uv("Symmetrize", 'SYMMETRIZE'), DIVIDER]

    def constraint(prop):
        items = s.bl_rna.properties[prop].enum_items
        return Menu(linear=[Item(e.name, (lambda value: lambda c: setattr(c.scene.uv_workbench, prop, value))(e.identifier),
                                 checked=getattr(s, prop) == e.identifier) for e in items])
    uv_editor = context.space_data.uv_editor
    linear += [
        sub("Tools", lambda c: Menu(linear=uv_tool_items())), DIVIDER,
        sub("Pinning", Menu(linear=[uv("Pin Selection", 'PIN'), uv("Inverse Pinning", 'INVERT_PIN'),
                                    uv("Unpin Selection", 'UNPIN'), uv("Unpin All", 'UNPIN_ALL')])), DIVIDER,
        sub("Reset Settings", Menu(linear=[uv("Reset UV Editor UI", 'CLEAR_SETTINGS')])), DIVIDER,
        sub("Selection Constraint", constraint('selection_constraint')),
        sub("Transform Constraint", constraint('transform_constraint')), DIVIDER,
        Item("Display Image", in_uv_editor(c('uv_workbench.command', action='DISPLAY_IMAGE')),
             checked=bool(context.space_data.image)),
        Item("Checker Map", in_uv_editor(lambda c: command.toggle_checker(c)),
             checked=bool(s.display_checker and context.space_data.image == s.display_checker)),
    ]
    if uv_editor:
        linear.append(toggle("Distortion Shader", lambda c: c.space_data.uv_editor, 'show_stretch'))
    return Menu(radial, linear)


def uv_convert(context):
    # texturePanelMenus.mel textureWindowCreatePopupConvertMenu
    return Menu({
        'S': sub("To Faces", Menu({'S': mode("To Faces", 'FACE', 'CONVERT'),
                                   'E': mode("To Connected Faces", 'FACE', 'SHELL'),
                                   'W': mode("To Contained Faces", 'FACE', 'CONTAINED'),
                                   'SE': mode("To Face Perimeter", 'FACE', 'PERIMETER'),
                                   'N': uv_native("To Face Path", 'shortest_path_select', use_face_step=True)})),
        'N': sub("To Edges", Menu({'N': mode("To Edges", 'EDGE', 'CONVERT'),
                                   'NE': mode("To Edge Perimeter", 'EDGE', 'PERIMETER'),
                                   'NW': mode("To Edge Loop", 'EDGE', 'LOOP'),
                                   'W': mode("To Edge Ring", 'EDGE', 'RING'),
                                   'E': mode("To Contained Edges", 'EDGE', 'CONTAINED')})),
        'E': sub("To UVs", Menu({'E': mode("To UVs", 'VERTEX', 'CONVERT'),
                                 'NE': mode("To UV Perimeter", 'VERTEX', 'PERIMETER'),
                                 'SE': mode("To UV Edge Loop", 'VERTEX', 'LOOP')})),
        'W': sub("To Vertices", Menu({'W': mode("To Vertices", 'MESH_VERTEX', 'CONVERT'),
                                      'NW': mode("To Vertex Perimeter", 'MESH_VERTEX', 'PERIMETER')})),
        'NE': sub("Grow Selection", Menu({'NE': uv("Grow", 'GROW'), 'N': uv("Grow Along Loop", 'GROW_LOOP')})),
        'NW': sub("Shrink Selection", Menu({'NW': uv("Shrink", 'SHRINK'), 'N': uv("Shrink Along Loop", 'SHRINK_LOOP')})),
        'SE': Item("To UV Shell", in_uv_editor(lambda c: call('uv_workbench.mode', mode=selection_mode(c),
                                                                 variant='SHELL', convert=1))),
        'SW': mode("To UV Shell Border", 'VERTEX', 'SHELL_BORDER'),
    }, [uv("Select All", 'ALL'), uv("Clear Selection", 'CLEAR'), uv("Inverse Selection", 'INVERSE'), DIVIDER,
        uv("Select Back-Facing", 'BACK'), uv("Select Front-Facing", 'FRONT'), uv("Select Overlapping", 'OVERLAP'),
        uv("Select Non-Overlapping", 'NON_OVERLAP'), uv("Select Texture Borders", 'BORDER'),
        uv("Select Unmapped Faces", 'UNMAPPED'), DIVIDER,
        uv_native("Shortest Edge Path", 'shortest_path_select')])


# --------------------------------------------------------------------------- entry point

def build(context, event, variant):
    if context.area.ui_type == 'UV':
        _UV_POINT[:] = context.region.view2d.region_to_view(event.mouse_region_x, event.mouse_region_y)
        return {'MAIN': uv_main, 'TOOLS': uv_tools, 'CONVERT': uv_convert}[variant](context)
    key = marking.target_key(context)
    if variant == 'MAIN' and pivot.editing(context.window):
        return pivot_menu(context)  # RMB while D is held
    if variant == 'MAIN':
        obj = marking.object_at(context, event)
        if obj is None and context.mode == 'EDIT_MESH':
            obj = context.edit_object
        if obj is None:
            marking._TARGETS.pop(key, None)
            return empty_menu(context)
        marking._TARGETS[key] = obj.name, (event.mouse_region_x, event.mouse_region_y)
        return object_menu(context, obj)
    target = context.edit_object or context.active_object
    if target is not None:
        marking._TARGETS[key] = target.name, (event.mouse_region_x, event.mouse_region_y)
    if variant == 'TOOLS':
        return TOOL_MENUS[component_kind(context)](context)
    if context.mode != 'EDIT_MESH':
        return None
    return convert_3d(context)

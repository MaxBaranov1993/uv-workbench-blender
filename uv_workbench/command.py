"""Workbench button actions and selection operations."""

from math import radians

import bmesh
import bpy
from bpy.props import BoolProperty, FloatProperty, IntProperty, StringProperty
from mathutils import Vector

from . import edit, projection, topology
from .topology import EPSILON, edit_objects, leave_corner_selection, meshes, native_uv, selection_mode, set_mode, uv_area, window_region


ACTION_LABELS = {
    'ALL': 'All', 'CLEAR': 'Clear', 'INVERSE': 'Inverse',
    'GROW': 'Grow Selection', 'SHRINK': 'Shrink Selection',
    'GROW_LOOP': 'Grow Along Loop', 'SHRINK_LOOP': 'Shrink Along Loop',
    'BACK': 'Back-Facing', 'FRONT': 'Front-Facing', 'OVERLAP': 'Overlapping',
    'NON_OVERLAP': 'Non-Overlapping', 'BORDER': 'Texture Borders', 'UNMAPPED': 'Unmapped',
    'PIN': 'Pin', 'UNPIN': 'Unpin', 'UNPIN_ALL': 'Unpin All', 'INVERT_PIN': 'Invert Pinning',
    'PIVOT': 'Set Pivot Anchor', 'PIVOT_RESET': 'Reset Pivot', 'PIVOT_EDIT': 'Edit Pivot',
    'NUDGE': 'Nudge', 'MOVE': 'Apply UV Position', 'READ_POSITION': 'Get UV Position',
    'ROTATE': 'Rotate', 'SCALE': 'Scale', 'FLIP': 'Flip', 'DISTRIBUTE': 'Distribute UVs',
    'SYMMETRIZE': 'Symmetrize UVs', 'CURVE_RESET': 'Reset Curve',
    'TEXEL_GET': 'Get Texel Density', 'TEXEL_SET': 'Set Texel Density',
    'AUTOMATIC': 'Automatic', 'NORMAL': 'Normal-Based', 'CYLINDER': 'Cylindrical', 'PLANAR': 'Planar',
    'PLANAR_X': 'Planar Map X', 'PLANAR_Y': 'Planar Map Y', 'PLANAR_Z': 'Planar Map Z',
    'SPHERE': 'Spherical', 'BEST_PLANE': 'Best Plane', 'CAMERA': 'Camera-Based', 'CONTOUR': 'Contour Stretch',
    'AUTO_SEAMS': 'Auto-Seams', 'CUT': 'Cut', 'SHELL': 'Create UV Shell', 'SHELL_GRID': 'Create Shell (Grid)',
    'SEW': 'Sew', 'STITCH': 'Stitch Together',
    'OPTIMIZE': 'Optimize', 'UNFOLD': 'Unfold', 'UNFOLD_ALONG': 'Unfold Along',
    'STRAIGHTEN': 'Straighten UVs', 'STRAIGHTEN_SHELL': 'Straighten Shell',
    'ALIGN': 'Align', 'LINEAR': 'Linear Align', 'SNAP_AREA': 'Snap to UV Area',
    'SNAP_TOGETHER': 'Snap Together', 'SNAP_STACK': 'Snap and Stack', 'GRID': 'Match Grid',
    'MATCH': 'Match UVs', 'NORMALIZE': 'Normalize', 'DISTRIBUTE_SHELLS': 'Distribute Shells',
    'TARGET': 'Distribute Toward Target', 'ORIENT': 'Orient Shells', 'ORIENT_EDGE': 'Orient to Edges',
    'STACK': 'Stack Shells', 'UNSTACK': 'Unstack Shells', 'STACK_ORIENT': 'Stack and Orient',
    'STACK_SIMILAR': 'Stack Similar', 'GATHER': 'Gather Shells', 'RANDOM': 'Randomize Shells',
    'MEASURE': 'Measure', 'LAYOUT': 'Layout', 'LAYOUT_ALONG': 'Layout Along',
    'CHECKER': 'Toggle Checker Image', 'CLEAR_SETTINGS': 'Reset Workbench Settings',
    'STRAIGHTEN_BORDER': 'Straighten Border', 'UNITIZE': 'Unitize', 'CYCLE': 'Cycle UVs',
    'ORIGIN_SET': 'Set Origin', 'ORIGIN_ANCHOR': 'Origin to Anchor', 'ORIGIN_CURSOR': 'Origin to 2D Cursor',
    'ANCHOR_TO_ORIGIN': 'Move Anchor to Origin', 'CURSOR_TO_ORIGIN': 'Rotate/Scale around Origin',
    'ORIGIN_CENTER': 'Origin to Selection Center', 'CENTER_ALL': 'Anchor + Origin to Center',
    'DELETE_UVS': 'Delete UVs', 'MAP_BORDER': 'Map UV Border', 'DISPLAY_IMAGE': 'Display Image',
    'RECTIFY': 'Rectify', 'STRAIGHTEN_UNFOLD': 'Straighten Edges and Unfold',
    'SELECT_SIMILAR': 'Similar Shells', 'SELECT_FLAT': 'Flat Region',
}
ANCHOR_NAMES = ('Bottom Left', 'Bottom', 'Bottom Right', 'Left', 'Center', 'Right', 'Top Left', 'Top', 'Top Right')


def anchor_point(settings, points):
    """A manually placed anchor or one of the selection's bounding-box points."""
    if settings.custom_anchor_active:
        return Vector(settings.pivot_uv)
    index = settings.pivot_anchor if settings.pivot_anchor >= 0 else 4
    return edit.box_point(edit.bounds(points), (index % 3) / 2, (index // 3) / 2)


def place_cursor(context, point):
    space = context.space_data
    if space and space.type == 'IMAGE_EDITOR':
        space.cursor_location = point
        space.pivot_point = 'CURSOR'


def place_anchor(context, point):
    settings = context.scene.uv_workbench
    settings.pivot_anchor = -1
    # Keep writing the legacy property for callers of earlier versions.
    settings.custom_anchor_uv = settings.pivot_uv = point
    settings.custom_anchor_active = settings.pivot_manual = True
    place_cursor(context, point)


SELECT_ACTIONS = {'ALL', 'CLEAR', 'INVERSE', 'GROW', 'SHRINK', 'GROW_LOOP', 'SHRINK_LOOP'}
TYPES = {'BACK', 'FRONT', 'OVERLAP', 'NON_OVERLAP', 'BORDER', 'UNMAPPED', 'SELECT_SIMILAR', 'SELECT_FLAT'}
MAPPING = projection.MAYA_ACTIONS | {'NORMAL', 'CAMERA', 'CONTOUR'}
ARRANGE = {'SNAP_AREA', 'SNAP_TOGETHER', 'SNAP_STACK', 'DISTRIBUTE_SHELLS', 'TARGET', 'ORIENT',
           'ORIENT_EDGE', 'STACK', 'UNSTACK', 'STACK_ORIENT', 'STACK_SIMILAR', 'GATHER', 'RANDOM',
           'LAYOUT_ALONG'}
ACTION_OPTIONS = {
    'AUTOMATIC': ('maya_auto_planes', 'maya_auto_spacing'),
    'NORMAL': ('projection_keep_aspect',),
    'CAMERA': (),
    'PLANAR': ('maya_planar_axis', 'maya_keep_image_ratio'),
    'BEST_PLANE': ('maya_keep_image_ratio',),
    'CONTOUR': ('iterations',),
    'AUTO_SEAMS': ('seam_angle', 'seam_select'),
    'OPTIMIZE': ('iterations',), 'UNFOLD': ('unfold_method', 'iterations'),
    'UNFOLD_ALONG': ('unfold_method', 'unfold_axis', 'iterations'),
    'STRAIGHTEN': ('straight_angle', 'straight_u', 'straight_v'),
    'GRID': ('grid_u', 'grid_v'), 'MATCH': ('match_tolerance',),
    'NORMALIZE': ('normalize_u', 'normalize_v', 'normalize_keep_aspect'),
    'UNSTACK': ('shell_padding',), 'STACK_SIMILAR': ('stack_tolerance',),
    'SELECT_SIMILAR': ('stack_tolerance',), 'SELECT_FLAT': ('wand_angle',),
    'RANDOM': ('random_u', 'random_v', 'random_rotate', 'random_scale', 'random_seed'),
    'LAYOUT': ('layout_margin', 'layout_rotate', 'layout_scale', 'layout_udim'),
    'LAYOUT_ALONG': ('layout_axis', 'shell_padding'),
}
PRESET_DEFAULTS = {'nudge': (.001, .01, .05, .1, .25, .5, 1), 'angle': (15, 30, 45, 90, 180),
                   'scale': (.25, .5, 1, 2, 4), 'texel_density': (64, 128, 256, 512, 1024)}
_RECENT = {}
_LAST_IMAGE = {}


def edit_poll(context):
    return context.mode == 'EDIT_MESH' and bool(context.edit_object)


def clear_order(context):
    _RECENT.pop(context.scene.as_pointer(), None)


def touch(context, mesh, mode, item):
    mesh.bm.faces.index_update()
    node_order = _RECENT.setdefault(context.scene.as_pointer(), {})
    for n in sorted(mesh.item_nodes(mode, item)):
        l = mesh.nodes[n][0]
        key = (mesh.obj.data.as_pointer(), l.face.index, list(l.face.loops).index(l))
        node_order.pop(key, None)
        node_order[key] = next(reversed(node_order.values()), 0) + 1
    while len(node_order) > 50000:
        del node_order[next(iter(node_order))]


def rank(context, mesh, nodes):
    history = _RECENT.get(context.scene.as_pointer(), {})
    if not history:
        return 0
    mesh.bm.faces.index_update()
    def score(n):
        return max((history.get((mesh.obj.data.as_pointer(), l.face.index, i), 0)
                    for l in mesh.nodes[n] for i, corner in enumerate(l.face.loops) if l == corner), default=0)
    return max(map(score, nodes), default=0)


def choose(context, data, mode, action):
    s = context.scene.uv_workbench
    for m in data:
        selected = m.selected(mode)
        if action == 'CLEAR':
            items = set()
        elif action in {'ALL', 'INVERSE'}:
            items = set(m.items(mode))
            if action == 'INVERSE':
                items -= selected
            items = m.extend_constraint(mode, items, s.selection_constraint)
            items = m.mirror_items(mode, items, s)
        else:
            along = action.endswith('_LOOP')
            if action.startswith('GROW'):
                new = {i for item in selected for i in m.neighbors(mode, item, along)}
                items = selected | m.extend_constraint(mode, new, s.selection_constraint)
            else:
                items = {item for item in selected if m.neighbors(mode, item, along) <= selected}
        m.write_selection(mode, items)
    if action in {'ALL', 'CLEAR', 'INVERSE'}:
        clear_order(context)


def _reveal_unsynced_faces(context, mesh, faces):
    """When UV Sync is off, newly selected UV faces must also be selected in 3D to appear in the UV Editor."""
    if context.tool_settings.use_uv_select_sync:
        return
    changed = False
    for face in faces:
        if not face.select and not face.hide:
            face.select_set(True)
            changed = True
    if changed:
        mesh.bm.select_flush_mode()
        bmesh.update_edit_mesh(mesh.obj.data, loop_triangles=False, destructive=False)


def choose_type(context, data, mode, action):
    if action == 'SELECT_SIMILAR':
        # RizomUV Select Similar: the shells with the shape (topology and edge lengths) of the selected ones.
        s = context.scene.uv_workbench
        everything = meshes(context, include_unselected=True)
        # The seeds are what the editor shows as selected; the shells are compared whole.
        seeds = {}
        for m in data:
            m.bm.faces.index_update()
            seeds[m.obj.name] = {face.index for face in m.chosen_faces(mode)}
        wanted = {edit.shape_signature(m, i, s.stack_tolerance) for m in everything
                  for i, (faces, _nodes) in enumerate(m.islands)
                  if any(face.index in seeds.get(m.obj.name, ()) for face in faces)}
        if not wanted:
            raise ValueError("Select a UV shell or components on it")
        found = 0
        for m in everything:
            shells = {i for i in range(len(m.islands)) if edit.shape_signature(m, i, s.stack_tolerance) in wanted}
            found += len(shells)
            if shells:
                _reveal_unsynced_faces(context, m, [f for i in shells for f in m.islands[i][0]])
            m.write_selection(mode, m.convert('ISLAND', mode, shells))
        clear_order(context)
        return f"{found} similar shell(s)"
    if action == 'SELECT_FLAT':
        s = context.scene.uv_workbench
        seeds = {}
        for m in data:
            m.bm.faces.index_update()
            faces = m.chosen_faces(mode)
            if faces:
                seeds[m.obj.name] = {face.index for face in faces}
        if not seeds:
            raise ValueError("Select a face to start from")
        everything = meshes(context, include_unselected=True)
        for m in everything:
            m.bm.faces.index_update()
            start = {face for face in m.faces if face.index in seeds.get(m.obj.name, ())}
            region = edit.flat_region(m, start, s.wand_angle) if start else set()
            if region:
                _reveal_unsynced_faces(context, m, region)
            m.write_selection(mode, m.convert('FACE', mode, region))
        clear_order(context)
        return None
    if action == 'UNMAPPED':
        set_mode(context, 'FACE')
        for obj in edit_objects(context):
            bm = bmesh.from_edit_mesh(obj.data)
            if bm.loops.layers.uv.active is None:
                for f in bm.faces:
                    if not f.hide:
                        f.select_set(True)
                bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
        for m in data:
            m.write_selection('FACE', {f for f in m.faces if abs(m.winding(f)) <= EPSILON ** 2})
    elif action in {'OVERLAP', 'NON_OVERLAP'}:
        selected = {}
        set_mode(context, 'FACE')
        try:
            for m in data:
                m.write_selection('FACE', ())
            try:
                native_uv(context, 'select_overlap', extend=False)
            except ValueError:
                pass
            selected = {m: m.selected('FACE') for m in data}
        finally:
            set_mode(context, mode)
        for m, overlap in selected.items():
            if action == 'OVERLAP':
                items = m.convert('FACE', mode, overlap)
            else:
                items = {i for i in m.items(mode) if all(
                    f not in overlap and abs(m.winding(f)) > EPSILON ** 2
                    for f in m.item_faces(mode, i))}
            m.write_selection(mode, items)
    else:
        constraint = 'TEXTURE' if action == 'BORDER' else action
        for m in data:
            items = m.extend_constraint(mode, set(m.items(mode)), constraint)
            m.write_selection(mode, items)
    clear_order(context)


def unfold(context, data, mode, axis=None):
    s = context.scene.uv_workbench
    selected = [(m, m.selected(mode), m.chosen_nodes(mode), m.selected_islands(mode)) for m in data]
    if not any(ns for _, _, ns, _ in selected):
        raise ValueError("Select UVs to unfold")
    originals = {}
    try:
        set_mode(context, 'FACE')
        for m, _, nodes, shells in selected:
            whole = {n for i in shells for n in m.islands[i][1]}
            faces = {f for i in shells for f in m.islands[i][0]}
            loops = [l for f in faces for l in f.loops]
            pins = {l: l[m.layer].pin_uv for l in loops}
            coords = {l: l[m.layer].uv.copy() for l in loops}
            seams = {l.edge: l.edge.seam for l in loops}
            originals[m] = pins, coords, seams
            for e in seams:
                e.seam = False
            for e, sides in m.edges.items():
                if m.boundary(e) and sides[0].edge in seams:
                    sides[0].edge.seam = True
            for n in whole - nodes:
                for l in m.nodes[n]:
                    if l in pins:
                        l[m.layer].pin_uv = True
            m.write_selection('FACE', faces)
        native_uv(context, 'unwrap', method=s.unfold_method, iterations=s.iterations, no_flip=True,
                  use_original_bounds=True, margin=0.0)
        if axis is not None:
            for m, (_, coords, _) in originals.items():
                for l, original in coords.items():
                    l[m.layer].uv[1 - axis] = original[1 - axis]
    finally:
        set_mode(context, mode)
        for m, items, _, _ in selected:
            if m in originals:
                pins, _, seams = originals[m]
                for l, pinned in pins.items():
                    l[m.layer].pin_uv = pinned
                for e, seam in seams.items():
                    e.seam = seam
            m.write_selection(mode, items)


def camera_projection(context):
    from bpy_extras.object_utils import world_to_camera_view
    from bpy_extras.view3d_utils import location_3d_to_region_2d

    view = next((a for a in context.screen.areas if a.type == 'VIEW_3D'), None)
    if view:
        region = window_region(view)
        rv = view.spaces.active.region_3d
        scale = max(1, min(region.width, region.height))
        def project(co):
            point = location_3d_to_region_2d(region, rv, co)
            if point is None:
                raise ValueError("The selection passes behind the current 3D view")
            return (point - Vector((region.width / 2, region.height / 2))) / scale + Vector((.5, .5))
        return project
    if context.scene.camera:
        return lambda co: world_to_camera_view(context.scene, context.scene.camera, co).to_2d()
    raise ValueError("Open a 3D View or set the scene camera")


def project(context, data, mode, action, maya_axis=None, *, viewport=False, whole_objects=False):
    s = context.scene.uv_workbench
    if whole_objects and action in projection.MAYA_ACTIONS:
        faces = {m: list(m.bm.faces) for m in data}  # Object Mode maps the whole mesh, hidden faces too
    elif whole_objects:
        faces = {m: m.all_faces for m in data}
    elif viewport:
        faces = {m: projection.viewport_faces(context, m.bm) for m in data}
    else:
        faces = {m: m.chosen_faces(mode) for m in data}
    if not any(faces.values()):
        raise ValueError("Select faces to project")
    touched = {m for m, picked in faces.items() if picked}

    if action in projection.MAYA_ACTIONS:
        maya_projection(s, faces, action, maya_axis)
    elif action == 'CONTOUR':
        targets = []
        for m, picked in faces.items():
            if not picked:
                continue
            anchors = set()
            if not viewport and mode in {'VERTEX', 'MESH_VERTEX'}:
                ids = m.selected_islands(mode)
                if len(ids) != 1:
                    raise ValueError("Choose four corner UVs on one shell")
                picked, _ = m.islands[ids[0]]
                anchors = m.chosen_nodes(mode)
            targets.append((m, edit.square_patch(m, picked, anchors, s.iterations)))
        for m, values in targets:
            for l, point in values.items():
                l[m.layer].uv = point
            m.flush()
    else:
        camera = camera_projection(context) if action == 'CAMERA' else None
        for m, picked in faces.items():
            edit.projection(m, action, s, camera, faces=picked, maya_axis=maya_axis)
    return touched


def maya_projection(s, faces, action, maya_axis):
    """Planar X/Y/Z, Planar, Best Plane, Cylindrical, Spherical and Automatic, computed like Maya."""
    for m, picked in faces.items():
        picked = list(picked)
        if not picked:
            continue
        world = m.obj.matrix_world
        corners = [[world @ l.vert.co for l in f.loops] for f in picked]
        axis = maya_axis or (s.maya_planar_axis.lower() if action == 'PLANAR' else None)
        if action == 'BEST_PLANE' or axis == 'b':
            normal_matrix = world.to_3x3().inverted_safe().transposed()
            rows = projection.best_plane(corners, [normal_matrix @ f.normal for f in picked], s.maya_keep_image_ratio)
        elif axis:
            rows = projection.planar(corners, axis, s.maya_keep_image_ratio and action == 'PLANAR')
        elif action == 'CYLINDER':
            rows = projection.cylindrical(corners)
        elif action == 'SPHERE':
            rows = projection.spherical(corners)
        else:
            index = {f: i for i, f in enumerate(picked)}
            adjacency = {i: [index[o] for e in f.edges for o in e.link_faces if o is not f and o in index]
                         for i, f in enumerate(picked)}
            rows = projection.automatic([[l.vert.co.copy() for l in f.loops] for f in picked],
                                        [f.normal.copy() for f in picked], adjacency,
                                        int(s.maya_auto_planes), s.maya_auto_spacing)
        for f, row in zip(picked, rows):
            for l, uv in zip(f.loops, row):
                l[m.layer].uv = uv
        m.flush()


def run_mapping(context, action):
    was_object = context.mode == 'OBJECT'
    viewport = was_object or not (context.area and context.area.ui_type == 'UV')
    if was_object and not any(o.type == 'MESH' for o in context.selected_objects):
        raise ValueError("Select a mesh to project")
    with topology.projection_edit_mode(context):
        maya_axis = projection.AXIS_ACTIONS.get(action)
        without_uvs = {obj.data for obj in edit_objects(context) if not obj.data.uv_layers}
        everything = meshes(context, create=True, include_unselected=viewport)
        # Blender also edits the active object when it is not selected; Object Mode maps the selection only.
        data = [m for m in everything if m.obj.select_get()] if was_object else everything

        def drop_new_uv_maps(touched):
            # A UV map made only for a projection that did not happen (or for a mesh it skipped) goes again.
            for m in touched:
                if m.obj.data in without_uvs and m.bm.loops.layers.uv.active is not None:
                    m.bm.loops.layers.uv.remove(m.bm.loops.layers.uv.active)
                    bmesh.update_edit_mesh(m.obj.data)
        drop_new_uv_maps([m for m in everything if m not in data])
        if not data:
            raise ValueError("Show a mesh with a UV map in the UV Editor")
        mode = None if viewport else selection_mode(context)
        try:
            touched = project(context, data, mode, action, maya_axis, viewport=viewport, whole_objects=was_object)
        except Exception:
            drop_new_uv_maps(data)
            raise
        drop_new_uv_maps([m for m in data if m not in touched])  # meshes in Edit Mode with nothing selected


def cut_sew(context, data, mode, action):
    s = context.scene.uv_workbench
    count = 0
    if action in {'SHELL', 'SHELL_GRID'}:
        results = []
        for m in data:
            faces = m.chosen_faces(mode)
            if not faces:
                continue
            boundaries = {l.edge for f in faces for l in f.loops
                          if any(adj not in faces for adj in l.edge.link_faces)}
            patch = edit.square_patch(m, faces, (), s.iterations) if action == 'SHELL_GRID' else {}
            results.append((m, boundaries, patch))
        if not results:
            raise ValueError("Select faces to separate")
        for m, boundaries, patch in results:
            count += edit.cut(m, boundaries)
            for l, co in patch.items():
                l[m.layer].uv = co
            m.flush()
        return count
    for m in data:
        if action == 'AUTO_SEAMS':
            faces = m.chosen_faces(mode) or set(m.faces)
            threshold = radians(s.seam_angle)
            candidates = {e for f in faces for e in m.face_edges[f]}
            seams = {edge for edge in candidates
                     if m.edges[edge][0].edge.is_manifold and m.edges[edge][0].edge.calc_face_angle() >= threshold}
            if s.seam_select:
                set_mode(context, 'EDGE')
                m.write_selection('EDGE', seams)
                count += len(seams)
                continue
            selection = seams
        else:
            selection = m.chosen_edges(mode)
        edges = {m.edges[e][0].edge for e in selection}
        if action in {'CUT', 'AUTO_SEAMS'}:
            if action == 'AUTO_SEAMS':
                count += edit.cut(m, edges)
            else:
                count += edit.cut(m, {e for e in edges if len(e.link_faces) > 1})
        else:
            shells = m.selected_islands(mode)
            preferred = max(shells, key=lambda i: rank(context, m, m.islands[i][1])) if shells else None
            if preferred is not None and not rank(context, m, m.islands[preferred][1]):
                preferred = None
            count += edit.sew(m, edges, action == 'STITCH', s.stitch_reverse, preferred)
        m.flush()
    return count


def toggle_checker(context):
    s = context.scene.uv_workbench
    space = context.space_data
    if space is None or space.type != 'IMAGE_EDITOR':
        area = uv_area(context)
        space = area.spaces.active if area else None
    if space is None or space.type != 'IMAGE_EDITOR':
        raise ValueError("Open the UV Editor")
    if not s.display_checker:
        s.display_checker = bpy.data.images.new("UV Workbench Checker", width=1024, height=1024)
        s.display_checker.generated_type = 'COLOR_GRID'
    key = space.as_pointer()
    if space.image == s.display_checker:
        uid = _LAST_IMAGE.pop(key, None)
        space.image = next((i for i in bpy.data.images if i.session_uid == uid), None)
    else:
        _LAST_IMAGE[key] = space.image.session_uid if space.image else None
        space.image = s.display_checker


def make_curve(settings):
    if settings.curve_tree is None:
        settings.curve_tree = bpy.data.node_groups.new("UV Workbench Soft Selection", 'ShaderNodeTree')
    if settings.soft_curve_node is None:
        settings.curve_tree.nodes.new('ShaderNodeFloatCurve')
    return settings.soft_mapping


def run(context, action, arg=0, x=0.0, y=0.0):
    s = context.scene.uv_workbench
    if action in MAPPING:
        return run_mapping(context, action)
    if action == 'CLEAR_SETTINGS':
        for key in list(s.keys()):
            # UV groups are data of the scene (shells are tagged with their ids) and the 3D pivot state owns
            # the 3D cursor for now: neither is a setting to reset.
            if not key.startswith(('uv_group', 'pivot3d_')):
                del s[key]
        from . import maya_keys, pivot, settings as settings_mod
        maya_keys.hotkeys_changed(s)
        pivot.pin_changed(s, context)
        settings_mod.update_shelf(s, context)
        settings_mod.redraw_uv_editors(s, context)
        return
    if action == 'CURVE_RESET':
        mapping = make_curve(s)
        mapping.reset_view()
        for point in tuple(mapping.curves[0].points)[1:-1]:
            mapping.curves[0].points.remove(point)
        mapping.curves[0].points[0].location = (0, 0)
        mapping.curves[0].points[-1].location = (1, 1)
        mapping.update()
        s.soft_curve = 'CUSTOM' if arg else 'SMOOTH'
        return
    if action == 'CHECKER':
        toggle_checker(context)
        return
    if action == 'DISPLAY_IMAGE':
        # Maya Display Image: hide the texture behind the UVs and bring it back.
        space = context.space_data
        if space is None or space.type != 'IMAGE_EDITOR':
            raise ValueError("Open the UV Editor")
        key = ('image', space.as_pointer())
        if space.image is not None:
            _LAST_IMAGE[key] = space.image.session_uid  # survives renaming the image
            space.image = None
        else:
            uid = _LAST_IMAGE.pop(key, None)
            space.image = next((i for i in bpy.data.images if i.session_uid == uid), None)
        return
    if action == 'PIVOT_EDIT':
        if not s.custom_anchor_active and not s.pivot_manual:
            m = meshes(context)
            mode = selection_mode(context)
            points = [mesh.coords(n) for mesh in m for n in mesh.chosen_nodes(mode)]
            if points or s.pivot_source == 'AREA':
                s.pivot_uv = edit.pivot(context, points)
        s.pivot_manual = True
        return
    if action == 'PIVOT_RESET':
        s.custom_anchor_active = False
        s.pivot_manual = False
        s.pivot_anchor = -1
        if context.space_data and context.space_data.type == 'IMAGE_EDITOR':
            context.space_data.pivot_point = 'MEDIAN_POINT'
        return
    if action == 'ORIGIN_SET':
        s.origin_uv = (x, y)
        return
    if action == 'ORIGIN_CURSOR':
        space = context.space_data
        if not space or space.type != 'IMAGE_EDITOR':
            raise ValueError("Open the UV Editor")
        s.origin_uv = space.cursor_location[:]
        return
    if action == 'CURSOR_TO_ORIGIN':
        if s.custom_anchor_active:
            place_anchor(context, s.origin_uv[:])
        else:
            s.pivot_uv, s.pivot_manual = s.origin_uv[:], True
            place_cursor(context, s.origin_uv[:])
        return
    mode = selection_mode(context)
    data = meshes(context)
    if not data and action != 'UNMAPPED':
        raise ValueError("Show a mesh with a UV map in the UV Editor")
    if action in SELECT_ACTIONS:
        choose(context, data, mode, action)
    elif action in TYPES:
        return choose_type(context, data, mode, action)
    elif action == 'DELETE_UVS':
        # Maya removes the texture coordinates of the faces; here they collapse to 0, 0, which the
        # toolkit treats as unmapped (Select Unmapped Faces finds them again).
        faces = {m: m.chosen_faces(mode) for m in data}
        if not any(faces.values()):
            raise ValueError("Select faces, or components of the faces whose UVs to delete")
        for m, picked in faces.items():
            for f in picked:
                for l in f.loops:
                    l[m.layer].uv = (0.0, 0.0)
            m.flush()
    elif action == 'MAP_BORDER':
        # Map UV Border: each selected shell's border goes to the edges of 0-1, the inside follows.
        results, skipped = [], 0
        for m in data:
            for index in m.selected_islands(mode):
                try:
                    results.append((m, edit.square_patch(m, m.islands[index][0], (), s.iterations)))
                except ValueError:
                    skipped += 1  # needs one closed border with at least four UVs
        if not results:
            raise ValueError("Select UVs on shells with one closed border of four or more UVs")
        message = (f"Skipped {skipped} shells without one closed border of four or more UVs" if skipped else None)
        for m, values in results:
            for l, point in values.items():
                l[m.layer].uv = point
        for m in {m for m, _ in results}:
            m.flush()
        return message
    elif action in {'PIN', 'UNPIN', 'UNPIN_ALL', 'INVERT_PIN'}:
        for m in data:
            nodes = m.nodes if action in {'INVERT_PIN', 'UNPIN_ALL'} else m.chosen_nodes(mode)
            for n in nodes:
                value = action == 'PIN' or (action == 'INVERT_PIN' and not m.pinned(n))
                for loop in m.nodes[n]:
                    loop[m.layer].pin_uv = value
            m.flush()
    elif action in {'ORIGIN_CENTER', 'CENTER_ALL'}:
        # Centre of the selection's bounding box (Maya's "Bounding Box Center").
        points = [m.coords(n) for m in data for n in m.chosen_nodes(mode)]
        if not points:
            raise ValueError("Select UV components first")
        center = edit.box_point(edit.bounds(points), .5, .5)
        s.origin_uv = center
        if action == 'CENTER_ALL':
            s.custom_anchor_active = False
            # Anchor = Center, and rotate / scale happen around that point.
            s.pivot_anchor = 4
            s.pivot_uv, s.pivot_manual = center, True
            place_cursor(context, center)
    elif action in {'ORIGIN_ANCHOR', 'ANCHOR_TO_ORIGIN'}:
        points = [m.coords(n) for m in data for n in m.chosen_nodes(mode)]
        if not points and (action != 'ORIGIN_ANCHOR' or not s.custom_anchor_active):
            raise ValueError("Select UV components first")
        if action == 'ANCHOR_TO_ORIGIN' and arg > 0:
            s.custom_anchor_active = False
            s.pivot_anchor = arg - 1  # arg is anchor index + 1; 0 keeps the current anchor
        anchor = anchor_point(s, points)
        if action == 'ORIGIN_ANCHOR':
            s.origin_uv = anchor
            return
        snap = s.move_snap
        s.move_snap = False
        try:
            edit.transform(context, data, mode, 'MOVE', *(Vector(s.origin_uv) - anchor), center=anchor)
        finally:
            s.move_snap = snap
        if s.custom_anchor_active:
            place_anchor(context, s.origin_uv[:])
        elif s.pivot_manual:
            s.pivot_uv = s.origin_uv[:]
            place_cursor(context, s.origin_uv[:])
    elif action == 'PIVOT':
        s.custom_anchor_active = False
        s.pivot_anchor = arg
        s.pivot_manual = False
        points = [m.coords(n) for m in data for n in m.chosen_nodes(mode)]
        if points or s.pivot_source == 'AREA':
            point = edit.pivot(context, points)
            s.pivot_uv = point
            s.pivot_manual = True
            if context.space_data and context.space_data.type == 'IMAGE_EDITOR':
                context.space_data.cursor_location = point
                context.space_data.pivot_point = 'CURSOR'
    elif action in {'NUDGE', 'MOVE', 'READ_POSITION', 'ROTATE', 'SCALE', 'FLIP'}:
        if action in {'MOVE', 'READ_POSITION'}:
            points = [m.coords(n) for m in data for n in m.chosen_nodes(mode)]
            if not points:
                raise ValueError("Select UV components first")
            pos = edit.box_point(edit.bounds(points), .5, .5)
            if action == 'READ_POSITION':
                s.move_uv = pos
                return
            dx, dy = Vector(s.move_uv) - (Vector((0, 0)) if s.move_relative else pos)
            edit.transform(context, data, mode, 'MOVE', dx, dy)
        elif action == 'NUDGE':
            if s.move_relative:
                edit.transform(context, data, mode, 'MOVE', x * s.nudge, y * s.nudge)
            else:
                points = [m.coords(n) for m in data for n in m.chosen_nodes(mode)]
                if not points:
                    raise ValueError("Select UV components first")
                pos = edit.box_point(edit.bounds(points), .5, .5)
                target = Vector((s.nudge if x else pos.x, s.nudge if y else pos.y))
                edit.transform(context, data, mode, 'MOVE', *(target - pos))
        elif action == 'ROTATE':
            edit.transform(context, data, mode, 'ROTATE', s.angle * (arg or 1))
        elif action == 'SCALE':
            edit.transform(context, data, mode, action, s.scale if s.scale_u else 1.0, s.scale if s.scale_v else 1.0)
        elif action == 'FLIP':
            edit.transform(context, data, mode, action, -1.0 if s.flip_u else 1.0, -1.0 if s.flip_v else 1.0)
    elif action == 'SYMMETRIZE':
        for m in data:
            edit.symmetrize(m, m.chosen_nodes(mode), s)
            m.flush()
    elif action.startswith('TEXEL'):
        edit.texel(context, data, mode, action == 'TEXEL_SET')
    elif action in {'AUTO_SEAMS', 'CUT', 'SHELL', 'SHELL_GRID', 'SEW', 'STITCH'}:
        if not cut_sew(context, data, mode, action) and action not in {'SHELL', 'SHELL_GRID'}:
            raise ValueError("No eligible shared mesh edges were selected")
    elif action == 'OPTIMIZE':
        native_uv(context, 'minimize_stretch', iterations=s.iterations, blend=0.0)
    elif action in {'UNFOLD', 'UNFOLD_ALONG'}:
        unfold(context, data, mode, int(s.unfold_axis == 'V') if action == 'UNFOLD_ALONG' else None)
    elif action == 'STRAIGHTEN_BORDER':
        for m in data:
            for index in m.selected_islands(mode):
                _, nodes = m.islands[index]
                border = {n for edge in m.edges if m.boundary(edge) and edge[0] in nodes for n in edge}
                edit.straighten(m, border, s)
                edit.relax(m, nodes - border, min(20, s.iterations), boundary=True)
            m.flush()
    elif action == 'UNITIZE':
        for m in data:
            for face in m.chosen_faces(mode):
                corners = list(face.loops)
                square = [(0, 0), (1, 0), (1, 1), (0, 1)]
                for i, loop in enumerate(corners):
                    if len(corners) == 4:
                        point = square[i]
                    else:
                        from math import cos, pi, sin
                        angle = 2 * pi * i / len(corners)
                        point = (.5 + .5 * cos(angle), .5 + .5 * sin(angle))
                    if not loop[m.layer].pin_uv:
                        loop[m.layer].uv = point
            m.flush()
    elif action == 'CYCLE':
        for m in data:
            for face in m.chosen_faces(mode):
                loops = list(face.loops)
                values = [l[m.layer].uv.copy() for l in loops]
                for loop, value in zip(loops, values[1:] + values[:1]):
                    loop[m.layer].uv = value
            m.flush()
    elif action == 'STRAIGHTEN_UNFOLD':
        fixed = {}
        for m in data:
            edges = m.chosen_edges(mode)
            if edges:
                fixed[m] = edit.straighten_chains(m, edges, arg)
                m.flush()
        if not any(fixed.values()):
            raise ValueError("Select open chains of edges to straighten (not a closed loop)")
        # The straight edges stay where they are (pinned for the solve); the rest of their shells is unfolded.
        island = context.tool_settings.use_uv_select_island
        saved = {m: m.selected(mode) for m in data}
        try:
            set_mode(context, 'VERTEX')
            free = False
            for m in data:
                held = fixed.get(m, set())
                loose = {n for _faces, nodes in m.islands if nodes & held for n in nodes} - held
                m.write_selection('VERTEX', loose)
                free = free or bool(loose)
            targets = {m: {n: m.coords(n) for n in held} for m, held in fixed.items()}
            if free:
                unfold(context, data, 'VERTEX')
                for m, held in fixed.items():
                    for _faces, nodes in m.islands:
                        if nodes & held:
                            edit.carry_back(m, nodes, targets[m])
                    m.flush()
        finally:
            set_mode(context, mode)
            context.tool_settings.use_uv_select_island = island
            for m, items in saved.items():
                m.write_selection(mode, items)
    elif action == 'RECTIFY':
        shells = [(m, i) for m in data for i in m.selected_islands(mode)]
        if not shells:
            raise ValueError("Select a UV shell or components on it")
        failed = []
        for m, index in shells:
            try:
                edit.rectify(m, m.islands[index][0])
            except ValueError as error:
                failed.append(str(error))
        for m in data:
            m.flush()
        if len(failed) == len(shells):
            raise ValueError(failed[0])
        return f"Rectified {len(shells) - len(failed)} shell(s)" + (f", {len(failed)} skipped: {failed[0]}" if failed else "")
    elif action in {'STRAIGHTEN', 'STRAIGHTEN_SHELL'}:
        for m in data:
            edit.straighten(m, m.chosen_nodes(mode), s, action == 'STRAIGHTEN_SHELL')
            m.flush()
    elif action in {'ALIGN', 'LINEAR', 'DISTRIBUTE', 'GRID', 'MATCH', 'NORMALIZE'}:
        edit.align(context, data, mode, action, arg, x, y)
    elif action in ARRANGE:
        edit.arrange(context, data, mode, action, arg, lambda m, ns: rank(context, m, ns))
    elif action == 'MEASURE':
        s.measurement = edit.measure(data, mode, s)
        return f"{s.measurement:.5g} " + {'U': 'UV units', 'V': 'UV units', 'PIXEL': 'px', 'ANGLE': '°'}[s.measure_mode]
    elif action == 'LAYOUT':
        picks = {m: m.selected(mode) for m in data}
        try:
            set_mode(context, 'FACE')
            for m, items in picks.items():
                shells = m.convert(mode, 'ISLAND', items)
                m.write_selection('FACE', m.convert('ISLAND', 'FACE', shells))
            tile = s.layout_udim
            space = uv_area(context).spaces.active if uv_area(context) else None
            if tile == 'ZERO' and space:
                image, cursor = space.image, space.cursor_location[:]
                space.image = None
                space.cursor_location = (.5, .5)
            try:
                native_uv(context, 'pack_islands', udim_source='ACTIVE_UDIM' if tile == 'ZERO' else tile,
                          rotate=s.layout_rotate, scale=s.layout_scale, pin=True,
                          margin_method='FRACTION', margin=s.layout_margin)
            finally:
                if tile == 'ZERO' and space:
                    space.image = image
                    space.cursor_location = cursor
        finally:
            set_mode(context, mode)
            for m, items in picks.items():
                m.write_selection(mode, items)
    else:
        raise ValueError(f"Unknown action {action}")


class UVW_OT_command(bpy.types.Operator):
    bl_idname = "uv_workbench.command"
    bl_label = "UV Workbench Command"
    bl_options = {'REGISTER', 'UNDO'}
    action: StringProperty(options={'SKIP_SAVE'})
    arg: IntProperty(options={'SKIP_SAVE'})
    x: FloatProperty(options={'SKIP_SAVE'})
    y: FloatProperty(options={'SKIP_SAVE'})
    options: BoolProperty(options={'SKIP_SAVE', 'HIDDEN'})

    @classmethod
    def poll(cls, context):
        return edit_poll(context) or bool(
            context.mode == 'OBJECT' and context.area and context.area.type == 'VIEW_3D'
            and ((context.active_object and context.active_object.type == 'MESH')
                 or any(o.type == 'MESH' for o in context.selected_objects)))

    @classmethod
    def description(cls, context, properties):
        label = ACTION_LABELS.get(properties.action, cls.bl_label)
        return label + " • Shift-click for options" if properties.action in ACTION_OPTIONS else label

    def draw(self, context):
        self.layout.label(text=ACTION_LABELS.get(self.action, self.bl_label))
        settings = context.scene.uv_workbench
        fields = ACTION_OPTIONS.get(self.action, ())
        for name in fields:
            self.layout.prop(settings, name)

    def invoke(self, context, event):
        if event.shift or self.options:
            if self.action == 'DISTRIBUTE' and not self.options:
                self.arg = 1
            elif self.action in ACTION_OPTIONS:
                return context.window_manager.invoke_props_dialog(self)
        return self.execute(context)

    def execute(self, context):
        if context.mode == 'OBJECT' and self.action not in MAPPING:
            return {'CANCELLED'}
        try:
            message = run(context, self.action, self.arg, self.x, self.y)
        except (ValueError, RuntimeError) as error:
            self.report({'WARNING'}, str(error))
            return {'CANCELLED'}
        if self.action in {'PIVOT', 'PIVOT_EDIT', 'PIVOT_RESET', 'CENTER_ALL', 'ANCHOR_TO_ORIGIN', 'CURSOR_TO_ORIGIN'}:
            context.scene.update_tag()
        if message:
            self.report({'INFO'}, message)
        return {'FINISHED'}


def convert_selection(m, source, target, items, variant=''):
    """Selection conversion used by Ctrl+click and the Ctrl+RMB marking menu (Maya Convert Selection)."""
    if variant == 'PERIMETER':
        return m.convert(source, target, items, True)
    if variant == 'CONTAINED':
        nodes = {n for item in items for n in m.item_nodes(source, item)}
        return {i for i in m.items(target) if all(n in nodes for n in m.item_nodes(target, i))}
    if variant in {'LOOP', 'RING'}:
        edges = m.convert(source, 'EDGE', items)
        edges = m.extend_constraint('EDGE', edges, variant)
        return edges if target == 'EDGE' else m.convert('EDGE', target, edges)
    if variant == 'SHELL':
        return m.convert('ISLAND', target, m.convert(source, 'ISLAND', items))
    if variant == 'SHELL_BORDER':
        shells = m.convert(source, 'ISLAND', items)
        nodes = {n for i in shells for n in m.islands[i][1]}
        border = {e for e in m.edges if m.boundary(e) and e[0] in nodes}
        return m.convert('EDGE', target, border) if target != 'EDGE' else border
    return m.convert(source, target, items)


class UVW_OT_mode(bpy.types.Operator):
    bl_idname = "uv_workbench.mode"
    bl_label = "Set or Convert Selection Mode"
    bl_options = {'UNDO'}
    mode: StringProperty(options={'SKIP_SAVE'})
    convert: IntProperty(default=0, options={'SKIP_SAVE'})
    variant: StringProperty(options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return edit_poll(context)

    @classmethod
    def description(cls, context, properties):
        return f"{properties.mode.replace('_', ' ').title()} • Ctrl: convert • Ctrl+Shift: perimeter"

    def invoke(self, context, event):
        if event.ctrl:
            self.convert = 2 if event.shift else 1
        return self.execute(context)

    def execute(self, context):
        leave_corner_selection(context)
        settings = context.scene.uv_workbench
        if not self.convert and not self.variant:
            # A plain mode switch is native and instant; only Ctrl/convert walks the UV topology,
            # which costs seconds on large meshes.
            set_mode(context, self.mode)
            if self.mode == 'ISLAND':
                settings.marking_component = 'SHELL'
            elif settings.marking_component == 'SHELL':
                settings.marking_component = ''
            return {'FINISHED'}
        data = meshes(context)
        old_mode = selection_mode(context)
        variant = self.variant or ('PERIMETER' if self.convert == 2 else '')
        conversions = [(m, convert_selection(m, old_mode, self.mode, m.selected(old_mode), variant))
                       for m in data]
        set_mode(context, self.mode)
        settings = context.scene.uv_workbench
        if self.mode == 'ISLAND':
            settings.marking_component = 'SHELL'
        elif settings.marking_component == 'SHELL':
            settings.marking_component = ''
        for m, items in conversions:
            m.write_selection(self.mode, items)
        return {'FINISHED'}


class UVW_OT_presets(bpy.types.Operator):
    bl_idname = "uv_workbench.preset"
    bl_label = "Set UV Workbench Preset"
    kind: StringProperty(options={'SKIP_SAVE'})
    operation: StringProperty(default="APPLY", options={'SKIP_SAVE'})
    value: FloatProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        s = context.scene.uv_workbench
        if self.kind not in PRESET_DEFAULTS:
            return {'CANCELLED'}
        if self.operation == "SAVE":
            value = getattr(s, self.kind)
            if not any(p.kind == self.kind and abs(p.value - value) < EPSILON for p in s.presets):
                p = s.presets.add()
                p.kind, p.value = self.kind, value
        elif self.operation == "CLEAR":
            for i in reversed(range(len(s.presets))):
                if s.presets[i].kind == self.kind:
                    s.presets.remove(i)
        else:
            setattr(s, self.kind, self.value)
        return {'FINISHED'}

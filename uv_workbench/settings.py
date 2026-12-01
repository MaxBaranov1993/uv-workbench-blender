"""Settings stored with the scene and editable without changing the mesh."""

import bpy
from bpy.props import (
    BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty,
    IntProperty, PointerProperty, StringProperty,
)


def options(*pairs):
    return [(key, label, "") for key, label in pairs]


class UVW_Preset(bpy.types.PropertyGroup):
    kind: StringProperty()
    value: FloatProperty()


def redraw_uv_editors(_owner=None, context=None):
    context = context or bpy.context
    manager = getattr(context, "window_manager", None)
    windows = manager.windows if manager else ()
    for window in windows:
        screen = window.screen
        for area in (screen.areas if screen else ()):
            if area.type == 'IMAGE_EDITOR':
                area.tag_redraw()


class UVW_Group(bpy.types.PropertyGroup):
    """A UV group: a named rectangle of the UV space that shells are unfolded, fitted or packed into.
    RizomUV's island groups with a packing box, shaped for trim sheets (uv_groups.py)."""
    uid: IntProperty()
    u_min: FloatProperty(name="U Min", default=0.0, precision=4, update=redraw_uv_editors)
    u_max: FloatProperty(name="U Max", default=1.0, precision=4, update=redraw_uv_editors)
    v_min: FloatProperty(name="V Min", default=0.0, precision=4, update=redraw_uv_editors)
    v_max: FloatProperty(name="V Max", default=1.0, precision=4, update=redraw_uv_editors)
    color: FloatVectorProperty(name="Colour", subtype='COLOR', size=3, min=0, max=1, default=(.25, .7, 1.0),
                               update=redraw_uv_editors)
    mode: EnumProperty(name="Fit", items=(
        ('FIT', "Fit", "Each shell is scaled to fit inside the region; its proportions stay"),
        ('FILL', "Fill", "Each shell is stretched over the whole region (a straight strip on a trim)"),
        ('FIT_V', "Trim Height", "Horizontal trim: each shell takes the height of the region and keeps its "
                                 "proportions; it may run past the region along U, where the trim repeats"),
        ('FIT_U', "Trim Width", "Vertical trim: each shell takes the width of the region and keeps its "
                                "proportions; it may run past the region along V"),
        ('PACK', "Pack", "The shells are packed side by side inside the region without overlaps"),
        ('STACK', "Stack", "Stack shells on top of each other inside the region, keeping uniform texel density"),
        ('SPREAD_U', "Layout X", "Distribute shells along U inside the region (overlaps allowed) so repeated walls "
                                 "do not show the same texture spot"),
        ('SPREAD_V', "Layout Y", "Distribute shells along V inside the region (overlaps allowed) so repeated walls "
                                 "do not show the same texture spot"),
        ('SPREAD_UV', "Layout XY", "Distribute shells across both U and V inside the region (overlaps allowed) "
                                   "to break texture repetition on modular panels"),
        ('KEEP', "Move Only", "The shells are moved into the region and keep their size (texel density)"),
    ), default='PACK')
    anchor: IntProperty(name="Anchor", default=4, min=0, max=8,
                        description="Corner, side or centre of the region the shells are placed on")
    margin: FloatProperty(name="Margin", default=0.0, min=0.0, max=.45, precision=4,
                          description="Gap kept free along the border of the region, in UV units")
    orient: BoolProperty(name="Auto Orient", default=True,
                         description="Straighten each shell and turn it a quarter where that fits the region better")
    spread_scale: FloatProperty(
        name="Shell Scale", default=1.0, min=0.1, max=1.0, precision=2, subtype='FACTOR',
        description="Size of shells inside the region for Layout X/Y/XY (lower values create more offset room "
                    "for square panels)")
    spread_step: FloatProperty(
        name="Offset Step", default=0.0, min=0.0, max=1.0, precision=3,
        description="Shift between consecutive shells as a fraction of the region (0 = spread evenly across "
                    "the whole region)")
    spread_order: EnumProperty(name="Order", items=(
        ('ANTI_REPEAT', "Anti-Repeat", "Adjacent 3D panels get maximally different UV offsets so stains never repeat"),
        ('SEQUENTIAL', "Sequential", "Shift shells smoothly along their 3D order from one side of the region to the other"),
    ), default='ANTI_REPEAT')
    show: BoolProperty(name="Show", default=True, update=redraw_uv_editors)


def update_navigation_hotkeys(settings, context):
    from .maya_keys import hotkeys_changed
    hotkeys_changed(settings)


def keyboard_profile_get(settings):
    return int(settings.navigation_hotkeys)


def keyboard_profile_set(settings, value):
    settings.navigation_hotkeys = bool(value)


def update_pivot_pin(settings, context):
    from .pivot import pin_changed
    pin_changed(settings, context)


def update_shelf(_settings, context):
    manager = getattr(context, "window_manager", None)
    for window in (manager.windows if manager else ()):
        screen = window.screen
        for area in (screen.areas if screen else ()):
            if area.ui_type in {'VIEW_3D', 'UV'}:
                area.tag_redraw()


class UVW_Settings(bpy.types.PropertyGroup):
    navigation_hotkeys: BoolProperty(name="Maya Hotkeys", default=True, update=update_navigation_hotkeys,
                                     description="Maya 2026 hotkeys (Alt navigation, F frame, Ctrl+1 isolate, Q/W, "
                                                 "Z undo, F8-F12, 1-7 display, X/C/V snapping…). Blender's G/R/S, E, A "
                                                 "and L stay. Off: every key goes back to Blender")

    keyboard_profile: EnumProperty(name="Keyboard Profile", items=(
        ('WORKBENCH', "UV Workbench Only", "Use Blender's keyboard shortcuts with Workbench panels and menus", 0),
        ('HYBRID', "Maya Hybrid", "Use the current Maya-style keys alongside Blender's G/R/S, E, A and L", 1),
    ), get=keyboard_profile_get, set=keyboard_profile_set)

    marking_enabled: BoolProperty(name="Right-click Marking Menus", default=True,
                                  description="Use Workbench marking gestures in the 3D View and UV Editor")
    shelf_enabled: BoolProperty(name="Workbench Shelf", default=True, update=update_shelf,
                                 description="Show modeling shortcuts in the upper editor tool header")
    marking_component: StringProperty(options={'SKIP_SAVE'})
    uv_corner_mode: BoolProperty(options={'SKIP_SAVE'})
    corner_saved_sync: BoolProperty(options={'SKIP_SAVE'})
    corner_saved_sticky: StringProperty(default='SHARED_LOCATION', options={'SKIP_SAVE'})

    interaction: BoolProperty(name="UV Workbench Mouse", default=True,
                              description="Use the Workbench's select modes, selection constraints and click order in the UV Editor")
    mouse_mode: EnumProperty(name="Selection Method", items=options(
        ('PICK', 'Pick/Marquee'), ('DRAG', 'Drag'), ('TWEAK', 'Tweak/Marquee')))
    tweak: EnumProperty(name="Tweak", items=options(('MOVE', 'Move'), ('ROTATE', 'Rotate'), ('SCALE', 'Scale')))
    mesh_vertex: BoolProperty()
    symmetry: EnumProperty(name="Symmetry", items=options(
        ('OFF', 'Off'), ('OBJECT_X', 'Object X'), ('OBJECT_Y', 'Object Y'), ('OBJECT_Z', 'Object Z'),
        ('WORLD_X', 'World X'), ('WORLD_Y', 'World Y'), ('WORLD_Z', 'World Z'), ('TOPO', 'Topology'),
        ('UV_U', 'UV U'), ('UV_V', 'UV V')))
    topo_axis: EnumProperty(name="Topology Axis", items=options(('X', 'X'), ('Y', 'Y'), ('Z', 'Z')))
    sym_uv_axis: EnumProperty(name="Mirror UV Axis", items=options(('UV_U', 'U'), ('UV_V', 'V')))
    sym_side: EnumProperty(name="Source Side", items=options(('LOW', 'Low to High'), ('HIGH', 'High to Low')))
    sym_tolerance: FloatProperty(name="Symmetry Tolerance", default=.01, min=.000001, precision=4)
    sym_center: FloatProperty(name="Mirror Line", default=.5, precision=4)
    selection_constraint: EnumProperty(name="Selection Constraint", items=options(
        ('OFF', 'Off'), ('BACK', 'Back-Facing'), ('FRONT', 'Front-Facing'), ('GEOMETRY', 'Geometry Borders'),
        ('TEXTURE', 'Texture Borders'), ('LOOP', 'UV Edge Loop'), ('RING', 'UV Edge Ring'), ('SHELL', 'UV Shell')))
    transform_constraint: EnumProperty(name="Transform Constraint", items=options(('OFF', 'Off'), ('EDGE', 'Edge Slide')))
    soft_enable: BoolProperty(name="Soft Select")
    soft_space: EnumProperty(name="Falloff Mode", items=options(
        ('VOLUME', 'Volume'), ('SURFACE', 'Surface'), ('GLOBAL', 'Global'), ('OBJECT', 'Object')))
    soft_radius: FloatProperty(name="Radius", default=.15, min=.000001, precision=4)
    soft_curve: EnumProperty(name="Falloff", items=options(
        ('SMOOTH', 'Smooth'), ('LINEAR', 'Linear'), ('SHARP', 'Sharp'), ('ROOT', 'Root'),
        ('CONSTANT', 'Constant'), ('CUSTOM', 'Custom Curve')))
    curve_tree: PointerProperty(type=bpy.types.NodeTree)

    @property
    def soft_curve_node(self):
        tree = self.curve_tree
        if tree is None:
            return None
        return next((n for n in tree.nodes if n.bl_idname == 'ShaderNodeFloatCurve'), None)

    @property
    def soft_mapping(self):
        node = self.soft_curve_node
        return node.mapping if node is not None else None

    pivot_source: EnumProperty(name="Pivot Source", items=options(('SELECTION', 'Selection'), ('AREA', 'UV Area')))
    d_point_target: EnumProperty(name="Hold D Edits", items=(
        # Numbered: files saved before 1.13 keep their choice (Anchor Point was 0, Origin 1).
        ('BOTH', "Anchor + Origin", "Drag the anchor and the origin together, like Maya's single pivot", 2),
        ('ANCHOR', "Anchor Point", "Drag the anchor used for UV rotation and scaling", 0),
        ('ORIGIN', "Origin", "Drag the reference point used by Move to Origin", 1),
    ), default='BOTH')

    # UV groups (uv_groups.py)
    uv_groups: CollectionProperty(type=UVW_Group)
    uv_group_index: IntProperty(name="Active UV Group", default=0, min=0, update=redraw_uv_editors)
    uv_group_uid: IntProperty(default=0, options={'HIDDEN'})
    uv_groups_show: BoolProperty(name="Show UV Groups", default=True, update=redraw_uv_editors,
                                 description="Draw the regions of the UV groups in the UV Editor")
    uv_group_rectify: BoolProperty(
        name="Rectify Quad Shells", default=True,
        description="Unfold to Group turns shells made of a regular grid of quads into straight rectangles")
    uv_group_keep_uv_cuts: BoolProperty(
        name="Keep UV Cuts", default=True,
        description="Preserve existing UV island borders when running Unfold to Group (like Maya/RizomUV Unfold). "
                    "Off: merge touching faces into one shell unless separated by a red seam")
    uv_group_auto_cut: BoolProperty(
        name="Auto Cut Hard", default=True,
        description="Automatically cut closed 3D solids, frames and sharp/hard-angle corners in Unfold to Group "
                    "so hard-surface architecture never crushes into overlapping triangles")
    uv_group_snap: IntProperty(
        name="Snap Divisions", default=32, min=1, max=4096,
        description="Ctrl while drawing or editing a region snaps its borders to this many steps per tile")
    uv_group_auto_fit: BoolProperty(
        name="Auto Fit Shells", default=True,
        description="Automatically refit the group's shells when its region is resized or moved in Edit Region")
    uv_group_link_edges: BoolProperty(
        name="Link Borders", default=False,
        description="Move touching borders of neighbouring groups together so adjacent regions stay docked")

    # 3D View: Maya selection and pivots (select_through.py, pivot.py)
    camera_based_selection: BoolProperty(
        name="Camera-Based Selection", default=False,
        description="Marquee and lasso select only what the camera sees. Off (Maya's default): components "
                    "behind the surface and back-facing ones are selected too")
    select_whole_face: BoolProperty(
        name="Select Whole Faces", default=True,
        description="Maya's Select faces with: Whole face. The marquee takes every face it touches. "
                    "Off: the centre of the face has to be inside the marquee")
    pivot_origin: BoolProperty(
        name="D Also Moves the Origin", default=True,
        description="Edit Mode: hold D and click to set the manipulator pivot and the object's origin together. "
                    "Off: only the manipulator pivot, like Maya's component pivot")
    pivot_pin: BoolProperty(
        name="Pin Component Pivot", default=False, update=update_pivot_pin,
        description="Keep the pivot placed with D when the selection changes. Off (Maya's default): the "
                    "manipulator returns to the selection")
    pivot_snap_position: BoolProperty(
        name="Snap Pivot Position", default=True,
        description="D + click puts the pivot on the vertex, the middle of the edge or the centre of the face "
                    "under the pointer. Off: on the exact point of the surface")
    pivot_snap_orientation: BoolProperty(
        name="Snap Pivot Orientation", default=True,
        description="Edit Mode: D + click also aligns the manipulator axes to the clicked component")
    pivot3d_custom: BoolProperty(options={'HIDDEN'})
    pivot3d_position: BoolProperty(options={'HIDDEN'})
    pivot3d_mode: StringProperty(default='BOUNDING_BOX_CENTER', options={'HIDDEN'})
    pivot3d_cursor: FloatVectorProperty(size=16, options={'HIDDEN'})
    pivot3d_matrix: FloatVectorProperty(size=16, options={'HIDDEN'})
    pivot3d_orientation: StringProperty(options={'HIDDEN'})
    pivot3d_checked: BoolProperty(options={'HIDDEN'})
    pivot_anchor: IntProperty(default=-1, min=-1, max=8)
    custom_anchor_active: BoolProperty()
    custom_anchor_uv: FloatVectorProperty(size=2)
    pivot_manual: BoolProperty()
    pivot_uv: FloatVectorProperty(name="Pivot UV", size=2, default=(.5, .5), precision=4)
    origin_uv: FloatVectorProperty(name="Origin", size=2, default=(0.0, 0.0), precision=4,
                                   description="Reference point for placing the selection's anchor")
    show_origin: BoolProperty(name="Show Origin", default=True, description="Draw the origin marker in the UV Editor")
    pivot_u_min: FloatProperty(name="U Min", default=0.0)
    pivot_u_max: FloatProperty(name="U Max", default=1.0)
    pivot_v_min: FloatProperty(name="V Min", default=0.0)
    pivot_v_max: FloatProperty(name="V Max", default=1.0)

    @property
    def pivot_box(self):
        return ((self.pivot_u_min, self.pivot_u_max), (self.pivot_v_min, self.pivot_v_max))

    move_uv: FloatVectorProperty(name="Position UV", size=2, precision=4)
    move_relative: BoolProperty(name="Relative", default=True)
    nudge: FloatProperty(name="Nudge", default=.1, min=.000001, precision=4)
    move_snap: BoolProperty(name="Step Snap")
    move_step: FloatProperty(name="Increment", default=.1, min=.000001, precision=4)
    retain_spacing: BoolProperty(name="Retain Component Spacing", default=True)
    distribute_u: BoolProperty(name="U", default=True)
    distribute_v: BoolProperty(name="V")
    angle: FloatProperty(name="Degrees", default=90, precision=2)
    rotate_snap: BoolProperty(name="Step Snap")
    rotate_step: FloatProperty(name="Increment", default=15, min=.000001)
    scale: FloatProperty(name="Factor", default=2, precision=4)
    scale_u: BoolProperty(name="U", default=True)
    scale_v: BoolProperty(name="V", default=True)
    scale_snap: BoolProperty(name="Step Snap")
    scale_step: FloatProperty(name="Increment", default=1, min=.000001, precision=4)
    prevent_negative: BoolProperty(name="Prevent Negative Scale", default=True)
    flip_u: BoolProperty(name="U", default=True)
    flip_v: BoolProperty(name="V")
    texel_density: FloatProperty(name="Texel Density (px/unit)", default=128, min=.000001, precision=4)
    map_size: IntProperty(name="Map Size", default=512, min=1, max=65536)
    presets: CollectionProperty(type=UVW_Preset)
    qa_tile_source: EnumProperty(name="Allowed Tiles", items=(
        ('SINGLE', "Single Tile", "Require each island to fit inside this UDIM tile"),
        ('IMAGE', "Image UDIMs", "Use the tiles of the active tiled image, or 1001 for a regular image"),
    ), default='IMAGE')
    qa_tile: IntProperty(name="UDIM Tile", default=1001, min=1001, max=2000)
    qa_density_tolerance: FloatProperty(name="Tolerance (%)", default=10, min=0, max=100, precision=1)

    maya_planar_axis: EnumProperty(name="Planar Direction", items=options(
        ('X', 'X'), ('Y', 'Y'), ('Z', 'Z'), ('B', 'Best Plane')), default='X')
    maya_keep_image_ratio: BoolProperty(name="Keep Image Ratio",
                                          description="Scale U and V equally instead of filling the 0-1 square")
    maya_auto_planes: EnumProperty(name="Projection Planes", items=options(
        ('4', '4'), ('5', '5'), ('6', '6'), ('8', '8'), ('12', '12')), default='6')
    maya_auto_spacing: FloatProperty(name="Spacing (%)", default=.2, min=0, max=5)

    projection_axis: EnumProperty(name="Projection Axis", items=options(
        ('AUTO', 'Auto'), ('X', 'X'), ('Y', 'Y'), ('Z', 'Z')))
    projection_keep_aspect: BoolProperty(name="Keep Aspect Ratio", default=True)
    seam_angle: FloatProperty(name="Seam Angle", default=45, min=0, max=180)
    seam_select: BoolProperty(name="Select Seams Only")
    stitch_reverse: BoolProperty()
    iterations: IntProperty(name="Iterations", default=20, min=1, max=300)
    unfold_axis: EnumProperty(name="Unfold Along", items=options(('U', 'U'), ('V', 'V')))
    unfold_method: EnumProperty(name="Unfold Method", items=options(
        ('ANGLE_BASED', 'Angle Based'), ('CONFORMAL', 'Conformal'), ('MINIMUM_STRETCH', 'Minimum Stretch')),
        default='MINIMUM_STRETCH')
    straight_angle: FloatProperty(name="Tolerance °", default=30, min=0, max=90)
    wand_angle: FloatProperty(name="Flat Angle °", default=15, min=0, max=180,
                              description="Flat Region grows over edges that bend less than this")
    straight_u: BoolProperty(name="U", default=True)
    straight_v: BoolProperty(name="V", default=True)

    snap_u_min: FloatProperty(name="U Min", default=0.0)
    snap_u_max: FloatProperty(name="U Max", default=1.0)
    snap_v_min: FloatProperty(name="V Min", default=0.0)
    snap_v_max: FloatProperty(name="V Max", default=1.0)

    @property
    def snap_box(self):
        return ((self.snap_u_min, self.snap_u_max), (self.snap_v_min, self.snap_v_max))

    snap_reverse: BoolProperty()
    grid_u: IntProperty(name="Grid U", default=10, min=1, max=65536)
    grid_v: IntProperty(name="Grid V", default=10, min=1, max=65536)
    match_tolerance: FloatProperty(name="UV Tolerance", default=.001, min=.000001, precision=5)
    normalize_u: BoolProperty(name="U", default=True)
    normalize_v: BoolProperty(name="V", default=True)
    normalize_keep_aspect: BoolProperty(name="Keep Aspect Ratio", default=True)
    shell_padding: FloatProperty(name="Shell Padding", default=.01, min=0, precision=4)
    layout_margin: FloatProperty(name="Layout Margin", default=.01, min=0, max=.49, precision=4)
    layout_rotate: BoolProperty(name="Rotate", default=True)
    layout_scale: BoolProperty(name="Scale to Fit", default=True)
    layout_udim: EnumProperty(name="Layout Tile", items=options(
        ('ZERO', '0–1 Tile'), ('ORIGINAL_AABB', 'Original Bounds'),
        ('ACTIVE_UDIM', 'Active Tile'), ('CLOSEST_UDIM', 'Closest Tile')), default='ZERO')
    layout_axis: EnumProperty(name="Layout Along", items=options(('U', 'U'), ('V', 'V')))
    stack_tolerance: FloatProperty(name="Similarity Tolerance", default=.03, min=.0001, max=1, precision=4)
    random_u: FloatProperty(name="Max U Offset", default=.1, min=0, precision=3)
    random_v: FloatProperty(name="Max V Offset", default=.1, min=0, precision=3)
    random_rotate: FloatProperty(name="Max Rotation °", default=30, min=0)
    random_scale: FloatProperty(name="Max Scale Change", default=.15, min=0, max=.99)
    random_seed: IntProperty(name="Seed", default=0, min=0)
    measure_mode: EnumProperty(name="Measure Type", items=options(
        ('PIXEL', 'Pixel Distance'), ('U', 'U Distance'), ('V', 'V Distance'), ('ANGLE', 'Angle Between')))
    measurement: FloatProperty(name="Measurement", precision=5)
    brush_radius: IntProperty(name="Brush Radius (px)", default=38, min=2, max=400)
    multicut_snap_step: IntProperty(name="Multi-Cut Snap Step %", default=25, min=1, max=50,
                                    description="Shift snaps cut points and edge loops to this step along the edge")
    multicut_edge_flow: BoolProperty(name="Multi-Cut Edge Flow", default=False,
                                     description="Inserted edge loops follow the surrounding curvature")
    paint_select_radius: IntProperty(name="Tab Paint Radius (px)", default=12, min=2, max=200,
                                     description="Brush size of Maya drag selection (hold Tab and drag)")
    brush_strength: FloatProperty(name="Brush Strength", default=.45, min=.01, max=1, subtype='FACTOR')
    lattice_u: IntProperty(name="Lattice U", default=3, min=2, max=10)
    lattice_v: IntProperty(name="Lattice V", default=3, min=2, max=10)
    display_checker: PointerProperty(type=bpy.types.Image)

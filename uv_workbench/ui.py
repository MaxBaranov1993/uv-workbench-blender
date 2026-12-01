"""Native Blender sidebar for the UV Workbench."""

import bpy

from . import icons, uv_groups
from .command import ACTION_LABELS, PRESET_DEFAULTS, edit_poll
from .interaction import TOOL_NAMES
from .topology import selection_mode


def button(layout, action, text=None, icon='NONE', arg=0, x=0, y=0, depress=False):
    text = text if text is not None else ACTION_LABELS[action]
    icon_value = icons.for_action(action, arg, x, y) if icon == 'NONE' else 0
    if icon_value:
        op = layout.operator("uv_workbench.command", text=text, icon_value=icon_value, depress=depress)
    else:
        op = layout.operator("uv_workbench.command", text=text, icon=icon, depress=depress)
    op.action, op.arg, op.x, op.y = action, arg, x, y
    return op


def tool(layout, action, text=None):
    icon_value = icons.get(icons.TOOL_ICONS.get(action, ""))
    layout.operator("uv_workbench.tool", text=TOOL_NAMES[action] if text is None else text,
                    icon_value=icon_value).tool = action


def pair(layout, left, right):
    row = layout.row(align=True)
    button(row, left)
    button(row, right)
    return row


def axes(layout, settings, u, v):
    layout.prop(settings, u, text="U", toggle=True)
    layout.prop(settings, v, text="V", toggle=True)


def area_fields(layout, settings, key):
    for axis in 'uv':
        row = layout.row(align=True)
        row.label(text=axis.upper())
        for field in ('min', 'max'):
            row.prop(settings, f"{key}_{axis}_{field}", text=field.title())


def anchors(layout, action, active=-1):
    grid = layout.column(align=True)
    for y in (2, 1, 0):
        row = grid.row(align=True)
        row.alignment = 'CENTER'
        for x in range(3):
            i = y * 3 + x
            label = '' if icons.for_action(action, i) else ('↖', '↑', '↗', '←', '•', '→', '↙', '↓', '↘')[(2 - y) * 3 + x]
            button(row, action, text=label, arg=i, depress=active == i)


class UVW_PT_base:
    bl_space_type = 'IMAGE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "UV Workbench"

    @classmethod
    def poll(cls, context):
        return context.area and context.area.ui_type == 'UV'


class UVW_PT_selection(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_selection"
    bl_label = "Selection"

    def draw(self, context):
        layout = self.layout
        if not edit_poll(context):
            layout.label(text="Select a mesh and enter Edit Mode", icon='INFO')
            return
        s = context.scene.uv_workbench
        active = selection_mode(context)
        modes = [('MESH_VERTEX', "Vertex"), ('EDGE', "Edge"), ('FACE', "Face"), ('VERTEX', "UV"), ('ISLAND', "Shell")]
        row = layout.row(align=True)
        row.scale_y = 1.5
        for key, text in modes:
            icon_value = icons.get(icons.MODE_ICONS[key])
            row.operator("uv_workbench.mode", text="" if icon_value else text, icon_value=icon_value,
                         depress=active == key).mode = key
        layout.column(align=True).prop(s, "mouse_mode", expand=True)
        if s.mouse_mode == 'TWEAK':
            layout.prop(s, "tweak", expand=True)
        for field, label in (("symmetry", "Symmetry"), ("selection_constraint", "Selection Constraint"),
                             ("transform_constraint", "Transform Constraint")):
            row = layout.split(factor=.56, align=True)
            row.label(text=label)
            options = row.row(align=True)
            options.prop(s, field, text="")
            if field == "symmetry":
                button(options, 'SYMMETRIZE', "", 'MOD_MIRROR')
        row = layout.row(align=True)
        for selection in ('ALL', 'CLEAR', 'INVERSE'):
            button(row, selection)
        row = layout.row(align=True)
        row.alignment = 'CENTER'
        for action, label in (('SHRINK_LOOP', 'Loop −'), ('SHRINK', 'Shrink'),
                              ('GROW', 'Grow'), ('GROW_LOOP', 'Loop +')):
            button(row, action, text="" if icons.for_action(action) else label)


class UVW_PT_pins(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_pins"
    bl_parent_id = "UVW_PT_selection"
    bl_label = "Pinning"

    def draw(self, context):
        row = self.layout.row(align=True)
        button(row, 'PIN')
        tool(row, 'PIN')
        pair(self.layout, 'UNPIN', 'UNPIN_ALL')
        button(self.layout, 'INVERT_PIN')


class UVW_PT_types(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_types"
    bl_parent_id = "UVW_PT_selection"
    bl_label = "Select By Type"

    def draw(self, context):
        pair(self.layout, 'BACK', 'FRONT')
        pair(self.layout, 'OVERLAP', 'NON_OVERLAP')
        pair(self.layout, 'BORDER', 'UNMAPPED')
        row = self.layout.row(align=True)
        button(row, 'SELECT_SIMILAR')
        button(row, 'SELECT_FLAT')
        row.prop(context.scene.uv_workbench, "wand_angle", text="")


class UVW_PT_soft(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_soft"
    bl_parent_id = "UVW_PT_selection"
    bl_label = "Soft Selection"

    def draw(self, context):
        s = context.scene.uv_workbench
        self.layout.prop(s, "soft_enable")
        col = self.layout.column()
        col.active = s.soft_enable
        col.prop(s, "soft_space")
        col.prop(s, "soft_radius")
        col.prop(s, "soft_curve")
        curve_node = s.soft_curve_node
        if s.soft_curve == 'CUSTOM' and curve_node is not None:
            col.template_curve_mapping(curve_node, "mapping")
        if curve_node is None:
            button(col, 'CURVE_RESET', "Edit Curve", arg=1)
        button(col, 'CURVE_RESET')


class UVW_PT_transform(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_transform"
    bl_label = "Transform"

    def draw(self, context):
        s = context.scene.uv_workbench
        pivot = self.layout.box()
        pivot.label(text="Pivot")
        pivot.prop(s, "d_point_target")
        pivot.prop(s, "pivot_source", expand=True)
        if s.pivot_source == 'AREA':
            area_fields(pivot, s, "pivot")
        anchors(pivot, 'PIVOT', s.pivot_anchor)
        row = pivot.row(align=True)
        tool(row, 'PIVOT')
        button(row, 'PIVOT_RESET', text="Reset")
        if s.pivot_manual:
            pivot.prop(s, "pivot_uv", text="")
        origin = self.layout.box()
        row = origin.row(align=True)
        row.label(text="Origin")
        row.prop(s, "show_origin", text="", icon='HIDE_OFF' if s.show_origin else 'HIDE_ON', emboss=False)
        origin.prop(s, "origin_uv", text="")
        row = origin.row(align=True)
        button(row, 'ORIGIN_ANCHOR', "From Anchor")
        button(row, 'ORIGIN_CURSOR', "From Cursor")
        row = origin.row(align=True)
        button(row, 'ANCHOR_TO_ORIGIN', "Anchor → Origin")
        button(row, 'CURSOR_TO_ORIGIN', "Pivot at Origin")
        row = origin.row(align=True)
        button(row, 'ORIGIN_CENTER', "Origin → Center")
        button(row, 'CENTER_ALL', "Anchor + Origin → Center")
        move = self.layout.box()
        move.label(text="Move")
        move.prop(s, "move_uv", text="")
        row = move.row(align=True)
        button(row, 'READ_POSITION', "Get")
        button(row, 'MOVE', "Apply")
        row.prop(s, "move_relative", text="Relative", toggle=True)
        # Maya's nudge pad: a compact 3×3 arrow block like the pivot grid, then the step amount.
        pad = move.column(align=True)
        for y, items in ((1, ('↖', '↑', '↗')), (0, ('←', '•', '→')), (-1, ('↙', '↓', '↘'))):
            row = pad.row(align=True)
            row.alignment = 'CENTER'
            for x, label in zip((-1, 0, 1), items):
                if x == 0 and y == 0:
                    cell = row.row(align=True)
                    cell.enabled = False
                    cell.operator("uv_workbench.command", text="", icon='BLANK1').action = 'NUDGE'
                    continue
                button(row, 'NUDGE', "" if icons.for_action('NUDGE', 0, x, y) else label, x=x, y=y)
        row = move.row(align=True)
        row.prop(s, "nudge", text="Nudge")
        row.menu("UVW_MT_nudge", text="", icon='PRESET')
        step_row(move, s, "move")
        move.prop(s, "retain_spacing")
        row = move.row(align=True)
        button(row, 'DISTRIBUTE', "Distribute")
        axes(row, s, "distribute_u", "distribute_v")
        rot = self.layout.box()
        row = rot.row(align=True)
        row.prop(s, "angle", text="Rotate")
        row.menu("UVW_MT_angle", text="", icon='PRESET')
        button(row, 'ROTATE', "" if icons.for_action('ROTATE', 1) else "↶", arg=1)
        button(row, 'ROTATE', "" if icons.for_action('ROTATE', -1) else "↷", arg=-1)
        step_row(rot, s, "rotate")
        scale = self.layout.box()
        row = scale.row(align=True)
        row.prop(s, "scale", text="Scale")
        row.menu("UVW_MT_scale", text="", icon='PRESET')
        button(row, 'SCALE', "", 'FULLSCREEN_ENTER')
        axes(row, s, "scale_u", "scale_v")
        step_row(scale, s, "scale")
        scale.prop(s, "prevent_negative")
        row = scale.row(align=True)
        button(row, 'FLIP')
        axes(row, s, "flip_u", "flip_v")
        texel = self.layout.box()
        texel.label(text="Texel Density (px/unit)")
        row = texel.row(align=True)
        button(row, 'TEXEL_GET', "Get")
        row.prop(s, "texel_density", text="")
        row.menu("UVW_MT_texel_density", text="", icon='PRESET')
        button(row, 'TEXEL_SET', "Set")
        texel.prop(s, "map_size")


def step_row(layout, s, kind):
    row = layout.row(align=True)
    row.prop(s, f"{kind}_snap")
    amount = row.row(align=True)
    amount.enabled = getattr(s, f"{kind}_snap")
    amount.prop(s, f"{kind}_step", text="")


class UVW_PT_brushes(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_brushes"
    bl_parent_id = "UVW_PT_transform"
    bl_label = "Tools"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        for left, right in (('GRAB', 'LATTICE'), ('PINCH', 'SMEAR')):
            row = self.layout.row(align=True)
            tool(row, left)
            tool(row, right)
        tool(self.layout, 'MIRROR')


class UVW_PT_create(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_create"
    bl_label = "Create"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        for left, right in (('AUTOMATIC', 'NORMAL'), ('CYLINDER', 'PLANAR'),
                            ('SPHERE', 'BEST_PLANE'), ('CAMERA', 'CONTOUR')):
            pair(self.layout, left, right)


class UVW_PT_cut(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_cut"
    bl_label = "Cut and Sew"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        button(self.layout, 'AUTO_SEAMS')
        row = self.layout.row(align=True)
        button(row, 'CUT')
        tool(row, 'CUT')
        pair(self.layout, 'SHELL', 'SHELL_GRID')
        row = self.layout.row(align=True)
        button(row, 'SEW')
        tool(row, 'SEW')
        row = self.layout.row(align=True)
        button(row, 'STITCH')
        s = context.scene.uv_workbench
        row.prop(s, "stitch_reverse", text="B to A" if s.stitch_reverse else "A to B", toggle=True)


class UVW_PT_unfold(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_unfold"
    bl_label = "Unfold"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        s = context.scene.uv_workbench
        for action in ('OPTIMIZE', 'UNFOLD'):
            row = self.layout.row(align=True)
            button(row, action)
            tool(row, action)
        row = self.layout.row(align=True)
        if 0 <= s.uv_group_index < len(s.uv_groups):
            active = s.uv_groups[s.uv_group_index]
            op = row.operator("uv_workbench.uv_group", text=f"Unfold → {active.name}", icon='UV')
            op.action = 'UNFOLD'
            op.group = s.uv_group_index
            if len(s.uv_groups) > 1:
                row.menu("UVW_MT_uv_group_pick", text="", icon='DOWNARROW_HLT')
        else:
            op = row.operator("uv_workbench.uv_group", text="Unfold to Group", icon='UV')
            op.action = 'UNFOLD'
        row = self.layout.row(align=True)
        button(row, 'UNFOLD_ALONG')
        row.prop(s, "unfold_axis", expand=True)
        row = self.layout.row(align=True)
        button(row, 'STRAIGHTEN')
        row.prop(s, "straight_angle", text="")
        axes(row, s, "straight_u", "straight_v")
        pair(self.layout, 'STRAIGHTEN_SHELL', 'STRAIGHTEN_BORDER')
        button(self.layout, 'RECTIFY')
        row = self.layout.row(align=True)
        button(row, 'STRAIGHTEN_UNFOLD', "Straighten + Unfold")
        button(row, 'STRAIGHTEN_UNFOLD', "H", arg=1)
        button(row, 'STRAIGHTEN_UNFOLD', "V", arg=2)


class UVW_PT_align(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_align"
    bl_label = "Align and Snap"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        s = context.scene.uv_workbench
        align = self.layout.box()
        for items in ((('Left', 0), ('Center U', 1), ('Right', 2)),
                      (('Top', 5), ('Center V', 4), ('Bottom', 3))):
            row = align.row(align=True)
            for label, arg in items:
                button(row, 'ALIGN', label, arg=arg)
        button(align, 'LINEAR')
        snap = self.layout.box()
        snap.label(text="Snap to UV Area")
        anchors(snap, 'SNAP_AREA')
        area_fields(snap, s, "snap")
        row = snap.row(align=True)
        button(row, 'SNAP_TOGETHER')
        row.prop(s, "snap_reverse", text="BA" if s.snap_reverse else "AB", toggle=True)
        button(snap, 'SNAP_STACK')
        pair(snap, 'GRID', 'MATCH')
        row = snap.row(align=True)
        button(row, 'NORMALIZE')
        axes(row, s, "normalize_u", "normalize_v")


class UVW_PT_arrange(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_arrange"
    bl_label = "Arrange and Layout"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        s = context.scene.uv_workbench
        row = self.layout.row(align=True)
        row.prop(s, "shell_padding", text="Padding")
        button(row, 'TARGET', "Target")
        row = self.layout.row(align=True)
        for icon, direction in (('←', 1), ('→', 0), ('↑', 2), ('↓', 3)):
            button(row, 'DISTRIBUTE_SHELLS', "" if icons.for_action('DISTRIBUTE_SHELLS', direction) else icon,
                   arg=direction)
        for left, right in (('ORIENT', 'ORIENT_EDGE'), ('STACK', 'UNSTACK'),
                            ('STACK_ORIENT', 'STACK_SIMILAR'), ('GATHER', 'RANDOM')):
            pair(self.layout, left, right)
        row = self.layout.row(align=True)
        button(row, 'MEASURE')
        row.prop(s, "measure_mode", text="")
        self.layout.label(text=f"{s.measurement:.6g}")
        button(self.layout, 'LAYOUT')
        row = self.layout.row(align=True)
        button(row, 'LAYOUT_ALONG')
        row.prop(s, "layout_axis", expand=True)


class UVW_PT_qa(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_qa"
    bl_label = "UV QA"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        from .uv_qa import CHECKS

        layout = self.layout
        s = context.scene.uv_workbench
        layout.prop(s, "qa_tile_source")
        if s.qa_tile_source == 'SINGLE':
            layout.prop(s, "qa_tile")
        layout.prop(s, "map_size", text="Map Size (px)")
        layout.prop(s, "texel_density", text="Target (px/unit)")
        layout.prop(s, "qa_density_tolerance")
        layout.operator("uv_workbench.qa_scan", icon='VIEWZOOM')
        report = context.window_manager.uv_workbench_qa
        scanned = report.scene == context.scene
        if scanned:
            layout.label(text=f"Last scan · {report.islands} islands")
        for key, label, _ in CHECKS:
            count = f"  ({getattr(report, key.lower())})" if scanned else ""
            layout.operator("uv_workbench.qa_select", text=f"Select {label}{count}").check = key
        layout.operator("uv_workbench.qa_select", text="Select All Issues").check = 'ALL'


class UVW_PT_sets(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_sets"
    bl_label = "UV Sets"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return bool(context.area and context.area.ui_type == 'UV' and context.object and context.object.type == 'MESH')

    def draw(self, context):
        layout = self.layout
        mesh = context.object.data
        layout.label(text=context.object.name, icon='MESH_DATA')
        row = layout.row()
        row.template_list("MESH_UL_uvmaps", "", mesh, "uv_layers", mesh.uv_layers, "active_index", rows=3)
        col = row.column(align=True)
        col.operator("uv_workbench.uv_set", text="", icon='ADD').action = 'NEW'
        col.operator("uv_workbench.uv_set", text="", icon='REMOVE').action = 'DELETE'
        col.separator()
        col.operator("uv_workbench.uv_set", text="", icon='TRIA_UP').action = 'UP'
        col.operator("uv_workbench.uv_set", text="", icon='TRIA_DOWN').action = 'DOWN'
        for items in ((('COPY', 'Copy'), ('PASTE', 'Paste')),
                      (('DUPLICATE', 'Duplicate'), ('PROPAGATE', 'Propagate')),
                      (('SHARED', 'Select Instances'), ('LINK', 'Link Material')),
                      (('TEXTURE', 'Auto-load Texture'),)):
            row = layout.row(align=True)
            for action, label in items:
                row.operator("uv_workbench.uv_set", text=label,
                             icon_value=icons.get(icons.UV_SET_ICONS.get(action, ""))).action = action
            if len(items) == 1:
                row.operator("uv.export_layout", text="UV Snapshot", icon_value=icons.get("UVEditorSnapshot"))


class UVW_PT_options(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_options"
    bl_label = "Workbench Options"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        s = context.scene.uv_workbench
        layout = self.layout
        layout.prop(s, "interaction")
        layout.prop(s, "marking_enabled")
        layout.prop(s, "shelf_enabled")
        layout.prop(s, "keyboard_profile")
        icons.draw_icon_set(layout)
        layout.prop(s, "paint_select_radius")
        for label, fields in (
            ("Symmetry", ("sym_uv_axis", "sym_center", "sym_side", "sym_tolerance", "topo_axis")),
            ("Brush and Lattice", ("brush_radius", "brush_strength", "lattice_u", "lattice_v")),
            ("Projection", ("maya_planar_axis", "maya_keep_image_ratio", "maya_auto_planes", "maya_auto_spacing",
                            "projection_keep_aspect")),
            ("Seams and Unfold", ("seam_angle", "seam_select", "iterations", "unfold_method")),
            ("Snap and Match", ("grid_u", "grid_v", "match_tolerance", "normalize_keep_aspect")),
            ("Layout", ("layout_margin", "layout_rotate", "layout_scale", "layout_udim", "stack_tolerance")),
            ("Randomize Shells", ("random_u", "random_v", "random_rotate", "random_scale", "random_seed")),
        ):
            box = layout.box()
            box.label(text=label)
            for name in fields:
                box.prop(s, name)
        button(layout, 'CLEAR_SETTINGS')
        layout.operator("wm.url_open", text="UV Toolkit Reference", icon='HELP').url = (
            "https://help.autodesk.com/cloudhelp/2024/ENU/Maya-Modeling/files/GUID-73BF7546-3BF2-44F3-9192-15A024CEC173.htm")


class UVW_PT_display(UVW_PT_base, bpy.types.Panel):
    bl_idname = "UVW_PT_display"
    bl_label = "Display"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        space = context.space_data
        uv = space.uv_editor
        self.layout.template_ID(space, "image", open="image.open")
        button(self.layout, 'CHECKER', "Checker")
        self.layout.prop(space, "display_channels", text="Channels")
        for field in ("show_faces", "show_stretch", "show_grid_over_image", "edge_display_type", "uv_opacity"):
            self.layout.prop(uv, field)
        self.layout.operator("uv_workbench.isolate", text="Isolate Selection")
        self.layout.prop(context.tool_settings, "show_uv_local_view", text="Show Same Material")
        self.layout.operator("uv.export_layout", text="UV Snapshot")


def preset_menu(kind):
    def draw(self, context):
        s = context.scene.uv_workbench
        values = sorted(set(PRESET_DEFAULTS[kind] + tuple(p.value for p in s.presets if p.kind == kind)))
        for value in values:
            op = self.layout.operator("uv_workbench.preset", text=f"{value:.5g}")
            op.kind, op.value = kind, value
        self.layout.separator()
        for action, label in (('SAVE', 'Save Current Value'), ('CLEAR', 'Clear Custom Presets')):
            op = self.layout.operator("uv_workbench.preset", text=label)
            op.kind, op.operation = kind, action
    name = f"UVW_MT_{kind}"
    return type(name, (bpy.types.Menu,), {'bl_idname': name, 'bl_label': "Presets", 'draw': draw})


classes = tuple(map(preset_menu, PRESET_DEFAULTS)) + (
    UVW_PT_selection, UVW_PT_pins, UVW_PT_types, UVW_PT_soft, UVW_PT_transform, UVW_PT_brushes,
    UVW_PT_create, UVW_PT_cut, UVW_PT_unfold, UVW_PT_align, UVW_PT_arrange, uv_groups.UVW_PT_groups, UVW_PT_qa, UVW_PT_sets, UVW_PT_display, UVW_PT_options,
)

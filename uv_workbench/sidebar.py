"""Open UV Workbench when a UV Editor becomes active."""

from math import cos, pi, sin

import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from .interaction import moving_origin


_opened = set()
_ORIGIN_HANDLE = []


def draw_origin():
    """Origin marker: the reference point that 'Move to Origin' places the selection's anchor on."""
    context = bpy.context
    area, region = context.area, context.region
    if area is None or area.ui_type != 'UV' or region is None or region.type != 'WINDOW':
        return
    scene = context.scene
    settings = getattr(scene, "uv_workbench", None) if scene else None
    if settings is None or not settings.show_origin or context.mode != 'EDIT_MESH' or moving_origin(context):
        return
    x, y = region.view2d.view_to_region(*settings.origin_uv, clip=False)
    scale = (context.preferences.system.ui_scale or 1.0) if context.preferences else 1.0
    r = 7 * scale
    ring = [(x + r * cos(i * pi / 12), y + r * sin(i * pi / 12)) for i in range(25)]
    cross = [(x - 2 * r, y), (x - r * .4, y), (x + r * .4, y), (x + 2 * r, y),
             (x, y - 2 * r), (x, y - r * .4), (x, y + r * .4), (x, y + 2 * r)]
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    depth = gpu.state.depth_test_get()
    gpu.state.depth_test_set('NONE')
    gpu.state.blend_set('ALPHA')
    gpu.state.line_width_set(2.0)
    shader.bind()
    for color, width in (((0, 0, 0, .7), 4.0), ((1.0, .78, .1, 1.0), 2.0)):
        gpu.state.line_width_set(width)
        shader.uniform_float("color", color)
        batch_for_shader(shader, 'LINE_STRIP', {'pos': ring}).draw(shader)
        batch_for_shader(shader, 'LINES', {'pos': cross}).draw(shader)
    gpu.state.line_width_set(1.0)
    gpu.state.blend_set('NONE')
    gpu.state.depth_test_set(depth)


def _open_in_active_uv_editors():
    manager = bpy.context.window_manager
    current = set()
    if manager is None:
        return 0.4
    prefs = bpy.context.preferences
    scale = (prefs.system.ui_scale or 1.0) if prefs else 1.0
    for window in manager.windows:
        screen = window.screen
        if screen is None:
            continue
        for area in screen.areas:
            if area.ui_type != 'UV':
                continue
            key = (window.as_pointer(), screen.as_pointer(), area.as_pointer())
            current.add(key)
            if key in _opened:
                continue
            space = area.spaces.active
            if not space.show_region_ui:
                # Keep a usable UV canvas in narrow splits. Users can still open the sidebar with N.
                if area.width < 280 * scale:
                    continue
                space.show_region_ui = True
                area.tag_redraw()
                continue
            region = next((r for r in area.regions if r.type == 'UI'), None)
            if region is None or region.width <= 1:
                continue
            if region.is_property_readonly('active_panel_category'):
                _opened.add(key)
                continue
            try:
                region.active_panel_category = "UV Workbench"
            except (TypeError, ValueError):
                # Blender creates the list of tab categories on the next draw.
                area.tag_redraw()
                continue
            _opened.add(key)
            area.tag_redraw()
    _opened.intersection_update(current)
    return 0.4


def register():
    _ORIGIN_HANDLE.append(bpy.types.SpaceImageEditor.draw_handler_add(draw_origin, (), 'WINDOW', 'POST_PIXEL'))
    if not bpy.app.background and not bpy.app.timers.is_registered(_open_in_active_uv_editors):
        bpy.app.timers.register(_open_in_active_uv_editors, first_interval=0.2, persistent=True)


def unregister():
    while _ORIGIN_HANDLE:
        bpy.types.SpaceImageEditor.draw_handler_remove(_ORIGIN_HANDLE.pop(), 'WINDOW')
    if bpy.app.timers.is_registered(_open_in_active_uv_editors):
        bpy.app.timers.unregister(_open_in_active_uv_editors)
    _opened.clear()

"""UV Workbench for Blender, an independent Blender-native UV Toolkit."""

bl_info = {
    "name": "UV Workbench",
    "author": "UV Workbench contributors",
    "version": (1, 15, 0),
    "blender": (5, 2, 0),
    "location": "3D View and UV Editor > Tool Header / Right Mouse / Sidebar",
    "description": "UV editing, modeling tools, and context-sensitive marking menus",
    "category": "UV",
}

import importlib
import sys

import bpy
from bpy.props import BoolProperty, PointerProperty

# F3 → Reload Scripts re-imports only this file; reload the submodules too (dependencies first),
# otherwise the old panel and menu code keeps running until Blender restarts.
for _name in ("settings", "topology", "edit", "projection", "command", "interaction", "icons", "uv_qa", "uv_groups", "ui", "uv_sets", "modeling",
              "viewport_shells", "selection_path", "mesh_extras", "cut_loops", "cut_path", "multicut", "pivot", "mm_engine", "marking", "mm_menus", "navigation", "sidebar", "maya_keys", "paint_select", "same_geometry", "merge_shells", "select_guard", "select_through", "shelf"):
    _module = sys.modules.get(f"{__name__}.{_name}")
    if _module is not None:
        importlib.reload(_module)

from . import (command, icons, interaction, marking, maya_keys, mesh_extras, modeling, multicut, pivot, select_guard, select_through, navigation, paint_select, settings, shelf, sidebar,
               ui, uv_groups, uv_sets, uv_qa, viewport_shells)


_CLASSES = (
    icons.UVW_AddonPreferences, settings.UVW_Preset, settings.UVW_Group, settings.UVW_Settings, command.UVW_OT_command, command.UVW_OT_mode,
    command.UVW_OT_presets, interaction.UVW_OT_mouse_select, interaction.UVW_OT_tool, uv_sets.UVW_OT_uv_set,
    viewport_shells.UVW_OT_viewport_shell_select, interaction.UVW_OT_hold_point,
) + mesh_extras.classes + multicut.classes + uv_qa.classes + uv_groups.classes + ui.classes + modeling.classes + marking.classes + navigation.classes + maya_keys.classes + paint_select.classes + pivot.classes + select_through.classes + shelf.classes
_KEYMAPS = []


def register_keymaps():
    config = bpy.context.window_manager.keyconfigs.addon
    if config is None:
        return
    # Maya hotkeys first: items added later with head=True are evaluated before them.
    maya_keys.register_keymaps(config, _KEYMAPS)
    paint_select.register_keymaps(config, _KEYMAPS)
    select_through.register_keymaps(config, _KEYMAPS)
    km = config.keymaps.new(name="UV Editor", space_type='EMPTY')
    item = km.keymap_items.new("uv_workbench.hold_point", 'D', 'PRESS', head=True)
    _KEYMAPS.append((km, item))
    for key, mode, alt in (('F9', 'MESH_VERTEX', False), ('F10', 'EDGE', False), ('F11', 'FACE', False),
                           ('F12', 'VERTEX', False), ('F12', 'ISLAND', True)):
        for ctrl, shift in ((False, False), (True, False), (True, True)):
            maya_keys.bind(_KEYMAPS, km, key, op="uv_workbench.mode", props={"mode": mode},
                           alt=alt, ctrl=ctrl, shift=shift)
    for button in ('LEFTMOUSE', 'MIDDLEMOUSE'):
        for ctrl, shift in ((False, False), (True, False), (False, True), (True, True)):
            item = km.keymap_items.new("uv_workbench.mouse_select", button, 'PRESS', ctrl=ctrl, shift=shift, head=True)
            item.properties.button = button
            _KEYMAPS.append((km, item))

    object_mode = config.keymaps.new(name="Object Mode", space_type='EMPTY')
    edit_mesh = config.keymaps.new(name="Mesh", space_type='EMPTY')
    for ctrl, shift in ((False, False), (True, False), (False, True), (True, True)):
        item = edit_mesh.keymap_items.new("uv_workbench.viewport_shell_select", 'LEFTMOUSE', 'PRESS',
                                           ctrl=ctrl, shift=shift, head=True)
        _KEYMAPS.append((edit_mesh, item))
    for keymap in (object_mode, edit_mesh, km):
        # Alt+RMB is Maya's dolly now; Blender's context menu is an item in the RMB marking menu.
        for variant, shift, ctrl, alt in (('MAIN', False, False, False), ('TOOLS', True, False, False),
                                         ('CONVERT', False, True, False)):
            item = keymap.keymap_items.new("uv_workbench.marking", 'RIGHTMOUSE', 'PRESS',
                                          shift=shift, ctrl=ctrl, alt=alt, head=True)
            item.properties.variant = variant
            _KEYMAPS.append((keymap, item))
    # A stays Blender's Select All (by request); Cmd+A selects all too.
    for keymap, operator in ((object_mode, "object.select_all"), (edit_mesh, "mesh.select_all"),
                             (km, "uv.select_all")):
        maya_keys.bind(_KEYMAPS, keymap, 'A', op=operator, props={"action": "SELECT"}, oskey=True)
    view = config.keymaps.new(name="3D View", space_type='VIEW_3D')
    for keymap in (view, object_mode, edit_mesh, km):
        bindings = [('F', False, 'SELECTED')]
        if keymap != km:
            bindings.extend([('F', True, 'SELECTED_VIEWS'), ('A', True, 'ALL_VIEWS')])
        for key, shift, operation in bindings:
            item = keymap.keymap_items.new("uv_workbench.frame", key, 'PRESS', shift=shift, head=True)
            item.properties.operation = operation
            _KEYMAPS.append((keymap, item))
        # Isolate Select: Ctrl+1 (Maya default) and Shift+1, both toggle back to the previous visibility.
        # With Preferences → Input → Emulate Numpad the top-row 1 arrives as Numpad 1, so bind that too.
        prefs = bpy.context.preferences
        keys = ('ONE', 'NUMPAD_1') if prefs and prefs.inputs.use_emulate_numpad else ('ONE',)
        for key in keys:
            for ctrl, shift in ((True, False), (False, True)):
                item = keymap.keymap_items.new("uv_workbench.isolate", key, 'PRESS', ctrl=ctrl, shift=shift, head=True)
                item.properties.from_hotkey = True
                _KEYMAPS.append((keymap, item))
    bpy.context.window_manager.keyconfigs.update()


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.uv_workbench = PointerProperty(type=settings.UVW_Settings)
    bpy.types.WindowManager.uv_workbench_qa = PointerProperty(type=uv_qa.UVW_QA_Report, options={'SKIP_SAVE'})
    bpy.types.WindowManager.uv_workbench_tool_running = BoolProperty(options={'SKIP_SAVE'})
    modeling.register_icons()
    icons.register()
    register_keymaps()
    sidebar.register()
    uv_groups.register()
    shelf.register()
    select_guard.register()
    pivot.register()


def unregister():
    interaction.end_point_edits()
    maya_keys.restore_holds()
    select_through.end_all()
    multicut.end_all()
    pivot.unregister()
    select_guard.unregister()
    shelf.unregister()
    uv_groups.unregister()
    sidebar.unregister()
    modeling.unregister_icons()
    icons.unregister()
    marking._TARGETS.clear()
    for km, item in _KEYMAPS:
        try:
            km.keymap_items.remove(item)
        except (RuntimeError, ReferenceError, ValueError):
            pass
    _KEYMAPS.clear()
    bpy.context.window_manager.keyconfigs.update()
    del bpy.types.WindowManager.uv_workbench_qa
    del bpy.types.WindowManager.uv_workbench_tool_running
    del bpy.types.Scene.uv_workbench
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)

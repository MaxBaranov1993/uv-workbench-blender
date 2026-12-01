"""Keep the user's component mode while Quad Draw (Blender's Poly Build tool) works.

Every Poly Build action adds Vertex Select to the current mode (Blender's polybuild operators call
"selectmode ensure VERT"), so after one stroke in Face mode both vertices and faces are lit in the header and
Blender treats the selection as mixed. Maya's Quad Draw never changes the selection mode. When the mode gains
vertices while Poly Build is the active tool, the previous single mode comes back once the action has finished.
"""

import bpy

_OWNER = object()
_STATE = {"last": None, "pending": False}


def poly_build_active(context):
    workspace = getattr(context, "workspace", None)
    if workspace is None:
        return False
    try:
        tool = workspace.tools.from_space_view3d_mode('EDIT_MESH', create=False)
    except (TypeError, RuntimeError, AttributeError):
        return False
    return tool is not None and tool.idname == 'builtin.poly_build'


def restore(previous, mixed):
    context = bpy.context
    try:
        tools = context.scene.tool_settings
    except AttributeError:
        return None
    wm = context.window_manager
    if any(window.modal_operators for window in wm.windows):
        return .1  # the Poly Build stroke is still running
    _STATE["pending"] = False
    if context.mode == 'EDIT_MESH' and tuple(tools.mesh_select_mode) == mixed:
        tools.mesh_select_mode = previous
        _STATE["last"] = previous
    return None


def changed():
    context = bpy.context
    tools = getattr(getattr(context, "scene", None), "tool_settings", None)
    if tools is None:
        return
    mode = tuple(tools.mesh_select_mode)
    previous, _STATE["last"] = _STATE["last"], mode
    if (previous is None or _STATE["pending"] or sum(previous) != 1 or previous[0] or not mode[0]
            or tuple(mode[1:]) != tuple(previous[1:]) or not poly_build_active(context)):
        return
    _STATE["pending"] = True
    bpy.app.timers.register(lambda: restore(previous, mode), first_interval=.05)


def subscribe(*_args):
    bpy.msgbus.clear_by_owner(_OWNER)
    bpy.msgbus.subscribe_rna(key=(bpy.types.ToolSettings, "mesh_select_mode"), owner=_OWNER, args=(),
                             notify=changed)
    try:
        _STATE["last"] = tuple(bpy.context.scene.tool_settings.mesh_select_mode)
    except AttributeError:
        _STATE["last"] = None


@bpy.app.handlers.persistent
def on_load(*_args):
    subscribe()


@bpy.app.handlers.persistent
def on_depsgraph(*_args):
    # Operators (Poly Build, select_mode) change the mode in C without a msgbus notification; every mesh edit
    # ends with a depsgraph update, so the mode is compared here as well.
    try:
        changed()
    except (AttributeError, ReferenceError):
        pass


def register():
    subscribe()
    if on_load not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(on_load)
    if on_depsgraph not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(on_depsgraph)


def unregister():
    bpy.msgbus.clear_by_owner(_OWNER)
    if on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_load)
    if on_depsgraph in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(on_depsgraph)
    _STATE.update(last=None, pending=False)

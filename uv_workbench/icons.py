"""Icons for the UV Toolkit sidebar, the marking menus and the Workbench shelf.

icons/workbench holds the add-on's own artwork (drawn by tools/make_workbench_icons.py) and is
published. icons/maya is optional: PNGs exported from a local, licensed Maya 2026 with
``resourceManager -saveAs`` under the same names. They are Autodesk artwork for personal use, never
published (git-ignored); when present they replace the matching Workbench icons. Every button falls
back to a Blender icon when neither file exists.
"""

from pathlib import Path

import bpy
import bpy.utils.previews

_SET = None
WORKBENCH_FOLDER = Path(__file__).with_name("icons") / "workbench"
FOLDER = Path(__file__).with_name("icons") / "maya"

ACTION_ICONS = {
    'SYMMETRIZE': "polySymmetrizeUV", 'SHRINK_LOOP': "shrinkUVSelectionAlongLoop", 'SHRINK': "shrinkUVSelection",
    'GROW': "growUVSelection", 'GROW_LOOP': "growUVSelectionAlongLoop",
    'PIN': "polyPinUV", 'INVERT_PIN': "invertUVpinning", 'UNPIN': "unpinUV", 'UNPIN_ALL': "unpinAllUV",
    'BACK': "selectBackFacingUV", 'FRONT': "selectFrontFacingUV", 'OVERLAP': "selectOverlappingUV",
    'NON_OVERLAP': "selectNonOverlappingUV", 'BORDER': "selectTextureBorders", 'UNMAPPED': "selectUnmapedFace",
    'DISTRIBUTE': "UVDistributeUVs", 'SCALE': "polyScaleUV", 'FLIP': "polyFlipUV",
    'AUTOMATIC': "polyAutoProj", 'NORMAL': "polyNormalProj", 'CYLINDER': "polyCylProj", 'PLANAR': "polyPlanProj",
    'SPHERE': "polySphereProj", 'BEST_PLANE': "polyBestPlanProj", 'CAMERA': "polyCameraProj",
    'CONTOUR': "polyContourProj", 'AUTO_SEAMS': "polyAutoSeams", 'CUT': "polyCutUV", 'SHELL': "polyCreateUVShell",
    'SHELL_GRID': "polyUVRectangle", 'SEW': "polySewUV", 'STITCH': "polyUVMultiStitch",
    'OPTIMIZE': "polyOptimizeUV", 'UNFOLD': "polyUnfoldUV", 'UNFOLD_ALONG': "polyUnfoldUV",
    'STRAIGHTEN': "polyStraightenUV", 'STRAIGHTEN_SHELL': "polyStraightenUVShell",
    'STRAIGHTEN_BORDER': "polyStraightenUVBorder", 'LINEAR': "polyAlignUVLinear",
    'SNAP_TOGETHER': "polyUVSnapPoints", 'SNAP_STACK': "polyUVSnapStackShells", 'GRID': "polyGridUV",
    'MATCH': "polyMatchUV", 'NORMALIZE': "polyNormalizeUV", 'ORIENT': "polyOrientShell",
    'ORIENT_EDGE': "polyOrientToEdge", 'STACK': "polyStackShell", 'UNSTACK': "polyUnstackShell",
    'STACK_ORIENT': "polyStackOrient", 'STACK_SIMILAR': "polyStackSimilarShells", 'GATHER': "polyGatherShell",
    'RANDOM': "polyRandomizeShell", 'MEASURE': "polyMeasureUV", 'LAYOUT': "polyLayoutUV",
    'LAYOUT_ALONG': "polyLayoutUVDirectional", 'UNITIZE': "polyUnitizeUVs", 'CYCLE': "cycleUVs",
    'CHECKER': "UVEditorCheckered", 'TARGET': "UVDistributeShells",
}
TOOL_ICONS = {
    'PIN': "pinUVTool", 'CUT': "cutUVTool", 'SEW': "sewUVTool", 'GRAB': "grabUVTool", 'PINCH': "pinchUVTool",
    'SMEAR': "smearUVTool", 'MIRROR': "symmetrizeUVTool", 'OPTIMIZE': "optimizeUVTool", 'UNFOLD': "unfoldUVTool",
    'LATTICE': "UVLatticeTool", 'PIVOT': "UVPivotCenter",
}
MODE_ICONS = {'MESH_VERTEX': "UVEditorVertex", 'EDGE': "UVEditorEdge", 'FACE': "UVEditorFace",
              'VERTEX': "UVEditorUV", 'ISLAND': "UVEditorShell"}
UV_SET_ICONS = {'PROPAGATE': "polyPropagateUVSet", 'DUPLICATE': "polyDuplicateUVSet", 'COPY': "polyCopyUV",
                'NEW': "polyCreateUVSet", 'LINK': "UVLinkingEditor", 'SHARED': "polyShareInstancesSelect",
                'TEXTURE': "loadLinkedTextureAutomatic", 'SNAPSHOT': "UVEditorSnapshot"}
GRID = ('TopLeft', 'Top', 'TopRight', 'Left', 'Center', 'Right', 'BottomLeft', 'Bottom', 'BottomRight')
NUDGE = {(-1, 1): "moveUVUpLeft", (0, 1): "moveUVUp", (1, 1): "moveUVUpRight", (-1, 0): "moveUVLeft",
         (1, 0): "moveUVRight", (-1, -1): "moveUVDownLeft", (0, -1): "moveUVDown", (1, -1): "moveUVDownRight"}
ALIGN = {0: "UVAlignLeft", 1: "UVAlignMiddleU", 2: "UVAlignRight", 3: "UVAlignBottom", 4: "UVAlignMiddleV",
         5: "UVAlignTop"}
SHELL_ARROWS = {0: "nudgeRight", 1: "nudgeLeft", 2: "nudgeUp", 3: "nudgeDown"}


def icon_set():
    addon = bpy.context.preferences.addons.get(__package__)
    return getattr(getattr(addon, "preferences", None), "icon_set", 'WORKBENCH')


def maya_available():
    return FOLDER.is_dir() and any(FOLDER.glob("*.png"))


def reload(_self=None, context=None):
    unregister()
    register()
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


class UVW_AddonPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    icon_set: bpy.props.EnumProperty(name="Icon Set", items=(
        ('WORKBENCH', "Workbench", "The add-on's own icons", 0),
        ('MAYA', "Maya (local)", "Maya UV Toolkit icons exported from your licensed Maya into icons/maya; "
                                 "missing files fall back to Workbench icons", 1),
    ), update=reload)

    def draw(self, _context):
        draw_icon_set(self.layout)


def draw_icon_set(layout):
    addon = bpy.context.preferences.addons.get(__package__)
    if addon is None or addon.preferences is None:
        return
    layout.prop(addon.preferences, "icon_set")
    if addon.preferences.icon_set == 'MAYA' and not maya_available():
        layout.label(text="No Maya icons in icons/maya: using Workbench icons", icon='INFO')


def register():
    global _SET
    _SET = bpy.utils.previews.new()
    # Later folders win: local Maya artwork, when chosen in the preferences, replaces the Workbench drawing.
    folders = (WORKBENCH_FOLDER, FOLDER) if icon_set() == 'MAYA' else (WORKBENCH_FOLDER,)
    paths = {path.stem: path for folder in folders if folder.is_dir()
             for path in sorted(folder.glob("*.png"))}
    if paths:
        for path in paths.values():
            # force_reload: after Reload Scripts or disabling/enabling the add-on Blender may still hold
            # the freed previews of the previous collection for these paths. Reading the sizes loads the
            # pixels now; deferred loading never finished in the tool header and the shelf showed blank
            # (or spinning) buttons.
            preview = _SET.load(path.stem, str(path), 'IMAGE', force_reload=True)
            preview.icon_size[:]
            preview.image_size[:]


def unregister():
    global _SET
    if _SET is not None:
        bpy.utils.previews.remove(_SET)
        _SET = None


def get(name):
    return _SET[name].icon_id if _SET is not None and name and name in _SET else 0


def for_action(action, arg=0, x=0.0, y=0.0):
    if action in {'PIVOT', 'SNAP_AREA'}:
        # Workbench anchors count from the bottom-left; Maya names them from the top-left.
        row, column = divmod(arg, 3)
        name = GRID[(2 - row) * 3 + column]
        return get(("UVPivot" if action == 'PIVOT' else "UVSnap") + name)
    if action == 'NUDGE':
        return get(NUDGE.get((int(x), int(y)), ""))
    if action == 'ALIGN':
        return get(ALIGN.get(arg, ""))
    if action == 'ROTATE':
        return get("polyRotateUVCCW" if arg > 0 else "polyRotateUVCW")
    if action == 'DISTRIBUTE_SHELLS':
        return get(SHELL_ARROWS.get(arg, ""))
    return get(ACTION_ICONS.get(action, ""))

"""Maya UV Toolkit icons for the sidebar.

The PNGs in icons/maya were exported from the local Maya 2026 install with
``resourceManager -saveAs``. They are Autodesk artwork for personal use with a licensed
Maya; do not redistribute that folder. Every button falls back to a Blender icon when a
file is missing.
"""

from pathlib import Path

import bpy
import bpy.utils.previews

_SET = None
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
    'LATTICE': "UVLatticeTool",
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


def register():
    global _SET
    _SET = bpy.utils.previews.new()
    if FOLDER.is_dir():
        for path in FOLDER.glob("*.png"):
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

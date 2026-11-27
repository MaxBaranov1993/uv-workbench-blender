"""Build the Workbench Shelf icons from a local, licensed Maya (personal use only).

Run with Maya's interpreter:
    mayapy tools/make_shelf_icons.py [ADDON_DIR/uv_workbench/icons/maya]

Exports the P62 Assets shelf artwork with ``resourceManager -saveAs`` and bakes Maya's
overlay labels (Hist, NH, Inve, RT, FT, BP) into 64x64 PNGs named ``shelf_<action>.png``.
The result is Autodesk artwork: keep it out of public packages (see .gitignore).
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SPEC = {
    'HISTORY': ("menuIconEdit", "Hist"), 'NON_DEFORM': ("menuIconEdit", "NH"),
    'INVERT': ("menuIconSelect", "Inve"), 'RESET': ("menuIconModify", "RT"),
    'FREEZE': ("menuIconModify", "FT"), 'CENTER': ("CenterPivot", None),
    'BAKE_PIVOT': ("menuIconModify", "BP"), 'FACE_NORMALS': ("polyNormalSetToFace", None),
    'CONTIGUOUS': ("polyLoopEdge", None), 'PERIMETER': ("polyConvertToEdgePerimeter", None),
}
SIZE = 64


def main():
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "uv_workbench/icons/maya"
    target.mkdir(parents=True, exist_ok=True)
    import maya.standalone
    maya.standalone.initialize(name='python')
    import maya.cmds as cmds
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QImage, QPainter
    app = QGuiApplication.instance() or QGuiApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        for name in {icon for icon, _ in SPEC.values()}:
            cmds.resourceManager(saveAs=(name + ".png", os.path.join(tmp, name + ".png")))
        for key, (icon, label) in SPEC.items():
            base = QImage(os.path.join(tmp, icon + ".png")).scaled(
                SIZE, SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            image = QImage(SIZE, SIZE, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            painter = QPainter(image)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setRenderHint(QPainter.TextAntialiasing)
            painter.drawImage(0, 0, base)
            if label:
                font = QFont("Helvetica Neue")
                font.setStretch(QFont.Condensed)
                font.setBold(True)
                font.setPixelSize(29)
                width = min(SIZE, QFontMetrics(font).horizontalAdvance(label) + 6)
                rect = QRectF((SIZE - width) / 2, SIZE - 30, width, 30)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 0, 0, 150))
                painter.drawRoundedRect(rect, 4, 4)
                painter.setFont(font)
                painter.setPen(QColor(220, 220, 220))
                painter.drawText(rect, Qt.AlignCenter, label)
            painter.end()
            image.save(str(target / f"shelf_{key.lower()}.png"))
    del app
    maya.standalone.uninitialize()
    print(f"Saved {len(SPEC)} shelf icons to {target}")


if __name__ == "__main__":
    main()

"""Draw the UV Workbench PNGs and review sheet with PySide6.

Run with Python + PySide6 or Maya's mayapy. No Blender or Maya session is needed.
The drawings use a 32-unit canvas, with positive Y pointing down.
"""

import math
import os
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QGuiApplication, QImage, QPainter, QPainterPath,
    QPen, QPolygonF,
)

ROOT = Path(__file__).resolve().parents[1]
ICON_DIR = ROOT / "uv_workbench" / "icons" / "workbench"
SHEET = ROOT / "tools" / "icon_sheet.png"

PAPER = "#dae2e8"
SOFT = "#98aab9"
BLUE = "#72a2df"
FILL = "#446a99"
DEEP = "#304963"
AMBER = "#ffb450"
GREEN = "#90d398"
RED = "#f1847f"
INK = "#202936"
BG = "#2b2b2b"
SIZE = 64


class Drawing:
    """Rounded strokes and solid shapes shared across the icon families."""

    def __init__(self, painter):
        self.p = painter

    def paint(self, fill, stroke, width):
        self.p.setBrush(QBrush(QColor(fill)) if fill else Qt.NoBrush)
        if stroke:
            pen = QPen(QColor(stroke), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            self.p.setPen(pen)
        else:
            self.p.setPen(Qt.NoPen)

    def line(self, pts, color=PAPER, w=2):
        self.paint(None, color, w)
        self.p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in pts]))

    def poly(self, pts, fill=FILL, stroke=PAPER, w=1.8):
        self.paint(fill, stroke, w)
        self.p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

    def box(self, x, y, width, height, fill=FILL, stroke=None, w=1.8, r=0):
        self.paint(fill, stroke, w)
        self.p.drawRoundedRect(QRectF(x, y, width, height), r, r)

    def oval(self, x, y, rx, ry, fill=None, stroke=PAPER, w=2):
        self.paint(fill, stroke, w)
        self.p.drawEllipse(QPointF(x, y), rx, ry)

    def dot(self, x, y, r=2.2, fill=AMBER, outline=None):
        self.oval(x, y, r, r, fill, outline, 1.2)

    def curve(self, start, segments, color=PAPER, w=2, fill=None):
        path = QPainterPath(QPointF(*start))
        for cx, cy, ex, ey in segments:
            path.quadTo(cx, cy, ex, ey)
        self.paint(fill, color, w)
        self.p.drawPath(path)

    def arrow(self, tail, tip, color=AMBER, w=2.6, head=5):
        dx, dy = tip[0] - tail[0], tip[1] - tail[1]
        length = math.hypot(dx, dy)
        ux, uy = dx / length, dy / length
        bx, by = tip[0] - head * ux, tip[1] - head * uy
        spread = head * .76
        self.line([tail, (bx, by)], color, w)
        self.poly([tip, (bx - uy * spread, by + ux * spread),
                   (bx + uy * spread, by - ux * spread)], color, color, .85)

    def rotated(self, x, y, degrees, draw):
        self.p.save()
        self.p.translate(x, y)
        self.p.rotate(degrees)
        draw()
        self.p.restore()


def patch(g, x, y, width, height, fill=FILL, stroke=PAPER, w=1.8):
    """An asymmetric island with one cut corner and a longer sloping edge."""
    outline = [(0, .25), (.32, 0), (1, 0), (.84, .78), (.56, 1), (0, .88)]
    g.poly([(x + a * width, y + b * height) for a, b in outline], fill, stroke, w)


def diamond(g, x, y, rx, ry, fill=FILL, stroke=PAPER, w=1.8):
    g.poly([(x-rx, y), (x, y-ry), (x+rx, y), (x, y+ry)], fill, stroke, w)


def corners(g, x, y, width, height, color=SOFT, length=4):
    for cx, sx in [(x, 1), (x+width, -1)]:
        for cy, sy in [(y, 1), (y+height, -1)]:
            g.line([(cx+sx*length, cy), (cx, cy), (cx, cy+sy*length)], color)


def axis(g, x, color=SOFT):
    for y in (3, 13, 23):
        g.line([(x, y), (x, y+5)], color, 1.7)


def sign(g, x, y, positive, radius=4, badge=True):
    color = GREEN if positive else RED
    if badge:
        g.dot(x, y, radius+2, INK)
    g.line([(x-radius, y), (x+radius, y)], color, 2.7)
    if positive:
        g.line([(x, y-radius), (x, y+radius)], color, 2.7)


def target(g, x, y, r=4.6):
    g.dot(x, y, r, INK, AMBER)
    g.dot(x, y, r*.47, AMBER)


def sparkle(g, x, y, r=4.8):
    g.poly([(x, y-r), (x+1.5, y-1.5), (x+r, y), (x+1.5, y+1.5),
            (x, y+r), (x-1.5, y+1.5), (x-r, y), (x-1.5, y-1.5)], AMBER, None)


def grid(g, x, y, side, fill=DEEP):
    g.box(x, y, side, side, fill, SOFT, 1.8)
    mid = side / 2
    g.line([(x+mid, y), (x+mid, y+side)], BLUE, 1.6)
    g.line([(x, y+mid), (x+side, y+mid)], BLUE, 1.6)


# Coordinate and component controls -------------------------------------------

POSITIONS = {
    "TopLeft": (6, 6), "Top": (16, 6), "TopRight": (26, 6),
    "Left": (6, 16), "Center": (16, 16), "Right": (26, 16),
    "BottomLeft": (6, 26), "Bottom": (16, 26), "BottomRight": (26, 26),
}
DIRECTIONS = {
    "UpLeft": -135, "Up": -90, "UpRight": -45, "Left": 180,
    "Right": 0, "DownLeft": 135, "Down": 90, "DownRight": 45,
}


def anchor(g, position, snap):
    x, y = POSITIONS[position]
    if snap:
        # Nine landing pads. A solid arrow arrives at the chosen pad from inside.
        corners(g, 6, 6, 20, 20, BLUE, 4)
        for px, py in POSITIONS.values():
            g.box(px-1.05, py-1.05, 2.1, 2.1, SOFT)
        dx, dy = 16-x, 16-y
        if not (dx or dy):
            dx, dy = -1, 1
        length = math.hypot(dx, dy)
        dx, dy = dx/length, dy/length
        g.box(x-3.2, y-3.2, 6.4, 6.4, AMBER, INK, 1.1, r=.8)
        g.arrow((x+dx*18, y+dy*18), (x+dx*4, y+dy*4), PAPER, 3, 6.4)
    else:
        g.box(6, 6, 20, 20, DEEP, BLUE, 1.8, r=1.6)
        g.line([(6, 16), (26, 16)], BLUE, 1.4)
        g.line([(16, 6), (16, 26)], BLUE, 1.4)
        g.dot(x, y, 4.65, AMBER, INK)
        g.dot(x, y, 1.7, INK)


def move(g, direction, nudge):
    def glyph():
        if nudge:
            # Distribute shells along this axis: an arrow above three islands.
            g.arrow((-11, -5), (12, -5), AMBER, 3.0, 6)
            for x in (-10, -2, 6):
                g.box(x, 2, 5.5, 7, BLUE, None, r=1.3)
        else:
            g.dot(-9, 0, 3.6, DEEP, BLUE)
            g.arrow((-4, 0), (13, 0), PAPER, 3.5, 8)
            g.dot(-9, 0, 1.35, AMBER)
    g.rotated(16, 16, DIRECTIONS[direction], glyph)


def align(g, position):
    horizontal = position in ("Top", "Bottom", "MiddleV")
    centered = position in ("MiddleU", "MiddleV")

    def glyph():
        axis_x = 16 if centered else 6
        g.line([(axis_x, 3), (axis_x, 29)], AMBER, 2.8)
        for y, width in [(8, 15), (16, 10), (24, 20)]:
            x = axis_x-width/2 if centered else axis_x
            g.box(x, y-2, width, 4, PAPER if y == 16 else BLUE, None, r=.9)
    g.p.save()
    if horizontal:
        g.p.translate(32, 0)
        g.p.rotate(90)
    if position in ("Right", "Bottom"):
        g.p.translate(32, 0)
        g.p.scale(-1, 1)
    glyph()
    g.p.restore()


def component(g, mode):
    hull = [(4, 12), (12, 5), (27, 7), (26, 21), (16, 27), (5, 23)]
    node = (15, 15)
    if mode == "UV":
        # Two UV corners on opposite banks of a split mesh edge.
        g.poly([(4, 6), (15, 10), (5, 24)], DEEP, BLUE, 1.8)
        g.poly([(27, 7), (26, 26), (16, 22)], FILL, PAPER, 1.8)
        for x, y in [(15, 10), (16, 22)]:
            g.box(x-2.7, y-2.7, 5.4, 5.4, AMBER, INK, 1, .6)
        return
    g.poly(hull, FILL if mode == "Shell" else DEEP, AMBER if mode == "Shell" else PAPER,
           3 if mode == "Shell" else 1.7)
    if mode == "Face":
        g.poly([hull[1], hull[2], hull[3], node], AMBER, INK, 1.3)
    for i in (1, 3, 5):
        g.line([hull[i], node], BLUE, 1.6)
    if mode == "Vertex":
        for i in (1, 3, 5):
            g.dot(*hull[i], 2.4, PAPER, INK)
        g.dot(*node, 3.8, AMBER, INK)
    elif mode == "Edge":
        g.line([hull[5], node, hull[3]], INK, 5)
        g.line([hull[5], node, hull[3]], AMBER, 3.2)


def rotate(g, clockwise):
    g.p.save()
    if not clockwise:
        g.p.translate(32, 0)
        g.p.scale(-1, 1)
    g.curve((7, 23), [(1, 14, 9, 8), (15, 3, 22, 8), (26, 11, 25, 16)], PAPER, 3)
    g.poly([(19.5, 13.5), (29, 14.5), (24, 21.5)], AMBER, None)
    patch(g, 9, 19, 10, 8, FILL, BLUE, 1.5)
    g.p.restore()


# Selection, pinning and interactive brushes ----------------------------------

def selection(g, grow, loop):
    if loop:
        for i in range(4):
            x, y = 3+i*6.5, 14-i*1.4
            g.poly([(x, y), (x+6.5, y-1.4), (x+6.5, y+8.6), (x, y+10)],
                   AMBER if i in (1, 2) else DEEP, BLUE, 1.4)
        g.line([(5, 10), (20, 7)], PAPER, 1.8)
    else:
        grid(g, 5, 5, 21)
        g.box(6, 6, 8.5, 8.5, AMBER)
        g.box(16.2, 6, 8.5, 8.5, FILL)
    sign(g, 24, 24, grow, 4.1)


def facing(g, front):
    diamond(g, 15, 19, 12, 7, FILL if front else DEEP)
    if front:
        g.arrow((15, 19), (15, 3), AMBER, 2.8, 5.8)
    else:
        g.line([(16, 8), (16, 13)], SOFT, 2)
        g.arrow((16, 19), (16, 29), AMBER, 2.8, 5.8)


def overlap(g, overlapping):
    if overlapping:
        g.box(3, 5, 16, 16, DEEP, BLUE, 1.8, 1)
        g.box(11, 12, 17, 16, FILL, PAPER, 1.8, 1)
        g.box(11, 12, 8, 9, AMBER, INK, 1)
    else:
        patch(g, 3, 4, 13, 12, FILL, PAPER)
        patch(g, 17, 17, 12, 11, AMBER, INK)
        g.line([(7, 24), (24, 7)], SOFT, 1.8)


def border(g, perimeter=False):
    hull = [(4, 9), (17, 4), (28, 12), (25, 24), (13, 27), (4, 20)]
    g.poly(hull, DEEP, AMBER, 2.8)
    g.line([hull[0], (15, 15), hull[2]], BLUE, 1.6)
    g.line([(15, 15), hull[4]], BLUE, 1.6)
    if not perimeter:
        g.poly([(9, 12), (13, 10), (15, 15), (10, 18)], INK, AMBER, 1.6)
    else:
        for i in (0, 2, 4):
            g.dot(*hull[i], 1.9, PAPER)


def unmapped(g):
    grid(g, 4, 5, 22)
    g.box(15, 16, 13, 12, INK, PAPER, 1.8)
    g.line([(18, 25), (25, 19)], RED, 2.6)


def pushpin(g, x, y, scale=1, color=AMBER):
    g.p.save()
    g.p.translate(x, y)
    g.p.scale(scale, scale)
    g.p.rotate(30)
    g.line([(0, 1), (0, 10)], PAPER, 2.2)
    g.poly([(-4.8, -8), (4.8, -8), (3, -4), (3, -1), (5.4, 2),
            (-5.4, 2), (-3, -1), (-3, -4)], color, INK, 1.1)
    g.p.restore()


def pin(g, kind):
    if kind == "invert":
        pushpin(g, 11, 12, .91, BLUE)
        pushpin(g, 22, 20, .91)
        g.line([(19, 5), (25, 5), (25, 9)], PAPER, 1.8)
        g.line([(13, 27), (7, 27), (7, 23)], PAPER, 1.8)
    elif kind == "all":
        pushpin(g, 10, 13, .95, BLUE)
        pushpin(g, 21, 15, .95, PAPER)
        sign(g, 24, 25, False, 4)
    else:
        diamond(g, 14, 24, 10, 4.8, DEEP, BLUE)
        pushpin(g, 17, 12, 1.15, AMBER if kind == "pin" else PAPER)
        if kind == "unpin":
            sign(g, 25, 23, False, 3.8)


def brush(g, kind):
    # A broken circular falloff is the common silhouette of drag tools.
    g.curve((5, 20), [(1, 9, 11, 5), (16, 3, 20, 5)], BLUE, 2.2)
    g.curve((27, 12), [(31, 23, 21, 27), (16, 29, 12, 27)], BLUE, 2.2)
    if kind == "grab":
        g.poly([(8, 16), (10, 14.5), (13, 17), (11, 10), (13, 9), (15, 14),
                (14, 7), (16.5, 7), (18, 13), (18, 8), (20.5, 8.5), (21, 14),
                (22, 11), (24, 12), (23, 19), (20, 23), (15, 24), (12, 21)],
               AMBER, INK, 1)
    elif kind == "pinch":
        g.arrow((6, 16), (13, 16), PAPER, 2.1, 4.2)
        g.arrow((26, 16), (19, 16), PAPER, 2.1, 4.2)
        g.dot(16, 16, 2, AMBER)
    elif kind == "smear":
        for x, y, color in [(5, 13, BLUE), (10, 18, AMBER), (14, 22, PAPER)]:
            g.curve((x, y), [(x+3, y+4, x+7, y-2), (x+10, y-6, x+13, y-5)], color, 2.2)
    elif kind == "pin":
        pushpin(g, 17, 14, 1.02)
    elif kind == "cut":
        g.poly([(8, 24), (13, 14), (23, 6), (25, 9), (18, 18)], PAPER, INK, 1.1)
        g.line([(14, 14), (18, 18)], AMBER, 2.4)
    elif kind == "sew":
        g.line([(7, 23), (20, 10)], AMBER, 2.7)
        g.oval(22, 8, 2.8, 2.8, DEEP, PAPER, 1.8)
        g.curve((24, 7), [(30, 2, 29, 8)], PAPER, 1.6)
    elif kind == "mirror":
        axis(g, 16)
        for x, inner, color in [(6, 13, BLUE), (26, 19, AMBER)]:
            g.poly([(x, 16), (inner, 11), (inner, 21)], color, None)
    elif kind == "optimize":
        g.curve((6, 19), [(10, 10, 16, 16), (21, 22, 26, 13)], PAPER, 2.8)
        g.dot(16, 16, 2.8, AMBER, INK)
    elif kind == "unfold":
        g.poly([(7, 19), (13, 11), (17, 17), (24, 11), (22, 20), (15, 23)],
               FILL, PAPER, 1.6)
        g.line([(13, 11), (15, 23), (17, 17)], AMBER, 1.8)


def lattice(g):
    rows = [[(5, 6), (16, 8), (27, 4)], [(7, 16), (18, 17), (26, 14)],
            [(4, 27), (15, 24), (25, 26)]]
    for row in rows:
        g.line(row, BLUE)
    for col in zip(*rows):
        g.line(col, PAPER)
    for i, j in [(0, 0), (0, 2), (2, 0), (2, 2)]:
        g.box(rows[i][j][0]-1.8, rows[i][j][1]-1.8, 3.6, 3.6, PAPER)
    g.dot(18, 17, 3.5, AMBER, INK)


# Projection solids are drawn in oblique view, with the active surface in amber.

def projection(g, kind):
    if kind == "camera":
        g.box(3, 9, 18, 15, FILL, PAPER, 2, 2.5)
        g.poly([(21, 14), (28, 9), (28, 24), (21, 19)], AMBER, PAPER, 1.6)
        g.dot(10, 16.5, 4, INK, BLUE)
    elif kind == "cylinder":
        g.box(6, 8, 20, 15, FILL)
        g.oval(16, 23, 10, 4.4, FILL, PAPER, 1.9)
        g.box(7, 12, 18, 11, FILL)
        for x in (6, 26):
            g.line([(x, 8), (x, 23)], PAPER)
        g.line([(18, 11), (18, 25)], AMBER, 2.4)
        g.oval(16, 8.5, 10, 4.4, DEEP, PAPER, 1.9)
    elif kind == "sphere":
        g.dot(16, 16, 12, FILL, PAPER)
        g.oval(16, 16, 5.4, 11.7, None, AMBER, 1.9)
        g.curve((4, 16), [(15, 24, 28, 16)], PAPER, 1.9)
    elif kind in ("plane", "normal", "best"):
        diamond(g, 15.5, 20, 12.5, 7, FILL)
        if kind == "plane":
            # Three parallel rays land on one plane.
            for x, y in [(9, 15), (16, 18), (23, 15)]:
                g.arrow((x+2, y-10), (x, y), AMBER, 1.8, 3.8)
        elif kind == "normal":
            for x, y in [(10, 20), (21, 18)]:
                g.arrow((x, y), (x-3, y-13), AMBER, 2.4, 5)
        else:
            g.poly([(6, 20), (14, 6), (23, 14), (20, 20), (14, 22)], DEEP, BLUE, 1.8)
            g.line([(5, 19), (15, 25), (27, 19)], AMBER, 2.8)
    elif kind == "auto":
        g.poly([(4, 12), (15, 7), (24, 12), (24, 23), (14, 28), (4, 23)], FILL, PAPER)
        g.line([(4, 12), (14, 17), (24, 12)], PAPER, 1.7)
        g.line([(14, 17), (14, 27)], BLUE, 2)
        sparkle(g, 24, 7, 6)
    elif kind == "contour":
        g.box(5, 6, 22, 20, DEEP, BLUE, 1.8)
        for y in (13, 20):
            g.curve((5, y), [(10, y-6, 16, y-1), (22, y+4, 27, y-1)], PAPER, 1.8)
        for x in (5, 27):
            for y in (6, 26):
                g.dot(x, y, 2.4, AMBER, INK)


def seams(g, kind):
    if kind == "shell":
        patch(g, 4, 5, 23, 21)
        g.line([(4, 11), (14, 17), (24, 9)], BLUE, 1.6)
        sign(g, 24, 24, True, 4)
    elif kind == "rectangle":
        grid(g, 5, 5, 22)
        for x, y in [(5, 5), (27, 5), (5, 27), (27, 27)]:
            g.box(x-1.8, y-1.8, 3.6, 3.6, AMBER)
    elif kind == "auto":
        patch(g, 3, 7, 23, 20)
        g.line([(6, 23), (12, 18), (11, 13)], AMBER, 2.5)
        g.line([(11, 10), (15, 7)], AMBER, 2.5)
        sparkle(g, 24, 7, 5.6)
    else:
        cut = kind == "cut"
        g.poly([(3, 8), (12, 5), (15, 12), (10, 19), (11, 25), (3, 27)], DEEP, BLUE, 1.7)
        g.poly([(21, 6), (28, 5), (27, 24), (19, 27), (17, 20), (22, 13)], FILL, PAPER, 1.7)
        if cut:
            g.line([(16, 5), (19, 12), (14, 19), (15, 26)], RED, 2.3)
        elif kind == "sew":
            for y, x in [(11, 14), (20, 12)]:
                g.line([(x-2, y+2), (x+8, y-1)], GREEN, 2.7)
        elif kind == "stitch":
            g.line([(10, 10), (22, 13), (10, 17), (21, 20), (10, 24)], AMBER, 2.5)


def unfold(g):
    g.poly([(3, 13), (10, 6), (17, 11), (26, 5), (29, 20), (21, 26), (14, 21), (6, 27)],
           FILL, PAPER, 2)
    g.poly([(10, 6), (17, 11), (21, 26), (14, 21)], DEEP, None)
    g.line([(10, 6), (14, 21)], AMBER, 2)
    g.line([(17, 11), (21, 26)], AMBER, 2)


def optimize(g):
    hull = [(4, 12), (11, 5), (25, 7), (28, 20), (18, 27), (5, 24)]
    g.poly(hull, DEEP, PAPER, 1.8)
    for i in (0, 2, 4):
        g.line([hull[i], (15, 16)], BLUE, 2)
    g.oval(15, 16, 5, 5, None, AMBER, 2)
    g.dot(15, 16, 1.5, PAPER)


def straighten(g, kind):
    if kind == "shell":
        g.poly([(5, 9), (22, 4), (28, 23), (10, 27)], DEEP, SOFT, 1.8)
        g.box(7, 8, 18, 17, FILL, AMBER, 2)
        g.line([(7, 17), (25, 17)], BLUE, 1.6)
    elif kind == "border":
        g.poly([(5, 8), (13, 5), (22, 11), (27, 9), (26, 24), (5, 24)], FILL, PAPER)
        g.line([(4, 24), (28, 24)], AMBER, 3)
        for x in (5, 17, 27):
            g.dot(x, 24, 1.8, PAPER)
    elif kind == "linear":
        g.line([(3, 25), (28, 6)], BLUE, 2)
        for x, y in [(7, 22), (16, 15), (25, 8)]:
            g.dot(x, y, 2.9, AMBER, INK)
    else:
        g.line([(4, 12), (11, 7), (20, 14), (28, 8)], SOFT, 2)
        g.line([(4, 23), (28, 23)], PAPER, 2.6)
        for x in (5, 16, 27):
            g.dot(x, 23, 2.4, AMBER, INK)


# UV operations and shell arrangement -----------------------------------------

def mirror(g, flip):
    axis(g, 16)
    g.poly([(3, 22), (12, 8), (12, 23)], FILL, PAPER, 1.8)
    g.poly([(29, 22), (20, 8), (20, 23)], AMBER, INK, 1.1)
    if flip:
        g.arrow((9, 5), (23, 5), PAPER, 1.8, 3.8)


def scale(g):
    patch(g, 4, 19, 11, 9, FILL, BLUE)
    g.line([(12, 5), (27, 5), (27, 20)], SOFT, 1.8)
    g.arrow((13, 19), (24, 8), AMBER, 2.8, 6)


def cycle(g):
    nodes = [(6, 20), (16, 5), (26, 22)]
    for a, b in zip(nodes, nodes[1:]+nodes[:1]):
        # Shorten each segment to make room for the next vertex.
        tip = tuple(a[i]*.27+b[i]*.73 for i in (0, 1))
        g.arrow(a, tip, BLUE, 2, 4)
    for i, (x, y) in enumerate(nodes):
        g.dot(x, y, 3.2, AMBER if i == 0 else PAPER, INK)


def distribute(g, shells):
    if shells:
        for x, y in [(3, 6), (10, 12), (17, 18)]:
            patch(g, x, y, 9, 7, FILL, BLUE, 1.5)
        target(g, 25, 25, 4.4)
    else:
        g.line([(4, 16), (28, 16)], BLUE, 2.1)
        for x in (5, 16, 27):
            g.line([(x, 7), (x, 25)], SOFT, 1.4)
            g.dot(x, 16, 3.2, AMBER, INK)


def snap_points(g):
    for a, b in [((4, 7), (11, 12)), ((28, 6), (21, 12)), ((16, 28), (16, 21))]:
        g.arrow(a, b, PAPER, 2.2, 4.2)
    target(g, 16, 16, 4.5)


def fit(g, kind):
    if kind == "grid":
        grid(g, 5, 5, 22)
        for x, y in [(5, 16), (16, 5), (16, 27), (27, 16)]:
            g.box(x-2, y-2, 4, 4, AMBER)
    elif kind == "normalize":
        corners(g, 4, 4, 24, 24, PAPER, 6)
        patch(g, 8, 9, 15, 15, FILL, BLUE)
        g.arrow((16, 16), (25, 7), AMBER, 2, 4.5)
    elif kind == "unitize":
        g.box(5, 5, 22, 22, FILL, PAPER, 2.2)
        g.line([(6, 26), (26, 6)], BLUE, 2)
        for x, y in [(5, 5), (27, 5), (5, 27), (27, 27)]:
            g.dot(x, y, 2.6, AMBER, INK)
    elif kind == "match":
        g.line([(4, 8), (13, 4), (25, 7)], BLUE, 2)
        g.line([(6, 24), (15, 20), (27, 23)], PAPER, 2)
        for x, y in [(5, 9), (15, 6), (25, 9)]:
            g.arrow((x, y+1), (x+1, y+10), AMBER, 1.8, 3.9)


def stack(g, kind):
    if kind == "unstack":
        diamond(g, 10, 22, 8, 4.7, FILL, BLUE)
        diamond(g, 23, 10, 7, 4.5, FILL, PAPER)
        g.arrow((8, 15), (16, 6), AMBER, 2, 4.4)
    elif kind == "similar":
        # The two notched outlines identify matching shells.
        for x, y, fill, stroke in [(5, 13, DEEP, BLUE), (9, 5, FILL, PAPER)]:
            g.poly([(x, y), (x+15, y), (x+15, y+5), (x+8, y+5), (x+8, y+12), (x, y+12)],
                   fill, stroke, 1.8)
        for y in (21, 25):
            g.line([(19, y), (28, y)], AMBER, 2)
    else:
        diamond(g, 15, 21, 12, 6, DEEP, BLUE)
        diamond(g, 15, 15, 12, 6, FILL, PAPER)
        if kind == "stack":
            g.line([(8, 14), (15, 10.5), (22, 14)], AMBER, 2)
        elif kind == "snap":
            target(g, 15, 15, 4.1)
            g.line([(15, 3), (15, 7)], AMBER, 2.1)
        elif kind == "orient":
            g.curve((10, 8), [(18, 0, 25, 8)], AMBER, 2.2)
            g.poly([(21, 8), (27, 5), (27, 12)], AMBER, None)


def orient(g, edge):
    if edge:
        patch(g, 5, 5, 22, 20)
        g.line([(6, 25), (26, 15)], AMBER, 3)
        g.line([(10, 29), (29, 19)], PAPER, 1.7)
    else:
        g.oval(16, 16, 11.3, 11.3, None, BLUE, 1.9)
        g.poly([(21, 4), (19, 18), (12, 16)], AMBER, PAPER, 1.3)
        g.poly([(12, 16), (19, 18), (10, 28)], FILL, PAPER, 1.3)


def arrange(g, kind):
    if kind == "gather":
        g.line([(4, 16), (4, 26), (27, 26), (27, 16)], PAPER, 2.4)
        for x, y, fill in [(7, 16, FILL), (17, 16, AMBER), (12, 8, BLUE)]:
            patch(g, x, y, 7, 6, fill, None)
    elif kind == "random":
        # Die pips on a skewed tile.
        g.poly([(7, 4), (29, 9), (24, 28), (3, 22)], FILL, PAPER, 2)
        for x, y in [(10, 10), (23, 13), (9, 18), (21, 21)]:
            g.dot(x, y, 1.85, PAPER)
        g.dot(16, 16, 2.1, AMBER)
    else:
        corners(g, 4, 4, 24, 24, PAPER, 5)
        if kind == "directional":
            for x, h in [(7, 8), (14, 12), (21, 15)]:
                g.box(x, 23-h, 4.5, h, BLUE, None, r=.8)
            g.arrow((7, 26), (26, 26), AMBER, 2.1, 4.4)
        else:
            g.poly([(7, 7), (16, 7), (16, 14), (12, 14), (12, 24), (7, 24)], FILL, BLUE, 1.3)
            g.box(19, 7, 6, 7, AMBER, None, r=1)
            g.poly([(15, 17), (25, 17), (25, 24), (15, 24)], BLUE, None)


def measure(g):
    def ruler():
        g.box(-13, -5, 26, 10, FILL, PAPER, 1.8, 1)
        for x, deep in [(-8, 4), (-3, 2), (2, 4), (7, 2)]:
            g.line([(x, -4), (x, -4+deep)], AMBER, 1.8)
    g.rotated(16, 16, -34, ruler)


# Material and UV-set management ----------------------------------------------

def page(g, x, y, w, h, fill=DEEP):
    fold = w*.32
    g.poly([(x, y), (x+w-fold, y), (x+w, y+fold), (x+w, y+h), (x, y+h)], fill, PAPER, 1.7)
    g.line([(x+w-fold, y+1), (x+w-fold, y+fold), (x+w-1, y+fold)], BLUE, 1.4)


def uv_set(g, kind):
    if kind == "new":
        page(g, 5, 4, 18, 23)
        sign(g, 23, 23, True, 4.5)
    elif kind == "duplicate":
        page(g, 3, 4, 15, 18)
        diamond(g, 8, 14, 2.5, 3, BLUE, None)
        page(g, 13, 10, 15, 18, FILL)
        diamond(g, 20, 21, 3.6, 4, AMBER, None)
    elif kind == "copy":
        g.box(9, 6, 17, 21, DEEP, PAPER, 1.8, 2)
        g.box(13, 4, 9, 4, AMBER, None, r=1)
        patch(g, 4, 15, 13, 12, FILL, BLUE)
    elif kind == "propagate":
        page(g, 3, 10, 10, 13)
        g.line([(14, 16), (18, 16), (18, 8), (22, 8)], AMBER, 2)
        g.line([(18, 16), (18, 24), (22, 24)], AMBER, 2)
        for y in (4, 20):
            g.box(22, y, 7, 8, FILL, PAPER, 1.5, 1)
    elif kind == "shared":
        g.line([(8, 21), (16, 9), (24, 21)], AMBER, 2.5)
        diamond(g, 16, 8, 7, 4.3, FILL, PAPER, 1.6)
        for x in (8, 24):
            diamond(g, x, 23, 6, 4.5, DEEP, BLUE, 1.7)


def checker(g, x, y, side):
    tile = side/3
    g.box(x, y, side, side, DEEP)
    for row, col in [(0, 0), (0, 2), (1, 1), (2, 0), (2, 2)]:
        g.box(x+col*tile, y+row*tile, tile, tile, PAPER)
    g.box(x, y, side, side, None, BLUE, 1.8, 1)


def linking(g):
    def link(x, y, color):
        g.rotated(x, y, -39, lambda: g.box(-7, -3.7, 14, 7.4, None, color, 2.8, 3.6))
    link(10, 21, BLUE)
    link(22, 11, PAPER)
    g.line([(13, 19), (19, 14)], AMBER, 2.8)


def texture(g):
    checker(g, 4, 5, 18)
    g.line([(17, 26), (27, 26), (27, 16)], PAPER, 2.3)
    g.arrow((27, 13), (27, 23), AMBER, 2.4, 4.6)


def snapshot(g):
    g.poly([(3, 11), (9, 11), (12, 7), (20, 7), (23, 11), (29, 11), (29, 26), (3, 26)],
           DEEP, PAPER, 2)
    g.dot(16, 18, 6, FILL, BLUE)
    g.dot(16, 18, 3, INK, AMBER)
    g.dot(25, 14, 1.2, PAPER)


# Shelf lettering is drawn as part of the icon, independent of installed fonts.
# Each glyph has its own advance and centerline strokes in an 8-unit cap height.
LETTERS = {
    "H": (5.5, [[(0, 0), (0, 8)], [(5.5, 0), (5.5, 8)], [(0, 4), (5.5, 4)]]),
    "i": (1, [[(.5, 3), (.5, 8)], [(.5, .5), (.5, .65)]]),
    "s": (4.3, [[(4.2, 2.6), (1.2, 2.6), (0, 3.7), (1, 4.9), (3.3, 5.5), (4.3, 6.5), (3.1, 8), (0, 8)]]),
    "t": (3.6, [[(1.1, .6), (1.1, 6.8), (2, 8), (3.5, 8)], [(0, 3), (3.4, 3)]]),
    "N": (5.5, [[(0, 8), (0, 0), (5.5, 8), (5.5, 0)]]),
    "I": (3.6, [[(0, 0), (3.6, 0)], [(1.8, 0), (1.8, 8)], [(0, 8), (3.6, 8)]]),
    "n": (4.6, [[(0, 8), (0, 2.6)], [(0, 3.9), (1.8, 2.6), (3.3, 2.6), (4.6, 4), (4.6, 8)]]),
    "v": (4.8, [[(0, 2.6), (2.4, 8), (4.8, 2.6)]]),
    "e": (4.6, [[(4.2, 7.7), (1.3, 8), (0, 6.5), (0, 4.2), (1.4, 2.6), (3.4, 2.6),
                 (4.6, 4.1), (4.6, 5.3), (.3, 5.3)]]),
    "R": (5.5, [[(0, 8), (0, 0), (3.7, 0), (5.3, 1.3), (5.3, 3), (3.7, 4.3), (0, 4.3)],
                 [(2.7, 4.3), (5.5, 8)]]),
    "T": (6, [[(0, 0), (6, 0)], [(3, 0), (3, 8)]]),
    "F": (5.3, [[(0, 8), (0, 0), (5.3, 0)], [(0, 3.8), (4.4, 3.8)]]),
    "B": (5.3, [[(0, 8), (0, 0), (3.6, 0), (5, 1.2), (5, 2.8), (3.6, 4), (0, 4)],
                 [(3.6, 4), (5.3, 5.2), (5.3, 6.7), (3.8, 8), (0, 8)]]),
    "P": (5.2, [[(0, 8), (0, 0), (3.7, 0), (5.2, 1.3), (5.2, 3.4), (3.7, 4.7), (0, 4.7)]]),
}


def label_plate(g, label):
    g.box(1.5, 16.2, 29, 14.8, INK, SOFT, 1, 3)
    spacing = 2.1
    width = sum(LETTERS[ch][0] for ch in label) + (len(label)-1)*spacing
    sx = min(1.29, 26/width)
    x = (32-width*sx)/2
    for ch in label:
        advance, strokes = LETTERS[ch]
        for path in strokes:
            g.line([(x+px*sx, 18.8+py*1.23) for px, py in path], "#f4f5f4", 1.65)
        x += (advance+spacing)*sx


def shelf(g, kind, label=None):
    if kind == "history":
        for x, y, w in [(5, 3, 15), (7, 8, 11), (10, 13, 7)]:
            g.line([(x, y), (x+w, y)], BLUE, 2.7)
        g.line([(22, 7), (28, 13)], RED, 2.5)
        g.line([(28, 7), (22, 13)], RED, 2.5)
    elif kind == "non_deform":
        g.curve((4, 7), [(8, 0, 13, 7), (17, 14, 22, 6), (25, 2, 28, 5)], BLUE, 2.4)
        g.line([(7, 13), (25, 13)], PAPER, 1.9)
        g.dot(16, 13, 2.3, AMBER)
    elif kind == "invert":
        diamond(g, 10, 8.5, 6.5, 5.5, AMBER, PAPER, 1.4)
        diamond(g, 23, 8.5, 6.5, 5.5, DEEP, BLUE, 1.6)
    elif kind == "same_geometry":
        for x in (2, 20):
            g.poly([(x, 10), (x + 7, 7), (x + 10, 10), (x + 10, 22), (x, 25)], FILL, AMBER, 1.9)
            g.line([(x, 17), (x + 10, 14)], BLUE, 1.6)
        for y in (14, 19):
            g.line([(14, y), (18, y)], PAPER, 2)
    elif kind == "merge_shells":
        # Two wall pieces that overlapped, now one shell: the dashed inner faces are gone, the corner is welded.
        g.poly([(3, 6), (12, 6), (12, 19), (29, 19), (29, 28), (3, 28)], FILL, BLUE, 1.9)
        for x0, x1 in ((4.5, 7.5), (9, 11)):
            g.line([(x0, 19), (x1, 19)], RED, 1.4)
        g.line([(12, 21), (12, 26.5)], RED, 1.4)
        g.dot(12, 19, 2.7, AMBER, INK)
    elif kind == "reset":
        g.curve((24, 13), [(27, 3, 17, 3), (12, 3, 9, 8)], BLUE, 2.5)
        g.poly([(6, 4), (6, 12), (14, 10)], AMBER, None)
        g.line([(15, 13), (22, 13)], PAPER, 2)
    elif kind == "freeze":
        def ice_branch():
            g.line([(-7, 0), (7, 0)], PAPER, 1.8)
            for s in (-1, 1):
                g.line([(s*5, -2.5), (s*3.6, 0), (s*5, 2.5)], BLUE, 1.6)
        for angle in (0, 60, 120):
            g.rotated(16, 8.5, angle, ice_branch)
        g.dot(16, 8.5, 2.2, AMBER)
    elif kind == "bake_pivot":
        diamond(g, 15, 11, 10, 3.8, FILL, BLUE, 1.5)
        g.line([(16, 2), (16, 11)], PAPER, 2)
        g.line([(11, 6), (21, 6)], PAPER, 2)
        g.dot(16, 6, 2.8, AMBER, INK)
    elif kind == "center":
        corners(g, 4, 5, 24, 22, BLUE, 6)
        g.line([(8, 16), (24, 16)], PAPER, 2)
        g.line([(16, 8), (16, 24)], PAPER, 2)
        target(g, 16, 16)
    elif kind == "face_normals":
        g.poly([(3, 19), (11, 13), (18, 18), (26, 13), (29, 21), (19, 27), (12, 22), (6, 26)],
               FILL, PAPER, 1.7)
        g.arrow((10, 19), (7, 7), AMBER, 2.4, 5.5)
        g.arrow((23, 18), (25, 5), AMBER, 2.4, 5.5)
    elif kind == "contiguous":
        pts = [(4, 24), (12, 16), (20, 16), (28, 7)]
        g.line([(7, 6), pts[1], (15, 27)], BLUE, 1.6)
        g.line([(13, 5), pts[2], (26, 25)], BLUE, 1.6)
        g.line(pts, AMBER, 3)
        for x, y in pts:
            g.dot(x, y, 2.1, PAPER, INK)
    elif kind == "perimeter":
        border(g, perimeter=True)
    if label:
        label_plate(g, label)


# Sheet order also defines the complete export manifest. Each entry is a PNG
# stem followed by a drawing function and its arguments.
GROUPS = [
    ("Components and selection", [
        *(("UVEditor"+mode, component, mode) for mode in ("Vertex", "Edge", "Face", "UV", "Shell")),
        ("UVEditorCheckered", checker, 4.5, 4.5, 23),
        ("growUVSelection", selection, True, False), ("shrinkUVSelection", selection, False, False),
        ("growUVSelectionAlongLoop", selection, True, True),
        ("shrinkUVSelectionAlongLoop", selection, False, True),
        ("selectFrontFacingUV", facing, True), ("selectBackFacingUV", facing, False),
        ("selectOverlappingUV", overlap, True), ("selectNonOverlappingUV", overlap, False),
        ("selectTextureBorders", border), ("selectUnmapedFace", unmapped),
    ]),
    ("Pivot and snap anchors", [
        (prefix+position, anchor, position, snap)
        for row in (("TopLeft", "Top", "TopRight"), ("Left", "Center", "Right"),
                    ("BottomLeft", "Bottom", "BottomRight"))
        for prefix, snap in (("UVPivot", False), ("UVSnap", True)) for position in row
    ]),
    ("Move, align and transform", [
        *(("moveUV"+direction, move, direction, False) for direction in DIRECTIONS),
        *(("nudge"+direction, move, direction, True) for direction in ("Up", "Left", "Right", "Down")),
        *(("UVAlign"+edge, align, edge) for edge in ("Left", "MiddleU", "Right", "Top", "MiddleV", "Bottom")),
        ("polyRotateUVCW", rotate, True), ("polyRotateUVCCW", rotate, False),
        ("polyScaleUV", scale), ("polyFlipUV", mirror, True), ("polySymmetrizeUV", mirror, False),
        ("cycleUVs", cycle), ("UVDistributeUVs", distribute, False),
    ]),
    ("UV tools and pins", [
        *((name, brush, kind) for name, kind in (
            ("grabUVTool", "grab"), ("pinchUVTool", "pinch"), ("smearUVTool", "smear"),
            ("cutUVTool", "cut"), ("sewUVTool", "sew"), ("pinUVTool", "pin"),
            ("symmetrizeUVTool", "mirror"), ("optimizeUVTool", "optimize"), ("unfoldUVTool", "unfold"))),
        ("UVLatticeTool", lattice), ("polyPinUV", pin, "pin"), ("invertUVpinning", pin, "invert"),
        ("unpinUV", pin, "unpin"), ("unpinAllUV", pin, "all"),
    ]),
    ("Projections and seams", [
        *((name, projection, kind) for name, kind in (
            ("polyPlanProj", "plane"), ("polyBestPlanProj", "best"), ("polyNormalProj", "normal"),
            ("polyCylProj", "cylinder"), ("polySphereProj", "sphere"), ("polyCameraProj", "camera"),
            ("polyAutoProj", "auto"), ("polyContourProj", "contour"))),
        *((name, seams, kind) for name, kind in (
            ("polyAutoSeams", "auto"), ("polyCutUV", "cut"), ("polySewUV", "sew"),
            ("polyUVMultiStitch", "stitch"), ("polyCreateUVShell", "shell"), ("polyUVRectangle", "rectangle"))),
    ]),
    ("Unfold, fit and straighten", [
        ("polyUnfoldUV", unfold), ("polyOptimizeUV", optimize),
        ("polyStraightenUV", straighten, "uv"), ("polyStraightenUVBorder", straighten, "border"),
        ("polyStraightenUVShell", straighten, "shell"), ("polyAlignUVLinear", straighten, "linear"),
        ("polyUVSnapPoints", snap_points), ("polyGridUV", fit, "grid"),
        ("polyNormalizeUV", fit, "normalize"), ("polyUnitizeUVs", fit, "unitize"),
        ("polyMatchUV", fit, "match"), ("polyMeasureUV", measure),
    ]),
    ("Arrange shells", [
        ("polyStackShell", stack, "stack"), ("polyUnstackShell", stack, "unstack"),
        ("polyUVSnapStackShells", stack, "snap"), ("polyStackOrient", stack, "orient"),
        ("polyStackSimilarShells", stack, "similar"), ("UVDistributeShells", distribute, True),
        ("polyOrientShell", orient, False), ("polyOrientToEdge", orient, True),
        ("polyLayoutUV", arrange, "layout"), ("polyLayoutUVDirectional", arrange, "directional"),
        ("polyGatherShell", arrange, "gather"), ("polyRandomizeShell", arrange, "random"),
    ]),
    ("UV sets and textures", [
        ("polyCreateUVSet", uv_set, "new"), ("polyDuplicateUVSet", uv_set, "duplicate"),
        ("polyCopyUV", uv_set, "copy"), ("polyPropagateUVSet", uv_set, "propagate"),
        ("polyShareInstancesSelect", uv_set, "shared"), ("UVLinkingEditor", linking),
        ("loadLinkedTextureAutomatic", texture), ("UVEditorSnapshot", snapshot),
    ]),
    ("Modeling shelf", [
        ("shelf_"+kind, shelf, kind, label) for kind, label in (
            ("history", "Hist"), ("non_deform", "NH"), ("invert", "Inve"), ("same_geometry", None),
            ("merge_shells", None), ("reset", "RT"),
            ("freeze", "FT"), ("bake_pivot", "BP"), ("center", None), ("face_normals", None),
            ("contiguous", None), ("perimeter", None))
    ]),
]


def render_icon(draw, args):
    raster = QImage(SIZE*4, SIZE*4, QImage.Format_RGBA8888_Premultiplied)
    raster.fill(Qt.transparent)
    p = QPainter(raster)
    try:
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(raster.width()/32, raster.height()/32)
        draw(Drawing(p), *args)
    finally:
        p.end()
    icon = raster.scaled(SIZE, SIZE, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return icon.convertToFormat(QImage.Format_RGBA8888)


def put_text(p, x, baseline, words, px, color, family, weight=QFont.Normal):
    font = QFont(family)
    font.setPixelSize(px)
    font.setWeight(weight)
    p.setFont(font)
    p.setPen(QColor(color))
    p.drawText(QPointF(x, baseline), words)


def save(image, path):
    if not image.save(str(path), "PNG"):
        raise OSError(f"Could not save {path}")


def contact_sheet(images):
    columns, cell_w, cell_h = 6, 228, 162
    margin, header, section = 36, 101, 53
    width = columns*cell_w + 2*margin
    height = header + margin + sum(
        section + math.ceil(len(entries)/columns)*cell_h for _, entries in GROUPS)
    sheet = QImage(width, height, QImage.Format_RGB32)
    sheet.fill(QColor(BG))
    p = QPainter(sheet)
    try:
        p.setRenderHints(QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        mono, sans = "Menlo", "Helvetica Neue"
        put_text(p, margin, 65, "UV Workbench", 43, PAPER, sans, QFont.DemiBold)
        put_text(p, margin+317, 64, f"{len(images)} icons", 19, SOFT, sans)
        put_text(p, width-margin-281, 63, "128 px (2x)   /   20 px", 19, PAPER, mono)
        top = header
        for title, entries in GROUPS:
            p.fillRect(QRectF(margin, top, width-2*margin, 1), QColor("#515457"))
            p.fillRect(QRectF(margin, top, 29, 2), QColor(AMBER))
            put_text(p, margin, top+33, title, 23, PAPER, sans, QFont.DemiBold)
            top += section
            for i, (name, *_) in enumerate(entries):
                x = margin + (i % columns)*cell_w
                y = top + (i // columns)*cell_h
                icon = images[name]
                p.drawImage(QRectF(x+6, y, 128, 128), icon)
                p.fillRect(QRectF(x+151, y+48, 1, 32), QColor("#494c50"))
                # Pre-filter from the delivered 64 px image for an accurate toolbar preview.
                small = icon.scaled(20, 20, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                p.drawImage(QPointF(x+169, y+54), small)
                put_text(p, x+4, y+145, name, 13, PAPER, mono)
            top += math.ceil(len(entries)/columns)*cell_h
    finally:
        p.end()
    return sheet


def main():
    app = QGuiApplication([])
    images = {}
    for _, entries in GROUPS:
        for name, draw, *args in entries:
            if name in images:
                raise ValueError(f"Duplicate icon name: {name}")
            images[name] = render_icon(draw, args)
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    for name, icon in images.items():
        save(icon, ICON_DIR / f"{name}.png")
    save(contact_sheet(images), SHEET)
    print(f"Wrote {len(images)} icons and {SHEET.relative_to(ROOT)}")
    app.quit()


if __name__ == "__main__":
    main()

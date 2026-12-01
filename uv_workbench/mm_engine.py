"""Maya-style marking menus drawn and driven by the add-on.

A marking menu has up to eight radial items around the press point and an optional
linear (overflow) list below it.  Behaviour follows Maya:

* press and drag toward an item, release to run it (a fast flick works too);
* a radial item with a radial submenu spawns that submenu centred under the cursor,
  so gestures can be chained (RMB → E → S runs "UV Shell");
* linear items with ▸ cascade on hover, items with □ run their options;
* a quick click without dragging keeps the menu posted; then click an item;
* moving back to the centre of a parent menu returns to it; Esc closes.
"""

import time
from math import atan2, cos, pi, sin

import blf
import bpy
import gpu
from bpy.props import StringProperty
from gpu_extras.batch import batch_for_shader
from mathutils import Vector


DIRS = ('E', 'NE', 'N', 'NW', 'W', 'SW', 'S', 'SE')
OVERLAY_REGIONS = {'HEADER', 'TOOL_HEADER', 'TOOLS', 'UI', 'ASSET_SHELF', 'ASSET_SHELF_HEADER', 'FOOTER'}
DIVIDER = None
GRACE = .3  # seconds a pause may last before the menu triangle stops protecting an open cascade


class Item:
    """A menu entry. ``run`` executes it, ``sub`` is a Menu or a callable returning one."""

    __slots__ = ('label', 'run', 'sub', 'option', 'enabled', 'checked', '_menu')

    def __init__(self, label, run=None, sub=None, option=None, enabled=True, checked=None):
        self.label, self.run, self.sub, self.option = label, run, sub, option
        self.enabled, self.checked, self._menu = enabled, checked, None

    def submenu(self, context):
        if self._menu is None and self.sub is not None:
            self._menu = self.sub(context) if callable(self.sub) else self.sub
        return self._menu


class Menu:
    def __init__(self, radial=None, linear=None):
        self.radial = {key: item for key, item in (radial or {}).items() if item is not None}
        self.linear = list(linear or ())

    @property
    def empty(self):
        return not self.radial and not any(self.linear)


# --------------------------------------------------------------------------- drawing

COLORS = {
    'item': (.30, .30, .30, .97), 'item_hi': (.32, .52, .66, 1.0), 'border': (.13, .13, .13, 1.0),
    'list': (.24, .24, .24, .98), 'text': (.87, .87, .87, 1.0), 'text_hi': (1, 1, 1, 1),
    'text_off': (.50, .50, .50, 1.0), 'divider': (.36, .36, .36, 1.0), 'trail': (.90, .90, .90, .85),
    'center': (.85, .85, .85, 1.0),
}
_SHADER = None


def shader():
    global _SHADER
    if _SHADER is None:
        _SHADER = gpu.shader.from_builtin('UNIFORM_COLOR')
    return _SHADER


def draw_rect(x, y, w, h, color):
    sh = shader()
    batch = batch_for_shader(sh, 'TRIS', {'pos': ((x, y), (x + w, y), (x + w, y + h),
                                                  (x, y), (x + w, y + h), (x, y + h))})
    sh.bind()
    sh.uniform_float("color", color)
    batch.draw(sh)


def draw_lines(points, color, kind='LINE_STRIP'):
    sh = shader()
    batch = batch_for_shader(sh, kind, {'pos': points})
    sh.bind()
    sh.uniform_float("color", color)
    batch.draw(sh)


def draw_frame(x, y, w, h, color):
    draw_lines(((x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)), color)


def faded(color, alpha):
    return color[:3] + (color[3] * alpha,)


class Box:
    __slots__ = ('x', 'y', 'w', 'h')

    def __init__(self, x, y, w, h):
        self.x, self.y, self.w, self.h = x, y, w, h

    def contains(self, p):
        return self.x <= p.x <= self.x + self.w and self.y <= p.y <= self.y + self.h


def overlap(a, b):
    w = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    h = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    return w * h if w > 0 and h > 0 else 0.0


def union(boxes):
    boxes = [b for b in boxes if b is not None]
    x0, y0 = min(b.x for b in boxes), min(b.y for b in boxes)
    return Box(x0, y0, max(b.x + b.w for b in boxes) - x0, max(b.y + b.h for b in boxes) - y0)


def split_columns(items, count, row_height):
    """Split a linear menu into ``count`` columns of similar height, never starting a column on a divider."""
    total = sum(row_height(i) for i in items)
    columns, current, height = [], [], 0.0
    for item in items:
        if item is None and not current:
            continue
        if current and len(columns) < count - 1 and height + row_height(item) > total / count + 1e-3:
            columns.append(current)
            current, height = [], 0.0
            if item is None:
                continue
        current.append(item)
        height += row_height(item)
    if current:
        columns.append(current)
    return columns


class Level:
    """One open menu: radial (root or spawned) or a cascading linear list.

    Maya draws its linear lists as real pop-up windows over the whole UI, so they never cover the ring
    or their parent list. Here the menu may use the whole area (it is drawn over the toolbar, sidebar and
    headers too); a list goes where it covers nothing, splits into columns when it is too tall, and only
    as a last resort takes the spot with the least overlap.
    """

    compact = False

    def __init__(self, session, menu, center=None, anchor=None, owner=None, flip=False, avoid=None):
        self.menu, self.center, self.owner = menu, center, owner
        self.from_list = False
        self.boxes = session.ring_boxes(menu, center) if center is not None else {}
        self.rows = []
        self.list_box = None
        self.clean = True  # False when the list could only be placed covering something
        if any(menu.linear):
            self.layout_list(session, anchor, flip, avoid)

    def layout_list(self, session, anchor, flip, avoid):
        s = session.scale
        x0, y0, x1, y1 = (v + d for v, d in zip(session.bounds, (4 * s, 4 * s, -4 * s, -4 * s)))
        width = max(session.text_width(i.label) for i in self.menu.linear if i) + 46 * s
        row_height = lambda item: session.row_h if item else 7 * s  # noqa: E731
        if anchor is None:
            center = self.center
            ring = union(list(self.boxes.values()) + [Box(center.x - 20 * s, center.y - 34 * s, 40 * s, 68 * s)])
            # A ring opened from a list keeps its own list off that parent list too.
            blocked = [ring] + ([avoid] if avoid is not None else [])
        else:
            ring = avoid or Box(anchor[0], anchor[1], 0, 0)
            blocked = [b for b in (avoid,) if b is not None]

        def place(columns):
            w = width * len(columns)
            h = max(sum(row_height(i) for i in col) for col in columns) + 8 * s
            if anchor is None:
                cx = min(max(self.center.x - w / 2, x0), x1 - w)
                cy = min(max(self.center.y + h / 2, y0 + h), y1)
                sides = (('below', cx, ring.y - 8 * s), ('above', cx, ring.y + ring.h + 8 * s + h),
                         ('right', ring.x + ring.w + 14 * s, cy), ('left', ring.x - 14 * s - w, cy))
            else:
                top = min(max(anchor[1], y0 + h), y1)
                right = (ring.x + ring.w + 1, top)
                left = (ring.x - 1 - w, top)
                sides = (('left',) + left, ('right',) + right) if flip else (('right',) + right, ('left',) + left)
                # No room beside a wide (multi-column) parent: hang below or above it instead.
                bx = min(max(anchor[0], x0), x1 - w)
                sides += (('under', bx, ring.y - 1), ('over', bx, ring.y + ring.h + 1 + h))
            for name, x, top in sides:
                yield Box(x, top - h, w, h), columns

        def fits(box):
            return (box.x >= x0 - 1e-3 and box.x + box.w <= x1 + 1e-3 and box.y >= y0 - 1e-3
                    and box.y + box.h <= y1 + 1e-3 and not any(overlap(box, b) for b in blocked))

        candidates = []
        normal = row_height
        compact = lambda item: 16 * s if item else 5 * s  # noqa: E731  (small editors only)
        for rows in (normal, compact):
            row_height = rows
            for count in range(1, 5):
                columns = split_columns(self.menu.linear, count, row_height)
                if len(columns) < count:
                    break
                for box, cols in place(columns):
                    if fits(box):
                        return self.build_rows(box, cols, width, row_height, s)
                    if rows is normal:
                        candidates.append((box, cols))
        row_height = normal
        # Nothing fits cleanly: keep it on screen (hidden rows are worst) and cover as little as possible.
        self.clean = False
        area = Box(x0, y0, x1 - x0, y1 - y0)
        best = None
        for box, cols in candidates:
            box = Box(min(max(box.x, x0), max(x0, x1 - box.w)), min(max(box.y, y0), max(y0, y1 - box.h)),
                      box.w, box.h)
            outside = box.w * box.h - overlap(box, area)
            score = outside * 100 + sum(overlap(box, b) for b in blocked)
            if best is None or score < best[0] - 1e-3:
                best = (score, box, cols)
        self.build_rows(best[1], best[2], width, row_height, s)

    def build_rows(self, box, columns, width, row_height, s):
        self.list_box = box
        for index, column in enumerate(columns):
            x, y = box.x + width * index, box.y + box.h - 4 * s
            for item in column:
                y -= row_height(item)
                self.rows.append((item, Box(x, y, width, row_height(item))))

    @property
    def radial(self):
        return self.center is not None


class CompactLevel:
    """One scrollable list. Submenus replace the visible page and expose a Back row."""

    compact = True
    radial = False
    center = None
    def __init__(self, session, menu, point, has_parent):
        self.menu = menu
        self.items = [menu.radial[key] for key in ('N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW')
                      if key in menu.radial]
        self.items.extend(item for item in menu.linear if item is not None)
        self.back = session.back_item if has_parent else None
        self.offset = 0
        s = session.scale
        x0, y0, x1, y1 = session.bounds
        margin = min(4 * s, (x1 - x0) / 4, (y1 - y0) / 4)
        width = min(max(session.text_width(item.label) + (34 + 16 * bool(item.option) + 10 * bool(item.sub)) * s
                        for item in self.items), x1 - x0 - margin * 2)
        self.row_h = min(session.row_h, (y1 - y0 - margin * 2) / (2 if has_parent else 1))
        capacity = max(1, int((y1 - y0 - margin * 2) / self.row_h) - bool(self.back))
        self.page_size = min(len(self.items), capacity)
        # Keep room to show the scroll position, without losing the last usable row.
        self.footer = self.row_h if self.page_size < len(self.items) and capacity >= 2 else 0
        if self.footer:
            self.page_size -= 1
        height = (self.page_size + bool(self.back)) * self.row_h + self.footer
        x = min(max(point.x - width / 2, x0 + margin), x1 - margin - width)
        top = min(max(point.y + self.row_h / 2, y0 + margin + height), y1 - margin)
        self.list_box = Box(x, top - height, width, height)
        self.rows = []
        self.rebuild_rows()

    def rebuild_rows(self):
        items = self.items[self.offset:self.offset + self.page_size]
        if self.back:
            items = [self.back, *items]
        box = self.list_box
        self.rows = [(item, Box(box.x, box.y + box.h - (index + 1) * self.row_h, box.w, self.row_h))
                     for index, item in enumerate(items)]

    def scroll(self, delta):
        offset = min(max(self.offset + delta, 0), len(self.items) - self.page_size)
        if offset != self.offset:
            self.offset = offset
            self.rebuild_rows()


class Session:
    def __init__(self, context, menu, center):
        self.region = context.region
        prefs = context.preferences
        # ui_scale already includes the display DPI (2× on Retina); it is 0 without a window.
        self.scale = (prefs.system.ui_scale if prefs else 0.0) or 1.0
        self.row_h = 20 * self.scale
        # Like Maya's pop-ups the menu may use the whole editor: it is drawn over the toolbar, sidebar and
        # headers as well (see MarkingModal.start). Bounds are in this region's coordinates.
        area = context.area
        if area is not None:
            x, y = area.x - self.region.x, area.y - self.region.y
            self.bounds = (x, y, x + area.width, y + area.height)
        else:
            self.bounds = (0, 0, self.region.width, self.region.height)
        self.left_edge, self.right_edge = self.bounds[0], self.bounds[2]
        self.font = 0
        self._rings = {}
        self._widths = {}
        self.back_item = Item("Back")
        self.compact_owner = None
        self.mouse = center.copy()
        self.aim = None  # where the last decision about travelling toward a cascade was taken
        self.kept = False  # the hover stays on a cascade's row only because the pointer travels toward it
        self.moved_at = time.monotonic()
        self.hover = None  # (level index, key, option?)
        if self.ring_fits(menu):
            root = Level(self, menu, center=center)
            x0, y0, x1, y1 = self.bounds
            ring_cut = any(b.x < x0 or b.x + b.w > x1 or b.y < y0 or b.y + b.h > y1
                           for b in root.boxes.values())
            if not root.clean or ring_cut:
                # Keep gestures when a different centre can accommodate the entire menu.
                root = self.relocate(menu, center)
        else:
            root = None
        self.levels = [root if root is not None else CompactLevel(self, menu, center, False)]
        if root is not None:
            self.mouse = root.center.copy()

    def ring_fits(self, menu):
        boxes = self.ring_boxes(menu, Vector((0, 0)))
        if not boxes:
            return True
        ring = union(boxes.values())
        x0, y0, x1, y1 = self.bounds
        return ring.w <= x1 - x0 and ring.h <= y1 - y0

    def compact_level(self):
        level = self.levels[-1]
        return level if level.compact else None

    def compact_click(self, context, item, option, point):
        """Enter a compact submenu or go back. Regular actions keep the normal undo path."""
        if item is self.back_item:
            self.levels.pop()
            self.compact_owner = None
            self.hover = None
            return True
        if item is None or not item.enabled or (option and item.option) or not item.sub:
            return False
        menu = item.submenu(context)
        if menu is None or menu.empty:
            return False
        if not self.compact_level() and self.hover[:2] != self.compact_owner and self.ring_fits(menu):
            return False
        del self.levels[self.hover[0] + 1:]
        self.levels.append(CompactLevel(self, menu, point, True))
        self.hover = None
        return True

    # -- geometry ------------------------------------------------------------
    def relocate(self, menu, center):
        """Nearest centre where ring and list both fit cleanly."""
        s = self.scale
        x0, y0, x1, y1 = self.bounds
        ring_boxes = self.ring_boxes(menu, Vector((0, 0)))
        if ring_boxes:
            ring = union(ring_boxes.values())
            min_x, max_x = x0 - ring.x, x1 - (ring.x + ring.w)
            min_y, max_y = y0 - ring.y, y1 - (ring.y + ring.h)
            if min_x <= max_x and min_y <= max_y:
                clamped = Vector((min(max(center.x, min_x), max_x), min(max(center.y, min_y), max_y)))
                level = Level(self, menu, center=clamped)
                if level.clean:
                    return level
        step = max(24 * s, (x1 - x0) / 28, (y1 - y0) / 28)
        points = [Vector((x0 + step * i, y0 + step * j))
                  for i in range(1, int((x1 - x0) / step)) for j in range(1, int((y1 - y0) / step))]
        points.sort(key=lambda p: (p - center).length_squared)
        for point in points:
            if ring_boxes:
                if not all(x0 <= point.x + b.x and point.x + b.x + b.w <= x1
                           and y0 <= point.y + b.y and point.y + b.y + b.h <= y1
                           for b in ring_boxes.values()):
                    continue
            level = Level(self, menu, center=point)
            if level.clean:
                return level
        return None

    def text_width(self, text):
        width = self._widths.get(text)
        if width is None:
            blf.size(self.font, 12 * self.scale)
            width = self._widths[text] = blf.dimensions(self.font, text)[0]
        return width

    def ring_boxes(self, menu, center):
        if not menu.radial:
            return {}
        if menu not in self._rings:
            origin = Vector((0.0, 0.0))

            def boxes(spread):
                return {key: self.radial_box(origin, key, item, spread) for key, item in menu.radial.items()}

            normal = boxes(1.0)
            width = union(normal.values()).w
            available = self.right_edge - self.left_edge - 8 * self.scale
            if width > available:
                # Fit long labels by tightening the horizontal gaps while leaving text and hit targets intact.
                minimum = .4
                compact = boxes(minimum)
                compact_width = union(compact.values()).w
                if compact_width < width:
                    fraction = max(0, (available - compact_width) / (width - compact_width))
                    normal = boxes(minimum + (1 - minimum) * fraction)
            self._rings[menu] = normal
        return {key: Box(center.x + box.x, center.y + box.y, box.w, box.h)
                for key, box in self._rings[menu].items()}

    def radial_box(self, center, key, item, spread):
        s = self.scale
        w = self.text_width(item.label) + 20 * s + (16 * s if item.option else 0) + (12 * s if item.sub else 0)
        h = 22 * s
        # Maya's ring: N/S above and below, E/W beside, diagonals on the 45° rays.
        dx, dy = {'N': (0, 66), 'S': (0, -66), 'E': (62, 0), 'W': (-62, 0),
                  'NE': (44, 40), 'NW': (-44, 40), 'SE': (44, -40), 'SW': (-44, -40)}[key]
        x = center.x + dx * s * spread
        y = center.y + dy * s
        if key in {'N', 'S'}:
            x -= w / 2
            y = y if key == 'N' else y - h
        else:
            if key in {'W', 'NW', 'SW'}:
                x -= w
            y -= h / 2
        return Box(x, y, w, h)

    def deepest_radial(self):
        return max(i for i, level in enumerate(self.levels) if level.radial)

    # -- hover ---------------------------------------------------------------
    def child_bounds(self, level):
        boxes = list(level.boxes.values()) + ([level.list_box] if level.list_box else [])
        if not boxes:
            return None
        return (min(b.x for b in boxes), min(b.y for b in boxes),
                max(b.x + b.w for b in boxes), max(b.y + b.h for b in boxes))

    def heading_to_child(self, index, previous, point):
        """Submenu intent (the 'menu triangle'): moving from the open row toward its submenu across
        neighbouring rows must not switch the submenu."""
        if len(self.levels) <= index + 1 or previous is None:
            return False
        child = self.levels[index + 1]
        if child.owner is None or child.owner[0] != index:
            return False
        bounds = self.child_bounds(child)
        if bounds is None:
            return False
        x0, y0, x1, y1 = bounds
        if x0 <= point.x <= x1 and y0 <= point.y <= y1:
            return False  # inside the cascade (e.g. a ring opened from a row): it handles the hover
        margin = 4 * self.scale
        if x0 - margin <= point.x <= x1 + margin and y0 - margin <= point.y <= y1 + margin:
            return True  # a pixel or two short of it
        # Judge the direction over a few pixels of travel, not per event: mouse events come in whole
        # pixels, and a single straight-up 1 px step says nothing about a diagonal heading.
        if self.aim is not None:
            previous = self.aim
        if (point - previous).length < 4 * self.scale:
            return True
        self.aim = point.copy()
        inside_x, inside_y = x0 <= previous.x <= x1, y0 <= previous.y <= y1
        if inside_x and inside_y:
            return False

        def side(p, q, r):
            return (q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x)

        def in_triangle(a, b, c):
            d1, d2, d3 = side(a, b, point), side(b, c, point), side(c, a, point)
            return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))
        triangles = []
        if not inside_y:
            # The cascade hangs above or below its row (no room beside a two-column list): aim at its
            # near horizontal edge, the path crosses the rows stacked in between.
            edge = y0 if y0 >= previous.y else y1
            if (edge - previous.y) * (point.y - previous.y) > 0:
                triangles.append((previous, Vector((x0, edge)), Vector((x1, edge))))
        if not inside_x:
            edge = x0 if x0 >= previous.x else x1
            if (edge - previous.x) * (point.x - previous.x) > 0:
                triangles.append((previous, Vector((edge, y0)), Vector((edge, y1))))
        return any(in_triangle(*t) for t in triangles)

    def update(self, context, point, aiming=True):
        """aiming=False for clicks: pick what is under the pointer, without the menu-triangle grace."""
        self._update(context, point, aiming)
        if not self.kept:
            self.aim = point.copy()  # the next travel toward a cascade is judged from here

    def _update(self, context, point, aiming):
        previous, self.mouse = self.mouse, point
        if (point - previous).length_squared > 1e-6:
            self.moved_at = time.monotonic()
        self.kept = False
        s = self.scale
        compact = self.compact_level()
        if compact:
            self.hover = next(((len(self.levels) - 1, row, bool(item.option) and point.x >= box.x + box.w - 18 * s)
                               for row, (item, box) in enumerate(compact.rows) if box.contains(point)), None)
            return
        # A ring opened from a list is drawn on top of it: its items win over the list rows beneath.
        r = self.deepest_radial()
        top = self.levels[r]
        deeper = any(level.list_box and level.list_box.contains(point) for level in self.levels[r + 1:])
        if r > 0 and top.from_list and not deeper:
            for key, box in top.boxes.items():
                if box.contains(point):
                    item = top.menu.radial[key]
                    option = bool(item.option) and point.x >= box.x + box.w - 16 * s
                    self.hover = (r, key, option)
                    self.open_child(context, r, key, item, box, top, radial_point=point)
                    return
        # Cascading lists take precedence, deepest first.
        for index in range(len(self.levels) - 1, -1, -1):
            level = self.levels[index]
            if level.list_box and level.list_box.contains(point):
                nxt = self.levels[index + 1] if len(self.levels) > index + 1 else None
                for row, (item, box) in enumerate(level.rows):
                    if item and box.contains(point):
                        if (aiming and nxt is not None and nxt.owner and nxt.owner[0] == index
                                and nxt.owner[1] != row and self.heading_to_child(index, previous, point)):
                            # Keep the open submenu while the pointer travels toward it.
                            self.hover = (index, nxt.owner[1], False)
                            self.kept = True
                            return
                        option = bool(item.option) and point.x >= box.x + box.w - 18 * s
                        self.hover = (index, row, option)
                        self.aim = point.copy()
                        self.open_child(context, index, row, item, box, level)
                        return
                self.hover = None
                return
        # Between a list and its cascade (a gap or the ring under it): keep the cascade while aiming at it.
        # Only the deepest cascade: an ancestor's row hidden under deeper menus must not take the hover.
        if aiming and len(self.levels) >= 2:
            index, nxt = len(self.levels) - 2, self.levels[-1]
            if (self.levels[index].list_box and nxt.owner and nxt.owner[0] == index
                    and isinstance(nxt.owner[1], int) and self.heading_to_child(index, previous, point)):
                self.hover = (index, nxt.owner[1], False)
                self.kept = True
                return
        r = self.deepest_radial()
        # Returning to the centre of a parent radial menu goes back to it.
        for index in range(r):
            level = self.levels[index]
            if level.radial and (point - level.center).length < 14 * s:
                del self.levels[index + 1:]
                self.hover = None
                return
        level = self.levels[r]
        offset = point - level.center
        if offset.length < 14 * s:
            del self.levels[r + 1:]
            self.hover = None
            return
        # Pointing straight at an item picks it: long labels reach into the neighbouring direction's
        # sector, so the angle alone would pick the neighbour (e.g. "Origin to Tile Center" → "Move to Origin").
        key = next((k for k, b in level.boxes.items() if b.contains(point)), None)
        if key is None:
            angle = atan2(offset.y, offset.x) % (2 * pi)
            key = DIRS[int((angle + pi / 8) // (pi / 4)) % 8]
        item = level.menu.radial.get(key)
        if item is None:
            # Keep a cascade opened from a radial item while travelling into it.
            if not (len(self.levels) > r + 1 and self.levels[r + 1].owner and
                    self.levels[r + 1].owner[0] == r):
                del self.levels[r + 1:]
            self.hover = None
            return
        box = level.boxes[key]
        option = bool(item.option) and box.contains(point) and point.x >= box.x + box.w - 16 * s
        self.hover = (r, key, option)
        self.open_child(context, r, key, item, box, level, radial_point=point)

    def open_child(self, context, index, key, item, box, level, radial_point=None):
        nxt = self.levels[index + 1] if len(self.levels) > index + 1 else None
        if nxt is not None and nxt.owner == (index, key):
            return
        del self.levels[index + 1:]
        self.compact_owner = None
        if not item.sub or not item.enabled:
            return
        menu = item.submenu(context)
        if menu is None or menu.empty:
            return
        if not self.ring_fits(menu):
            self.compact_owner = (index, key)
            return
        s = self.scale
        if menu.radial and radial_point is not None:
            # Maya spawns a radial submenu where the stroke enters its parent item.
            # Only on the item itself or past the whole ring (a flick): crossing its sector on the way to a
            # long neighbouring label must not spawn it.
            reach = max(max((Vector((x, y)) - level.center).length for x in (b.x, b.x + b.w) for y in (b.y, b.y + b.h))
                        for b in level.boxes.values())
            if not box.contains(radial_point) and (radial_point - level.center).length < reach:
                return
            self.levels.append(Level(self, menu, center=radial_point.copy(), owner=(index, key)))
            self.hover = None
            return
        if menu.radial:
            # Opened from a list row: the whole ring (and its own list) goes beside, below or above the
            # parent list, never on top of it, otherwise clicks land on hidden rows.
            parent = level.list_box or box
            boxes = self.ring_boxes(menu, Vector((0.0, 0.0)))
            ring = union(list(boxes.values()) + [Box(-20 * s, -34 * s, 40 * s, 68 * s)])
            x0, y0, x1, y1 = self.bounds
            gap = 14 * s

            def clamp(cx, cy):
                cx = min(max(cx, x0 + 4 * s - ring.x), x1 - 4 * s - ring.x - ring.w)
                cy = min(max(cy, y0 + 4 * s - ring.y), y1 - 4 * s - ring.y - ring.h)
                return Vector((cx, cy))
            row_y, row_x = box.y + box.h / 2, box.x + box.w / 2
            centers = (clamp(parent.x + parent.w + gap - ring.x, row_y),   # right of the list
                       clamp(parent.x - gap - ring.x - ring.w, row_y),     # left of the list
                       clamp(row_x, parent.y - gap - ring.y - ring.h),     # below it
                       clamp(row_x, parent.y + parent.h + gap - ring.y))   # above it
            area = Box(x0, y0, x1 - x0, y1 - y0)
            best = None
            for order, center in enumerate(centers):
                sub = Level(self, menu, center=center, owner=(index, key), avoid=parent)
                parts = list(sub.boxes.values()) + ([sub.list_box] if sub.list_box else [])
                covered = sum(overlap(p, parent) + 100 * (p.w * p.h - overlap(p, area)) for p in parts)
                if best is None or covered < best[0] - 1e-3:
                    best = (covered, sub)
                if covered <= 1e-3:
                    break
            if best[0] > 1e-3:
                step = 24 * s
                row = Vector((row_x, row_y))
                points = [clamp(x0 + step * i, y0 + step * j) for i in range(1, int((x1 - x0) / step))
                          for j in range(1, int((y1 - y0) / step))]
                points.sort(key=lambda p: (p - row).length_squared)
                for center in points:
                    sub = Level(self, menu, center=center, owner=(index, key), avoid=parent)
                    parts = list(sub.boxes.values()) + ([sub.list_box] if sub.list_box else [])
                    if not any(overlap(p, parent) or p.w * p.h - overlap(p, area) > 1 for p in parts):
                        best = (0.0, sub)
                        break
            if best[0] > 1e-3:
                self.compact_owner = (index, key)
                return
            sub = best[1]
            sub.from_list = True
            self.levels.append(sub)
            return
        # Open beside the row like a Maya cascade: to the right (left for west radial items), flipping
        # sides when there is no room, and never on top of the list it came from.
        flip = radial_point is not None and key in {'W', 'NW', 'SW'}
        avoid = level.list_box if radial_point is None and level.list_box else box
        anchor = (box.x, box.y + box.h + 4 * s)
        child = Level(self, menu, anchor=anchor, owner=(index, key), flip=flip, avoid=avoid)
        parent = level.list_box
        if (radial_point is None and parent and child.list_box
                and child.list_box.x < box.x + box.w and box.x < child.list_box.x + child.list_box.w):
            # No room beside the whole (multi-column) list, so the cascade hangs above or below it and the
            # way there crosses other rows. Open it beside the row's own column instead, over the
            # neighbouring column like an ordinary cascade, so the pointer reaches it sideways.
            column = Box(box.x, parent.y, box.w, parent.h)
            beside = Level(self, menu, anchor=anchor, owner=(index, key), avoid=column)
            if beside.clean and not (beside.list_box.x < column.x + column.w and column.x < beside.list_box.x + beside.list_box.w):
                child = beside
        if child.clean:
            self.levels.append(child)
        else:
            self.compact_owner = (index, key)

    def settle(self, context):
        """The pointer rested on another row while the menu triangle kept a cascade open: like desktop
        menus, a short pause hands the hover to what is under the pointer (e.g. the row right above
        "Mapping" when its cascade hangs above the list). Returns True when the hover changed."""
        if not self.kept or time.monotonic() - self.moved_at < GRACE:
            return False
        if not any(item is not None and box.contains(self.mouse)
                   for level in self.levels if level.list_box for item, box in level.rows):
            return False  # resting in a gap or over the ring: only another row may take the hover
        before = self.hover
        self.update(context, self.mouse, aiming=False)
        return self.hover != before

    def far_from_radial(self, point):
        """True when a radial hover comes only from the direction, far outside the drawn ring."""
        if self.hover is None or isinstance(self.hover[1], int):
            return False
        level = self.levels[self.hover[0]]
        box = level.boxes.get(self.hover[1])
        if box is not None and box.contains(point):
            return False
        return (point - level.center).length > 150 * self.scale

    def hovered_item(self):
        if self.hover is None:
            return None, False
        index, key, option = self.hover
        if index >= len(self.levels):
            return None, False
        level = self.levels[index]
        if isinstance(key, int):
            return level.rows[key][0], option
        return level.menu.radial.get(key), option

    # -- drawing -------------------------------------------------------------
    def draw(self):
        # The UV Editor leaves depth testing on in POST_PIXEL; a 2D overlay must not be depth-clipped.
        depth = gpu.state.depth_test_get()
        gpu.state.depth_test_set('NONE')
        try:
            self._draw()
        finally:
            gpu.state.depth_test_set(depth)

    def _draw(self):
        gpu.state.blend_set('ALPHA')
        s = self.scale
        compact = self.compact_level()
        active = len(self.levels) - 1 if compact else self.deepest_radial()
        blf.size(self.font, 12 * s)
        cap = blf.dimensions(self.font, "Xg")[1]
        for index, level in enumerate(self.levels):
            if index < active and (compact or not self.levels[active].from_list):
                # Maya removes the parent marking menu once a radial submenu takes over.
                continue
            alpha = 1.0
            if level.radial:
                c = level.center
                ring = [(c.x + 5 * s * cos(a * pi / 8), c.y + 5 * s * sin(a * pi / 8)) for a in range(17)]
                draw_lines(ring, faded(COLORS['center'], alpha))
                if index == active:
                    gpu.state.line_width_set(1.5)
                    draw_lines((tuple(c), tuple(self.mouse)), COLORS['trail'], 'LINES')
                    gpu.state.line_width_set(1.0)
                for key, box in level.boxes.items():
                    item = level.menu.radial[key]
                    hot = self.hover is not None and self.hover[:2] == (index, key)
                    self.draw_item(item, box, hot, alpha, cap, radial=True)
            if level.list_box:
                b = level.list_box
                draw_rect(b.x, b.y, b.w, b.h, faded(COLORS['list'], alpha))
                draw_frame(b.x, b.y, b.w, b.h, faded(COLORS['border'], alpha))
                for row, (item, box) in enumerate(level.rows):
                    if item is None:
                        y = box.y + box.h / 2
                        draw_lines(((box.x + 6 * s, y), (box.x + box.w - 6 * s, y)), faded(COLORS['divider'], alpha))
                        continue
                    hot = self.hover is not None and self.hover[:2] == (index, row)
                    self.draw_item(item, box, hot, alpha, cap, radial=False, compact=bool(compact))
                if compact and compact.footer:
                    blf.color(self.font, *COLORS['text_off'])
                    blf.position(self.font, b.x + 8 * s, b.y + 4 * s, 0)
                    blf.draw(self.font, f"{compact.offset + 1}–{compact.offset + compact.page_size} / {len(compact.items)}")
        gpu.state.blend_set('NONE')

    def draw_item(self, item, box, hot, alpha, cap, radial, compact=False):
        s = self.scale
        option_hot = hot and self.hover[2]
        if radial:
            draw_rect(box.x, box.y, box.w, box.h, faded(COLORS['item_hi'] if hot and not option_hot else COLORS['item'], alpha))
            draw_frame(box.x, box.y, box.w, box.h, faded(COLORS['border'], alpha))
        elif hot and item.enabled and not option_hot:
            draw_rect(box.x + 1, box.y, box.w - 2, box.h, faded(COLORS['item_hi'], alpha))
        color = COLORS['text_off'] if not item.enabled else COLORS['text_hi'] if hot else COLORS['text']
        blf.color(self.font, *faded(color, alpha))
        x = box.x + (10 * s if radial else 22 * s)
        blf.position(self.font, x, box.y + (box.h - cap) / 2 + 2 * s, 0)
        label = item.label
        if compact:
            reserved = (12 + (16 if item.option else 0) + (10 if item.sub else 0)) * s
            available = box.x + box.w - x - reserved
            if blf.dimensions(self.font, label)[0] > available:
                while label and blf.dimensions(self.font, label + "…")[0] > available:
                    label = label[:-1]
                label = label + "…" if label else ""
        blf.draw(self.font, label)
        if item.checked is not None and not radial:
            cx, cy = box.x + 11 * s, box.y + box.h / 2
            if item.checked:
                draw_lines(((cx - 4 * s, cy), (cx - 1 * s, cy - 3 * s), (cx + 4 * s, cy + 4 * s)), faded(color, alpha))
            else:
                draw_frame(cx - 4 * s, cy - 4 * s, 8 * s, 8 * s, faded(COLORS['text_off'], alpha))
        right = box.x + box.w - 6 * s
        if item.option:
            ox, oy = right - 10 * s, box.y + box.h / 2 - 5 * s
            if option_hot:
                draw_rect(ox - 3 * s, box.y + 1, 16 * s, box.h - 2, faded(COLORS['item_hi'], alpha))
            draw_frame(ox, oy, 10 * s, 10 * s, faded(COLORS['text'], alpha))
            right -= 16 * s
        if item.sub:
            cy = box.y + box.h / 2
            tri = ((right - 6 * s, cy - 4 * s), (right, cy), (right - 6 * s, cy + 4 * s))
            sh = shader()
            batch = batch_for_shader(sh, 'TRIS', {'pos': tri})
            sh.bind()
            sh.uniform_float("color", faded(color, alpha))
            batch.draw(sh)


# --------------------------------------------------------------------------- operator driver

class MarkingModal:
    """Mixin providing the modal loop. Subclasses implement ``build(context, event)``."""

    _handle = None
    stale = None

    def start(self, context, event, menu):
        if menu is None or menu.empty:
            return {'CANCELLED'}
        pressed = Vector((event.mouse_region_x, event.mouse_region_y))
        self.session = Session(context, menu, pressed)
        self.button = event.type
        self.window, self.area, self.region = context.window, context.area, context.region
        center = self.session.mouse
        self.stale = None
        if (center - pressed).length > 1:
            # The menu was moved to fit the editor: bring the pointer to its centre so gestures start there.
            context.window.cursor_warp(int(self.region.x + center.x), int(self.region.y + center.y))
            self.stale = pressed
        self.started = time.monotonic()
        self.start_point = self.session.mouse.copy()
        self.moved = False
        self.sticky = False
        self.pending = None
        space = type(context.space_data)
        self._space = space
        # Draw in every region of the editor (toolbar, sidebar, headers draw over the main region), so the
        # menu sits on top of the whole editor like Maya's pop-up menus.
        self._handles = []
        kinds = ['WINDOW'] + sorted({r.type for r in self.area.regions if r.type in OVERLAY_REGIONS})
        for kind in kinds:
            try:
                self._handles.append((space.draw_handler_add(self._draw, (), kind, 'POST_PIXEL'), kind))
            except (TypeError, ValueError, RuntimeError):
                pass
        self._handle = self._handles[0][0] if self._handles else None
        self._timer = context.window_manager.event_timer_add(.1, window=context.window)
        if not context.window_manager.modal_handler_add(self):
            self.cleanup()
            return {'CANCELLED'}
        self.area.tag_redraw()
        return {'RUNNING_MODAL'}

    def _draw(self):
        region = bpy.context.region
        try:
            if region is None or bpy.context.area != self.area:
                return
            if region == self.region:
                self.session.draw()
                return
            gpu.matrix.push()
            gpu.matrix.translate((self.region.x - region.x, self.region.y - region.y))
            try:
                self.session.draw()
            finally:
                gpu.matrix.pop()
        except ReferenceError:
            pass

    def cleanup(self):
        for handle, kind in getattr(self, '_handles', ()):
            self._space.draw_handler_remove(handle, kind)
        self._handles = []
        self._handle = None
        timer, self._timer = getattr(self, '_timer', None), None
        if timer is not None:
            bpy.context.window_manager.event_timer_remove(timer)
        try:
            self.area.tag_redraw()
        except ReferenceError:
            pass

    def point(self, event):
        return Vector((event.mouse_x - self.region.x, event.mouse_y - self.region.y))

    def execute_item(self, context, item, option):
        self.cleanup()
        fn = item.option if option and item.option else item.run
        if fn is None or not item.enabled:
            return {'CANCELLED'}
        _PENDING[:] = [fn]
        with context.temp_override(window=self.window, area=self.area, region=self.region):
            bpy.ops.uv_workbench.mm_run('EXEC_DEFAULT', True, label=item.label)
        return {'FINISHED'}

    def modal(self, context, event):
        session = self.session
        if event.type in {'ESC', 'WINDOW_DEACTIVATE'}:
            self.cleanup()
            return {'CANCELLED'}
        if event.type == 'TIMER':
            if session.settle(context):
                self.area.tag_redraw()
            return {'PASS_THROUGH'}
        if self.stale is not None:
            # The menu was moved and the pointer warped: events still reporting the press position are
            # stale. A release there is a quick click (menu stays open), never a gesture toward an item.
            if (self.point(event) - self.stale).length <= 2:
                if event.type == self.button and event.value == 'RELEASE':
                    self.sticky = True
                return {'RUNNING_MODAL'}
            self.stale = None
        compact = session.compact_level()
        if compact and event.type in {'WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'UP_ARROW', 'DOWN_ARROW'}:
            if event.value == 'PRESS':
                compact.scroll(-1 if event.type in {'WHEELUPMOUSE', 'UP_ARROW'} else 1)
                session.update(context, self.point(event))
                self.pending = None
                self.area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            p = self.point(event)
            if (p - self.start_point).length > 6 * session.scale:
                self.moved = True
            session.update(context, p)
            self.area.tag_redraw()
            return {'RUNNING_MODAL'}
        if not self.sticky:
            if event.type == self.button and event.value == 'RELEASE':
                point = self.point(event)
                if (point - session.mouse).length_squared > 1e-6:
                    # Releasing where the pointer already is keeps the highlighted item: re-testing the
                    # menu triangle without movement would hand it to the row under the pointer.
                    session.update(context, point)
                item, option = session.hovered_item()
                if compact or session.compact_click(context, item, option, self.point(event)):
                    self.sticky = True
                    self.area.tag_redraw()
                    return {'RUNNING_MODAL'}
                if item is not None and item.enabled and (item.run or (option and item.option)):
                    return self.execute_item(context, item, option)
                quick = time.monotonic() - self.started < .35 or not self.moved
                if (item is not None and item.sub) or (item is None and quick):
                    self.sticky = True
                    self.area.tag_redraw()
                    return {'RUNNING_MODAL'}
                # FINISHED consumes the release; CANCELLED would hand it on to other key-map items.
                self.cleanup()
                return {'FINISHED'}
            return {'RUNNING_MODAL'}
        if event.type in {'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE'}:
            if getattr(self, "closing", False):
                # Swallow the release of the click that closed the menu.
                return {'FINISHED'} if event.value == 'RELEASE' else {'RUNNING_MODAL'}
            point = self.point(event)
            session.update(context, point, aiming=False)
            item, option = session.hovered_item()
            if item is not None and session.far_from_radial(point):
                # A click well outside the ring closes the menu instead of picking by direction.
                item = None
            if event.value == 'PRESS':
                self.pending = (item, option)
                if item is None:
                    # Clicking away closes the menu like Maya. The click must not reach the editor:
                    # returning CANCELLED would pass it to UV selection and clear the selection.
                    self.cleanup()
                    self.closing = True
                    return {'RUNNING_MODAL'}
                return {'RUNNING_MODAL'}
            if event.value == 'RELEASE' and self.pending is not None:
                pending, self.pending = self.pending, None
                if item is not None and item is pending[0] and item.enabled:
                    if session.compact_click(context, item, option, point):
                        self.area.tag_redraw()
                    elif item.run or (option and item.option):
                        return self.execute_item(context, item, option)
                return {'RUNNING_MODAL'}
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        self.cleanup()


_PENDING = []
_SKIP_UNDO = []
ERRORS = (ValueError, RuntimeError, TypeError, KeyError, AttributeError, IndexError)


def skip_undo():
    """Called by a menu item that recorded its undo step itself, or changed nothing that undo stores."""
    _SKIP_UNDO.append(True)


def error_text(error):
    text = str(error).strip()
    return text.splitlines()[-1] if text else type(error).__name__


class UVW_OT_mm_run(bpy.types.Operator):
    """Runs one marking menu item as a single undo step"""
    bl_idname = "uv_workbench.mm_run"
    bl_label = "Marking Menu"
    bl_options = {'UNDO', 'INTERNAL'}
    label: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def execute(self, context):
        if not _PENDING:
            return {'CANCELLED'}
        fn = _PENDING.pop()
        _SKIP_UNDO.clear()
        try:
            fn(context)
        except ERRORS as error:
            self.report({'WARNING'}, f"{self.label}: {error_text(error)}")
            return {'CANCELLED'}
        if _SKIP_UNDO:
            _SKIP_UNDO.clear()
            return {'CANCELLED'}  # no second undo step
        return {'FINISHED'}

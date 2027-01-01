# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Small tools shared by the scripts that draw copper: positions in millimetres, tracks, vias, areas, and free places.

They need the Python of KiCad.  Positions are those of the file, y downwards.
"""
import math

import pcbnew

# The two outer layers have the same name on every board; the project names its inner ones.
FRONT, REAR = pcbnew.F_Cu, pcbnew.B_Cu
# Standard via of the manufacturer, without extra cost.
VIA, DRILL = 0.6, 0.3
# Distance to the other nets, a little more than the rule of the board, and to the edge.
CLEARANCE, EDGE = 0.16, 0.5


def layers(board):
    """Every copper layer of the board, from the front to the rear."""
    return list(board.GetEnabledLayers().CuStack())


def point(x, y):
    """Turns millimetres into a position of KiCad."""
    return pcbnew.VECTOR2I(pcbnew.FromMM(float(x)), pcbnew.FromMM(float(y)))


def place(item):
    """Position of a pad or a part, in millimetres."""
    where = item.GetPosition()
    return pcbnew.ToMM(where.x), pcbnew.ToMM(where.y)


def pad(board, reference, number):
    """The pad `number` of a part.  A missing one is an error: silence would leave a net without its copper."""
    part = board.FindFootprintByReference(reference)
    # Several pads may have the same number, as the shell of a plug: the first one stands for them.
    found = [p for p in part.Pads() if p.GetNumber() == number] if part else []
    if not found:
        raise RuntimeError(f"no pad {reference}.{number}")
    return found[0]


def net(board, name):
    """A net by its name; an unknown one is an error."""
    found = board.FindNet(name)
    # The net without name exists on every board: copper given to it would be joined to nothing, without a word.
    if found is None or not found.GetNetname():
        raise RuntimeError(f"no net {name}")
    return found


def area(board, owner, corners, layer, priority, name, solid=False, room=0.2, relief=(0.2, 0.3)):
    """Adds an area of copper, empty until it is filled.

    `solid` joins the pads by their whole edge, for a strong current.  Otherwise four thin arms let the pad be soldered by hand.
    Where two areas overlap, the higher `priority` takes the place.  `room` is the distance kept from the other nets, in millimetres.
    `relief` gives the gap around such a pad and the width of its arms: wider arms carry more current and are harder to solder.
    """
    zone = pcbnew.ZONE(board)
    zone.SetLayer(layer)
    zone.SetNet(owner)
    zone.SetZoneName(name)
    zone.SetAssignedPriority(priority)
    zone.SetLocalClearance(pcbnew.FromMM(room))
    # Thinner pieces of copper could come off during the manufacture.
    zone.SetMinThickness(pcbnew.FromMM(0.2))
    zone.SetPadConnection(pcbnew.ZONE_CONNECTION_FULL if solid else pcbnew.ZONE_CONNECTION_THERMAL)
    zone.SetThermalReliefGap(pcbnew.FromMM(relief[0]))
    zone.SetThermalReliefSpokeWidth(pcbnew.FromMM(relief[1]))
    # A piece of copper joined to nothing is an antenna.
    zone.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    _outline(zone, corners)
    board.Add(zone)
    return zone


def _outline(zone, corners):
    """Gives its closed outline to an area; `corners` in millimetres, in the order of a walk around it."""
    line = pcbnew.SHAPE_LINE_CHAIN()
    for corner in corners:
        line.Append(point(*corner))
    # `corners` does not repeat its first point: the last side is drawn here.
    line.SetClosed(True)
    zone.Outline().AddOutline(line)


def forbid(board, corners, layers, name, *, pour=False, tracks=False, vias=False, parts=False):
    """Adds a rule area, an area without copper of its own where KiCad and the router refuse what is set to True.

    It applies to every net, also to the ones that it protects: the pieces drawn by rule must be allowed by it.
    """
    zone = pcbnew.ZONE(board)
    zone.SetIsRuleArea(True)
    # One area for all the layers: a copy on each one would be moved by a person on one of them only.
    chosen = pcbnew.LSET()
    for layer in layers:
        chosen.AddLayer(layer)
    zone.SetLayerSet(chosen)
    zone.SetZoneName(name)
    zone.SetDoNotAllowZoneFills(pour)
    zone.SetDoNotAllowTracks(tracks)
    zone.SetDoNotAllowVias(vias)
    zone.SetDoNotAllowFootprints(parts)
    # The pads are never refused: they come with the parts, and a part that may not stand here is refused as a whole.
    zone.SetDoNotAllowPads(False)
    _outline(zone, corners)
    board.Add(zone)
    return zone


def box(x0, y0, x1, y1):
    """The four corners of a rectangle."""
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


class Copper:
    """Draws tracks and vias, and answers whether a new one keeps its distance from everything else.

    The rule check of KiCad would find the same faults, but only when the board is finished.
    """

    def __init__(self, board, rooms=None, fences=None, refuse=None):
        """Reads the copper that exists; the pieces drawn later are added to it.

        `rooms` gives the nets that need more distance than CLEARANCE, `{net: millimetres}`.  `fences` gives the nets that must stay
        between two positions from left to right, `{net: (x0, x1)}`, such as the two sides of an insulation.  `refuse(box, net)` answers
        for a frontier of any other shape: the reason why this net may not enter this box, or None.
        """
        self.board, self.rooms, self.fences, self.refuse = board, rooms or {}, fences or {}, refuse
        self.layers = layers(board)
        # The first filter of `free` must not throw away a neighbour that needs the largest distance, nor a hole, which needs 0.26 mm.
        self.widest = max([0.3, *self.rooms.values()])
        # What stopped the last piece, for the message of `track`: without it, the search takes longer than the correction.
        self.blocker = "nothing"
        # This box goes to the outer side of the line that draws the edge: half of its width more than the real board, 0.05 mm for a line of 0.1.
        # The rule of the board, that KiCad checks at the end, counts from the middle of the line.
        edge = board.GetBoardEdgesBoundingBox()
        self.edge = tuple(pcbnew.ToMM(v) for v in (edge.GetLeft(), edge.GetTop(), edge.GetRight(), edge.GetBottom()))
        # Boxes of the white texts: a new via stays out of them.
        self.ink = []
        # Pads and tracks only: the areas are poured afterwards and give way by themselves.
        self.items = [*board.GetTracks(), *(p for f in board.GetFootprints() for p in f.Pads())]
        self.boxes = [item.GetBoundingBox() for item in self.items]

    def free(self, start, end, width, layer, owner, hole=False):
        """True when a track (or a via, with `hole` and twice the same point) keeps its distance from the foreign copper."""
        # The questions without geometry come first: most of the refused places end here, at no cost.
        x0, y0, x1, y1 = self.edge
        margin = EDGE + width / 2
        self.blocker = "the edge of the board or a fence"
        if any(not (x0 + margin <= x <= x1 - margin and y0 + margin <= y <= y1 - margin) for x, y in (start, end)):
            return False
        # Two positions from left to right are enough to describe the side of a net on a board cut by a vertical band.
        low, high = self.fences.get(owner, (x0, x1))
        if any(not low + width / 2 <= x <= high - width / 2 for x, _ in (start, end)):
            return False
        if self.refuse and not self._allowed(start, end, width / 2, owner):
            return False
        self.blocker = "a white text"
        if hole and any(a - 0.25 < start[0] < c + 0.25 and b - 0.25 < start[1] < d + 0.25 for a, b, c, d in self.ink):
            return False
        shape = pcbnew.SHAPE_SEGMENT(point(*start), point(*end), pcbnew.FromMM(width))
        # The boxes first: an exact distance to each of the thousands of pieces would take minutes.
        near = shape.BBox(pcbnew.FromMM(self.widest + 0.1))
        for item, around in zip(self.items, self.boxes):
            if not near.Intersects(around):
                continue
            # Kept even if this piece is far enough: the last one before a refusal is the culprit.
            self.blocker = f"{item.GetNetname() or 'a piece without net'} at {place(item)}"
            room = max(CLEARANCE, self.rooms.get(owner, 0), self.rooms.get(item.GetNetname(), 0))
            is_pad = item.GetClass() == "PAD"
            same = item.GetNetname() == owner
            if hole:
                # On its own net a via may touch a track, but not a pad: the solder would flow into the hole.
                if same and not is_pad:
                    if item.GetClass() == "PCB_VIA" and shape.Collide(item.GetEffectiveShape(REAR), pcbnew.FromMM(0.1)):
                        return False
                    continue
                layers = [side for side in self.layers if item.IsOnLayer(side)]
            else:
                layers = [layer] if item.IsOnLayer(layer) and not same else []
            if any(shape.Collide(item.GetEffectiveShape(side), pcbnew.FromMM(0.1 if same else room)) for side in layers):
                return False
            # A hole without copper (screw, pin of the plug) also keeps the copper away.
            if is_pad and item.HasHole() and not same and shape.Collide(item.GetEffectiveHoleShape(), pcbnew.FromMM(0.26)):
                return False
        return True

    def _allowed(self, start, end, reach, owner):
        """Asks `refuse` along the piece, in steps: the box around a whole slanted track would touch a frontier without a reason."""
        steps = max(1, round(math.dist(start, end) / 0.5))
        for k in range(steps + 1):
            x, y = (a + (b - a) * k / steps for a, b in zip(start, end))
            reason = self.refuse((x - reach, y - reach, x + reach, y + reach), owner)
            if reason:
                self.blocker = reason
                return False
        return True

    def _add(self, item):
        """Locks the new piece, so that the router keeps it, and remembers it."""
        item.SetLocked(True)
        self.board.Add(item)
        self.items.append(item)
        self.boxes.append(item.GetBoundingBox())

    def track(self, owner, points, width, layer):
        """Draws straight pieces through the points, after checking each one."""
        # KiCad has no polyline of copper: one object for each straight piece.
        for start, end in zip(points, points[1:]):
            # Each piece is remembered at once: the next one must keep its distance from it too.
            if not self.free(start, end, width, layer, owner.GetNetname()):
                raise RuntimeError(f"no room for the track of {owner.GetNetname()} from {start} to {end}: {self.blocker}")
            piece = pcbnew.PCB_TRACK(self.board)
            piece.SetStart(point(*start))
            piece.SetEnd(point(*end))
            piece.SetWidth(pcbnew.FromMM(width))
            piece.SetLayer(layer)
            piece.SetNet(owner)
            self._add(piece)

    def via(self, owner, x, y, check=True):
        """Adds a via through all the layers: blind and buried vias are not used, they cost more.

        `check=False` is only for the vias wanted inside a heat pad.
        """
        if check and not self.free((x, y), (x, y), VIA, None, owner.GetNetname(), hole=True):
            raise RuntimeError(f"no room for the via of {owner.GetNetname()} at {x:.2f}, {y:.2f}: {self.blocker}")
        # Without a layer: a new via of KiCad goes from the front to the rear.
        piece = pcbnew.PCB_VIA(self.board)
        piece.SetPosition(point(x, y))
        piece.SetWidth(pcbnew.FromMM(VIA))
        piece.SetDrill(pcbnew.FromMM(DRILL))
        piece.SetNet(owner)
        self._add(piece)

    def tap(self, target, layer, widths=(0.4, 0.3, 0.2), reach=2.4):
        """Joins a pad to the inner layers by its own via, as near as possible; returns False when there is no place."""
        owner = target.GetNet()
        cx, cy = place(target)
        size = target.GetBoundingBox()
        half = pcbnew.ToMM(size.GetWidth()) / 2, pcbnew.ToMM(size.GetHeight()) / 2
        steps = int((max(half) + reach) / 0.1)
        # From the nearest to the farthest from the edge of the pad; i and j make the order the same at each run.
        spots = sorted((round(math.hypot(max(abs(i) * 0.1 - half[0], 0), max(abs(j) * 0.1 - half[1], 0)), 3), abs(i) + abs(j), i, j)
                       for i in range(-steps, steps + 1) for j in range(-steps, steps + 1))
        for far, _, i, j in spots:
            # Too near, the solder of the pad flows into the hole; too far, the via does not help the pad any more.
            if not VIA / 2 + 0.1 <= far <= reach:
                continue
            x, y = cx + 0.1 * i, cy + 0.1 * j
            if not self.free((x, y), (x, y), VIA, None, owner.GetNetname(), hole=True):
                continue
            # The track leaves the pad at the point of its middle line that is the nearest to the via.
            start = min(max(x, cx - half[0] * 0.6), cx + half[0] * 0.6), min(max(y, cy - half[1] * 0.6), cy + half[1] * 0.6)
            # The widest track that has room: a wide one gives a better joint for a supply.
            for width in widths:
                if width <= 2 * min(half) + 0.01 and self.free(start, (x, y), width, layer, owner.GetNetname()):
                    self.via(owner, x, y)
                    self.track(owner, [start, (x, y)], width, layer)
                    return True
        return False

    def lead(self, target, goals, width, side=REAR, over=FRONT, reach=2.4):
        """Joins a pad to the nearest possible point of `goals` by a via and a track on the layer `over`.

        For the few supplies that must not depend on what the router drew before them.  Without goal, only the via.  Returns the
        place of the via, so that the next pad of the same net can go there; raises an error when no way is free.
        """
        owner, name = target.GetNet(), target.GetNetname()
        cx, cy = place(target)
        steps = int(reach / 0.1)
        spots = sorted((round(math.hypot(i, j), 3), i, j) for i in range(-steps, steps + 1) for j in range(-steps, steps + 1))
        for _, i, j in spots:
            via = cx + 0.1 * i, cy + 0.1 * j
            if not self.free(via, via, VIA, None, name, hole=True) or not self.free((cx, cy), via, width, side, name):
                continue
            if not goals:
                self.via(owner, *via)
                self.track(owner, [(cx, cy), via], width, side)
                return via
            # The nearest goal first: a short track crosses fewer others.
            for goal in sorted(goals, key=lambda other: (math.dist(via, other), other)):
                dx, dy = goal[0] - via[0], goal[1] - via[1]
                short = min(abs(dx), abs(dy))
                step = math.copysign(short, dx), math.copysign(short, dy)
                # One straight piece and one at 45 degrees, in the two possible orders.
                for knee in ((via[0] + step[0], via[1] + step[1]), (goal[0] - step[0], goal[1] - step[1])):
                    pieces = [p for p in ((via, knee), (knee, goal)) if math.dist(*p) > 0.01]
                    if all(self.free(a, b, width, over, name) for a, b in pieces):
                        self.via(owner, *via)
                        self.track(owner, [(cx, cy), via], width, side)
                        for piece in pieces:
                            self.track(owner, piece, width, over)
                        return via
        raise RuntimeError(f"no way for {name} from {target.GetParentFootprint().GetReference()}.{target.GetNumber()}")

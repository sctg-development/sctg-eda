# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Places the white texts of a board: reference of each part, names, warnings, signature.  Needs the Python of KiCad.

Two rules:
1. a text touches no pad, no hole, no part and no other text;
2. it is nearer to its own part than to any other, otherwise it names the wrong one.
A text without place is reported: the placement must change, the text must not disappear.

The order matters, the first texts take the best places: `sides`, then the signature and the texts at a chosen place, then
`Ink.write` for the names that a person must read to use the board, and `references` last.  `written` and `spoiled` read the result.
"""
import math

import pcbnew

from . import logo
from .copper import point

SIZES = (1.2, 1.0, 0.8)                             # millimetres; the manufacturer prints nothing below 0.8 properly
LINE = 0.153                                        # its check asks for 0.152: thinner white lines may be printed with holes
VIA_COST = 6.0                                      # as bad as a text 6 mm farther
STEP = 0.2                                          # distance between two places that are tried; 0.1 finds nothing more
PASSES = 40                                         # stops before when STUCK passes in a row bring nothing
STUCK = 12
# Searches, each with the lines of the names that the former one lost.
TRIALS = 8


def rectangle(item, margin=0.0):
    """Box around an item, in millimetres, with a margin."""
    around = item.GetBoundingBox()
    return (pcbnew.ToMM(around.GetLeft()) - margin, pcbnew.ToMM(around.GetTop()) - margin,
            pcbnew.ToMM(around.GetRight()) + margin, pcbnew.ToMM(around.GetBottom()) + margin)


def apart(a, b):
    """True when two boxes do not touch."""
    return a[2] <= b[0] or a[0] >= b[2] or a[3] <= b[1] or a[1] >= b[3]


def gap(a, b):
    """Distance between two boxes, 0 when they touch."""
    return math.hypot(max(b[0] - a[2], a[0] - b[2], 0), max(b[1] - a[3], a[1] - b[3], 0))


class Ink:
    """The texts and the obstacles of one side."""

    def __init__(self, board, rear, sizes=SIZES):
        """Lists what a text must not touch on this side."""
        # Sizes to try for a text, the preferred one first.
        self.board, self.rear, self.sizes = board, rear, sizes
        self.layer = pcbnew.B_SilkS if rear else pcbnew.F_SilkS
        copper = pcbnew.B_Cu if rear else pcbnew.F_Cu
        edge = board.GetBoardEdgesBoundingBox()
        self.edge = tuple(pcbnew.ToMM(v) for v in (edge.GetLeft(), edge.GetTop(), edge.GetRight(), edge.GetBottom()))
        # `texts` are the places used by the texts, `known` the possible places of each reference.
        self.taken, self.bodies, self.texts, self.known = [], {}, [], {}
        # Boxes closed to the free texts only, such as the band of an insulation: a name there would say that something may stand on it.
        # A reference may, since the parts that cross the band have no other place.
        self.barred = []
        for part in board.GetFootprints():
            # White ink on a pad prevents the solder from holding; in a hole it is lost.
            for pad in part.Pads():
                if pad.IsOnLayer(copper) or pad.HasHole():
                    self.taken.append(rectangle(pad, 0.15))
            for item in part.GraphicalItems():
                if item.GetLayer() == self.layer:
                    self.taken.append(rectangle(item, 0.1))
            # The screws stand on both sides, and their heads hide what is below.
            if part.IsFlipped() == rear or part.GetReference().startswith("H"):
                part.BuildCourtyardCaches()
                shape = part.GetCourtyard(part.GetLayer()).BBox()
                body = tuple(pcbnew.ToMM(v) for v in (shape.GetLeft(), shape.GetTop(), shape.GetRight(), shape.GetBottom()))
                self.bodies[part.GetReference()] = body
                # The courtyard is a little wider than the part: a text may come 0.1 mm inside it.
                self.taken.append((body[0] + 0.1, body[1] + 0.1, body[2] - 0.1, body[3] - 0.1))
        # A closed via below a text is not a fault, only less pretty: it costs, but does not forbid.
        self.vias = [rectangle(track, -0.1) for track in board.GetTracks() if track.GetClass() == "PCB_VIA"]

    def places(self, text, home, owner, reach, size, turns, near=True):
        """Every place of `text` near the box `home` that touches nothing fixed, the best first.

        `near` keeps it nearer to `owner` than to any other part: only a text with a line may do without.

        The other texts are not looked at here: they move from one trial to the next, the rest does not.
        """
        # Only what stands near can matter: comparing with the whole board would take minutes.
        others = [body for reference, body in self.bodies.items() if reference != owner and gap(body, home) < 2 * reach]
        taken = [one for one in self.taken if gap(one, home) < reach + 2.0 + 0.9 * len(text.GetText())]
        vias = [one for one in self.vias if gap(one, home) < reach + 2.0 + 0.9 * len(text.GetText())]
        if owner is None:
            taken += self.barred
        x0, y0, x1, y1 = self.edge
        cx, cy = (home[0] + home[2]) / 2, (home[1] + home[3]) / 2
        found = []
        for turn in turns:
            # The box of a text is only known once it is turned: measured at zero, then moved by calculation, because asking
            # KiCad again for each of the thousands of places would be very slow.
            text.SetTextAngleDegrees(turn)
            text.SetPosition(point(0, 0))
            shape = rectangle(text)
            width, height = shape[2] - shape[0], shape[3] - shape[1]
            nx, ny = (int((side + reach) / STEP) for side in ((home[2] - home[0] + width) / 2, (home[3] - home[1] + height) / 2))
            for i in range(-nx, nx + 1):
                for j in range(-ny, ny + 1):
                    mx, my = cx + i * STEP, cy + j * STEP
                    spot = mx - width / 2, my - height / 2, mx + width / 2, my + height / 2
                    # 0.4 mm from the edge: the saw of the manufacturer is not exact.
                    far = gap(spot, home)
                    if far > reach or spot[0] < x0 + 0.4 or spot[1] < y0 + 0.4 or spot[2] > x1 - 0.4 or spot[3] > y1 - 0.4:
                        continue
                    if not all(apart(spot, one) for one in taken):
                        continue
                    if near and owner and any(gap(spot, body) < far + 0.05 for body in others):
                        continue
                    # Among equal distances, a text centred on its part and read without turning the head comes first.
                    cost = far + (0.05 * min(abs(i), abs(j)) + 0.02 * (abs(i) + abs(j))) * STEP + (0.3 if turn else 0)
                    cost += VIA_COST * sum(not apart(spot, one) for one in vias)
                    found.append((cost, turn, size, mx - shape[0] - width / 2, my - shape[1] - height / 2, spot))
        return sorted(found)

    def settle(self, text, home, owner=None, reach=4.0, sizes=None, turns=(0, 90)):
        """Puts `text` near the box `home`; `owner` is the part that it names.  Returns False without place."""
        for size in sizes or self.sizes:
            text.SetTextSize(point(size, size))
            text.SetTextThickness(pcbnew.FromMM(LINE))
            # The places of a reference do not change between two passes: searched once, used by all of them.
            key = owner, size
            if owner is None or key not in self.known:
                self.known[key] = self.places(text, home, owner, reach, size, turns)
            # The first free place is the best one, since they are sorted by cost.
            for _, turn, _, x, y, spot in self.known[key]:
                if all(apart(spot, other) for other in self.texts):
                    text.SetTextAngleDegrees(turn)
                    text.SetPosition(point(x, y))
                    self.texts.append((spot[0] - 0.1, spot[1] - 0.1, spot[2] + 0.1, spot[3] + 0.1))
                    return True
        return False

    def write(self, words, home, **options):
        """Adds a free text near the box `home`."""
        text = pcbnew.PCB_TEXT(self.board)
        text.SetText(words)
        text.SetLayer(self.layer)
        text.SetMirrored(self.rear)
        self.board.Add(text)
        if not self.settle(text, home, **options):
            raise RuntimeError(f"no place for the text {words!r}")


def pad_box(board, reference, number):
    """Box of one pad, to put a name beside it."""
    return rectangle(next(p for p in board.FindFootprintByReference(reference).Pads() if p.GetNumber() == number))


def sides(board, sizes=SIZES):
    """Removes the free white texts, shows the references, hides the values; returns the `Ink` of the front, then the one of the rear.

    May be called again on the same board: everything is renewed.  The screws, named H1, H2..., get no reference.
    `sizes` gives the sizes to try for the free texts, the preferred one first.
    """
    for old in [d for d in board.GetDrawings() if d.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS)]:
        board.Delete(old)
    for part in board.GetFootprints():
        part.Value().SetVisible(False)
        part.Reference().SetVisible(not part.GetReference().startswith("H"))
        part.Reference().SetKeepUpright(True)
    return Ink(board, False, sizes), Ink(board, True, sizes)


def free_text(board, ink, words, x, y, size, line, turn=0):
    """Writes a text at a chosen place, and keeps the others away from it."""
    text = pcbnew.PCB_TEXT(board)
    text.SetText(words)
    text.SetLayer(ink.layer)
    text.SetMirrored(ink.rear)
    text.SetTextSize(point(size, size))
    text.SetTextThickness(pcbnew.FromMM(line))
    text.SetTextAngleDegrees(turn)
    text.SetPosition(point(x, y))
    board.Add(text)
    # Its place was chosen by hand: when a part moves, somebody must choose again.
    touched = [tuple(round(v, 1) for v in one) for one in ink.taken if not apart(rectangle(text), one)]
    if touched:
        raise RuntimeError(f"the text {words!r}, {rectangle(text)}, touches {touched}: choose another place")
    ink.taken.append(rectangle(text, 0.2))
    return text


def line(board, ink, x0, y0, x1, y1, width):
    """Draws a white line; the texts keep away from it."""
    shape = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
    shape.SetLayer(ink.layer)
    shape.SetWidth(pcbnew.FromMM(width))
    shape.SetStart(point(x0, y0))
    shape.SetEnd(point(x1, y1))
    board.Add(shape)
    ink.taken.append(rectangle(shape, 0.2))


def stamp(board, ink, source, x, y, side):
    """Prints the logo of the SVG file `source`, `side` millimetres wide; its upper left corner is at (x, y)."""
    # Polygons and not a picture: they stay sharp, and the check of the distances sees them.
    for outline in logo.shapes(source, x, y, side):
        shape = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_POLY)
        shape.SetPolyShape(outline)
        shape.SetFilled(True)
        shape.SetWidth(0)
        shape.SetLayer(ink.layer)
        board.Add(shape)


def signature(board, ink, source, lines, zone="SIGNATURE"):
    """Prints a logo and lines of text beside it, in the place kept by the rule area named `zone`.  For the rear side.

    `lines` holds `(words, size, thickness, distance from the top)`, in millimetres.  Seen from behind, left and right are exchanged:
    the logo, read first, stands on the side of the large x.  A line wider than the place is an error.
    """
    kept = next(area for area in board.Zones() if area.GetZoneName() == zone)
    x0, y0, x1, y1 = rectangle(kept)
    side = y1 - y0 - 0.4
    stamp(board, ink, source, x1 - 0.2 - side, y0 + 0.2, side)
    for words, size, line, y in lines:
        text = pcbnew.PCB_TEXT(board)
        text.SetText(words)
        text.SetLayer(ink.layer)
        text.SetMirrored(ink.rear)
        text.SetTextSize(point(size, size))
        text.SetTextThickness(pcbnew.FromMM(line))
        text.SetHorizJustify(pcbnew.GR_TEXT_H_ALIGN_LEFT)
        text.SetPosition(point(x1 - side - 0.9, y0 + y))
        board.Add(text)
        if size > 1:
            # The large words of the name fill the same width, so that they form one block beside the logo.
            left, _, right, _ = rectangle(text)
            text.SetTextWidth(int(text.GetTextWidth() * (right - x0 - 0.3) / (right - left)))
        if rectangle(text)[0] < x0:
            raise RuntimeError(f"the signature is wider than its place: {words}")
    # No reference inside: the logo keeps an empty border.
    ink.taken.append((x0, y0, x1, y1))


def gaps_in(ink, x, top, bottom):
    """Pieces of the vertical line at `x`, from `top` to `bottom`, that cross no pad and no drawing."""
    # From the top to the bottom, 0.2 mm at a time.
    pieces, start, y = [], None, top
    while y < bottom:
        free = all(apart((x - 0.3, y - 0.3, x + 0.3, y + 0.3), one) for one in ink.taken)
        if free and start is None:
            start = y
        elif not free and start is not None:
            pieces.append((start, y - 0.2))
            start = None
        y += 0.2
    if start is not None:
        pieces.append((start, y - 0.2))
    return [(a, b) for a, b in pieces if b - a > 1.5]


def references(board, front, rear, first=(), sizes=(0.8,), rear_sizes=None):
    """Places the reference of each part near it, on its side; returns those that found no place, even with a line.

    `first` names the parts that choose first: those with a single good place, such as parts that touch each other.  `rear_sizes`
    allows other sizes behind, where a board may have more room.
    """
    # Small first: a small part has fewer free sides than a large one.  A part that finds no place takes the head of the list and
    # everything starts again: this is short, and the result does not depend on chance.
    order = [p.GetReference() for p in sorted(board.GetFootprints(), key=lambda p: (p.GetPadCount(), p.GetReference()))
             if not p.GetReference().startswith("H")]
    order = [*first, *(reference for reference in order if reference not in first)]
    sizes = {front: sizes, rear: rear_sizes or sizes}
    start = {ink: list(ink.texts) for ink in (front, rear)}
    # Some references have no place near their part, whatever the other texts do: they need a line.  Drawn last, it depended on the room left by the
    # others, and a change at the other end of the board was enough to lose a name.  So the ones that were lost get their line before the
    # others, and the search starts again.
    lined, drawn = [], []
    # Without the lines of the trials: `known`, which is kept from one to the next, was searched without them.
    fixed = {ink: list(ink.taken) for ink in (front, rear)}
    for _ in range(TRIALS):
        for item in drawn:
            board.Delete(item)
        for ink, taken in start.items():
            ink.texts, ink.taken = list(taken), list(fixed[ink])
        before = {item.m_Uuid.AsString() for item in board.GetDrawings()}
        lost = [reference for reference in lined if not leader(board, front, rear, reference)]
        ahead = {ink: list(ink.texts) for ink in (front, rear)}
        lost += settle_best(board, ahead, [reference for reference in order if reference not in lined], sizes)
        lost = [reference for reference in lost if not leader(board, front, rear, reference)]
        drawn = [item for item in board.GetDrawings() if item.m_Uuid.AsString() not in before]
        if not lost:
            break
        lined = lost + [reference for reference in lined if reference not in lost]
    return lost


def settle_best(board, start, order, sizes):
    """Places the references of `order`, those without place choosing first at the next pass.  Returns the ones still lost.

    `start` gives the texts already there and `sizes` the sizes to try, for each side.
    """
    # The best result so far, and the number of passes without progress.
    best, since = None, 0
    for _ in range(PASSES):
        # Each pass starts again from the texts above only.
        lost = settle_all(board, start, order, sizes)
        since += 1
        if best is None or len(lost) < len(best[0]):
            best, since = (lost, list(order)), 0
        if not lost or since > STUCK:
            break
        order = lost + [reference for reference in order if reference not in lost]
    # The best order found, once more, because the last pass may be a worse one.
    return settle_all(board, start, best[1], sizes) if best[0] else []


def settle_all(board, start, order, sizes):
    """Places every reference in this order; `start` and `sizes` as in `settle_best`.  Returns the lost ones."""
    for ink, taken in start.items():
        ink.texts = list(taken)
    # The parts of the rear are named behind, those of the front in front.
    faces, lost = {ink.rear: ink for ink in start}, []
    for reference in order:
        part = board.FindFootprintByReference(reference)
        ink = faces[part.IsFlipped()]
        if not ink.settle(part.Reference(), ink.bodies[reference], owner=reference, sizes=sizes[ink]):
            lost.append(reference)
    return lost


def leader(board, front, rear, reference):
    """Last chance of a reference: farther than the rule allows, joined to its part by a thin line.  Returns False without place."""
    part = board.FindFootprintByReference(reference)
    ink, text = rear if part.IsFlipped() else front, part.Reference()
    body = ink.bodies[reference]
    text.SetTextSize(point(SIZES[-1], SIZES[-1]))
    text.SetTextThickness(pcbnew.FromMM(LINE))
    x, y = (body[0] + body[2]) / 2, (body[1] + body[3]) / 2
    for _, turn, _, tx, ty, spot in ink.places(text, body, reference, 6.0, SIZES[-1], (0, 90), near=False):
        # The line starts in the middle of the nearest side of the text, and ends at the body.
        ax, ay = min(max(x, spot[0]), spot[2]), min(max(y, spot[1]), spot[3])
        bx, by = min(max(ax, body[0]), body[2]), min(max(ay, body[1]), body[3])
        steps = [(ax + (bx - ax) * i / 20, ay + (by - ay) * i / 20) for i in range(1, 20)]
        blocked = [one for one in ink.taken if one != tuple(b + d for b, d in zip(body, (0.1, 0.1, -0.1, -0.1)))] + ink.texts
        if any(not apart(spot, one) for one in ink.texts) or any(not apart((px, py, px, py), one) for px, py in steps for one in blocked):
            continue
        text.SetTextAngleDegrees(turn)
        text.SetPosition(point(tx, ty))
        ink.texts.append((spot[0] - 0.1, spot[1] - 0.1, spot[2] + 0.1, spot[3] + 0.1))
        if math.hypot(ax - bx, ay - by) > 0.3:
            line(board, ink, ax, ay, bx, by, LINE)
            # The line counts as a text, in small pieces: the names placed later must not cross it.
            ink.texts += [(px - 0.1, py - 0.1, px + 0.1, py + 0.1) for px, py in steps]
        return True
    return False


def written(board):
    """Boxes of every white text, in millimetres."""
    texts = [*(p.Reference() for p in board.GetFootprints() if p.Reference().IsVisible()), *board.GetDrawings()]
    return [rectangle(text) for text in texts if text.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS)]


def spoiled(board):
    """References and texts with a via below them."""
    vias = [rectangle(track, -0.1) for track in board.GetTracks() if track.GetClass() == "PCB_VIA"]
    texts = [*(p.Reference() for p in board.GetFootprints() if p.Reference().IsVisible()),
             *(d for d in board.GetDrawings() if d.GetClass() == "PCB_TEXT")]
    return sorted(text.GetText() for text in texts if text.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS)
                  and any(not apart(rectangle(text), via) for via in vias))

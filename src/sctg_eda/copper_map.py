# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Reads the real copper of a board, then gives the voltage drop of its paths and its temperature.

    python3 -m sctg_eda.copper_map <board> <net> <pad> <pad> <amperes>          for example:  board.kicad_pcb +5V U1.2 J2.1 3.5

Needs the Python of KiCad.  A width of track read on a drawing would miss a neck in an area or a missing via: here the copper is the one
of the file, so run this again after each routing.  The areas must be filled, and saved.

The project gives the currents, the heat of its parts and the limits: nothing in the board file tells them.
"""
import math
import sys

import numpy as np
import pcbnew

from .conduction import COLD, PLATING, Stack, fill, path, rise
from .copper import layers, place

# Error allowed on the round shapes, in millimetres: far smaller than a cell.
ROUND = 0.005


def _chains(shape):
    """Outlines and holes of a shape of KiCad, in millimetres."""
    lines = []
    for number in range(shape.OutlineCount()):
        lines.append(shape.Outline(number))
        lines += [shape.Hole(number, hole) for hole in range(shape.HoleCount(number))]
    # Read whole first: KiCad frees a line when its shape changes.
    return [[(pcbnew.ToMM(p.x), pcbnew.ToMM(p.y)) for p in (line.CPoint(k) for k in range(line.PointCount()))] for line in lines]


class CopperMap:
    """Copper of a board, or of one of its nets, cut into cells.  `copper` and `barrels` have the form that `conduction` wants."""

    def __init__(self, board, cell, net=None):
        """cell: side in millimetres; anything smaller is lost, so take half of the thinnest track that matters.  net: a name, or None for all.

        Raises RuntimeError for a net without copper, and for an area that is not filled: the result would be false and look normal.
        """
        self.board, self.cell, self.net = board, cell, net
        self.layers = layers(board)
        # Pads and tracks here, areas apart: KiCad gives their copper by two different functions.
        self.items = [item for item in [*board.GetTracks(), *(p for f in board.GetFootprints() for p in f.Pads())] if self._ours(item)]
        zones = [zone for zone in board.Zones() if not zone.GetIsRuleArea() and self._ours(zone)]
        if not all(zone.IsFilled() for zone in zones):
            raise RuntimeError("an area is not filled: fill them all in KiCad, and save")
        if not self.items and not zones:
            raise RuntimeError(f"no copper for {net}")
        # One net only needs its own place: on a large board this is ten times less to calculate.
        boxes = [item.GetBoundingBox() for item in (*self.items, *zones)] if net else [board.GetBoardEdgesBoundingBox()]
        self.x0, self.y0 = (min(pcbnew.ToMM(v) for v in side) for side in ([b.GetLeft() for b in boxes], [b.GetTop() for b in boxes]))
        x1, y1 = (max(pcbnew.ToMM(v) for v in side) for side in ([b.GetRight() for b in boxes], [b.GetBottom() for b in boxes]))
        # Rounded up: a last cell half outside is better than copper left out.
        self.columns, self.rows = math.ceil((x1 - self.x0) / cell), math.ceil((y1 - self.y0) / cell)
        self.copper = np.stack([self._layer(layer, zones) for layer in self.layers])
        self.barrels = np.zeros((len(self.layers) - 1, self.rows, self.columns))
        for item in self.items:
            self._hole(item)

    def _ours(self, item):
        """True for the copper of the wanted net."""
        return self.net is None or item.GetNetname() == self.net

    def _cells(self, shape):
        """Cells inside a shape of KiCad."""
        # Millimetres of the file become cells counted from the corner of the map.
        scale = lambda line: [((x - self.x0) / self.cell, (y - self.y0) / self.cell) for x, y in line]
        return fill([scale(line) for line in _chains(shape)], self.rows, self.columns)

    def _layer(self, layer, zones):
        """Cells of copper of a layer."""
        # Everything that belongs to the layer is gathered first, then cut into cells in one time.
        shape = pcbnew.SHAPE_POLY_SET()
        for item in self.items:
            if item.IsOnLayer(layer):
                item.TransformShapeToPolygon(shape, layer, 0, pcbnew.FromMM(ROUND), pcbnew.ERROR_INSIDE)
        for zone in zones:
            if zone.IsOnLayer(layer):
                shape.Append(zone.GetFilledPolysList(layer))
        # One shape without overlap: two pieces of copper on one another would count as a hole.
        shape.Simplify()
        return self._cells(shape)

    def _hole(self, item):
        """Adds the wall of a plated hole to the gaps that it crosses."""
        if item.GetClass() == "PCB_VIA":
            wide = high = pcbnew.ToMM(item.GetDrillValue())
        elif item.GetClass() == "PAD" and item.GetAttribute() != pcbnew.PAD_ATTRIB_NPTH:
            wide, high = (pcbnew.ToMM(v) for v in item.GetDrillSize())
        else:
            # A track has no hole, and the hole of a screw has no copper on its wall.
            return
        # A pad without a hole has a drill of zero.
        if not wide:
            return
        # The wall of a slot: two straight sides and two half circles.  The solder inside would help, but nobody can promise its amount.
        small, large = sorted((wide, high))
        section = (math.pi * small + 2 * (large - small)) * 1e-3 * PLATING
        x, y = place(item)
        # Shared by all the cells of the hole: through a single one, a current would meet the resistance of the point of a needle.
        # Only the square around the hole is looked at: a ground net has hundreds of holes on a grid of a million cells.
        middle_x, middle_y, reach = (x - self.x0) / self.cell, (y - self.y0) / self.cell, small / 2 / self.cell
        around = [np.arange(max(int(m - reach) - 1, 0), min(int(m + reach) + 2, last))
                  for m, last in ((middle_y, self.rows), (middle_x, self.columns))]
        rows, columns = np.meshgrid(*around, indexing="ij")
        far = np.hypot(columns + 0.5 - middle_x, rows + 0.5 - middle_y)
        # A hole smaller than a cell takes the nearest one.
        mine = (far <= reach) | ((far == far.min()) & (far.min() > reach))
        cells = rows[mine], columns[mine]
        # A via that stops on an inner layer joins only the layers that it crosses.
        for gap, (upper, lower) in enumerate(zip(self.layers, self.layers[1:])):
            if item.IsOnLayer(upper) and item.IsOnLayer(lower):
                self.barrels[gap][cells] += section / mine.sum()

    def inside(self):
        """Cells of the board itself (row, column), without its cuts and its notches."""
        shape = pcbnew.SHAPE_POLY_SET()
        if not self.board.GetBoardPolygonOutlines(shape, False):
            raise RuntimeError("the edge of the board is not closed")
        return self._cells(shape)

    def under(self, pads):
        """Cells of some pads, for each layer.  A pad smaller than a cell takes the nearest one: its heat must not disappear."""
        found = np.zeros(self.copper.shape, bool)
        for pad in pads:
            for number, layer in enumerate(self.layers):
                if not pad.IsOnLayer(layer):
                    continue
                shape = pcbnew.SHAPE_POLY_SET()
                pad.TransformShapeToPolygon(shape, layer, 0, pcbnew.FromMM(ROUND), pcbnew.ERROR_INSIDE)
                cells = self._cells(shape)
                if not cells.any():
                    x, y = place(pad)
                    cells[min(int((y - self.y0) / self.cell), self.rows - 1), min(int((x - self.x0) / self.cell), self.columns - 1)] = True
                found[number] |= cells
        return found


def _face(read, board, name, inside):
    """Cells under the pads of a part, on the face where its body stands.

    A leg crosses every layer, but its heat comes from the body.  Shared on all the layers, most of it would have to climb back along the
    thin wall of the hole, and the part would look much too hot.
    """
    cells = read.under(pads_of(board, name)) & inside
    side = -1 if board.FindFootprintByReference(name.partition(".")[0]).IsFlipped() else 0
    only = np.zeros_like(cells)
    only[side] = cells[side]
    if not only.any():
        raise RuntimeError(f"{name}: no pad on the face of its part")
    return only


def pads_of(board, name):
    """Pads of `J1.2`, or every pad of `J1`.  All the pads with the same number: the heat pad of a part is often cut in pieces."""
    reference, _, number = name.partition(".")
    part = board.FindFootprintByReference(reference)
    # An unknown part or number is an error: a path to nowhere would look like a cut track.
    found = [p for p in part.Pads() if not number or p.GetNumber() == number] if part else []
    if not found:
        raise RuntimeError(f"no pad {name}")
    return found


def resistance(board, net, start, end, stack, cell=0.1, resistivity=COLD):
    """Resistance in ohms of a net between two pads such as `J1.2`; infinite when the copper does not join them."""
    # Only this net is read: the others cannot change its resistance.
    read = CopperMap(board, cell, net)
    return path(read.copper, read.barrels, read.under(pads_of(board, start)), read.under(pads_of(board, end)), stack, resistivity)[0]


def temperatures(board, heat, stack, film, cell=0.5, bodies=None, currents=()):
    """Kelvins above the air of each part named in `heat`, and the map of the whole board.

    heat: `{"U1": watts}`, shared on all the pads of the part, on its own face, or `{"U1.4": watts}` for the pad that carries the chip.  A part with 0 watt
    is only observed.  bodies: `{"L1": W/K}` given to the air by the part itself.  currents: `(net, pad, pad, amperes)` of the strong
    paths, whose copper warms itself.  film: see `conduction.rise`.

    Returns ({name: mean under its pads}, map (layer, row, column), watts of the copper).
    """
    read = CopperMap(board, cell)
    inside = read.inside()
    source, air = np.zeros(read.copper.shape), np.zeros(read.copper.shape)
    spots = {name: _face(read, board, name, inside) for name in heat}
    # The heat enters by the pads, in proportion to their surface.
    for name, watts in heat.items():
        source[spots[name]] += watts / spots[name].sum()
    for name, value in (bodies or {}).items():
        cells = _face(read, board, name, inside)
        air[cells] += value / cells.sum()
    # Heat made by the currents themselves.  On most boards it is small, in front of a regulator or a transistor.
    warm = 0.0
    for net, start, end, amperes in currents:
        one = CopperMap(board, cell, net)
        ohms, lost = path(one.copper, one.barrels, one.under(pads_of(board, start)), one.under(pads_of(board, end)), stack)
        if lost is None:
            raise RuntimeError(f"{net}: no copper from {start} to {end}")
        # The map of one net is smaller than the board and does not begin at the same place: each cell goes to the one that holds its centre.
        layer, row, column = np.nonzero(lost)
        row_here = np.clip(((row + 0.5) * cell + one.y0 - read.y0) / cell, 0, read.rows - 1).astype(int)
        column_here = np.clip(((column + 0.5) * cell + one.x0 - read.x0) / cell, 0, read.columns - 1).astype(int)
        np.add.at(source, (layer, row_here, column_here), lost[layer, row, column] * amperes ** 2)
        warm += ohms * amperes ** 2
    level = rise(read.copper, read.barrels, inside, cell * 1e-3, stack, source, film, air)
    return {name: float(level[cells].mean()) for name, cells in spots.items()}, level, warm


def main(words):
    """Prints the voltage drop of one path, described at the top of this file."""
    if len(words) != 5:
        raise SystemExit(__doc__)
    file, net, start, end, amperes = words
    # The thickness of the copper comes from the file too: a board of 70 um resists half as much.
    ohms = resistance(pcbnew.LoadBoard(file), net, start, end, Stack.read(file))
    print(f"{net}, {start} to {end}: {ohms * 1e3:.3f} milliohm, {ohms * float(amperes) * 1e3:.1f} mV at {amperes} A, copper at 20 degrees")


if __name__ == "__main__":
    main(sys.argv[1:])

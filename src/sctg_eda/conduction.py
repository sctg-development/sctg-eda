# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""How a current and how heat spread in the copper of a board: voltage drop of a path, temperature of each place.

Both are the same calculation.  The board is cut into square cells on each layer of copper.  Each cell is joined to its neighbours, and
to the next layer by the holes, with a conductance; what enters a cell must leave it.  This gives one large system of equations.

Calculated is not measured.  The copper is known well; the exchange with the air and the heat of each part are not.  Give the worst
values, and measure the first board.

This module only needs numpy.  `copper_map` reads the copper of a KiCad board in the form that is used here:
    copper   booleans (layer, row, column), from the front to the rear: is the cell on copper?
    barrels  section of copper of the holes in square metres (gap, row, column): gap 0 is between the two first layers
"""
import math
from dataclasses import dataclass

import numpy as np

from .sexp import find, find_all, parse

# Ohm metre.  Copper on a board is a little less pure than a wire; at 70 degrees it resists 20 % more than at 20 degrees.
COLD, HOT = 1.72e-8, 2.1e-8
# Watt per metre and kelvin.  The glass fibres of FR4 lie in the plane of the board, and carry heat better than the resin between them.
K_COPPER, K_ALONG, K_THROUGH = 390.0, 0.8, 0.3
# Thinnest copper that the usual makers accept on the wall of a hole, in metres.
PLATING = 18e-6
# Cells of the coarsest grid used by `solve`: its exact solution costs the cube of this number.
COARSE = 600


@dataclass
class Stack:
    """Thickness of each layer of copper, and of the glass between two of them, in metres, from the front to the rear."""

    copper: tuple
    glass: tuple

    def __post_init__(self):
        """Refuses lists that do not fit: a missing glass would otherwise shift all the following ones."""
        if len(self.glass) != len(self.copper) - 1:
            raise ValueError(f"{len(self.copper)} layers of copper need {len(self.copper) - 1} of glass, not {len(self.glass)}")

    @classmethod
    def read(cls, path):
        """Reads the stack written in a `.kicad_pcb` file.

        Raises ValueError when the file has none: KiCad then shows a usual stack, but nobody chose it.
        """
        with open(path, encoding="utf-8") as file:
            setup = find(parse(file.read()), "setup")
        stack = find(setup, "stackup") if setup else None
        if not stack:
            raise ValueError(f"{path}: no stack, write it in the setup of the board")
        copper, glass = [], []
        for layer in find_all(stack, "layer"):
            thick = find(layer, "thickness")
            if find(layer, "type")[1] == "copper":
                copper.append(float(thick[1]) * 1e-3)
                glass.append(0.0)
            elif copper and thick:
                # Two sheets of glass may follow each other.  What comes after the last copper is the varnish, left out below.
                glass[-1] += float(thick[1]) * 1e-3
        return cls(tuple(copper), tuple(glass[:-1]))


def fill(chains, rows, columns):
    """Cells whose centre is inside a shape.  `chains` holds its outlines and its holes, lists of points `(x, y)` in cells.

    Holes need no mark: each edge turns over all the cells on its right, and a cell turned twice is outside.  The shapes must not overlap.
    """
    turns = np.zeros((rows, columns + 1), dtype=np.int32)
    if not len(chains):
        return turns[:, :columns] > 0
    # Each edge as its two ends.  The centre of a cell is half a cell after its corner.
    loops = [np.asarray(chain, float) - 0.5 for chain in chains]
    a, b = np.vstack(loops), np.vstack([np.roll(loop, -1, axis=0) for loop in loops])
    # Always from the top to the bottom: the direction in which the edge was drawn must not matter.
    swap = (a[:, 1] > b[:, 1])[:, None]
    a, b = np.where(swap, b, a), np.where(swap, a, b)
    # The lower end belongs to the next edge: counted twice, a corner would open a line of cells.
    first, last = (np.clip(np.ceil(end[:, 1]), 0, rows).astype(int) for end in (a, b))
    length = np.maximum(last - first, 0)
    edge = np.repeat(np.arange(len(a)), length)
    row = np.arange(len(edge)) - np.repeat(np.cumsum(length) - length, length) + first[edge]
    slope = (b[edge, 0] - a[edge, 0]) / (b[edge, 1] - a[edge, 1])
    column = np.clip(np.ceil(a[edge, 0] + (row - a[edge, 1]) * slope), 0, columns).astype(int)
    np.add.at(turns, (row, column), 1)
    return np.cumsum(turns, axis=1)[:, :columns] % 2 == 1


def _sides(axis):
    """Two selections: every cell but the last one along `axis`, and every cell but the first one.  Together, all the neighbours."""
    low, high = [slice(None)] * 3, [slice(None)] * 3
    low[axis], high[axis] = slice(None, -1), slice(1, None)
    return tuple(low), tuple(high)


class _Grid:
    """One set of equations, and a coarser one below it with a quarter of the cells, down to one that is small enough to solve exactly.

    Two cells far from each other only learn of each other step by step along a grid.  On the coarse ones they are neighbours: the number of
    steps then hardly grows with the size of the board.
    """

    def __init__(self, links, leak):
        """links, leak: as in `solve`."""
        self.links, self.leak = list(zip(links, (2, 1, 0))), leak
        total = leak.copy()
        for g, axis in self.links:
            low, high = _sides(axis)
            total[low] += g
            total[high] += g
        self.used = total > 0
        self.below = self.exact = None
        if leak.size <= COARSE:
            self.exact = self._solution(total)
        else:
            self.column = self._columns(total, links[2])
            # Four cells become one; the layers stay apart, because only a few holes join them.  A link between two cells of the same four
            # disappears, the others are added.
            odd_x, odd_y = np.pad(links[0], ((0, 0), (0, 0), (1, 0))), np.pad(links[1], ((0, 0), (1, 0), (0, 0)))
            odd_x[:, :, 1::2] = 0
            odd_y[:, 1::2] = 0
            along, down = self._quarter(odd_x)[:, :, 1:], self._quarter(odd_y)[:, 1:]
            self.below = _Grid([along, down, self._quarter(links[2])], self._quarter(leak))

    @staticmethod
    def _quarter(fine):
        """Sum of each square of four cells; the missing ones of an odd size count for zero."""
        fine = np.pad(fine, ((0, 0), (0, fine.shape[1] % 2), (0, fine.shape[2] % 2)))
        fine = fine[:, ::2] + fine[:, 1::2]
        return fine[:, :, ::2] + fine[:, :, 1::2]

    def _columns(self, total, through):
        """Inverse of the equations of each column, the same place on all the layers, for known neighbours.

        A hole joins two layers much more than the copper joins two cells.  Cell by cell, the layers would pass the same error to each other.
        """
        count = total.shape[0]
        matrix = np.zeros((*total.shape[1:], count, count))
        for i in range(count):
            # A cell without any link keeps the level 0: 1 on its own, see `used`.
            matrix[..., i, i] = np.where(total[i] > 0, total[i], 1.0)
        for i, g in enumerate(through):
            matrix[..., i, i + 1] = matrix[..., i + 1, i] = -g
        # An island of two layers without leak nor neighbour would have no inverse.
        inverse = np.linalg.inv(matrix + np.eye(count) * 1e-12 * (total.max() or 1.0))
        # The layers first, as in every other table: the product of `_relax` is then four times faster.
        return 0.7 * np.ascontiguousarray(np.moveaxis(inverse, (0, 1), (2, 3))) * self.used

    def _relax(self, rest):
        """Level that balances each column alone, already reduced to 0.7 of it because the neighbours move too."""
        return np.stack([sum(one * part for one, part in zip(line, rest)) for line in self.column])

    def _solution(self, total):
        """Inverse of the whole set of equations."""
        number = np.arange(total.size).reshape(total.shape)
        matrix = np.diag(np.where(total > 0, total, 1.0).ravel())
        for g, axis in self.links:
            low, high = _sides(axis)
            i, j = number[low].ravel(), number[high].ravel()
            matrix[i, j] -= g.ravel()
            matrix[j, i] -= g.ravel()
        # A piece that is joined to nothing has no level: a tiny leak gives it one, and the end test of `solve` refuses it if it matters.
        return np.linalg.inv(matrix + np.diag(np.full(total.size, 1e-12 * total.max() or 1.0)))

    def leaving(self, level):
        """What leaves each cell for these levels."""
        out = self.leak * level
        for g, axis in self.links:
            low, high = _sides(axis)
            flow = g * (level[low] - level[high])
            out[low] += flow
            out[high] -= flow
        return out

    def estimate(self, rest):
        """Cheap answer for what is not balanced yet.  The same work before and after the coarse grid: `solve` needs this symmetry."""
        if self.exact is not None:
            return (self.exact @ rest.ravel()).reshape(rest.shape)
        level = self._relax(rest)
        # Twice: one visit of a grid that is itself only estimated would leave too much to the finer one.
        for _ in range(2 if self.below.exact is None else 1):
            coarse = self.below.estimate(self._quarter(rest - self.leaving(level)))
            # The coarse answer is a little too small, because four cells share one level.  Making it larger saves one step in ten on most
            # boards, and gives no solution at all on some others: it stays as it is.
            level += np.repeat(np.repeat(coarse, 2, axis=1), 2, axis=2)[:, :rest.shape[1], :rest.shape[2]] * self.used
        return level + self._relax(rest - self.leaving(level))


def solve(links, leak, source, tolerance=1e-6):
    """Level of each cell (temperature or voltage) when `source` enters and everything leaves by `leak`.

    links: conductances between neighbours along the columns, along the rows, and between the layers.  leak: conductance of each cell to
    the level 0.  source: what enters each cell.  Raises RuntimeError when no solution is found, for instance when something enters a
    place that is joined to nothing.

    Method: conjugate gradients, because the system is symmetric, each step helped by the coarser grids of `_Grid`.  They only shorten the
    search: the end test is on the fine grid.
    """
    grid = _Grid(links, leak)
    level, rest = np.zeros_like(leak), source.astype(float)
    step = grid.estimate(rest)
    power, goal = float((rest * step).sum()), tolerance * np.linalg.norm(rest)
    # A usual board needs some tens of turns; the limit only stops a wrong input.
    for _ in range(1000):
        if np.linalg.norm(rest) <= goal:
            return level
        moved = grid.leaving(step)
        share = float((step * moved).sum())
        if not share > 0:
            break
        level += power / share * step
        rest -= power / share * moved
        ready = grid.estimate(rest)
        power, before = float((rest * ready).sum()), power
        step = ready + power / before * step
    raise RuntimeError("no solution: something enters a place that is joined to nothing")


def reached(copper, barrels, start):
    """Cells that a current can reach from the cells `start`, along the copper and through the holes."""
    seen, before = start & copper, -1
    # One number for each straight run of copper: when one of its cells is reached, all are.
    runs = []
    for axis in (1, 2):
        # Each line begins with a new number, or the end of a line would join the start of the next one.
        lines = np.moveaxis(copper, axis, -1)
        change = np.diff(lines.astype(np.int8), axis=-1, prepend=-1) != 0
        runs.append(np.moveaxis(np.cumsum(change.ravel()).reshape(change.shape), -1, axis))
    while seen.sum() != before:
        before = seen.sum()
        for run in runs:
            hit = np.zeros(run.max() + 1, bool)
            hit[run[seen]] = True
            seen |= copper & hit[run]
        for gap, section in enumerate(barrels):
            both = (section > 0) & (seen[gap] | seen[gap + 1])
            seen[gap] |= both & copper[gap]
            seen[gap + 1] |= both & copper[gap + 1]
    return seen


def path(copper, barrels, start, end, stack, resistivity=COLD):
    """Resistance between two groups of cells, such as two pads, and the heat that one ampere gives to each cell.

    copper, barrels: one net only.  start, end: booleans of the same shape; a leg is soldered on them, so each one has a single voltage.
    Returns (ohms, watts for each cell).  The voltage drop is ohms x amperes, the heat is watts x amperes squared.  The resistance is
    infinite, and the heat None, when no copper joins them.
    """
    # The wall of a hole is copper on each layer that it crosses, even where the net has no area there.
    metal = copper.copy()
    for gap, section in enumerate(barrels):
        metal[gap] |= section > 0
        metal[gap + 1] |= section > 0
    start, end = start & metal, end & metal
    if not start.any() or not end.any():
        raise ValueError("a pad without copper: wrong net, or cells too large")
    way = reached(metal, barrels, start)
    if not (way & end).any():
        return math.inf, None
    # A square resists the same whatever its size: the side of the cell is not needed.
    sheet = np.array(stack.copper)[:, None, None] / resistivity
    links = [(way[low] & way[high]) * sheet for low, high in (_sides(2), _sides(1))]
    links.append(np.stack([section / (resistivity * glass) for section, glass in zip(barrels, stack.glass)]) * (way[:-1] & way[1:]))
    # The two pads have a known voltage, 1 and 0: their links become what enters and what leaves the other cells.
    free, source, leak, inner = way & ~start & ~end, np.zeros(copper.shape), np.zeros(copper.shape), []
    for g, axis in zip(links, (2, 1, 0)):
        for here, there in (_sides(axis), _sides(axis)[::-1]):
            source[here] += g * (free[here] & start[there])
            leak[here] += g * (free[here] & (start[there] | end[there]))
        low, high = _sides(axis)
        inner.append(g * (free[low] & free[high]))
    volts = np.where(start, 1.0, solve(inner, leak, source, 1e-4) if source.any() else 0.0)
    # The heat of a link, voltage squared times conductance, is shared by its two cells.
    heat = np.zeros(copper.shape)
    for g, axis in zip(links, (2, 1, 0)):
        low, high = _sides(axis)
        lost = g * (volts[low] - volts[high]) ** 2 / 2
        heat[low] += lost
        heat[high] += lost
    # With one volt, the heat is the conductance.  Its error is the square of the error of the voltages: hence the modest 1e-4 above, where
    # the current counted at one pad would ask a hundred times more.
    conductance = heat.sum()
    return 1 / conductance, heat / conductance ** 2


def rise(copper, barrels, inside, cell, stack, heat, film, bodies=None):
    """Temperature of each cell above the air, in kelvins, when nothing changes any more.

    copper, barrels: every net together.  inside: cells of the board (row, column), without its cuts.  cell: side in metres.
    heat: watts in each cell, for each layer or for the front only.  film: exchange of each face with the air, in W/(m2 K), one value or
    (front, rear); between 5 in a closed box and 10 in free air, see `still_air`.  bodies: W/K that the parts give to the air by
    themselves, in each cell, for each layer or for the front only.

    The heat of a part must be shared on its pads, the way by which it enters the board.  The junction of the part is hotter: add its
    power times the resistance from the junction to the board, in its data sheet.
    """
    front, rear = film if isinstance(film, (tuple, list)) else (film, film)
    glass = (0.0, *stack.glass, 0.0)
    # Each layer also carries the half of the glass that touches it: without copper, heat still goes along this glass.
    along = np.stack([(copper[i] * K_COPPER * thick + K_ALONG * (glass[i] + glass[i + 1]) / 2) * inside for i, thick in enumerate(stack.copper)])
    links = []
    for axis in (2, 1):
        low, high = (along[side] for side in _sides(axis))
        # Two half cells one after the other.  It is zero outside of the board: no heat crosses its edge, which is thin.
        links.append(np.divide(2 * low * high, low + high, out=np.zeros_like(low), where=low + high > 0))
    links.append(np.stack([(K_THROUGH * cell ** 2 + K_COPPER * section) * inside / thick for section, thick in zip(barrels, stack.glass)]))
    leak = np.zeros(copper.shape)
    # Only the two faces touch the air.
    leak[0] += front * cell ** 2 * inside
    leak[-1] += rear * cell ** 2 * inside
    source = np.zeros(copper.shape)
    for whole, given in ((source, heat), (leak, bodies)):
        if given is not None:
            # A map without layers is the one of the front.
            whole[0 if given.ndim == 2 else slice(None)] += given
    level = solve(links, leak, source)
    # What enters must leave: a proof of the result that does not depend on the way it was found.
    if abs((leak * level).sum() - source.sum()) > 1e-3 * source.sum():
        raise RuntimeError("the board does not give all its heat to the air")
    return level


def still_air(hotter, air=40.0, length=0.1, emissivity=0.9):
    """Exchange of a horizontal board with still air, mean of its two faces, in W/(m2 K).

    hotter: kelvins of the face above the air.  air: degrees.  length: side of the board in metres.  Usual laws of natural convection for a
    small plate, 1.32 (dT/L)^0.25 above and 0.59 below, plus the radiation: a varnished board radiates almost like a black one.
    """
    convection = (1.32 + 0.59) / 2 * (hotter / length) ** 0.25
    return convection + 4 * emissivity * 5.67e-8 * (air + 273.15 + hotter / 2) ** 3

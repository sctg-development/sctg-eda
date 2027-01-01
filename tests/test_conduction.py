# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Tests of the current and of the heat in the copper: each one has an answer that a person can calculate."""
import math

import numpy as np
import pytest

from sctg_eda.conduction import COLD, K_ALONG, K_COPPER, PLATING, Stack, fill, path, rise, solve

OUNCE = 35e-6
# Two layers, the plainest board.  Four layers, as the usual stack of 1.6 mm.
TWO = Stack((OUNCE, OUNCE), (1.53e-3,))
FOUR = Stack((OUNCE, 15.2e-6, 15.2e-6, OUNCE), (210e-6, 1065e-6, 210e-6))
# Resistance of a square of copper of 35 um: 0.49 milliohm, whatever its size.
SQUARE = COLD / OUNCE


def strip(layers=2, length=52, width=10):
    """Copper of a straight track on the front, and its two ends."""
    # Three empty cells around: the current must not use the border of the map.
    copper = np.zeros((layers, width + 6, length + 6), bool)
    copper[0, 3:3 + width, 3:3 + length] = True
    start, end = np.zeros_like(copper), np.zeros_like(copper)
    start[0, 3:3 + width, 3] = end[0, 3:3 + width, 2 + length] = True
    return copper, np.zeros((layers - 1, *copper.shape[1:])), start, end


def test_resistance_of_a_strip():
    """51 steps of one cell for 10 cells of width: 5.1 squares.  The heat of one ampere is the resistance."""
    ohms, heat = path(*strip(), TWO)
    assert math.isclose(ohms, 5.1 * SQUARE, rel_tol=1e-6) and math.isclose(heat.sum(), ohms, rel_tol=1e-9)


def test_cut_track_is_infinite():
    """A gap of one cell: a number, even a large one, would be a lie."""
    copper, barrels, start, end = strip()
    copper[0, :, 20] = False
    assert path(copper, barrels, start, end, TWO) == (math.inf, None)


def test_hole_joins_through_an_empty_inner_layer():
    """Front to rear on four layers: the wall of the hole conducts, although the net has no copper on the two inner layers."""
    copper, barrels = np.zeros((4, 9, 9), bool), np.zeros((3, 9, 9))
    # One pad on each face, and one hole of 0.3 mm in the middle.
    copper[0, 2:7, 2:7] = copper[3, 2:7, 2:7] = True
    barrels[:, 4, 4] = math.pi * 0.3e-3 * PLATING
    start, end = np.zeros_like(copper), np.zeros_like(copper)
    # The ends cover the two pads, so that the hole alone is measured.
    start[0], end[3] = copper[0], copper[3]
    assert math.isclose(path(copper, barrels, start, end, FOUR)[0], COLD * sum(FOUR.glass) / barrels[0, 4, 4], rel_tol=1e-6)


def test_pad_outside_of_the_net():
    """A wrong name of pad must not give a resistance."""
    copper, barrels, start, _ = strip()
    # No cell for the second pad: this is what a pad of another net gives.
    with pytest.raises(ValueError):
        path(copper, barrels, start, np.zeros_like(copper), TWO)


def test_plate_heated_everywhere():
    """The same heat in each cell: no heat moves, and the rise is the power divided by the exchange of the two faces."""
    inside = np.ones((20, 30), bool)
    # No copper at all: the result must not depend on it, since no heat has a reason to move.
    level = rise(np.zeros((2, 20, 30), bool), np.zeros((1, 20, 30)), inside, 1e-3, TWO, np.full((2, 20, 30), 1e-3), 10.0)
    assert np.allclose(level, 1e-3 / (10.0 * 1e-6), rtol=1e-4)


def test_notch_receives_no_heat():
    """A cut in the board stays at the temperature of the air, and turns the heat round it."""
    inside = np.ones((20, 30), bool)
    # A cut of two cells from one side, as between a hot and a cold half of a board.  The part is far on the left.
    inside[:15, 14:16] = False
    heat = np.zeros((20, 30))
    heat[2, 2] = 1.0
    cut = rise(np.ones((2, 20, 30), bool) & inside, np.zeros((1, 20, 30)), inside, 1e-3, TWO, heat, 10.0)
    whole = rise(np.ones((2, 20, 30), bool), np.zeros((1, 20, 30)), np.ones((20, 30), bool), 1e-3, TWO, heat, 10.0)
    # Colder behind the cut, hotter in front of it.
    assert not cut[:, :15, 14:16].any() and cut[0, 2, 28] < whole[0, 2, 28] < whole[0, 2, 2] < cut[0, 2, 2]


def bessel(order, x):
    """Modified Bessel function K0 or K1, from its integral: scipy does not come with KiCad."""
    # Above 12 the exponential is zero for the values used here.
    t = np.linspace(0, 12, 24001)
    f = np.exp(-x * np.cosh(t)) * np.cosh(order * t)
    return float((f[1:] + f[:-1]).sum() / 2 * (t[1] - t[0]))


def test_hot_disc_on_a_large_plate():
    """The formula of a cooling fin: outside of the disc the temperature follows K0(m r), with m = sqrt(2 h / sheet)."""
    n, cell, film, sheet = 240, 0.5e-3, 80.0, K_COPPER * sum(FOUR.copper) + K_ALONG * sum(FOUR.glass)
    y, x = np.indices((n, n)) - (n - 1) / 2
    disc = np.hypot(x, y) * cell <= 5e-3
    # Very many holes, so that the four layers act as the single sheet of the formula.
    barrels = np.full((3, n, n), 20 * math.pi * 0.3e-3 * PLATING)
    # The plate is twelve times larger than the disc, and cooled well: seen from the disc, it has no end.
    level = rise(np.ones((4, n, n), bool), barrels, np.ones((n, n), bool), cell, FOUR, disc / disc.sum(), film)
    # The formula gives the temperature at the edge, not in the middle of the disc.
    edge = disc & (np.hypot(x, y) * cell > 4.6e-3)
    # The radius that gives the real area of the cells: otherwise the stairs of the disc would be measured.
    radius, m = cell * math.sqrt(disc.sum() / math.pi), math.sqrt(2 * film / sheet)
    wanted = 1 / (2 * math.pi * radius * sheet * m * bessel(1, m * radius) / bessel(0, m * radius) + 2 * film * math.pi * radius ** 2)
    assert math.isclose(level[0][edge].mean(), wanted, rel_tol=0.03)


def test_source_joined_to_nothing():
    """Heat that cannot leave has no temperature: an error, not a very large number."""
    # No link and no leak anywhere, but something enters.
    nothing = np.zeros((1, 4, 4))
    with pytest.raises(RuntimeError):
        solve([nothing[:, :, 1:], nothing[:, 1:], nothing[1:]], nothing, np.ones((1, 4, 4)))


def test_fill_a_square_with_a_hole():
    """Cells by their centre, in both directions of drawing."""
    outer, hole = [(1, 1), (7, 1), (7, 6), (1, 6)], [(3, 2), (3, 4), (5, 4), (5, 2)]
    # Counted by hand: 30 cells for the square, 4 less for its hole.
    wanted = np.zeros((8, 9), bool)
    wanted[1:6, 1:7], wanted[2:4, 3:5] = True, False
    for chains in ([outer, hole], [outer[::-1], hole]):
        assert (fill(chains, 8, 9) == wanted).all()
    assert not fill([], 8, 9).any()


def test_stack_of_a_board(tmp_path):
    """Varnish left out, two sheets of glass added; a file without a stack is refused."""
    # Written as KiCad does, with more than one sheet of glass between two layers.
    layer = lambda name, kind, thick: f'(layer "{name}" (type "{kind}") (thickness {thick}))'
    text = "".join((layer("F.Mask", "Top Solder Mask", 0.01), layer("F.Cu", "copper", 0.035), layer("dielectric 1", "prepreg", 0.1),
                    layer("dielectric 2", "core", 1.4), layer("B.Cu", "copper", 0.07), layer("B.Mask", "Bottom Solder Mask", 0.01)))
    file = tmp_path / "board.kicad_pcb"
    file.write_text(f"(kicad_pcb (setup (stackup {text})))", encoding="utf-8")
    stack = Stack.read(file)
    assert np.allclose(stack.copper, (35e-6, 70e-6)) and np.allclose(stack.glass, (1.5e-3,))
    # KiCad leaves the stack out of a new board: it must not become a usual one by itself.
    file.write_text("(kicad_pcb (setup))", encoding="utf-8")
    with pytest.raises(ValueError, match="no stack"):
        Stack.read(file)
    with pytest.raises(ValueError, match="of glass"):
        Stack((1, 1), ())

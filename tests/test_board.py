# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Tests of the modules that work on a board.  Each check meets a fault made on purpose, and must see it.

They need `pcbnew`, which only the Python of KiCad has: docs/README.md says how to run them.  With `SCTG_EDA_NEEDS_KICAD`, as in the
workflow, its absence is a failure and not a test left out.
"""
import json
import math
import os

import pytest

if "SCTG_EDA_NEEDS_KICAD" not in os.environ:
    pytest.importorskip("pcbnew")
import pcbnew

from sctg_eda import conduction, copper, copper_map, finish, lands, last_wires, logo, pinouts, repair, rp2350b, silkscreen
from sctg_eda.copper import FRONT, REAR, Copper, area, box, net, pad, point


def board(*parts, size=(40, 30), count=2, nets=("GND", "A", "B")):
    """Board with small parts: `(reference, x, y, net of pad 1, net of pad 2)`, pads of 1 mm at 2 mm from each other, on the front."""
    # Drawn by the test and not read from a file: the distances of each test are then visible in the test.
    one = pcbnew.CreateEmptyBoard()
    one.SetCopperLayerCount(count)
    edge = pcbnew.PCB_SHAPE(one, pcbnew.SHAPE_T_RECT)
    edge.SetLayer(pcbnew.Edge_Cuts)
    edge.SetStart(point(0, 0))
    edge.SetEnd(point(*size))
    one.Add(edge)
    for name in nets:
        one.Add(pcbnew.NETINFO_ITEM(one, name))
    for reference, x, y, *owners in parts:
        part = pcbnew.FOOTPRINT(one)
        part.SetReference(reference)
        # No footprint of KiCad: the tests must not depend on the version of its library.
        for number, (shift, owner) in enumerate(zip((-1, 1), owners), 1):
            spot = pcbnew.PAD(part)
            spot.SetNumber(str(number))
            spot.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
            spot.SetShape(pcbnew.PAD_SHAPE_RECT)
            spot.SetSize(point(1, 1))
            layers = pcbnew.LSET()
            layers.AddLayer(FRONT)
            spot.SetLayerSet(layers)
            # Placed around (0, 0), then moved with the part: this is also the order of a real placement.
            spot.SetPosition(point(shift, 0))
            spot.SetNet(net(one, owner))
            part.Add(spot)
        # The texts look at the courtyard, as the placement does.
        yard = pcbnew.PCB_SHAPE(part, pcbnew.SHAPE_T_RECT)
        yard.SetLayer(pcbnew.F_CrtYd)
        yard.SetWidth(pcbnew.FromMM(0.05))
        yard.SetStart(point(-1.75, -0.75))
        yard.SetEnd(point(1.75, 0.75))
        part.Add(yard)
        part.SetPosition(point(x, y))
        one.Add(part)
    return one


def loose_track(one, name, points, width=0.2, layer=FRONT):
    """Tracks as a router leaves them: not checked and not locked."""
    made = []
    for start, end in zip(points, points[1:]):
        piece = pcbnew.PCB_TRACK(one)
        piece.SetStart(point(*start))
        piece.SetEnd(point(*end))
        piece.SetWidth(pcbnew.FromMM(width))
        piece.SetLayer(layer)
        piece.SetNet(net(one, name))
        one.Add(piece)
        made.append(piece)
    return made


def loose_via(one, name, x, y):
    """A via as a router leaves it."""
    via = pcbnew.PCB_VIA(one)
    via.SetPosition(point(x, y))
    via.SetWidth(pcbnew.FromMM(0.6))
    via.SetDrill(pcbnew.FromMM(0.3))
    via.SetNet(net(one, name))
    one.Add(via)
    return via


# ---------------------------------------------------------------- copper
# KiCad would find the same faults, but on the finished board: here the script stops at the line that made them.

def test_track_keeps_its_distance():
    """A free way is drawn; the same way through a foreign pad is refused, and the message names the pad's net."""
    one = board(("R1", 10, 10, "A", "B"))
    pieces = Copper(one)
    # From pad 1 downwards, where nothing stands.
    pieces.track(net(one, "A"), [(9, 10), (9, 15)], 0.2, FRONT)
    with pytest.raises(RuntimeError, match=r"\bB\b"):
        pieces.track(net(one, "A"), [(9, 10), (20, 10)], 0.2, FRONT)
    # 0.15 mm between the edges, 0.01 mm less than asked: the limit itself is tested, not only a crossing.
    assert not pieces.free((5, 9.25), (20, 9.25), 0.2, FRONT, "GND")
    assert pieces.free((5, 9.23), (20, 9.23), 0.2, FRONT, "GND")


def test_wider_distances_fences_and_frontiers():
    """The three ways to protect a net: more distance, two positions, or any frontier of the project."""
    one = board(("R1", 10, 10, "A", "B"))
    # A way that passes 0.9 mm above the pads: good for the usual distance, too near for each protection.
    way = (5, 8.5), (20, 8.5), 0.2, FRONT, "GND"
    assert Copper(one).free(*way)
    assert not Copper(one, rooms={"B": 2.0}).free(*way)
    assert not Copper(one, fences={"GND": (0, 15)}).free(*way)
    # The answer of the project is a reason in words, which must reach the person who reads the message.
    guarded = Copper(one, refuse=lambda around, owner: "the island" if owner == "GND" and around[2] > 18 else None)
    assert not guarded.free(*way) and guarded.blocker == "the island"


def test_missing_names_are_errors():
    """A pad or a net that does not exist must stop the script: silence would leave a net without its copper."""
    one = board(("R1", 10, 10, "A", "B"))
    # A pad of a part, a pad of no part, and a net.
    for wrong in (lambda: pad(one, "R1", "3"), lambda: pad(one, "R9", "1"), lambda: net(one, "C")):
        with pytest.raises(RuntimeError):
            wrong()


def test_tap_leads_a_pad_to_a_via():
    """The via stands beside the pad, not in it; without room, nothing is drawn and the caller knows it."""
    one = board(("R1", 10, 10, "GND", "B"))
    assert Copper(one).tap(pad(one, "R1", "1"), FRONT)
    via = next(t for t in one.GetTracks() if t.GetClass() == "PCB_VIA")
    assert not pad(one, "R1", "1").HitTest(via.GetPosition())
    # On a board just larger than its part, every place is too near of the edge.
    narrow = board(("R1", 2, 0.65, "GND", "B"), size=(4, 1.3))
    assert not Copper(narrow).tap(pad(narrow, "R1", "1"), FRONT) and not len(narrow.GetTracks())


# ---------------------------------------------------------------- silkscreen
# KiCad only says that a text overlaps something.  It never says that a name stands beside the wrong part.

def test_references_find_a_place():
    """Each name touches no pad, and is nearer to its own part than to the other one."""
    one = board(("R1", 10, 10, "A", "B"), ("R2", 10, 12.5, "A", "B"))
    # 2.5 mm between the two parts: a name fits between them, and would then name either.
    front, rear = silkscreen.sides(one)
    assert silkscreen.references(one, front, rear) == []
    # Both rules, for each of the two names.
    for name, other in (("R1", "R2"), ("R2", "R1")):
        spot = silkscreen.rectangle(one.FindFootprintByReference(name).Reference())
        assert all(silkscreen.apart(spot, silkscreen.rectangle(p)) for part in one.GetFootprints() for p in part.Pads())
        assert silkscreen.gap(spot, front.bodies[name]) < silkscreen.gap(spot, front.bodies[other])


def test_reference_without_place_is_reported():
    """The board is hardly larger than the part: the name must be reported, not printed on a pad."""
    one = board(("R1", 2, 1, "A", "B"), size=(4, 2))
    assert silkscreen.references(one, *silkscreen.sides(one)) == ["R1"]


def test_text_at_a_chosen_place_must_be_free():
    """When a part moves below a text placed by hand, somebody must choose again."""
    one = board(("R1", 10, 10, "A", "B"))
    front, _ = silkscreen.sides(one)
    silkscreen.free_text(one, front, "FREE", 25, 20, 1.0, 0.153)
    with pytest.raises(RuntimeError, match="TAKEN"):
        silkscreen.free_text(one, front, "TAKEN", 10, 10, 1.0, 0.153)


def test_via_below_a_text_is_seen():
    """`spoiled` is what the finish prints for a person."""
    one = board(("R1", 10, 10, "A", "B"))
    front, _ = silkscreen.sides(one)
    silkscreen.free_text(one, front, "WORD", 25, 20, 1.0, 0.153)
    assert "WORD" not in silkscreen.spoiled(one)
    # In the middle of the word, as a router would do: it does not see the texts.
    loose_via(one, "GND", 25, 20)
    assert "WORD" in silkscreen.spoiled(one)


# ---------------------------------------------------------------- logo

# The smallest drawing with one path; each test writes its own orders in it.
SQUARE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="{}"/></svg>'


def test_logo_keeps_its_size(tmp_path):
    """Half of the page in each direction, printed 8 mm wide: 4 mm x 4 mm, with 2 micrometres more on each side."""
    file = tmp_path / "logo.svg"
    file.write_text(SQUARE.format("M0,0h5v5h-5Z"), encoding="utf-8")
    # One shape and not several: the pieces that touch become one.
    (shape,) = logo.shapes(file, 0, 0, 8)
    # KiCad counts in nanometres.
    assert abs(shape.Area() / 1e12 - 16) < 0.05


def test_unknown_order_of_svg_is_refused(tmp_path):
    """An arc is not understood: a logo with a silent gap would be printed on every board."""
    file = tmp_path / "logo.svg"
    file.write_text(SQUARE.format("M0,0A1,1,0,0,1,5,5Z"), encoding="utf-8")
    with pytest.raises(ValueError):
        logo.shapes(file, 0, 0, 8)


# ---------------------------------------------------------------- repair
# These tools remove copper: the tests look at what they leave as much as at what they take.

def test_gaps_gives_the_nearest_ends():
    """Two pads and half a track: one opening, from the end of the track to the other pad."""
    one = board(("R1", 10, 10, "A", "B"), ("R2", 30, 10, "A", "B"))
    loose_track(one, "A", [(9, 10), (9, 14), (20, 14)])
    # KiCad only knows what touches what after this call.
    one.BuildConnectivity()
    assert sorted(repair.gaps(one, "A")) == [(20.0, 14.0), (29.0, 10.0)]
    loose_track(one, "A", [(20, 14), (29, 14), (29, 10)])
    one.BuildConnectivity()
    assert repair.gaps(one, "A") == []


@pytest.mark.parametrize("seed", range(6))
def test_rip_respects_what_is_locked(tmp_path, capsys, seed):
    """The open net goes, what was drawn by rule stays, whatever the seed.  The net has a slash, that KiCad writes in two ways."""
    one = board(("R1", 10, 10, "IO{slash}1", "B"), ("R2", 30, 10, "IO{slash}1", "B"), nets=("GND", "IO{slash}1", "B"))
    loose_track(one, "IO{slash}1", [(9, 10), (9, 14)])
    # Just beside the open connection, so every seed would choose it if it could.
    (kept,) = loose_track(one, "B", [(11, 10), (11, 8)])
    kept.SetLocked(True)
    # By files, as the caller does: a net name is written differently in the board and in the report.
    source, target, check = (str(tmp_path / name) for name in ("one.kicad_pcb", "two.kicad_pcb", "check.json"))
    pcbnew.SaveBoard(source, one)
    # What KiCad writes for this opening, reduced to the fields that are read.
    items = [{"description": "Pad 1 [IO/1] of R1", "pos": {"x": x, "y": 10}} for x in (9, 29)]
    with open(check, "w", encoding="utf-8") as file:
        json.dump({"unconnected_items": [{"items": items}], "violations": []}, file)
    repair.main(["GND", "rip", source, check, str(seed), target])
    assert capsys.readouterr().out.splitlines()[0] == "IO{slash}1"
    assert [t.GetNetname() for t in pcbnew.LoadBoard(target).GetTracks()] == ["B"]


# ---------------------------------------------------------------- finish
# The same care: a piece that looks useless is sometimes the only contact between two others.

def test_loose_end_is_cut(tmp_path):
    """A track that goes 5 mm too far is shortened to its last contact; a locked one is left alone."""
    one = board(("R1", 10, 10, "A", "B"), ("R2", 10, 20, "A", "B"))
    # R2.1 is 10 mm below R1.1: the last 5 mm lead nowhere.
    (track,) = loose_track(one, "A", [(9, 10), (9, 25)])
    (locked,) = loose_track(one, "B", [(11, 10), (11, 15)])
    locked.SetLocked(True)
    # KiCad names both tracks: only the lock tells which one waits for an area.
    report = tmp_path / "drc.json"
    report.write_text(json.dumps({"violations": [{"type": "track_dangling", "items": [{"uuid": t.m_Uuid.AsString()}]} for t in (track, locked)]}),
                      encoding="utf-8")
    assert finish.cut_loose_ends(one, report) == 1
    # The contact ends at the edge of the pad of R2, 0.5 mm after its middle.
    assert abs(pcbnew.ToMM(max(track.GetStart().y, track.GetEnd().y)) - 20.5) < 0.1
    assert abs(pcbnew.ToMM(locked.GetLength()) - 5) < 0.01


def test_clean_opens_nothing():
    """The useless via goes; the one that joins two layers stays, and so does the connection."""
    one = board(("R1", 10, 10, "A", "B"), ("R2", 30, 10, "A", "B"))
    # The wire of A passes by the rear, so its two vias are needed.  The one of B joins nothing.
    loose_track(one, "A", [(9, 10), (9, 15)])
    loose_track(one, "A", [(9, 15), (29, 15)], layer=REAR)
    loose_track(one, "A", [(29, 15), (29, 10)])
    for x in (9, 29):
        loose_via(one, "A", x, 15)
    loose_via(one, "B", 20, 25)
    assert finish.clean(one) == 1
    one.BuildConnectivity()
    assert repair.gaps(one, "A") == [] and sum(t.GetClass() == "PCB_VIA" for t in one.GetTracks()) == 2


def test_slit_between_two_wires_is_filled():
    """0.05 mm between two wires of one net is filled, 0.3 mm is not a slit."""
    # The first case would not be etched cleanly, the second one is a normal distance.
    for distance, filled in ((0.45, 1), (0.7, 0)):
        # Wires of 0.4 mm, so 0.45 mm between their middles leaves 0.05 mm.
        one = board(("R1", 10, 10, "A", "B"))
        for y in (20, 20 + distance):
            for piece in loose_track(one, "GND", [(5, y), (25, y)], width=0.4):
                # Only the copper drawn by rule is read.
                piece.SetLocked(True)
        assert finish.join_neighbours(one, (FRONT, REAR)) == filled


def test_ground_vias_stay_out_of_closed_places():
    """Vias where both grounds are, none below a coil closed by a rule, none where the project refuses them."""
    def stitched(refuse=None, closed=False):
        """Places of the vias on a board of 20 x 20 mm, its left half closed by a rule when `closed`."""
        one = board(size=(20, 20))
        if closed:
            copper.forbid(one, box(0, 0, 10, 20), copper.layers(one), "COIL", vias=True)
        # The two outer grounds of a finished board.
        for layer, name in ((FRONT, "UP"), (REAR, "DOWN")):
            area(one, net(one, "GND"), box(0.5, 0.5, 19.5, 19.5), layer, 0, name)
        # Without a pad or a track of its net, an area is an island and KiCad removes it.
        loose_via(one, "GND", 10, 10)
        pcbnew.ZONE_FILLER(one).Fill(one.Zones())
        pieces = Copper(one)
        count = finish.stitch(one, pieces, net(one, "GND"), ("UP", "DOWN"), pieces.edge, refuse)
        # The vias of the library are locked, the one added above is not.
        spots = [copper.place(t) for t in one.GetTracks() if t.IsLocked()]
        assert len(spots) == count
        return spots

    # Four rows of four at 5 mm.
    assert len(stitched()) == 16
    assert 0 < len(stitched(closed=True)) < 16 and all(x > 10 for x, _ in stitched(closed=True))
    assert stitched(refuse=lambda spot: True) == []


# ---------------------------------------------------------------- processor
# Only the search of the ways out.  The regulator needs a whole placement: the boards that use it are its test.

def test_ways_out_of_a_fine_row():
    """Twenty pins at 0.4 mm: each one gets a via, and no two ways touch.  With a wall outside and inside, none does."""
    def row(walls=()):
        """One side of a QFN-80, on the rear, each pin on its own net."""
        # A different net for each pin, otherwise two ways could share a via.
        names = [f"S{i}" for i in range(20)]
        one = board(nets=("WALL", *names))
        part = pcbnew.FOOTPRINT(one)
        part.SetReference("U1")
        for i, name in enumerate(names):
            pin = pcbnew.PAD(part)
            pin.SetNumber(str(i + 1))
            pin.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
            pin.SetShape(pcbnew.PAD_SHAPE_RECT)
            pin.SetSize(point(0.2, 0.8))
            layers = pcbnew.LSET()
            layers.AddLayer(REAR)
            pin.SetLayerSet(layers)
            # 4.9 mm from the middle of the processor, where the leads of this package stand.
            pin.SetPosition(point(20 + (i - 9.5) * 0.4, 15 + 4.9))
            pin.SetNet(net(one, name))
            part.Add(pin)
        one.Add(part)
        # A track across all the pins, on each side where a way could leave.
        for y in walls:
            loose_track(one, "WALL", [(14, y), (26, y)], width=0.3, layer=REAR)
        return rp2350b.exits(Copper(one), list(part.Pads()), (20, 15))

    # The search may leave a pin to the router: here there is room for all.
    ways = row()
    assert None not in ways
    assert all(rp2350b.apart(ways[i], ways[j]) for i in range(20) for j in range(i))
    assert row(walls=(20.6, 19.1)) == [None] * 20


def test_two_ways_too_near():
    """The measure used above: vias 0.7 mm apart are refused, 0.8 mm is enough."""
    # Straight wires, side by side, each one with its via at the end.
    ways = [[(x, 0), (x, 2)] for x in (0, 0.7, 0.8)]
    assert not rp2350b.apart(ways[0], ways[1]) and rp2350b.apart(ways[0], ways[2])
    assert math.isclose(rp2350b.gap((0, 1), (1, 0), (1, 2)), 1.0)


def saved(one, folder):
    """Path of the board written in a file: `pinouts` reads files, as a person does before an order."""
    path = str(folder / "one.kicad_pcb")
    pcbnew.SaveBoard(path, one)
    return path


def test_legs_by_position(tmp_path):
    """A diode the right way round passes; the same one turned, numbered the other way, moved or forgotten does not."""
    good = saved(board(("D1", 10, 10, "A", "GND")), tmp_path)
    legs = lands.two(1.0)
    assert pinouts.check(good, {"D1": ("C1", legs, ["A", "GND"])}, {}) == ([], 1)
    # A partner pad stands for a net that KiCad named itself.
    assert pinouts.check(good, {"D1": ("C1", legs, ["D1.1", "GND"])}, {})[0] == []
    # Another maker draws the band on the other end: the numbers are the same, the places are not.
    wrong = pinouts.check(good, {"D1": ("C1", legs[::-1], ["A", "GND"])}, {})[0]
    assert len(wrong) == 2 and all("must be on" in fault for fault in wrong)
    assert "found no pad" in pinouts.check(good, {"D1": ("C1", lands.two(3.0), ["A", "GND"])}, {})[0][0]
    assert pinouts.check(good, {}, {})[0] == ["D1: in neither PINOUTS nor EXEMPT"]
    assert pinouts.check(good, {}, {"D1": "no orientation"}) == ([], 0)


def test_legs_that_prove_nothing(tmp_path):
    """A part with the same net on both legs passes in both directions: the check says that it is blind there."""
    same = saved(board(("D1", 10, 10, "A", "A")), tmp_path)
    assert pinouts.check(same, {"D1": ("C1", lands.two(1.0), ["A", "A"])}, {})[0] == ["D1: the reversed part is not detected"]


def test_arms_of_a_pad():
    """The gap and the arms of an area follow `relief`, and keep their usual sizes without it."""
    one = board()
    usual = area(one, net(one, "GND"), box(1, 1, 5, 5), FRONT, 0, "USUAL")
    wide = area(one, net(one, "GND"), box(6, 1, 9, 5), FRONT, 0, "WIDE", relief=(0.25, 0.4))
    sizes = [(pcbnew.ToMM(z.GetThermalReliefGap()), pcbnew.ToMM(z.GetThermalReliefSpokeWidth())) for z in (usual, wide)]
    assert sizes == [(0.2, 0.3), (0.25, 0.4)]


def test_resistance_read_on_a_board():
    """A track of 20 mm x 1 mm is 20 squares of 0.49 milliohm; twice this by the rear, plus two vias; infinite once it is cut."""
    one, stack = board(("R1", 9, 10, "B", "A"), ("R2", 31, 10, "A", "B")), conduction.Stack((35e-6, 35e-6), (1.53e-3,))
    square = conduction.COLD / 35e-6
    # From the edge of a pad to the edge of the other one: the copper under the pads has one voltage.
    loose_track(one, "A", [(10.5, 10), (29.5, 10)], width=1.0)
    assert math.isclose(copper_map.resistance(one, "A", "R1.2", "R2.1", stack), 19 * square, rel_tol=0.03)
    # Pad 1 of R1 goes to pad 2 of R2 by the rear.
    for x in (8, 32):
        loose_via(one, "B", x, 15)
        loose_track(one, "B", [(x, 10), (x, 15)], width=1.0)
    loose_track(one, "B", [(8, 15), (32, 15)], width=1.0, layer=REAR)
    found = copper_map.resistance(one, "B", "R1.1", "R2.2", stack)
    barrel = conduction.COLD * 1.53e-3 / (math.pi * 0.3e-3 * conduction.PLATING)
    # 4 mm on each side and 24 mm on the rear, and the walls of two holes.  The corners and the needles of the vias add a little.
    assert 30 * square + 2 * barrel < found < 36 * square + 2 * barrel
    for track in [t for t in one.GetTracks() if t.IsOnLayer(REAR) and t.GetClass() == "PCB_TRACK"]:
        one.Delete(track)
    assert copper_map.resistance(one, "B", "R1.1", "R2.2", stack) == math.inf


def test_temperature_read_on_a_board():
    """All the heat leaves by the two faces, the hot part is the hottest, and a part on the rear warms the rear."""
    one, stack = board(("R1", 10, 10, "A", "GND"), ("R2", 30, 20, "B", "GND")), conduction.Stack((35e-6, 35e-6), (1.53e-3,))
    at, level, warm = copper_map.temperatures(one, {"R1": 0.5, "R2": 0.0}, stack, 10.0)
    # Exchange, surface of a cell, both faces: what enters must leave.
    assert math.isclose(level.sum() * 10.0 * 0.5e-3 ** 2, 0.5, rel_tol=1e-3) and warm == 0
    assert at["R1"] > 5 * at["R2"] > 0 and math.isclose(level.max(), at["R1"], rel_tol=0.2)
    # The same part under the board: its heat must enter by the rear.
    part = one.FindFootprintByReference("R1")
    part.Flip(part.GetPosition(), pcbnew.FLIP_DIRECTION_LEFT_RIGHT)
    level = copper_map.temperatures(one, {"R1": 0.5}, stack, 10.0)[1]
    assert level[1].max() > level[0].max()


def test_area_without_copper_is_refused():
    """An area that nobody filled would be read as no copper at all: too hot, too much voltage lost, and no message."""
    one = board(("R1", 10, 10, "A", "GND"))
    area(one, net(one, "GND"), box(1, 1, 39, 29), REAR, 0, "ground")
    with pytest.raises(RuntimeError, match="not filled"):
        copper_map.CopperMap(one, 0.5)


@pytest.mark.skipif(not last_wires.available() and "SCTG_EDA_NEEDS_KICAD" not in os.environ, reason="rustc is not installed")
def test_last_wires_move_only_what_is_in_the_way(tmp_path):
    """A track of B cuts the board between the two pads of A, and could go round.  C, far from there, must not move."""
    one = board(("R1", 10, 15, "GND", "A"), ("R2", 30, 15, "A", "GND"), ("R3", 20, 4, "B", "GND"), ("R4", 20, 26, "B", "GND"),
                ("R5", 4, 4, "C", "GND"), ("R6", 4, 26, "C", "GND"), nets=("GND", "A", "B", "C"))
    # The pads of the ground stay open: the areas would join them, and this must not count.
    # The rear is closed: without this, a via would be the easy answer and nobody would have to move.
    copper.forbid(one, box(1, 1, 39, 29), [REAR], "no rear", tracks=True, vias=True)
    # The straight way of B crosses the straight way of A.
    loose_track(one, "B", [(19, 4), (19, 26)])
    # C stands between the left edge and everything else, where nobody has a reason to go.
    far = loose_track(one, "C", [(3, 4), (3, 26)])[0].m_Uuid.AsString()
    check = tmp_path / "check.json"
    item = lambda x: {"description": "pad [A]", "pos": {"x": x, "y": 15}}
    check.write_text(json.dumps({"violations": [], "unconnected_items": [{"items": [item(11), item(29)]}]}), encoding="utf-8")
    settings = last_wires.Settings(areas=("GND",), limit=60)
    # One layer and two nets that would cross: one of them goes round the pads of the other, where the board is empty.
    done, missing = last_wires.draw(one, settings, str(check))
    assert sorted(done) == ["A", "B"] and not missing
    assert far in {track.m_Uuid.AsString() for track in one.GetTracks()}
    # Asked from KiCad and not from our own program, which could be wrong twice in the same way.
    one.BuildConnectivity()
    assert not repair.gaps(one, "A") and not repair.gaps(one, "B")
    # What KiCad would say: no piece of a net nearer than the distance to another net, pads included.
    pieces = [*one.GetTracks(), *(p for f in one.GetFootprints() for p in f.Pads())]
    for track in one.GetTracks():
        for other in pieces:
            if other.GetNetname() != track.GetNetname() and other.IsOnLayer(FRONT):
                assert not track.GetEffectiveShape(FRONT).Collide(other.GetEffectiveShape(FRONT), pcbnew.FromMM(0.15))


@pytest.mark.skipif(not last_wires.available() and "SCTG_EDA_NEEDS_KICAD" not in os.environ, reason="rustc is not installed")
def test_last_wires_say_what_is_impossible(tmp_path):
    """A pad behind a locked wall from one edge to the other: the net is named, and nothing is drawn."""
    one = board(("R1", 10, 15, "GND", "A"), ("R2", 30, 15, "A", "GND"))
    wall = [*loose_track(one, "B", [(20, 0.3), (20, 29.7)]), *loose_track(one, "B", [(20, 0.3), (20, 29.7)], layer=REAR)]
    # Both sides, or a via would pass under it.
    for track in wall:
        track.SetLocked(True)
    check = tmp_path / "check.json"
    items = [{"description": "pad [A]", "pos": {"x": x, "y": 15}} for x in (11, 29)]
    check.write_text(json.dumps({"violations": [], "unconnected_items": [{"items": items}]}), encoding="utf-8")
    assert last_wires.draw(one, last_wires.Settings(), str(check)) == ([], ["A"]) and len(one.GetTracks()) == 2


@pytest.mark.skipif(not last_wires.available() and "SCTG_EDA_NEEDS_KICAD" not in os.environ, reason="rustc is not installed")
def test_closed_way_names_its_wall(tmp_path):
    """The same wall, asked before the router: the place and the net of the wall.  A loose track is no wall."""
    one = board(("R1", 10, 15, "GND", "A"), ("R2", 30, 15, "A", "GND"))
    wall = [*loose_track(one, "B", [(20, 0.3), (20, 29.7)]), *loose_track(one, "B", [(20, 0.3), (20, 29.7)], layer=REAR)]
    check = tmp_path / "check.json"
    items = [{"description": "pad [A]", "pos": {"x": x, "y": 15}} for x in (11, 29)]
    check.write_text(json.dumps({"violations": [], "unconnected_items": [{"items": items}]}), encoding="utf-8")
    # Not locked yet: it can be moved.
    assert last_wires.explain(one, last_wires.Settings(), str(check)) == []
    for track in wall:
        track.SetLocked(True)
    (name, x, y, side, blocker), = last_wires.explain(one, last_wires.Settings(), str(check))
    # The straight way from pad to pad meets the wall at 20 mm, half a track and the distance before its middle.
    assert name == "A" and abs(x - 20) < 0.5 and abs(y - 15) < 0.6 and side == "front" and blocker == "locked copper of B"


@pytest.mark.skipif(not last_wires.available() and "SCTG_EDA_NEEDS_KICAD" not in os.environ, reason="rustc is not installed")
def test_via_between_two_cells_is_an_end(tmp_path):
    """A way out drawn by rule ends where its rule says, not on the grid of the search: here 0.05 mm beside it, on both axes."""
    one = board(("R1", 10, 15, "GND", "A"), ("R2", 30, 15, "A", "GND"))
    # The front is closed after the via, so the wire must leave it by the rear.  Seen on a real board: the net was called closed.
    for track in loose_track(one, "A", [(11, 15), (12.45, 15.05)]):
        track.SetLocked(True)
    loose_via(one, "A", 12.45, 15.05).SetLocked(True)
    for track in loose_track(one, "B", [(14, 0.3), (14, 29.7)]):
        track.SetLocked(True)
    check = tmp_path / "check.json"
    items = [{"description": "pad [A]", "pos": {"x": x, "y": 15}} for x in (11, 29)]
    check.write_text(json.dumps({"violations": [], "unconnected_items": [{"items": items}]}), encoding="utf-8")
    assert last_wires.explain(one, last_wires.Settings(), str(check)) == []
    assert last_wires.draw(one, last_wires.Settings(), str(check)) == (["A"], [])
    one.BuildConnectivity()
    assert not repair.gaps(one, "A")


@pytest.mark.skipif(not last_wires.available() and "SCTG_EDA_NEEDS_KICAD" not in os.environ, reason="rustc is not installed")
def test_thin_wires_of_a_strong_net_stay(tmp_path):
    """A net with a wide track is only completed.  Seen on a real board: its thin wires were removed, and the net was said to be joined."""
    one = board(("R1", 10, 15, "GND", "A"), ("R2", 30, 15, "A", "GND"), ("R3", 30, 25, "A", "GND"))
    # Pads at 11 and 29 mm: the thin wire joins R2 to R3, the wide one leaves R1 and stops in the open.
    thin, = loose_track(one, "A", [(29, 15), (29, 25)])
    wide, = loose_track(one, "A", [(11, 15), (15, 15)])
    wide.SetWidth(pcbnew.FromMM(1))
    check = tmp_path / "check.json"
    items = [{"description": "pad [A]", "pos": {"x": x, "y": 15}} for x in (11, 29)]
    check.write_text(json.dumps({"violations": [], "unconnected_items": [{"items": items}]}), encoding="utf-8")
    assert last_wires.draw(one, last_wires.Settings(), str(check)) == (["A"], [])
    assert thin.m_Uuid.AsString() in {t.m_Uuid.AsString() for t in one.GetTracks()}
    one.BuildConnectivity()
    assert not repair.gaps(one, "A")

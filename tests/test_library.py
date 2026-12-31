# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Tests of the library.  The faults are made on purpose: a check that never complains proves nothing.

The tests that need KiCad are left out without it, except in the workflow, where `SCTG_EDA_NEEDS_KICAD` makes them fail: a green result
that checked nothing would be worse than a red one.
"""
import csv
import os

import pytest

from examples.indicator import board as indicator
from sctg_eda import catalogue, kicad, netlist, sexp, symbols
from sctg_eda.project import Page
from sctg_eda.schematic import Part, Sheet


def found():
    """True when KiCad is on this computer."""
    try:
        return bool(kicad.command() and kicad.symbol_folder() and kicad.footprint_folder())
    except FileNotFoundError:
        return False


needs_kicad = pytest.mark.skipif(not found() and "SCTG_EDA_NEEDS_KICAD" not in os.environ, reason="KiCad 10 is not installed")


def sheet(*references):
    """Sheet with small two-pin parts, that needs no library of KiCad.  Pin 1 on the left, pin 2 on the right."""
    # Without KiCad: these tests run on any computer.
    node = symbols.block("BOX", "Two pins", 2, -1, 1, [(1, "A", -4, 0, "passive"), (2, "B", 4, 0, "passive")])
    parts = {name: Part(name, "BOX", "x") for name in references}
    return Sheet(parts, {"BOX": symbols.geometry(node)}, {"BOX": sexp.dump(node)}, "Test", "test.kicad_sch", 2, "s", "r", project="test")


def test_text_survives_reading_and_writing():
    """A quoted word must stay quoted, with its marks: KiCad refuses the file otherwise."""
    tree = ["a", sexp.Str('say "yes" \\ no'), ["b", "1.27", sexp.Str("")]]
    again = sexp.parse(sexp.dump(tree))
    assert again == tree and isinstance(again[1], sexp.Str) and not isinstance(again[2][1], sexp.Str)


def test_missing_bracket_is_refused():
    """Half a file must not pass for a whole one."""
    for text in ("(a (b)", "a)"):
        with pytest.raises(ValueError):
            sexp.parse(text)


def test_wire_joins_two_parts():
    """The plain case: nothing to say, and at least one wire."""
    one = sheet("X1", "X2")
    # Multiples of 2.54 mm: a part off the grid would have pins that no wire can reach.
    one.place("X1", 50.8, 50.8)
    one.place("X2", 101.6, 50.8)
    one.wire_net("N", ["X1.2", "X2.1"])
    one.nc("X1.1")
    one.nc("X2.2")
    assert one.build() == [] and one.wires


def test_forgotten_pin_is_refused():
    """A pin that is neither joined nor marked is the most common mistake."""
    one = sheet("X1", "X2")
    one.place("X1", 50.8, 50.8)
    one.place("X2", 101.6, 50.8)
    one.wire_net("N", ["X1.2", "X2.1"])
    one.nc("X1.1")
    # X2.2 is the pin left out; its name must be in the message, or nobody finds it on a large sheet.
    assert any("X2.2" in error for error in one.build())


def test_pin_in_two_nets_is_refused():
    """The same pin in two nets joins them: this is a short circuit."""
    one = sheet("X1", "X2", "X3")
    for i, name in enumerate(("X1", "X2", "X3")):
        one.place(name, 50.8 + 50.8 * i, 50.8)
    one.wire_net("N", ["X1.2", "X2.1"])
    one.wire_net("M", ["X1.2", "X3.1"])
    # All the other pins are in order, so that the only possible fault is the one of X1.2.
    for pin in ("X1.1", "X2.2", "X3.2"):
        one.nc(pin)
    assert one.build()


def test_net_list_faults():
    """Cut, short circuit, and an exchange that the check cannot see."""
    # The names of the nets are not the ones of the functions: only the pins count.
    groups = {"a": ["U1.1", "U2.1"], "b": ["U1.2", "U2.2"]}
    right = {"U1.1": "A", "U2.1": "A", "U1.2": "B", "U2.2": "B"}
    assert netlist.check(right, groups, [("U1.1", "U1.2")]) == []
    assert "cut" in netlist.faults({**right, "U2.1": "C"}, groups)[0]
    assert any("joined" in fault for fault in netlist.faults(dict.fromkeys(right, "A"), groups))
    # The two pins of one net change nothing when they are exchanged: the trial is useless, and must be reported.
    assert netlist.check(right, groups, [("U1.1", "U2.1")]) == ["exchange of U1.1 and U2.1 not seen"]


def test_catalogue_has_each_pin_once():
    """Two pins with one number: the second one would hide the first one."""
    for make, count in ((catalogue.rp2350b, 81), (catalogue.usblc6, 6), (catalogue.flash_so8, 8), (catalogue.crystal_3225, 4),
                        (catalogue.marked_coil, 2)):
        numbers = [str(sexp.find(pin, "number")[1]) for unit in sexp.find_all(make(), "symbol") for pin in sexp.find_all(unit, "pin")]
        assert sorted(numbers, key=int) == [str(i) for i in range(1, count + 1)]


@needs_kicad
def test_catalogue_agrees_with_kicad():
    """The names of our pins against the stock symbols, then the same check on a symbol with two pins exchanged."""
    spelling = {"DO/IO1": "IO1", "DI/IO0": "IO0", "WP/IO2": "IO2", "HOLD/RESET/IO3": "IO3", "I/O1": "IO1", "I/O2": "IO2"}
    opinions = (("RP2350B_QFN80", "MCU_RaspberryPi", "RP2350B"), ("W25Q32_SO8", "Memory_Flash", "W25Q32JVSS"),
                ("USBLC6_SOT23_6", "Power_Protection", "USBLC6-2SC6"))
    # No symbol of KiCad is copied in this library: only our own drawing is compared.
    library = symbols.Library("test", {}, drawn=[catalogue.rp2350b(), catalogue.usblc6(), catalogue.flash_so8()])
    assert netlist.numbering_faults(library, opinions, spelling) == []
    pins = sexp.find_all(sexp.find(library.drawn[2], "symbol"), "pin")
    one, other = sexp.find(pins[0], "number"), sexp.find(pins[1], "number")
    # What a tired eye does in a table of pins.  Both pins must be reported.
    one[1], other[1] = other[1], one[1]
    assert len(netlist.numbering_faults(library, opinions, spelling)) == 2


@needs_kicad
def test_example_is_right_and_repeats(tmp_path):
    """KiCad finds no fault, the signals go where they must, and two builds give the same files."""
    texts = []
    # Two folders with different names: a path that slips into a file would show here.
    for name in ("one", "two"):
        folder = tmp_path / name
        folder.mkdir()
        project = indicator.board(folder)
        assert project.make() == []
        assert netlist.check(netlist.read(project.path("indicator.net")), indicator.WANTED, indicator.TRIALS) == []
        # The PDF and the report of KiCad hold the time.  Everything else must be equal.
        texts.append({file.name: file.read_bytes() for file in folder.iterdir() if file.is_file() and file.suffix not in (".pdf", ".json", ".kicad_prl")})
    assert texts[0] == texts[1] and len(texts[0]) == 8


@needs_kicad
def test_wrong_footprint_and_reference_used_twice(tmp_path):
    """Two mistakes that KiCad accepts without a word."""
    project = indicator.board(tmp_path)

    # Two pins on three pads: KiCad leaves the third pad without net and says nothing.
    def parts():
        """The example, its resistor on a footprint with three pads."""
        return {**indicator.parts(), "R1": Part("R1", "R", "1k", "Package_TO_SOT_SMD:SOT-23")}

    # The same sheet twice, so every reference is used twice.
    project.pages = [Page("light.kicad_sch", "Light", 2, parts, indicator.draw), Page("again.kicad_sch", "Again", 3, indicator.parts, indicator.draw)]
    assert "again.kicad_sch: J1 is already used in light.kicad_sch" in project.build()
    assert "R1: pins and pads differ: 3" in project.footprint_faults()


@needs_kicad
def test_each_ground_is_drawn_downwards():
    """A second ground drawn like a supply would be read as one, on the paper where the insulation is checked."""
    library = symbols.Library("test", {}, rails={"+5V_BUS": "+5V", "GND_BUS": "GND"})
    middle = {name: sum(symbols.geometry(node)[1]["bbox"][1::2]) / 2 for name, node in library.symbols().items()}
    assert middle["GND_BUS"] < 0 < middle["+5V_BUS"]
    # The net takes the name of the symbol, and not the one of its model: two grounds would be joined without a word.
    assert '"Value" "GND_BUS"' in library.text() and '"Value" "GND"' not in library.text()


@needs_kicad
def test_accessories_are_in_the_parts_list(tmp_path):
    """What is bought and not drawn must not be forgotten by the person who orders."""
    board = indicator.board(tmp_path)
    board.accessories = [("Fuse", "F-1", "C1", 2, "never a glass one")]
    board.parts_list()
    with open(board.path(f"{board.name}-bom.csv"), encoding="utf-8") as file:
        assert file.read().endswith("Fuse (never a glass one),,,C1,F-1,2,by hand\n")


@needs_kicad
def test_a_screw_hole_is_not_in_the_parts_list(tmp_path):
    """The assembler would look for it, and the export refuses a list that names something without place on the board."""
    board = indicator.board(tmp_path)
    # A page cannot be changed: it is replaced by the same one, whose function gives our parts.
    page = board.pages[0]
    drawn = page.parts()
    # The first part plays the hole: only the mark counts, not the symbol.
    hole = next(iter(drawn))
    drawn[hole].in_bom = False
    board.pages = [page._replace(parts=lambda: drawn)]
    board.parts_list()
    with open(board.path(f"{board.name}-bom.csv"), encoding="utf-8", newline="") as file:
        listed = {ref for row in csv.DictReader(file) for ref in row["Designator"].split(",")}
    # All the others are still there: a list that lost everything would also be without the hole.
    assert listed == set(drawn) - {hole}

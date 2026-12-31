# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Smallest complete board: a connector, a resistor and a light.  Read it first, then copy it.

    python3 examples/indicator/board.py [folder]

Writes the KiCad project in `build/indicator` or in the folder given, has KiCad check it, and follows the signals.
"""
import sys
from pathlib import Path

from sctg_eda import netlist
from sctg_eda.project import Page, Project, title_block
from sctg_eda.schematic import G, Part
from sctg_eda.symbols import Library

# Name in the project: (stock library, stock symbol).
LIBRARY = Library("indicator", {
    "R": ("Device", "R"),
    "LED": ("Device", "LED"),
    "Conn_2": ("Connector_Generic", "Conn_01x02"),
    "+5V": ("power", "+5V"),
    "GND": ("power", "GND"),
    "PWR_FLAG": ("power", "PWR_FLAG"),
})


def parts():
    """The parts of the sheet.  The code of the order is a field: the parts list is made from it."""
    return {
        "J1": Part("J1", "Conn_2", "5 V", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical"),
        # A red light drops about 2 V: (5 V - 2 V) / 1 kohm = 3 mA, enough to be seen on a desk.
        "R1": Part("R1", "R", "1k", "Resistor_SMD:R_0603_1608Metric", {"LCSC": "C21190"}),
        "D1": Part("D1", "LED", "RED", "LED_SMD:LED_0603_1608Metric", {"LCSC": "C2286"}),
    }


def draw(sheet):
    """Places the parts on the grid and says what is joined.  The library finds the way of the wires."""
    # Mirrored: its pins look at the rest of the circuit.
    sheet.place("J1", 30 * G, 40 * G, text="L", mirror=True)
    sheet.place("R1", 60 * G, 40 * G, 90)
    sheet.place("D1", 80 * G, 40 * G, 180)
    # Direction and length of the last piece of wire: supplies point upwards (3) and grounds downwards (1), as people expect.
    up, down = (3, 4 * G), (1, 4 * G)
    # The flag tells KiCad that the supply really comes in here: without it, the check says that nobody feeds the net.
    sheet.rail("J1.1", "+5V", turn=up, flag=True)
    sheet.rail("J1.2", "GND", turn=down, flag=True)
    sheet.rail("R1.1", "+5V", turn=up)
    sheet.wire_net("LIGHT", ["R1.2", "D1.2"])
    sheet.rail("D1.1", "GND", turn=down)
    sheet.note("The light shows that the supply is present.", 30 * G, 55 * G)


# What the circuit must do, written a second time from the data sheets: on this footprint, 1 is the cathode of the light.
WANTED = {"supply": ["J1.1", "R1.1"], "light": ["R1.2", "D1.2"], "ground": ["J1.2", "D1.1"]}
# Mistakes that the check must see: supply reversed, light reversed.
TRIALS = (("J1.1", "J1.2"), ("D1.1", "D1.2"))


def board(folder):
    """The `Project`, written in `folder`."""
    title = title_block("Indicator", "2026-12-31", "A", "Example of sctg-eda")
    return Project(LIBRARY, [Page("light.kicad_sch", "Light", 2, parts, draw)], title, folder)


def main():
    """Builds the example and returns the exit code: 0 when nothing is wrong."""
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "build/indicator")
    folder.mkdir(parents=True, exist_ok=True)
    project = board(folder)
    faults = project.make()
    faults += netlist.check(netlist.read(project.path("indicator.net")), WANTED, TRIALS)
    print("\n".join(faults) or f"drawing complete in {folder}, {len(TRIALS)} faults made on purpose were seen")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())

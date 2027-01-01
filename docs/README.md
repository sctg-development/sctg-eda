# Manual of sctg-eda

| Page | Content |
|---|---|
| [Describe a board](describe-a-board.md) | Sheets, wires, supplies, symbols, and the check of the signals |
| [Prepare and finish a board](prepare-a-board.md) | Copper by rule, router, finish, white texts, files of a release |
| [Calculate a board](calculate-a-board.md) | Simulation of the circuit, voltage drops, temperatures, and what they do not prove |
| [Use it in a project](use-in-a-project.md) | One exact version, the Python of KiCad, a build that repeats in ten years |

## Modules

| Module | Role |
|---|---|
| `project` | Describes one board, writes all its files, calls KiCad and gathers the faults |
| `schematic` | One sheet: parts, nets, supplies, texts, and the `.kicad_sch` file |
| `grid_router` | Finds the way of the wires on the grid of 1.27 mm |
| `symbols` | Copies of the symbols of KiCad, symbols drawn by a script, library of the project |
| `catalogue` | Symbols that several boards share, each with its data sheet |
| `netlist` | Follows the signals in the net list written by KiCad |
| `sexp` | Reads and writes the files of KiCad |
| `kicad` | Finds the program and its libraries |
| `copper` * | Tracks, vias and areas in millimetres, each one checked against what surrounds it |
| `rp2350b` * | First copper around this processor and around a USB-C plug |
| `route` | Routes in stages with KiCadRoutingTools, judges, repairs, and keeps a journal |
| `last_wires` * | Draws the last open wires and moves only what stands in their way; its search is in Rust |
| `repair` * | Small tools for `route`: counts what is open, removes what closes the way |
| `finish` * | Loose ends, useless vias, slits, ground vias |
| `silkscreen` *, `logo` * | White texts and signature |
| `pinouts` *, `lands` | Legs of the ordered parts against the pads, by position: sees two legs exchanged |
| `spice` | Runs ngspice circuits with the values of the schematic |
| `conduction` | Current and heat in the copper: one calculation for both, without KiCad |
| `copper_map` * | Reads the copper of a board for `conduction`: voltage drop of a path, temperature of the parts |
| `export` | Files of a release, refused when a check fails |
| `packages` | Simple 3D models for the pictures |

\* needs `pcbnew`, so the Python of KiCad.

## Run the tests

```sh
python3 -m pytest
```

On Linux this is all, when `pcbnew` belongs to the same Python. On macOS it only exists in the Python of the application, which has no pytest.
Give it one in a folder of its own, because nothing should be installed in the application:

```sh
KPY=/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3
"$KPY" -m pip install --target build/pytest "pytest>=8,<9"
PYTHONPATH=build/pytest "$KPY" -m pytest tests/test_board.py
```

## Rules for a change

- Two builds give the same bytes. No time, no random number, no path of the computer in a file.
- A new check comes with a test that makes the fault on purpose.
- Each `.py` starts with the copyright and the licence, and has 30 % of comment lines compared with its code lines, or more. A test checks both.
- Nothing that belongs to one product: a part goes in the catalogue when a second board uses it, with the page of its data sheet.
- A change that modifies the drawing of an existing board is a new minor version, and says so in its release note.

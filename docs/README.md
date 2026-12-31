# Manual of sctg-eda

| Page | Content |
|---|---|
| [Describe a board](describe-a-board.md) | Sheets, wires, supplies, symbols, and the check of the signals |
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

## Rules for a change

- Two builds give the same bytes. No time, no random number, no path of the computer in a file.
- A new check comes with a test that makes the fault on purpose.
- Nothing that belongs to one product: a part goes in the catalogue when a second board uses it, with the page of its data sheet.
- A change that modifies the drawing of an existing board is a new minor version, and says so in its release note.

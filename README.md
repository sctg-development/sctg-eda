# sctg-eda

Write a KiCad 10 schematic with Python scripts, and prove that it is right.

KiCad checks a drawing, but does not draw it for you. This library does: you place the parts, you say which pins are joined, and
it finds the way of the wires. The result is a normal KiCad project, with real wires, that a person can open, read and print.

![Schematic of the example: a connector, a resistor and a light](docs/images/indicator.png)

```python
def draw(sheet):
    sheet.place("R1", 60 * G, 40 * G, 90)
    sheet.place("D1", 80 * G, 40 * G, 180)
    sheet.rail("R1.1", "+5V", turn=(3, 4 * G))
    sheet.wire_net("LIGHT", ["R1.2", "D1.2"])
    sheet.rail("D1.1", "GND", turn=(1, 4 * G))
```

## What it gives

- **Same bytes at each build.** No clock and no random number in the files: a review shows only what changed.
- **A forgotten pin stops the build.** Each pin is in a net, on a supply, or marked as not connected.
- **KiCad has the last word.** It reads the drawing again, and its net list and its report are what is checked.
- **Checks that are checked.** You write what the circuit must do a second time, from the data sheets. The library then exchanges pins
  on purpose, and refuses a check that does not see it.
- **Pins against pads, and pins against KiCad.** Each symbol is compared with its footprint, and with the stock symbol when there is one.

It does not choose parts, and it does not replace a person with the data sheets.

## Install

Python 3.9 or later, numpy, and [KiCad 10](https://www.kicad.org/). A board should always use one exact version:

```sh
python3 -m pip install "sctg-eda @ git+https://github.com/sctg-development/sctg-eda@<commit>"
```

KiCad is found in its usual place on macOS and Linux. Elsewhere, set `KICAD_CLI`, `KICAD10_SYMBOL_DIR` and `KICAD10_FOOTPRINT_DIR`.
Windows was not tried.

## Try it

```sh
python3 examples/indicator/board.py
```

It writes a whole project in `build/indicator`. Then read [examples/indicator/board.py](examples/indicator/board.py), 90 lines, and
[the manual](docs/README.md).

## The board

The placement stays yours. Around it, the library does what a router cannot judge and what a person forgets:

| Step | Module |
|---|---|
| Tracks, vias and areas that must follow a rule, each one checked against everything around | `copper` |
| A way out for each pin of an RP2350B, with its regulator and its USB plug as the data sheets ask | `rp2350b` |
| The router in stages, each one judged by KiCad, with a journal of what was tried | `route` |
| The last open wires: finds the few tracks that are in the way, and moves only these | `last_wires` |
| Loose ends, useless vias, slits, ground vias | `finish` |
| References, warnings and logo in white, none on a pad, each one near its own part | `silkscreen`, `logo` |
| Legs of the ordered parts against the pads, by position: a net list test does not see two legs exchanged | `pinouts` |
| Voltage drop of a path and temperature of the parts, from the real copper of the file | `copper_map`, `conduction` |
| Gerber, drill, placement, parts list and PDF, refused when a check fails | `export` |

The circuit itself can be simulated before: `spice` runs the ngspice that comes with KiCad, with the values of the schematic. Read
[Calculate a board](docs/calculate-a-board.md).

There is no router inside. `route` starts [KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools), which you install apart; the other modules accept any router that keeps locked tracks.
Read [Prepare and finish a board](docs/prepare-a-board.md).

## State

Version 0.6: the schematic and its simulation, then the routing in stages, the calculations of its copper, the silkscreen and the files of a release.
We make this for our own boards and share it as it is. Questions and corrections are welcome, an answer may take time.

[MIT licence](LICENSE).

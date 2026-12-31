# Describe a board

The [example](../examples/indicator/board.py) shows each step on three parts.

## 1. The symbols

`Library(name, stock, rails, drawn)` holds every symbol of the board. `name` is also the name of the KiCad project.

- `stock`: symbols copied from KiCad, `{"R": ("Device", "R")}`. They are copied into the project: a later release of KiCad cannot change the drawing.
- `rails`: supplies that KiCad does not have, for example `("+3V3A",)`. With several grounds, give the model of each one:
  `{"+5V_BUS": "+5V", "GND_BUS": "GND"}`, and name the grounds in `Project(grounds=...)` too, so that they point downwards.
- `drawn`: symbols made with `block`, or taken in `catalogue`. Draw the integrated circuits this way, from the data sheet of the part you order.

## 2. The parts

A function returns `{reference: Part}`. `Part(reference, symbol, value, footprint, fields)`: the fields `LCSC` and `MPN` go to the parts list. `dnp=True`
leaves the part on the drawing and out of the order.

## 3. The drawing

A function receives the sheet. Positions are in millimetres, y downwards; use multiples of `2 * G`, that is 2.54 mm.

| Call | Effect |
|---|---|
| `place(ref, x, y, rot, unit)` | Puts a part. `text="L"`, `"R"`, `"T"` or `"B"` moves its name |
| `wire_net(net, pins)` | Joins pins with wires. The library finds the way |
| `port(net, x, y, out)` | Label towards another sheet; it counts as one more pin of the net |
| `rail(pin, supply, turn=(direction, length))` | Supply or ground symbol. Directions: 0 right, 1 down, 2 left, 3 up |
| `rail(..., flag=True)` | Tells KiCad that the supply comes in here |
| `nc(pin)` | Pin left open on purpose |
| `route(net, points)` | Forces the way of one wire, when the order of the drawing carries a meaning |
| `note(text, x, y)`, `frame(x0, y0, x1, y1)` | Explanation, and box around a function |

When a wire finds no way, the build says which net. Move the parts apart: this is quicker than forcing the wire.

## 4. The project

`Project(library, pages, title, folder)`, with one `Page(file, name, page, parts, draw)` for each sheet. Page 1 is the index, made by the library.
`make()` builds, exports and returns the faults; `main()` does the same for a command line.

`in_bom=False` keeps a screw hole or a logo out of the parts list: it has a place on the board and nothing to buy.

`accessories` lists what is bought with the board and not drawn, such as the fuse of a holder: these lines end the parts list.

A drawing frame is used when the folder has a file `<name>.kicad_wks`. The rules of the board, in the `.kicad_pro` file, are kept.

## 5. The second opinion

KiCad accepts D+ and D- exchanged. So write what the circuit must do a second time, from the data sheets and **not from the drawing**:

```python
WANTED = {"supply": ["J1.1", "R1.1"], "light": ["R1.2", "D1.2"], "ground": ["J1.2", "D1.1"]}
TRIALS = (("J1.1", "J1.2"), ("D1.1", "D1.2"))
faults = netlist.check(netlist.read("build/indicator/indicator.net"), WANTED, TRIALS)
```

`TRIALS` are the likely mistakes. Each one is made on a copy, and must be seen. If one person writes both lists from the same wrong page, the check
passes: have the pins read by somebody else.

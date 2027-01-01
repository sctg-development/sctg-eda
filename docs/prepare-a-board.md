# Prepare and finish a board

The placement is a script of your project: a person decides where the parts stand. This page starts from a placed board.

## Order of the work

1. **Copper by rule.** Your script draws what needs a judgement: regulator, strong currents, supplies. All of it is locked.
2. **Router, in stages**, and **repair** while a connection is open: `route` does both.
3. **Journal**: read what was tried before you change an option.
4. **Finish**: areas, cleaning, white texts, ground vias.
5. **Rule check** of KiCad, then your own checks of the board. The library does not replace them.

## Copper by rule

```python
board = pcbnew.LoadBoard("placed.kicad_pcb")
pcbnew.KIID.SeedGenerator(2)                    # the same identifiers at each run
copper = Copper(board)
copper.track(net(board, "+12V"), [(20, 30), (20, 42), (35, 42)], 1.5, FRONT)
if not copper.tap(pad(board, "C7", "2"), REAR):
    raise SystemExit("C7.2 has no room for its via")
```

Positions are in millimetres, y downwards. A track without room raises an error that names what is in the way. `tap` and `inner_vias` return
instead what they could not do, because another place is often possible: read their answer.

Three protections, given when `Copper` is created:

| Parameter | Use |
|---|---|
| `rooms={"MAINS": 3.0}` | more distance around some nets |
| `fences={"GND": (0, 80)}` | nets that stay between two positions from left to right |
| `refuse=function(box, net)` | any other frontier: returns the reason in words, or None |

They only bind the copper drawn here. For the router and for KiCad, draw a rule area too, with `forbid`, and **measure the distance on the
finished board** when it protects a person.

## Around an RP2350B

`rp2350b.escape` draws the regulator like figures 23 and 24 of the RP2350 data sheet, then finds a via for each pin that leaves. It treats
the pins of one side together: one by one, the first ones close the way of the next. The processor must be on the rear, with its small parts placed
as in the figures. The names of your parts and nets go in `Names` and `Plug`.

## Route in stages

```python
from sctg_eda.route import Routing

job = Routing("build/route", "build/prepared.kicad_pcb", areas=["GND", "+3V3"])
job.stage("short", ["Net-(U1-X*", "USB_D?"], lock=True)
job.stage("supplies", ["+5V", "+12V"], widths={"+5V": 0.5, "+12V": 0.6}, lock=True)
job.stage("signals")
if not job.repair():
    raise SystemExit(f"{job.open} connections are open, see build/route/journal.json")
```

Your script says what belongs to the board. The library calls [KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools), gives fixed
identifiers to its tracks, puts the real rules beside each copy and asks KiCad for its judgement. `KRT` is the folder of the router, and
`KRT_PY` a Python with its dependencies.

### Before the first stage

```python
for line in job.closed():
    print(line)         # /KEY3: closed at 41.2, 18.6 (front) by C12.1 (GND)
```

It looks for a way for each open net, alone on the board with the parts and the locked copper. A line here is a fault of the placement or of the
copper by rule, which no router can repair: move the part that is named. No line does not promise success, because the nets still have to pass together.

### The stages

- **One stage for each kind of net.** The router keeps the largest distance and the widest track of its nets for a whole run. A supply of
  0.6 mm beside a fine processor closes all its pins.
- **A stage without list takes every net that is still open.** The names come from the rule check, so nobody writes them twice.
- `journal.json` holds the options, the duration and the result of each stage. Look there before you try another option.

### The last wires

`repair` first calls `last_wires`. Here a wire may pass over the others, at a price: the cheapest way then shows the few tracks that are really in
the way. They are removed and drawn again by the same rule. Locked copper, areas and wide tracks do not move. It needs the Rust compiler, and gives
the same board at each run.

If a connection is still open, the router tries again with other neighbours, chosen by chance. When this turns many times, stop and look
at the placement: no option of a router opens a way that does not exist.

## The tools between two runs

```sh
python3 -m sctg_eda.repair GND,+3V3 count routed.json          # "<open signals> <faults>"
python3 -m sctg_eda.repair GND,+3V3 rip routed.kicad_pcb routed.json 7 next.kicad_pcb
```

The first word names the nets that the areas complete afterwards. `rip` prints the open nets, an empty line, then the neighbours that it
removed: give the first ones to the router with the highest priority. The seed, here 7, chooses the neighbours. Make several trials and keep the best.

## Finish

The docstring of `finish` gives the order of the calls. Read `Copper(board)` again after `clean`: the former one still holds the pieces
that were removed, and KiCad crashes on them.

`clean` removes one via or one track at a time, and puts it back when a connection opens. `stitch` adds the vias between the grounds last, because
they have a thousand possible places.

Two runs give the same copper. KiCad may give the identifiers to the last vias in another order, so compare the objects and not the bytes.

## White texts

```python
front, rear = silkscreen.sides(board)
rear.write("RESET", rear.bodies["SW2"], reach=6.0, turns=(0,))
lost = silkscreen.references(board, front, rear, first=("C3", "L1"))
```

The first texts take the best places. A reference without place near its part gets a thin line. One that still has none is in `lost`: move
a part, do not hide the text.

## Legs of the ordered parts

A net list test compares pin numbers. Two makers may number the same package in opposite directions: the test stays green and the transistor
is soldered with two legs exchanged. `pinouts` compares places instead. Write one table for your board, from the drawing of each part that you order:

```python
from sctg_eda.lands import SMA, SOT23

PINOUTS = {"D1": ("C2758496", SMA, ["+12V", "GND"]),                       # the band first
           "Q1": ("C20917", SOT23, ["LAMP_GATE", "GND", "LAMP"])}           # legs down: left, right, then the single one
EXEMPT = {"JP1": "copper bridge, no part"}
```

```sh
python3 -m sctg_eda.pinouts routed.kicad_pcb my_table.py                   # with the Python of KiCad
```

Read the drawing seen from above. The person who writes the table should not be the one who chose the footprint.

## Files of a release

```sh
python3 -m sctg_eda.export hardware/my_board build/board my-board-1.2.0
```

It works on a copy, needs only `kicad-cli`, and writes nothing when a check fails: errors of KiCad, open connections, difference between the
schematic and the board, or a part that is on the board and not in the list. Two runs give the same archives.

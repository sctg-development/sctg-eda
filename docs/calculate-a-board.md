# Calculate a board

Three questions that the rule check of KiCad cannot answer: does the circuit work, does the copper carry the current, does a part get too
hot? The library gives the calculation. Your project gives the values: currents, heat of each part, limits, models. They come from data
sheets, and their place is beside your board.

**Calculated is not measured.** Each tool here is tested with cases that a person can calculate. This proves the calculation, not your
values. Measure the first board, and write the result beside the calculated one.

## The circuit

`spice` runs the ngspice that comes with KiCad. It reads the passive parts in the net list of the board, so a changed resistor is changed
in the next simulation too.

```python
from sctg_eda.spice import Board, run

board = Board("kicad/my_board.net")
time, out = run([f"Vin {board.net('R1.1')} 0 5", board.passives("R1 C1")],
                "tran 1u 10m uic", "time", board.net("C1.1"))
```

- Calculate the expected value by hand first, and let your script compare. A wrong model gives a beautiful curve.
- `passives("R1 C1", R1=990)` tries another value: use it for the tolerances.
- A model of a maker often has its own licence. Keep it out of a public repository when it does not allow copies. Models written for
  LTspice or PSpice need `command("set ngbehavior=ltpsa")`, and some need `load_code_models()`.
- ngspice sometimes stops in the middle and says nothing. `run` refuses such a result.
- One simulator for each process: use `multiprocessing` to run several circuits at once.

Set `NGSPICE_LIBRARY` when the library is not found.

## The voltage drops

```sh
python3 -m sctg_eda.copper_map board.kicad_pcb +5V U1.2 J2.1 3.5            # with the Python of KiCad
```

The copper is cut into cells of 0.1 mm, so a neck in an area or a missing via is seen. Fill the areas before, and write the stack of the
layers in the setup of the board: its thickness is used. From a script, `copper_map.resistance` gives the ohms, for your own limits.

Keep the cells of 0.1 mm. On one of our boards, cells of 0.2 mm gave 19 mV instead of 15 mV for a ground path: the arms of 0.3 mm around a
pad were only one or two cells wide. A ground net of a large board takes about a minute; any other net takes some seconds.

## The temperatures

```python
from sctg_eda.conduction import Stack
from sctg_eda.copper_map import temperatures

at, level, warm = temperatures(board, {"U1": 0.8, "Q1.2": 0.3, "U5": 0}, Stack.read(path), film=6.0,
                               currents=[("+5V", "U1.2", "J2.1", 3.5)])
```

`at["U1"]` is how many degrees the pads of U1 are above the air. Add the air, then the power of the part times the resistance from its
junction to the board, from its data sheet.

What the model knows badly, in the order of importance:

| Value | Advice |
|---|---|
| Heat of each part | From the worst case of your calculations. The sum must be the electrical power that stays on the board |
| `film`, exchange with the air | 10 W/(m2 K) in free air, 5 to 6 in a closed box, or `conduction.still_air`. Calculate both cases |
| Air around the board | In a box it is hotter than the room, often by 10 to 20 degrees |
| Large parts | A coil or a relay cools itself: give its `bodies`, heat divided by rise, from its data sheet |
| Legs | The solder and the metal inside a hole are left out: the real board is a little colder |

Heat enters on the face where the part stands. Cells of 0.5 mm are enough for a mean temperature; try 0.25 mm once, and keep the
larger ones when the result does not move.

## One method for both

A cell gives heat to its neighbours as it gives them current, in proportion to the difference. `conduction` solves this once, without
KiCad: it also serves for a plate that is not a board. Read its first lines to use it alone.

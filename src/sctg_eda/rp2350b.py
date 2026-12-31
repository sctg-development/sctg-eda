# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""First copper around an RP2350B on the rear side: what its maker draws, and a way out for each pin that leaves.

1. `escape` draws the internal regulator of the processor, the ring that takes the 1.1 V to the core, and a via for each pin that leaves
   for another part of the board.
2. `usb_plug` and `usb_supply` join the contacts of a USB-C plug, which alternate.
3. `supply_pins` leads the other 3.3 V pins by their capacitor.
4. `inner_vias` gives one via to each pad of a supply, to its plane: no part shares its way with a neighbour, and the router has fewer
   connections to find.

Everything is locked: the router keeps it.  The positions come from the pads, so they follow the parts when the board changes its size.
The small parts must stand around the pins as in the RP2350 data sheet, figures 23 and 24: a wire without room stops the script.
Needs the Python of KiCad.
"""
import dataclasses
import functools
import math

import pcbnew

from .copper import FRONT, REAR, VIA, forbid, layers, net, pad, place


@dataclasses.dataclass(frozen=True)
class Names:
    """References and nets of one board.  The parts are those of the internal regulator, as the data sheet draws them."""

    # The processor, then the input capacitor, the output capacitor and the coil of its regulator, and the filter of its quiet supply.
    processor: str
    input: str
    output: str
    coil: str
    filter: str
    resistor: str
    # First letters of the signals that leave for another part of the board; the others end at a small part beside the processor.
    far: tuple
    # Ground plane beside the rear: it is cut below the coil.
    plane: int
    core: str = "CORE_1V1"
    supply: str = "+3V3"
    ground: str = "GND"


@dataclasses.dataclass(frozen=True)
class Plug:
    """References and nets of a USB-C plug on the rear, with its protection USBLC6, its two resistors of 5.1 kohm and its fuse."""

    plug: str
    protection: str
    # Resistors of the contacts A5 and B5, in this order.
    resistors: tuple
    fuse: str
    plus: str
    minus: str


def core(board, copper, names, vias):
    """Joins the four 1.1 V pins by a square of copper in front of the processor, inside the two rows of vias."""
    owner = net(board, names.core)
    mx, my = place(board.FindFootprintByReference(names.processor))
    r = 1.9
    copper.track(owner, [(mx - r, my - r), (mx + r, my - r), (mx + r, my + r), (mx - r, my + r), (mx - r, my - r)], 0.4, FRONT)
    for x, y in vias:
        # Straight towards the square, then along it when the pin stands farther than its corner.
        if abs(x - mx) > abs(y - my):
            knee = mx + math.copysign(r, x - mx), y
        else:
            knee = x, my + math.copysign(r, y - my)
        corner = min(max(knee[0], mx - r), mx + r), min(max(knee[1], my - r), my + r)
        copper.track(owner, [(x, y), knee] + ([corner] if corner != knee else []), 0.4, FRONT)


def regulator(board, copper, names):
    """Draws the internal regulator of the processor as its maker does (RP2350 data sheet, figures 23 and 24).

    The current jumps from one loop to the other in a few nanoseconds, so nothing here is left to the router.  Coordinates: `across`
    grows from pin 61 to pin 65, `out` is the distance from the row of pins, away from the processor.
    Returns the pads that need no other way to the planes.
    """
    x0, y0 = place(pad(board, names.processor, "63"))

    def at(across, out):
        """Position in the file; the row of pins looks up."""
        return x0 + across, y0 - out

    ground, supply, switch = net(board, names.ground), net(board, names.supply), pad(board, names.processor, "63").GetNet()
    core_net, clean = net(board, names.core), pad(board, names.processor, "61").GetNet()
    (vin, vin_out), (gnd, gnd_out) = ((abs(p[0] - x0) * s, y0 - p[1]) for p, s in (
        (place(pad(board, names.input, "1")), 1), (place(pad(board, names.input, "2")), -1)))
    out_c = y0 - place(pad(board, names.output, "1"))[1]
    coil = y0 - place(pad(board, names.coil, "1"))[1]
    # The switched node: straight between the pads of both capacitors.  Thin beside the pins, 0.4 mm apart, then wider.
    copper.track(switch, [at(0, 0), at(0, 1.7)], 0.2, REAR)
    copper.track(switch, [at(0, 1.7), at(0, coil - 1.1), at(-0.7, coil - 0.4)], 0.3, REAR)
    # The input capacitor, on the two pins that share its current.  Both wires stop just inside the pads, to keep off the switched node.
    copper.track(supply, [at(0.4, 0), at(0.4, vin_out - 0.4)], 0.2, REAR)
    copper.track(ground, [at(-0.4, 0), at(-0.4, gnd_out - 0.4)], 0.2, REAR)
    # The supply comes from below the package, because the wire of pin 65 closes the outer side.  Two vias: up to 0.3 A.
    for depth in (1.2, 2.2):
        copper.via(supply, *at(0.4, -depth))
    copper.track(supply, [at(0.4, 0), at(0.4, -2.2)], 0.2, REAR)
    # The two grounds meet, then go to the planes at one point only, by two vias: "The GND via placement is critical".
    copper.track(ground, [at(gnd, gnd_out), at(gnd, out_c)], 0.6, REAR)
    for out in (gnd_out, out_c - 0.6):
        copper.via(ground, *at(gnd - 0.98, out))
        copper.track(ground, [at(gnd, out), at(gnd - 0.98, out)], 0.5, REAR)
    # The 1.1 V: coil, capacitor, then two vias.  Pin 65 measures it at the capacitor, not at the coil.
    copper.track(core_net, [at(vin, coil), at(vin, out_c)], 0.6, REAR)
    exit_x = vin + 1.18
    copper.track(core_net, [at(vin, out_c), at(exit_x, out_c)], 0.4, REAR)
    for out in (out_c + 0.35, out_c + 1.1):
        copper.via(core_net, *at(exit_x, out))
        copper.track(core_net, [at(exit_x, out), at(exit_x, out_c)], 0.4, REAR)
    # 1.49 mm: as near to the capacitor as the rule allows, because the USB wires leave just beside.
    copper.track(core_net, [at(0.8, 0), at(0.8, 0.71), at(1.49, 1.4), at(1.49, out_c)], 0.2, REAR)
    # The two USB wires turn with it, 0.36 mm apart, and find their vias one after the other.  The bends differ a little: at 45 degrees,
    # wires that turn at the same height come nearer to each other than their pins.
    for number, across, bend, aside, end in (("66", 1.2, 0.6, 2.1, 2.65), ("67", 1.6, 0.49, 2.7, 1.85)):
        owner = pad(board, names.processor, number).GetNet()
        copper.via(owner, *at(aside, end))
        copper.track(owner, [at(across, 0), at(across, bend), at(aside, bend + aside - across), at(aside, end)], 0.2, REAR)
    # In front, down to the square of copper that feeds the four supply pins of the core.
    mx, my = place(board.FindFootprintByReference(names.processor))
    low = y0 - (my - 1.9)
    side = 1.1
    copper.track(core_net, [at(exit_x, out_c + 0.35), at(side, out_c + 0.35 - (exit_x - side)), at(side, low)], 0.4, FRONT)
    # Quiet supply of the regulator: pin, capacitor, resistor.
    cap, res = place(pad(board, names.filter, "1")), place(pad(board, names.resistor, "2"))
    copper.track(clean, [at(-0.8, 0), at(-0.8, 0.75), (cap[0] + 0.3, y0 - 0.75), (cap[0], y0 - 1.05), cap, res], 0.2, REAR)
    # No ground below the coil and the switched node: their field would make a current turn in it (figure 24).
    hole = [at(-1.7, coil + 1.0), at(1.7, coil + 1.0), at(1.7, coil - 0.4), at(2.35, coil - 0.4), at(2.35, out_c - 0.45),
            at(1.0, out_c - 0.45), at(1.0, 0.2), at(-0.3, 0.2), at(-0.3, out_c + 0.4), at(-1.7, coil - 1.0)]
    forbid(board, hole, (names.plane, REAR), "COIL_CUT", pour=True)
    # The router stays away as well: no wire between the two pads of the coil, no via below it.
    forbid(board, [at(-0.45, coil + 0.8), at(0.45, coil + 0.8), at(0.45, coil - 0.3), at(-0.45, coil - 0.3)], (REAR,), "COIL_WIRES", tracks=True)
    forbid(board, [at(-1.5, coil + 0.8), at(1.5, coil + 0.8), at(1.5, coil - 0.8), at(-1.5, coil - 0.8)], layers(board), "COIL_VIAS", vias=True)
    return {(names.processor, "62"), (names.processor, "64"), (names.input, "1"), (names.input, "2"), (names.output, "2")}


# Distance of the two rows of vias from the middle of the processor.
ROWS = (3.75, 2.75)
# Distances of the vias outside, the nearest one first.
OUTER = (5.9, 6.75, 7.6)


def along(start, end, step=0.05):
    """Points of a straight piece, close enough to measure a distance to it."""
    count = max(1, math.ceil(math.dist(start, end) / step))
    return [(start[0] + (end[0] - start[0]) * i / count, start[1] + (end[1] - start[1]) * i / count) for i in range(count + 1)]


def gap(spot, start, end):
    """Shortest distance from the point `spot` to the straight piece from `start` to `end`."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    part = ((spot[0] - start[0]) * dx + (spot[1] - start[1]) * dy) / (dx * dx + dy * dy)
    part = min(max(part, 0), 1)
    return math.hypot(spot[0] - start[0] - part * dx, spot[1] - start[1] - part * dy)


def apart(one, two):
    """True when two exits (track of 0.2 mm, then a via of 0.6 mm at the end) keep 0.16 mm between their copper."""
    if math.dist(one[-1], two[-1]) < 0.76:
        return False
    for mine, other in ((one, two), (two, one)):
        for a, b in zip(other, other[1:]):
            if gap(mine[-1], a, b) < 0.56 or any(gap(q, a, b) < 0.36 for p, r in zip(mine, mine[1:]) for q in along(p, r)):
                return False
    return True


def exits(copper, group, middle):
    """Finds the way out of all the pins of one side of the processor at the same time.

    Each pin has a list of possible ways.  The best set leaves the fewest pins without way, then the fewest
    pairs of vias that close the way of the pins behind them, then has the shortest tracks.
    Returns the points of each way; None for a pin that had to be left out.
    """
    mx, my = middle
    choices = []
    for pin in group:
        x, y = place(pin)
        flat = abs(x - mx) > abs(y - my)
        ways = [[(depth, 0)] for depth in OUTER]
        ways += [[(knee, 0), (knee + abs(aside), aside), (depth, aside)] for depth in OUTER
                 for aside in (0.2, -0.2, 0.4, -0.4, 0.6, -0.6, 0.8, -0.8) for knee in (5.4,) if knee + abs(aside) <= depth]
        # Below the package.
        ways += [[(depth, 0)] for depth in ROWS]
        ways += [[(4.3, 0), (4.3 - abs(aside), aside), (depth, aside)] for depth in ROWS for aside in (0.2, -0.2, 0.4, -0.4)]
        possible = []
        for way in ways:
            points = [(x, y)] + [(mx + math.copysign(depth, x - mx), y + aside) if flat else (x + aside, my + math.copysign(depth, y - my))
                                 for depth, aside in way]
            if (copper.free(points[-1], points[-1], VIA, None, pin.GetNetname(), hole=True)
                    and all(copper.free(a, b, 0.2, REAR, pin.GetNetname()) for a, b in zip(points, points[1:]))):
                possible.append(points)
        choices.append(possible)

    @functools.lru_cache(maxsize=None)
    def agree(rank, way, other_rank, other):
        """The distance between two ways, measured once."""
        return apart(choices[rank][way], choices[other_rank][other])

    @functools.lru_cache(maxsize=None)
    def wall(rank, way, other_rank, other):
        """True when no track passes between the vias of two ways: 0.6 mm of via, 0.2 mm of track and twice 0.16 mm."""
        return math.dist(choices[rank][way][-1], choices[other_rank][other][-1]) < 1.12

    def cost(points):
        """Length of a way.  A way below the package counts less: it leaves the space outside to the signals that need it."""
        length = sum(map(math.dist, points, points[1:]))
        return length * (0.6 if math.dist(points[-1], middle) < math.dist(points[0], middle) else 1.0)

    # Only the best partial solutions are kept: all the combinations would take hours.
    kept = [(0, 0.0, ())]
    for rank, possible in enumerate(choices):
        after = {}
        for missing, length, taken in kept:
            near = [(r, taken[r]) for r in range(max(0, rank - 4), rank) if taken[r] is not None]
            options = [(missing, length + cost(possible[w]) + 3 * sum(wall(rank, w, r, o) for r, o in near), taken + (w,))
                       for w in range(len(possible)) if all(agree(rank, w, r, o) for r, o in near)]
            for option in options + [(missing + 1, length, taken + (None,))]:
                # Two solutions with the same last ways have the same future: the best one is enough.
                key = option[2][-4:]
                if key not in after or option[:2] < after[key][:2]:
                    after[key] = option
        kept = sorted(after.values(), key=lambda s: (s[0], round(s[1], 6), [-1 if w is None else w for w in s[2]]))[:900]
    best = kept[0][2]
    closed = sum(wall(a, best[a], b, best[b]) for a in range(len(best)) for b in range(max(0, a - 4), a) if None not in (best[a], best[b]))
    print("pairs of vias without passage:", closed)
    return [None if way is None else choices[rank][way] for rank, way in enumerate(best)]


def escape(board, copper, names):
    """Leads one pin of the processor out of two to a via below the package, and returns the supply pins treated.

    The pins are 0.4 mm apart and a via needs 0.6 mm: if all of them left outwards, each via would close the way of its
    neighbours.  Between the pins and the heat pad there is a free ring of 2.5 mm.  Two rows of vias there, one pin out of four
    in each, leave wide passages in the ground plane, which must not be cut around the processor.
    """
    part = board.FindFootprintByReference(names.processor)
    mx, my = place(part)
    pins = sorted((p for p in part.Pads() if p.GetNumber().isdigit() and p.GetNetname().startswith(names.far)), key=lambda p: int(p.GetNumber()))
    # The core supply first: its four pins stand on the four sides and meet below the package.  Then the 3.3 V, which goes down
    # to its plane.  The pins 61 to 67, regulator and USB, have their own drawing.
    pins = [p for p in pins if p.GetNumber() not in ("64", "65", "66", "67")]
    pins.sort(key=lambda p: (names.core, names.supply).index(p.GetNetname()) if p.GetNetname() in (names.core, names.supply) else 2)
    inside = {}
    # First of all, because its wires have a single good place.
    settled = regulator(board, copper, names)
    for pin in (p for p in pins if p.GetNetname() in (names.core, names.supply)):
        number = int(pin.GetNumber())
        x, y = place(pin)
        flat = abs(x - mx) > abs(y - my)
        beside = [inside[n] for n in (number - 1, number + 1) if n in inside]
        if beside:
            if [name for name, _ in beside] == [pin.GetNetname()]:
                # Two neighbours on the same net (pins 68 and 69) share one via.
                ox, oy = beside[0][1]
                a, b = 4.5, 4.1
                knee = (mx + math.copysign(a, x - mx), y) if flat else (x, my + math.copysign(a, y - my))
                join = (mx + math.copysign(b, x - mx), oy) if flat else (ox, my + math.copysign(b, y - my))
                copper.track(pin.GetNet(), [(x, y), knee, join], 0.2, REAR)
                inside[number] = beside[0]
            continue
        # The two rows follow each other along the side; the other row is the second choice, near a corner for example.
        # Near a corner always the row beside the pins: farther in, the via would close the way of the next side.
        corner = min(abs(x - mx), abs(y - my)) > 2.9
        for depth in ROWS if corner or number // 2 % 2 else ROWS[::-1]:
            end = (mx + math.copysign(depth, x - mx), y) if flat else (x, my + math.copysign(depth, y - my))
            name = pin.GetNetname()
            if copper.free(end, end, VIA, None, name, hole=True) and copper.free((x, y), end, 0.2, REAR, name):
                copper.via(pin.GetNet(), *end)
                copper.track(pin.GetNet(), [(x, y), end], 0.2, REAR)
                inside[number] = name, end
                break
    core(board, copper, names, [end for name, end in inside.values() if name == names.core])
    outside = 0
    # The others go outside or below the package.  The pins of one side are treated together: one by one, a pin closed the way
    # of the next.
    # A 3.3 V pin beside a core pin has no place below: it takes its place in the search.
    rest = [p for p in pins if int(p.GetNumber()) not in inside and p.GetNetname() != names.core]
    for side in range(4):
        group = sorted((p for p in rest if (int(p.GetNumber()) - 1) // 20 == side), key=lambda p: int(p.GetNumber()))
        for pin, points in zip(group, exits(copper, group, (mx, my))):
            if points is None:
                print("left to the router:", pin.GetNetname())
                continue
            copper.via(pin.GetNet(), *points[-1])
            copper.track(pin.GetNet(), points, 0.2, REAR)
            outside += 1
            if pin.GetNetname() == names.supply:
                inside[int(pin.GetNumber())] = names.supply, points[-1]
    print(outside, "signals of the processor have their via,", len(inside), "supply pins leave below it")
    return {(names.processor, str(number)) for number, (name, _) in inside.items() if name == names.supply} | settled


def supply_pins(board, copper, names, done, capacitors):
    """Joins each 3.3 V pin of the processor left outside to its capacitor by a short straight track, when the way is free.

    The current of the pin then passes by the capacitor before it goes to the plane.  The pins without a straight way get
    their own via, like every other pad (`inner_vias`).  Returns the pins joined here.

    `done` holds the pins already led to the plane, and `capacitors` the first letters of the capacitors of the processor.
    """
    owner, joined = net(board, names.supply), set()
    reserves = [p for f in board.GetFootprints() if f.GetReference().startswith(capacitors) for p in f.Pads() if p.GetNetname() == names.supply]
    pins = [p for p in board.FindFootprintByReference(names.processor).Pads()
            if p.GetNetname() == names.supply and (names.processor, p.GetNumber()) not in done]
    for pin in sorted(pins, key=lambda p: int(p.GetNumber())):
        start = place(pin)
        end = min((place(p) for p in reserves), key=lambda other: (math.dist(start, other), other))
        # Straight out of the pin first: a track at an angle would touch the next pin, 0.4 mm away.
        flat = pin.GetBoundingBox().GetWidth() > pin.GetBoundingBox().GetHeight()
        middle = place(board.FindFootprintByReference(names.processor))
        away = 0.75 if (start[0] > middle[0] if flat else start[1] > middle[1]) else -0.75
        knee = (start[0] + away, start[1]) if flat else (start[0], start[1] + away)
        if math.dist(start, end) < 3.6 and all(copper.free(a, b, 0.2, REAR, names.supply) for a, b in ((start, knee), (knee, end))):
            copper.track(owner, [start, knee, end], 0.2, REAR)
            joined.add((names.processor, pin.GetNumber()))
    return joined


def inner_vias(board, copper, name, done=(), heat_pads=()):
    """One via to the inner layers for each pad of the net `name`, except those `done`; returns the pads left without.

    `heat_pads` names the parts whose large pad, wider than 1.4 mm, has its own vias already.
    """
    pads = [p for f in board.GetFootprints() for p in f.Pads()
            if p.GetNetname() == name and (f.GetReference(), p.GetNumber()) not in done and p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD
            and not (f.GetReference() in heat_pads and p.GetBoundingBox().GetWidth() > pcbnew.FromMM(1.4))]
    # By name, so that the result does not depend on the order of the file.
    pads.sort(key=lambda p: (p.GetParentFootprint().GetReference(), p.GetNumber(), place(p)))
    return [f"{p.GetParentFootprint().GetReference()}.{p.GetNumber()}" for p in pads
            if not copper.tap(p, REAR if p.IsOnLayer(REAR) else FRONT)]


def usb_plug(board, copper, names):
    """Joins the two D+ and the two D- of the USB-C plug, whose pads alternate, and leads them to the protection.

    `names` is a `Plug`.

    D+ is joined below the shell, D- on the side of the board: they never cross, so no via is needed.
    """
    plus, minus = net(board, names.plus), net(board, names.minus)
    (x, a6), (_, b6) = place(pad(board, names.plug, "A6")), place(pad(board, names.plug, "B6"))
    a7, b7 = place(pad(board, names.plug, "A7"))[1], place(pad(board, names.plug, "B7"))[1]
    (px, py), (mx, my) = place(pad(board, names.protection, "3")), place(pad(board, names.protection, "1"))
    inwards = math.copysign(1.0, px - x)
    copper.track(plus, [(x, a6), (x - inwards * 1.15, a6), (x - inwards * 1.15, b6), (x, b6)], 0.2, REAR)
    copper.track(minus, [(x, a7), (x + inwards * 1.05, a7), (x + inwards * 1.05, b7), (x, b7)], 0.2, REAR)
    copper.track(plus, [(x, b6), (px - inwards * abs(py - b6), b6), (px, py)], 0.2, REAR)
    # The two resistors that announce the board to the computer, one on each side of the data wires.
    for contact, reference in zip(("A5", "B5"), names.resistors):
        (cx, cy), (rx, ry) = place(pad(board, names.plug, contact)), place(pad(board, reference, "1"))
        out = cx + inwards * 1.4
        copper.track(pad(board, reference, "1").GetNet(), [(cx, cy), (out, cy), (out, ry), (rx, ry)], 0.2, REAR)
    copper.track(minus, [(x + inwards * 1.05, b7), (mx - inwards * abs(my - b7), b7), (mx, my)], 0.2, REAR)


def usb_supply(board, copper, names):
    """Joins the two 5 V contacts of the plug and leads them to the fuse, on the front, above the data wires.

    The plug works in both directions, so a contact left open would cut the supply for one position of the cable out of two.
    """
    fuse = pad(board, names.fuse, "1")
    # 0.3 mm is enough for the short piece of one contact, which carries half of 0.5 A; the pads leave no room for more.
    first = copper.lead(pad(board, names.plug, "A4"), [], 0.3)
    second = copper.lead(pad(board, names.plug, "A9"), [], 0.3)
    copper.track(fuse.GetNet(), [first, second], 0.6, FRONT)
    copper.lead(fuse, [first], 0.6)

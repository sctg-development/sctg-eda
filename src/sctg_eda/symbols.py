# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Symbols: copies of the ones of KiCad, symbols drawn by a script, and the library of a project that holds both.

Every symbol lives in the library of the project, stock ones included: the schematic embeds a copy of each symbol, and the
check of KiCad complains as soon as this copy differs from the library.  A later release of KiCad cannot change the
drawing silently either.

The integrated circuits are best drawn as plain rectangles with `block`.  Their pin numbers come from the data sheet of the
ordered part, named beside each symbol: a stock symbol may follow another maker, or hide the supply pins.

`geometry` returns, per unit, the pin connection points and the body bounding box in symbol space (mm, y axis UP, KiCad
symbol-editor convention).  `schematic.py` converts them to sheet space (y DOWN).
"""
import copy
import os

from . import kicad
from .sexp import Str, dump, find, find_all, parse

_cache = {}


def _stock_lib(lib):
    """Parsed stock library `lib` (cached: Device.kicad_sym alone is several MB).

    Returns {symbol name: node}.  Raises FileNotFoundError if KiCad is not found, see `sctg_eda.kicad`.
    """
    if lib not in _cache:
        with open(os.path.join(kicad.symbol_folder(), lib + ".kicad_sym"), encoding="utf-8") as f:
            _cache[lib] = {s[1]: s for s in find_all(parse(f.read()), "symbol")}
    return _cache[lib]


def rename_units(node, old, new):
    """Rename the unit sub-symbols '<old>_u_s' of a symbol node to '<new>_u_s' (in place)."""
    for sub in find_all(node, "symbol"):
        if sub[1].startswith(old + "_"):
            sub[1] = Str(new + sub[1][len(old):])


def set_property(node, name, value, hide=True):
    """Set (or create) property `name` of a library symbol node; new properties are hidden at the origin."""
    for p in find_all(node, "property"):
        if p[1] == name:
            p[2] = Str(value)
            return
    eff = ["effects", ["font", ["size", "1.27", "1.27"]]] + ([["hide", "yes"]] if hide else [])
    idx = max(i for i, x in enumerate(node) if isinstance(x, list) and x[0] == "property") + 1
    node.insert(idx, ["property", Str(name), Str(value), ["at", "0", "0", "0"], eff])


def stock_symbol(lib, sname, name=None):
    """Flattened copy of the symbol `sname` of the stock library `lib`, renamed to `name` when it is given.

    Raises KeyError when the library has no such symbol: a new release of KiCad may have renamed it.
    """
    name = name or sname
    syms = _stock_lib(lib)
    node = copy.deepcopy(syms[sname])
    ext = find(node, "extends")
    if ext is not None:
        # Derived symbol: start from the parent (recursively flattened) and keep the child's own properties.
        parent = copy.deepcopy(syms[ext[1]])
        while find(parent, "extends") is not None:
            parent = copy.deepcopy(syms[find(parent, "extends")[1]])
        rename_units(parent, parent[1], sname)
        props = find_all(node, "property")
        body = [x for x in parent if not (isinstance(x, list) and x[0] == "property")]
        # Insert the child's properties where the parent's were (after the flags, before the units).
        first_unit = next(i for i, x in enumerate(body) if isinstance(x, list) and x[0] == "symbol")
        node = body[:first_unit] + props + body[first_unit:]
        node[1] = Str(sname)
    rename_units(node, sname, name)
    node[1] = Str(name)
    return node


# ----------------------------------------------------------------------------------------------- drawn symbols
def font():
    """Size of every text of a symbol, 1.27 mm as in KiCad."""
    return ["effects", ["font", ["size", "1.27", "1.27"]]]


def prop(name, value, x=0.0, y=0.0, hide=False):
    """Property of a symbol: a name and its value, at (x, y)."""
    eff = font() + ([["hide", "yes"]] if hide else [])
    return ["property", Str(name), Str(value), ["at", f"{x:g}", f"{y:g}", "0"], eff]


def pin(num, name, x, y, ang, length=2.54, etype="passive", hidden=False):
    """Pin whose connection point is (x, y); `ang` points from that point into the body (KiCad convention)."""
    n = ["pin", etype, "line", ["at", f"{x:g}", f"{y:g}", str(ang)], ["length", f"{length:g}"]]
    if hidden:
        n.append(["hide", "yes"])
    n += [["name", Str(name), font()], ["number", Str(str(num)), font()]]
    return n


def rect(x0, y0, x1, y1, fill="background", dash=False):
    """Rectangle between two corners, dashed for a part of the package that is not a body."""
    return ["rectangle", ["start", f"{x0:g}", f"{y0:g}"], ["end", f"{x1:g}", f"{y1:g}"],
            ["stroke", ["width", "0.254"], ["type", "dash" if dash else "default"]], ["fill", ["type", fill]]]


def poly(pts, fill="none"):
    """Line through the points `pts`."""
    return ["polyline", ["pts"] + [["xy", f"{x:g}", f"{y:g}"] for x, y in pts],
            ["stroke", ["width", "0.254"], ["type", "default"]], ["fill", ["type", fill]]]


def text(s, x, y):
    """Text drawn in the body of a symbol."""
    return ["text", Str(s), ["at", f"{x:g}", f"{y:g}", "0"], font()]


def symbol(name, ref, desc, units, footprint="", datasheet="", pin_names=True, in_bom=True, power=False,
            value=None):
    """Assemble a library symbol node.  `units` = list of (graphics, pins) per unit, plus optional common graphics
    given as unit 0 when the list starts with ('common', graphics)."""
    node = ["symbol", Str(name)]
    if power:
        node.append(["power", "global"])
    if not pin_names:
        node += [["pin_numbers", ["hide", "yes"]], ["pin_names", ["offset", "0"], ["hide", "yes"]]]
    else:
        node.append(["pin_names", ["offset", "0.508"]])
    node += [["exclude_from_sim", "no"], ["in_bom", "yes" if in_bom else "no"], ["on_board", "no" if power else "yes"]]
    node += [prop("Reference", ref, 0, 2.54, hide=power), prop("Value", value or name, 0, -2.54),
             prop("Footprint", footprint, hide=True), prop("Datasheet", datasheet, hide=True),
             prop("Description", desc, hide=True)]
    start = 1
    if units and units[0][0] == "common":
        node.append(["symbol", Str(f"{name}_0_1")] + units[0][1])
        units = units[1:]
    for i, (gfx, pins) in enumerate(units, start=start):
        node.append(["symbol", Str(f"{name}_{i}_1")] + gfx + pins)
    node.append(["embedded_fonts", "no"])
    return node


def block(name, desc, half_width, top, bottom, pins, ref="U", graphics=()):
    """Rectangular symbol with the pins where the board wants them: by function, and not in the order of the package.

    Dimensions and pin positions are in grid cells, y down as on the sheet.  `pins` is a list of
    (number, name, x, y, electrical type); a pin at (0, 0) is hidden: it exists in the package only.
    The side of a pin is found from its position.
    """
    # Distances in cells and not in millimetres: a pin off the grid cannot be written by mistake.
    drawn = []
    for number, label, x, y, etype in pins:
        # KiCad angles point from the connection point into the body.
        angle = 0 if x < -half_width else 180 if x > half_width else 270 if y < top else 90
        drawn.append(pin(number, label, x * 1.27, -y * 1.27, angle, etype=etype,
                          hidden=(x, y) == (0, 0)))
    body = rect(-half_width * 1.27, -top * 1.27, half_width * 1.27, -bottom * 1.27)
    return symbol(name, ref, desc, [([body, *graphics], drawn)])


# ----------------------------------------------------------------------------------------------- library
class Library:
    """Library of symbols of one project."""

    def __init__(self, name, stock, rails=(), drawn=()):
        """name: the project; KiCad writes it in front of each symbol.

        stock: {name in the project: (stock library, stock symbol)}.  rails: supplies without a stock symbol; the net
        takes the name of the symbol.  They are drawn like "+5V", or like the symbol given by `{rail: stock symbol}`: a board with several
        grounds draws them like "GND".  drawn: nodes made with `block` or `symbol`.
        """
        self.name, self.stock, self.drawn = name, dict(stock), list(drawn)
        self.rails = dict(rails) if isinstance(rails, dict) else dict.fromkeys(rails, "+5V")

    def symbols(self):
        """Every symbol as {name: node}, sorted by name."""
        out = {name: stock_symbol(*source, name) for name, source in self.stock.items()}
        # The symbols of the project last: one with the name of a stock symbol replaces it.
        out.update({name: rail(name, model) for name, model in self.rails.items()})
        out.update({node[1]: node for node in self.drawn})
        return dict(sorted(out.items()))

    def text(self):
        """Full text of the library.  The symbols are sorted, so that two builds give the same file."""
        root = ["kicad_symbol_lib", ["version", "20251024"], ["generator", Str(f"{self.name}_build")],
                ["generator_version", Str("1.0")]] + list(self.symbols().values())
        return dump(root) + "\n"


def rail(name, model="+5V"):
    """Supply symbol drawn like `model`, a symbol of the library "power" of KiCad."""
    node = stock_symbol("power", model, name)
    # In KiCad the name of the net is the value of the symbol.  The name of the pin is set too, for older readers.
    set_property(node, "Value", name)
    set_property(node, "Description", f"Power symbol creates a global label with name \"{name}\"")
    for sub in find_all(node, "symbol"):
        for one in find_all(sub, "pin"):
            find(one, "name")[1] = Str(name)
    return node


# ----------------------------------------------------------------------------------------------- geometry
def geometry(node):
    """Per-unit geometry of a library symbol node.

    Returns {unit: {"pins": {number: (x, y, angle, name, etype, hidden)}, "bbox": (x0, y0, x1, y1)}} in symbol
    space (mm, y up).  Unit 0 graphics (common to all units) are merged into every unit's bounding box.  The bbox
    covers the drawing only (not the pin lines), because wires legitimately run up to the pin ends.
    """
    units, common, common_pins = {}, [], {}
    name = node[1]
    for sub in find_all(node, "symbol"):
        tail = sub[1][len(name) + 1:].split("_")
        unit, style = int(tail[0]), int(tail[1])
        if style not in (0, 1):
            continue          # De Morgan alternate body: not used on this board
        pts, pins = [], {}
        for g in sub[2:]:
            if not isinstance(g, list):
                continue
            if g[0] == "pin":
                at = find(g, "at")
                pins[str(find(g, "number")[1])] = (float(at[1]), float(at[2]), int(float(at[3])), str(find(g, "name")[1]),
                                                   g[1], find(g, "hide") is not None)
            elif g[0] in ("rectangle",):
                pts += [(float(find(g, "start")[1]), float(find(g, "start")[2])), (float(find(g, "end")[1]), float(find(g, "end")[2]))]
            elif g[0] in ("polyline", "bezier"):
                pts += [(float(p[1]), float(p[2])) for p in find(g, "pts")[1:]]
            elif g[0] == "circle":
                c, r = find(g, "center"), float(find(g, "radius")[1])
                pts += [(float(c[1]) - r, float(c[2]) - r), (float(c[1]) + r, float(c[2]) + r)]
            elif g[0] == "arc":
                pts += [(float(find(g, k)[1]), float(find(g, k)[2])) for k in ("start", "mid", "end")]
        if unit == 0:
            common += pts
            common_pins.update(pins)
            continue
        u = units.setdefault(unit, {"pins": {}, "pts": []})
        u["pins"].update(pins)
        u["pts"] += pts
    out = {}
    for unit, u in units.items():
        pts = u["pts"] + common
        if not pts:   # pin-only units (e.g. power symbol drawing in unit 0 only)
            pts = [(p[0], p[1]) for p in u["pins"].values()]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        out[unit] = {"pins": u["pins"], "bbox": (min(xs), min(ys), max(xs), max(ys))}
    if not out and common:
        xs, ys = [p[0] for p in common], [p[1] for p in common]
        out[1] = {"pins": {}, "bbox": (min(xs), min(ys), max(xs), max(ys))}
    for u in out.values():
        # The arrows of a LED go past its pin, on the side.  They would close the way of its wire for the router.
        ends = [(p[0], p[1]) for p in u["pins"].values()]
        if len(ends) == 2 and ends[0][1] == ends[1][1]:
            x0, y0, x1, y1 = u["bbox"]
            low, high = sorted(p[0] for p in ends)
            u["bbox"] = (max(x0, low + 1.27), y0, min(x1, high - 1.27), y1)
    for u in out.values():          # pins drawn in unit 0 belong to every unit (e.g. PWR_FLAG)
        u["pins"].update(common_pins)
    return out

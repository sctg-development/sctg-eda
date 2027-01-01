# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Compares the legs drawn in the data sheets with the pads of a board, by POSITION and never by pin number.

    python3 -m sctg_eda.pinouts <board.kicad_pcb> <table.py>          with the Python of KiCad

Why: two makers can number the same package in opposite directions (BCX56 of Nexperia and JSCJ, BSS84 of ROHM).  A net list test
compares numbers, so it stays green while the part is soldered with two legs exchanged.  Here every leg is a point in millimetres read
on the maker's drawing; the pad found under that point must carry the right net.

The table is a Python file that defines:
    PINOUTS = {"Q1 Q2": (code, legs, nets)}   the references share one part; `nets` follows the order of `legs`
    EXEMPT  = {"JP1": "reason"}               parts with no orientation, or checked by another test
`code` is the number of the ordered part: a new code means a new drawing to read.  `legs` often comes from `lands`.  `nets` may be a
dictionary, one list for each reference.  A net is written as its name without the sheet path, as a partner pad "R1.2" when KiCad
named the net itself, or as None for a leg left open on purpose.

A leg on the wrong net is a problem, as well as a leg without a pad, and an oriented part in neither list.  The program also reverses
every entry and requires a failure: a test that cannot fail proves nothing.
"""
import re
import runpy
import sys

import pcbnew

# References whose orientation matters.  Resistors, plain capacitors, inductors, fuses and test points can be turned.
ORIENTED = re.compile(r"^(D|DLI|DLO|Q|U|K|J|JP|X|SW|RV)\d+$")
PARTNER = re.compile(r"^[A-Z]+\d+\.\w+$")


def short(net):
    """Return a net name without its sheet path ("/Power supply/REV_G" -> "REV_G")."""
    return net.rsplit("/", 1)[-1] if net.startswith("/") else net


def read_board(path):
    """Return ({ref: footprint}, {"REF.PAD": net}) of a board file."""
    parts, by_pad = {}, {}
    for fp in pcbnew.LoadBoard(path).GetFootprints():
        parts[fp.GetReference()] = fp
        for pad in fp.Pads():
            if pad.GetNumber():
                by_pad[f"{fp.GetReference()}.{pad.GetNumber()}"] = pad.GetNetname()
    return parts, by_pad


def nets_under(fp, x, y):
    """Return the set of nets of the pads of `fp` that contain the point (x, y).

    The point is in the frame of the footprint seen from above (mm, y downwards), so the place and the rotation of
    the part on the board do not matter.  Pads without a number (paste openings, locating holes) are ignored.
    """
    found = set()
    for pad in fp.Pads():
        pos, size = pad.GetFPRelativePosition(), pad.GetSize()
        # The bounding rectangle is enough: the drawings give the centre of a foot, not its corners.
        dx, dy = abs(pcbnew.ToMM(pos.x) - x), abs(pcbnew.ToMM(pos.y) - y)
        if pad.GetNumber() and dx <= pcbnew.ToMM(size.x) / 2 and dy <= pcbnew.ToMM(size.y) / 2:
            found.add(pad.GetNetname())
    return found


def errors(ref, legs, nets, parts, by_pad):
    """Return the list of problems of one part (empty when every leg is on its net)."""
    if ref not in parts:
        return [f"{ref}: not on the board"]
    if len(legs) != len(nets):
        return [f"{ref}: {len(legs)} legs but {len(nets)} nets in the table"]
    out = []
    for (x, y), want in zip(legs, nets):
        got = nets_under(parts[ref], x, y)
        if want is None:  # leg left open on purpose: only the presence of the pad is required
            ok = len(got) == 1 and next(iter(got)).startswith("unconnected-")
        elif PARTNER.match(want):
            ok = got == {by_pad.get(want)}
        else:
            ok = {short(n) for n in got} == {want}
        if not ok:
            out.append(f"{ref}: leg at ({x}, {y}) must be on {want}, found {sorted(got) or 'no pad'}")
    return out


def check(board, pinouts, exempt):
    """Compare the board file with its tables; return the problems, as sentences, and the number of parts looked at."""
    parts, by_pad = read_board(board)
    fails, seen, blind = [], set(), []
    for refs, (_code, legs, nets) in pinouts.items():
        for ref in refs.split():
            # Parts used several times have one list of nets each, in a dictionary keyed by reference.
            names = nets[ref] if isinstance(nets, dict) else nets
            seen.add(ref)
            problems = errors(ref, legs, names, parts, by_pad)
            fails += problems
            # Only asked for a good part: one that stands the wrong way round passes this trial, and its own problems are already said.
            if not problems and not errors(ref, legs, names[::-1], parts, by_pad):
                blind.append(ref)
    fails += [f"{r}: the reversed part is not detected" for r in blind]
    for ref in sorted(parts):
        if ORIENTED.match(ref) and ref not in seen and ref not in exempt:
            fails.append(f"{ref}: in neither PINOUTS nor EXEMPT")
    return fails, len(seen)


def main():
    """Read the command line, print the problems of one board, and return the exit code: 1 for a problem, 2 for a wrong command."""
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    data = runpy.run_path(sys.argv[2])
    fails, count = check(sys.argv[1], data["PINOUTS"], data["EXEMPT"])
    for fail in fails:
        print("FAIL", fail)
    print(f"pinouts by position: {count} parts checked, {len(data['EXEMPT'])} exempt -> {'FAIL' if fails else 'PASS'}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Simple 3D models of the packages that KiCad does not have, for the pictures of a board.

    packages.write("kicad/my_board.3dshapes", {"TS-1187A": packages.ts1187a()})

They have the dimensions of the data sheets, and show where a part stands and how high it is.  They are not made to be cut or moulded.
VRML and not STEP, because it is a text that this short program can write, with its colours, without a CAD program.
"""
import math
import os

UNIT = 2.54                                         # KiCad reads a VRML length as tenths of an inch
# Red, green, blue, from 0 to 1.
PLASTIC, TIN, STEEL, MARK = (0.09, 0.09, 0.1), (0.78, 0.78, 0.76), (0.7, 0.71, 0.72), (0.6, 0.6, 0.6)
BRASS = (0.8, 0.65, 0.35)


def prism(corners, low, high, colour):
    """A solid with a flat base: `corners` in millimetres, counterclockwise seen from above, y upwards."""
    count = len(corners)
    points = [f"{x / UNIT:.5f} {y / UNIT:.5f} {z / UNIT:.5f}" for z in (low, high) for x, y in corners]
    # Seen from outside, each face turns counterclockwise: otherwise it is lit from the wrong side.
    faces = [list(range(count - 1, -1, -1)), list(range(count, 2 * count))]
    faces += [[i, (i + 1) % count, (i + 1) % count + count, i + count] for i in range(count)]
    red, green, blue = colour
    return (f"Shape {{ appearance Appearance {{ material Material {{ diffuseColor {red} {green} {blue} specularColor 0.2 0.2 0.2 "
            f"shininess 0.3 }} }} geometry IndexedFaceSet {{ creaseAngle 0.5 coord Coordinate {{ point [ {', '.join(points)} ] }} "
            f"coordIndex [ {' '.join(' '.join(map(str, face)) + ' -1' for face in faces)} ] }} }}")


def block(x, y, wide, deep, low, high, colour, cut=0.0):
    """A box around the middle (x, y); `cut` removes its four upright corners."""
    a, b = wide / 2, deep / 2
    if not cut:
        return prism([(x - a, y - b), (x + a, y - b), (x + a, y + b), (x - a, y + b)], low, high, colour)
    around = [(cut - a, -b), (a - cut, -b), (a, cut - b), (a, b - cut), (a - cut, b), (cut - a, b), (-a, b - cut), (-a, cut - b)]
    return prism([(x + dx, y + dy) for dx, dy in around], low, high, colour)


def disc(x, y, radius, low, high, colour):
    """A cylinder, drawn with 32 sides."""
    return prism([(x + radius * math.cos(i * math.pi / 16), y + radius * math.sin(i * math.pi / 16)) for i in range(32)], low, high, colour)


def rp2350b():
    """RP2350B, QFN-80, data sheet page 1329: 10 x 10 x 0.85 mm, 80 leads of 0.2 x 0.4 mm at 0.4 mm, heat pad of 3.4 mm."""
    parts = [block(0, 0, 10, 10, 0.02, 0.85, PLASTIC), block(0, 0, 3.4, 3.4, 0, 0.03, TIN)]
    for i in range(20):
        along = (i - 9.5) * 0.4
        # The leads pass the body by 0.01 mm: at the same place, two colours would flicker in the picture.
        for side in (-1, 1):
            parts.append(block(side * 4.81, along, 0.4, 0.2, 0, 0.203, TIN))
            parts.append(block(along, side * 4.81, 0.2, 0.4, 0, 0.203, TIN))
    # Pin 1 is at the upper left, where the maker prints its mark.
    return [*parts, disc(-3.9, 3.9, 0.35, 0.85, 0.86, MARK)]


def ts1187a():
    """TS-1187A-B-A-B, single page: 5.1 mm wide, 6.5 mm with its legs, body of 1.2 mm, 1.5 mm with the brass button of 2 mm."""
    legs = [block(x, y, 1.0, 0.5, 0, 0.3, TIN) for x in (-2.75, 2.75) for y in (-1.85, 1.85)]
    return [*legs, block(0, 0, 5.1, 5.1, 0.02, 1.2, STEEL, cut=0.9), disc(0, 0, 1.0, 1.2, 1.5, BRASS)]


def write(folder, models):
    """Writes one `.wrl` file for each entry of `models`, `{name: list of shapes}`, in `folder`, created if needed."""
    os.makedirs(folder, exist_ok=True)
    for name, shapes in models.items():
        with open(os.path.join(folder, f"{name}.wrl"), "w", encoding="utf-8") as file:
            file.write("#VRML V2.0 utf8\n" + "\n".join(shapes) + "\n")

# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Places of the legs of the usual packages, read on the makers' drawings, for the tables of `pinouts`.

Every function gives points in millimetres in the frame of the KiCad footprint: seen from ABOVE, y downwards, the side of leg 1 on the
left.  A drawing with the legs at the bottom is turned a quarter clockwise, so its legs from left to right become the left column from
top to bottom.  A drawing marked "bottom view" must be mirrored first.
Points are the centres of the soldered feet, not the centres of the pads: this also checks the land pattern.
"""


def dual(count, pitch, x):
    """Two-row package: left column downwards, then right column upwards (the order of the usual numbering)."""
    rows = count // 2
    ys = [round((i - (rows - 1) / 2) * pitch, 3) for i in range(rows)]
    return [(-x, y) for y in ys] + [(x, y) for y in reversed(ys)]


def two(x):
    """Diode or LED: the marked end (cathode band, green corner) on the left, then the other end."""
    return [(-x, 0), (x, 0)]


# Foot centre = half of the overall width of the drawing minus half of the foot.
SOT23 = [(-1.0, -0.95), (-1.0, 0.95), (1.0, 0)]  # legs down: left, right, then the single leg on the other side
SOT23_6 = dual(6, 0.95, 1.2)
SOT23_5 = SOT23_6[:4] + SOT23_6[5:]  # no leg in the middle of the right column
SC70_6 = dual(6, 0.65, 0.9)
SC70_5 = SC70_6[:4] + SC70_6[5:]
SOT223 = [(-3.2, -2.3), (-3.2, 0), (-3.2, 2.3), (3.2, 0)]  # the tab is the last point
DPAK = [(-5.0, -2.28), (-5.0, 2.28), (2.5, 0)]  # the short middle leg is not soldered; the tab is the last point
SOIC8, SOIC16, SOIC16W = dual(8, 1.27, 2.7), dual(16, 1.27, 2.7), dual(16, 1.27, 4.8)
MSOP10, TSSOP20 = dual(10, 0.5, 2.2), dual(20, 0.65, 2.9)
SMA, SMB, SOD123F, SOD123, LED0603 = two(2.2), two(2.3), two(1.5), two(1.6), two(0.65)

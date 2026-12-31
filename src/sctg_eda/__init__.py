# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Write, draw and check a KiCad 10 schematic, then prepare and finish its board, from Python scripts.

`project` writes the files and calls KiCad; `schematic` places the parts and draws the wires with `grid_router`; `symbols` and
`catalogue` give the symbols; `netlist` follows the signals; `sexp` reads and writes the files of KiCad.

For the board, with the Python of KiCad: `copper` draws tracks, vias and areas; `rp2350b` leads the pins of this processor out; `repair`
works between two runs of a router; `finish` cleans the result; `silkscreen` and `logo` place the white texts.  `export` makes the files of
a release and `packages` simple 3D models, both without that Python.
"""
__version__ = "0.3.0"

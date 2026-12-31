# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Where KiCad is on this computer: its program, its symbols and its footprints.

Three environment variables have the last word.  `KICAD10_SYMBOL_DIR` and `KICAD10_FOOTPRINT_DIR` are the names that KiCad itself
uses; `KICAD_CLI` is ours.  Without them, the usual places of macOS and Linux are tried.  They are read at each call and not when
the module is loaded, so that a program or a test can set them.
"""
import os
import shutil

_MAC = "/Applications/KiCad/KiCad.app/Contents"
_LINUX = "/usr/share/kicad"


def _folder(variable, mac, linux):
    """First folder that exists.  Raises FileNotFoundError with the name of the variable to set: a bare path would not help."""
    if variable in os.environ:
        return os.environ[variable]
    for path in (f"{_MAC}/{mac}", f"{_LINUX}/{linux}"):
        if os.path.isdir(path):
            return path
    raise FileNotFoundError(f"KiCad 10 not found: set {variable}")


def symbol_folder():
    """Folder of the stock `.kicad_sym` files."""
    return _folder("KICAD10_SYMBOL_DIR", "SharedSupport/symbols", "symbols")


def footprint_folder():
    """Folder of the stock `.pretty` folders."""
    return _folder("KICAD10_FOOTPRINT_DIR", "SharedSupport/footprints", "footprints")


def command():
    """Path of `kicad-cli`.  Raises FileNotFoundError when there is none."""
    path = os.environ.get("KICAD_CLI") or shutil.which("kicad-cli") or f"{_MAC}/MacOS/kicad-cli"
    if not os.path.exists(path):
        raise FileNotFoundError("kicad-cli not found: set KICAD_CLI")
    return path

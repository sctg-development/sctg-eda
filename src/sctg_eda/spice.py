# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Runs ngspice circuits from Python, with the simulator that KiCad contains: nothing else to install.

    board = Board("kicad/my_board.net")
    time, out = run([f"Vin {board.net('R1.1')} 0 5", board.passives("R1 C1")], "tran 1u 10m uic", "time", board.net("C1.1"))

The passive parts come from the net list of the board, so a simulation follows the schematic: when somebody changes a resistor, the
next run uses the new value.  Only what a net list cannot describe is written by hand: the sources, and the behaviour of the
integrated circuits.

A simulation is worth what its models are worth.  Calculate each result by hand first, even roughly, and compare: this program only
refuses what it can see, a circuit that ngspice rejects, a result that is missing, and a run that stops before its end.

The simulator keeps global variables: there is one for each process.  Several circuits at the same time need `multiprocessing`.
"""
import ctypes
import ctypes.util
import functools
import glob
import os
import re

import numpy as np

from .sexp import find, find_all, parse

_MAC = "/Applications/KiCad/KiCad.app/Contents"
_FACTOR = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "r": 1.0, "k": 1e3, "M": 1e6}
# ngspice reads "1M" as a thousandth, and "1meg" as a million: its own table, for the times of an analysis.
_SECONDS = {"": 1.0, "s": 1.0, "m": 1e-3, "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}


class _Complex(ctypes.Structure):
    """Complex number of ngspice."""

    _fields_ = [("re", ctypes.c_double), ("im", ctypes.c_double)]


class _Vector(ctypes.Structure):
    """`vector_info` of sharedspice.h: one result."""

    _fields_ = [("name", ctypes.c_char_p), ("type", ctypes.c_int), ("flags", ctypes.c_short), ("real", ctypes.POINTER(ctypes.c_double)),
                ("cplx", ctypes.POINTER(_Complex)), ("length", ctypes.c_int)]


# What the simulator said since the last circuit.  A failure shows the end of it.
_messages = []


def _place():
    """Path or name of the library.  Raises FileNotFoundError with the variable to set."""
    if "NGSPICE_LIBRARY" in os.environ:
        return os.environ["NGSPICE_LIBRARY"]
    inside = f"{os.environ.get('KICAD_APP', _MAC)}/Frameworks/libngspice.0.dylib"
    found = inside if os.path.exists(inside) else ctypes.util.find_library("ngspice")
    if not found:
        raise FileNotFoundError("ngspice not found: set NGSPICE_LIBRARY to the path of its shared library")
    return found


@functools.lru_cache(maxsize=None)
def _library():
    """Loads the simulator, once: a second start in the same process would find its global variables in an unknown state."""
    library = ctypes.CDLL(_place())
    library.ngGet_Vec_Info.restype = ctypes.POINTER(_Vector)
    number, text, flag, pointer = ctypes.c_int, ctypes.c_char_p, ctypes.c_bool, ctypes.c_void_p

    def listen(line, _number, _user):
        """Keeps one line of the simulator."""
        _messages.append(line.decode(errors="replace"))
        return 0

    # Text, state, exit, data, first data, thread: the order of sharedspice.h.  Only the first one is used.
    calls = (ctypes.CFUNCTYPE(number, text, number, pointer)(listen),
             ctypes.CFUNCTYPE(number, text, number, pointer)(lambda *_: 0),
             ctypes.CFUNCTYPE(number, number, flag, flag, number, pointer)(lambda *_: 0),
             ctypes.CFUNCTYPE(number, pointer, number, number, pointer)(lambda *_: 0),
             ctypes.CFUNCTYPE(number, pointer, number, pointer)(lambda *_: 0),
             ctypes.CFUNCTYPE(number, flag, number, pointer)(lambda *_: 0))
    # Python would free these functions while the library still holds their address, and the program would crash.
    library.calls = calls
    library.ngSpice_Init(*calls, None)
    return library


def command(words):
    """Gives one command to the simulator, such as `set ngbehavior=ltpsa` for the models written for LTspice and PSpice.

    A setting stays until the end of the process, for every circuit that follows.  Returns False when ngspice refuses it.
    """
    return _library().ngSpice_Command(words.encode()) == 0


def load_code_models(folder=None):
    """Loads the extensions of ngspice, which some models of the makers need: `POLY` sources for instance.  Returns how many."""
    places = [folder] if folder else [f"{os.environ.get('KICAD_APP', _MAC)}/PlugIns/sim/ngspice", "/usr/lib/*/ngspice", "/usr/lib/ngspice"]
    files = [path for place in places for path in sorted(glob.glob(f"{place}/*.cm"))]
    for path in files:
        command(f"codemodel {path}")
    return len(files)


def _failure(reason):
    """Error with the last messages of ngspice: its return code alone says nothing."""
    return RuntimeError(reason + "\n" + "\n".join(_messages[-15:]))


def _end(analysis, lines):
    """Last time asked by a transient analysis, in seconds, from the command or from the `.tran` line of the circuit; None without one."""
    for line in (analysis, *lines):
        words = line.lower().split()
        if words and words[0] in ("tran", ".tran"):
            value, unit = re.match(r"([\d.]+(?:e[-+]?\d+)?)([a-z]*)", words[2]).groups()
            return float(value) * _SECONDS[unit[:1]]
    return None


def _result(name):
    """One result as a numpy array, complex for an `ac` analysis."""
    found = _library().ngGet_Vec_Info(name.encode())
    if not found or not found.contents.length:
        raise _failure(f"no result {name}")
    vector = found.contents
    # Copied: the next run frees the memory of this one.
    if vector.cplx:
        raw = np.ctypeslib.as_array(ctypes.cast(vector.cplx, ctypes.POINTER(ctypes.c_double)), (vector.length, 2))
        return raw[:, 0] + 1j * raw[:, 1]
    return np.array(np.ctypeslib.as_array(vector.real, (vector.length,)))


def run(circuit, analysis, *names):
    """Simulates a circuit and returns one numpy array for each name of `names`.

    circuit: lines of ngspice, as one text or a list of texts, without `.end`.  analysis: `op`, `ac dec 10 1 1meg`, `tran 1u 10m uic`,
    or `run` when the circuit holds its own analysis.  names: `time`, `frequency`, a node, or a current such as `vin#branch`.

    Raises RuntimeError with the last messages of ngspice when something fails: an incomplete result looks like a good one on a graph.
    """
    lines = "\n".join([circuit] if isinstance(circuit, str) else circuit).strip().splitlines()
    library = _library()
    # Nothing may stay from the former circuit: a missing node would then answer with its old result.
    command("destroy all")
    command("remcirc")
    _messages.clear()
    # The first line is a title for ngspice: without it, the first part would be ignored.
    text = ["* " + analysis, *lines, ".end"]
    if library.ngSpice_Circ((ctypes.c_char_p * (len(text) + 1))(*[line.encode() for line in text], None)):
        raise _failure("circuit refused")
    if not command(analysis):
        raise _failure("analysis refused")
    results = [_result(name) for name in names]
    end = _end(analysis, lines)
    # ngspice can give up in the middle and still report a success.  A normal run never ends exactly at the time asked, hence 0.1 %.
    if end and _result("time")[-1] < 0.999 * end:
        raise _failure(f"stopped at {_result('time')[-1]:.4g} s instead of {end:.4g} s")
    return results


def value(text):
    """Value of a passive part, in ohms, farads or henries: `5,6k`, `0R1 3W`, `4k7` and `100nF` are understood.

    Returns None when the text does not start with a number.  `K` is accepted for kilo, but `M` and `m` are different, as everywhere.
    """
    text = text.strip().replace(",", ".").replace("K", "k").replace("R", "r")
    found = re.match(r"(\d*\.?\d+)\s*([pnuµmrkM]?)(\d*)", text)
    if not found:
        return None
    whole, unit, decimals = found.groups()
    # "4k7" and "0r1": the letter takes the place of the decimal point.
    if unit and decimals and "." not in whole:
        whole = f"{whole}.{decimals}"
    return float(whole) * _FACTOR.get(unit, 1.0)


class Board:
    """Values and nets of a board, from the net list that KiCad exported (`kicad-cli sch export netlist --format kicadsexpr`)."""

    def __init__(self, path, ground="GND"):
        """path: the `.net` file.  ground: net that becomes the node 0, the reference of ngspice."""
        with open(path, encoding="utf-8") as file:
            root = parse(file.read())
        self.ground = ground
        self.values = {find(part, "ref")[1]: find(part, "value")[1] for part in find_all(find(root, "components"), "comp")}
        self.pins = {}
        for net in find_all(find(root, "nets"), "net"):
            for node in find_all(net, "node"):
                self.pins.setdefault(find(node, "ref")[1], {})[find(node, "pin")[1]] = find(net, "name")[1]
        # Two nets with the same name would be joined without any message: `Net-(U56-+)` and `Net-(U56--)` for instance.
        nets = {name for pins in self.pins.values() for name in pins.values()}
        if len({self._name(name) for name in nets}) != len(nets):
            raise ValueError("two nets get the same name in ngspice")

    def _name(self, net):
        """Name of a net with the characters that ngspice accepts."""
        return "0" if net == self.ground else re.sub(r"[^a-z0-9]", "_", net.lower().replace("+", "plus"))

    def net(self, pin):
        """Net of a pin such as `U57.3`, in a form that ngspice accepts.  Raises KeyError for an unknown pin."""
        ref, number = pin.split(".")
        return self._name(self.pins[ref][number])

    def value(self, ref):
        """Value of a passive part, in ohms, farads or henries.  Raises ValueError when its text does not start with a number."""
        found = value(self.values[ref])
        if found is None:
            raise ValueError(f"{ref}: no value in {self.values[ref]!r}")
        return found

    def passives(self, refs, **changed):
        """Lines for the resistors, capacitors and inductors `refs`, separated by spaces.

        `changed` replaces values, to try another one or a tolerance: `passives("R1 C1", R1=990)`.
        """
        lines = []
        for ref in refs.split():
            # Nine digits: with the usual six, a choke of 330.0015 uH becomes another one, and two close runs become equal.
            lines.append(f"{ref} {self.net(ref + '.1')} {self.net(ref + '.2')} {changed.get(ref, self.value(ref)):.9g}")
        return "\n".join(lines)


def cross(time, signal, level, rising=True, after=0.0):
    """First time when `signal` passes `level` after `after`; None when it never does."""
    above = signal > level if rising else signal < level
    index = np.flatnonzero(above & (time > after))
    return time[index[0]] if len(index) else None

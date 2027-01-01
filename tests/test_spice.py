# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Tests of the simulation.  Each circuit has a result that a person can calculate, and each fault is made on purpose.

They need the ngspice that comes with KiCad; in the workflow its absence is a failure.
"""
import math
import os

import numpy as np
import pytest

from sctg_eda import spice


def found():
    """True when the simulator is on this computer."""
    try:
        return bool(spice._library())
    except (FileNotFoundError, OSError):
        return False


needs_ngspice = pytest.mark.skipif(not found() and "SCTG_EDA_NEEDS_KICAD" not in os.environ, reason="ngspice is not installed")

# The smallest net list with everything that matters: two passive parts, a part without a value, a name with a sign, a ground.
# A resistor and a capacitor, as KiCad writes them.
NETS = '''(export (version "E")
  (components (comp (ref "R1") (value "1k")) (comp (ref "C1") (value "1uF 16V")) (comp (ref "J1") (value "Input")))
  (nets (net (code "1") (name "/+IN") (node (ref "J1") (pin "1")) (node (ref "R1") (pin "1")))
    (net (code "2") (name "/OUT") (node (ref "R1") (pin "2")) (node (ref "C1") (pin "1")))
    (net (code "3") (name "GND") (node (ref "C1") (pin "2")) (node (ref "J1") (pin "2")))))'''


# The reader of the net list needs no simulator: its tests run on every computer.
@pytest.fixture
def board(tmp_path):
    """Board of the net list above."""
    file = tmp_path / "small.net"
    file.write_text(NETS, encoding="utf-8")
    return spice.Board(file)


def test_values_of_the_parts():
    """The writings met on real boards.  A capital M is a million, a small one a thousandth."""
    for text, wanted in (("5,6k", 5600), ("0R1 3W", 0.1), ("4k7", 4700), ("100nF", 1e-7), ("1M", 1e6), ("1m", 1e-3), ("10K 1%", 1e4), ("47", 47)):
        assert math.isclose(spice.value(text), wanted)
    assert spice.value("LM317") is None


def test_board_follows_its_net_list(board):
    """Names that ngspice accepts, the ground as node 0, and a value that a trial may replace."""
    assert board.net("J1.1") == "_plusin" and board.net("C1.2") == "0"
    assert board.passives("R1 C1", R1=990) == "R1 _plusin _out 990\nC1 _out 0 1e-06"
    with pytest.raises(ValueError, match="J1"):
        board.value("J1")
    with pytest.raises(KeyError):
        board.net("R1.3")


def test_two_nets_with_one_name_are_refused(tmp_path):
    """`A-` and `A_` both become `a_`: the simulator would join them without a word."""
    file = tmp_path / "twins.net"
    file.write_text(NETS.replace("/+IN", "A-").replace("/OUT", "A_"), encoding="utf-8")
    with pytest.raises(ValueError, match="same name"):
        spice.Board(file)


@needs_ngspice
def test_charge_of_a_capacitor(board):
    """After one time constant, R x C = 1 ms, the capacitor is at 63.2 % of the supply."""
    # `uic` starts with an empty capacitor; without it ngspice first looks for the final state and nothing moves.
    time, out = spice.run([f"Vin {board.net('R1.1')} 0 5", board.passives("R1 C1")], "tran 1u 5m uic", "time", board.net("C1.1"))
    assert math.isclose(np.interp(1e-3, time, out), 5 * (1 - math.exp(-1)), rel_tol=2e-3)
    assert math.isclose(spice.cross(time, out, 2.5), 1e-3 * math.log(2), rel_tol=5e-3)
    assert spice.cross(time, out, 6) is None


@needs_ngspice
def test_filter_at_its_corner(board):
    """At 1 / (2 pi R C) the signal is divided by the square root of two and late by 45 degrees: the results are complex."""
    corner = 1 / (2 * math.pi * 1e-3)
    out, = spice.run([f"Vin {board.net('R1.1')} 0 dc 0 ac 1", board.passives("R1 C1")], f"ac lin 1 {corner} {corner}", board.net("C1.1"))
    assert abs(out[0] - (0.5 - 0.5j)) < 1e-6


@needs_ngspice
def test_analysis_written_in_the_circuit():
    """`run` with a `.tran` line gives the same protection as the command."""
    time, = spice.run("V1 a 0 1\nR1 a 0 1k\n.tran 1u 1m", "run", "time")
    assert time[-1] >= 0.999e-3


@needs_ngspice
def test_failures_are_not_silent():
    """A wrong line, a node that does not exist, and one that only existed in the former circuit."""
    # The old circuit really has this node, so only the cleaning between two runs can make it unknown.
    spice.run("V1 old 0 1\nR1 old 0 1k", "op", "old")
    for circuit, name in (("V1 a 0 1\nR1 a 0 1k", "old"), ("V1 a 0 1\nR1 a 0 1k", "b"), ("V1 a 0 1\nX1 a 0 unknown_part", "a")):
        with pytest.raises(RuntimeError):
            spice.run(circuit, "op", name)


@needs_ngspice
def test_run_that_stops_early_is_refused(monkeypatch):
    """Half a run must not pass for a whole one, even when ngspice reports a success."""
    # The end asked is made later than the real one.  A circuit that fails on purpose today may converge in the next ngspice.
    monkeypatch.setattr(spice, "_end", lambda *_: 2e-3)
    with pytest.raises(RuntimeError, match="stopped at"):
        spice.run("V1 a 0 1\nR1 a 0 1k", "tran 1u 1m", "time")


def test_end_of_an_analysis():
    """The units of ngspice, where `m` is a thousandth."""
    assert [spice._end(text, []) for text in ("tran 1u 250m", "tran 0.2u 3e-6 uic", "op")] == [0.25, 3e-6, None]

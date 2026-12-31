# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Follows the signals in the net list that KiCad read from the drawing, from end to end.

The check of KiCad only sees electrical types: it accepts D+ and D- exchanged.  Here the board writes the wanted circuit a second
time, from the data sheets, in terms of functions and not of drawing: `{function: pins that must be on one net}`.  Then `check` spoils
the net list and requires a complaint each time: a check that never complains proves nothing.

This does not replace a person with the data sheets: whoever wrote both files may have read the same page wrongly.
"""
import re

from .symbols import geometry, stock_symbol


def read(path):
    """`{pin: net}` from a KiCad net list, a pin being written "U301.12"."""
    with open(path, encoding="utf-8") as file:
        text = file.read()
    nets = {}
    # One block per net.  The names are only used in the messages: the check compares pins, never names, because a wrong wire
    # can carry the right name.
    for block in re.split(r"\(net\s", text)[1:]:
        name = re.search(r'\(name "([^"]*)"', block).group(1).lstrip("/")
        for ref, pin in re.findall(r'\(ref "([^"]+)"\)\s*\(pin "([^"]+)"', block):
            nets[f"{ref}.{pin}"] = name
    return nets


def faults(nets, groups):
    """Sentences about the groups of pins that are cut, or joined to another one.

    groups: `{function: [pins]}`.  Two groups must never be on the same net: this is how a short circuit is found.
    """
    found, owners = [], {}
    # `owners` remembers who came first on each net: the second one is a short circuit.
    for name, pins in groups.items():
        reached = {nets.get(pin, f"nothing ({pin})") for pin in pins}
        if len(reached) > 1:
            found.append(f"{name}: cut between {', '.join(sorted(reached))}")
        for net in reached:
            if owners.setdefault(net, name) != name:
                found.append(f"{name}: joined to {owners[net]} by {net}")
    return found


def swapped(nets, one, other):
    """Copy of the net list with two pins exchanged, like a wrong pinout does."""
    copy = dict(nets)
    copy[one], copy[other] = nets[other], nets[one]
    return copy


def check(nets, groups, trials):
    """Faults of the net list, then the exchanges of `trials`, pairs of pins, that the check would not have seen."""
    missed = [f"exchange of {one} and {other} not seen" for one, other in trials if not faults(swapped(nets, one, other), groups)]
    return faults(nets, groups) + missed


def numbering_faults(library, opinions, spelling):
    """Differences between the pin names of our symbols and those of the stock symbols of KiCad.

    opinions: (our symbol, stock library, stock symbol) for each part that KiCad also has.  spelling: `{name in one place: name in the
    other one}`, for the pins that two makers write in two ways, in capitals and without spaces, bars or underscores.
    """
    drawn, found = library.symbols(), []

    def names(node):
        """`{number: plain name}` of a symbol, without the marks that KiCad draws."""
        pins = {number: pin[3] for unit in geometry(node).values() for number, pin in unit["pins"].items()}
        plain = {number: re.sub(r"[~{}_ ]", "", name).upper() for number, name in pins.items()}
        return {number: spelling.get(name, name) for number, name in plain.items()}

    for ours, stock_library, stock in opinions:
        first, second = names(drawn[ours]), names(stock_symbol(stock_library, stock))
        found += [f"{ours} pin {number}: {first.get(number)} here, {name} in KiCad" for number, name in second.items()
                  if first.get(number) != name]
    return found

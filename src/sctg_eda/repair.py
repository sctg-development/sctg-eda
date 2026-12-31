# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Tools for the time between two runs of a router: what is still open, what is wrong, and what to remove before the next trial.

    python3 -m sctg_eda.repair <areas> lock <board> <new board>                       locks every track: the next run keeps them
    python3 -m sctg_eda.repair <areas> count <rule check>                             prints "<open signals> <faults>"
    python3 -m sctg_eda.repair <areas> rip <board> <rule check> <seed> <new board>    removes tracks around the open connections
    python3 -m sctg_eda.repair <areas> keep <board> <former board> <new board>        copies the tracks of a former board for the open nets
    python3 -m sctg_eda.repair <areas> clear <board> <rule check> <new board>         removes the copied tracks that touch something else

<areas> names the nets that the copper areas complete after the router, with commas: open here is normal.  Example: GND,+3V3

Why `rip`: the router takes the nets one after the other, and the last ones may find no way left.  Starting again from nothing loses
what is good.  Removing only the tracks around an open connection, then routing the open net first, changes a small area and keeps the
rest.  Which tracks to remove is not known in advance: the seed chooses, the caller makes several trials and keeps the best.

Needs the Python of KiCad, except `count`.
"""
import collections
import json
import math
import random
import re
import sys

try:
    import pcbnew
except ImportError:
    # `count` only reads the report: it works, and is tested, without KiCad.
    pcbnew = None

# What the finish repairs, and what does not concern the copper.
HARMLESS = {"via_dangling", "track_dangling", "lib_footprint_issues", "lib_footprint_mismatch", "silk_edge_clearance",
            "silk_overlap", "silk_over_copper"}


def plain(name):
    """Name of a net as the report writes it: the board writes a slash inside a name as `{slash}`."""
    return name.replace("{slash}", "/")


def open_ends(path, areas):
    """Ends of the open signals of a rule check: `{net: [(x, y), ...]}` in millimetres, two ends for each opening.

    `areas` holds the nets left out.
    """
    # From the report of `kicad-cli pcb drc --format json`: KiCad says what is open better than a count of ours would.
    ends = collections.defaultdict(list)
    with open(path, encoding="utf-8") as file:
        report = json.load(file)
    for fault in report["unconnected_items"]:
        net = re.search(r"\[([^\]]+)\]", fault["items"][0]["description"])
        # An opening without a net name is unknown: never leave it out of the count.
        name = net[1] if net else "?"
        if name not in areas:
            ends[name].append(sorted((item["pos"]["x"], item["pos"]["y"]) for item in fault["items"]))
    # KiCad checks with several threads: without sorting, the order may change from one run to the next, and the result with it.
    return {name: [end for pair in sorted(ends[name]) for end in pair] for name in sorted(ends)}


def count(path, areas):
    """Prints the number of open signals and of copper faults."""
    with open(path, encoding="utf-8") as file:
        faults = [v["type"] for v in json.load(file)["violations"] if v["type"] not in HARMLESS]
    print(sum(len(ends) // 2 for ends in open_ends(path, areas).values()), len(faults))


def distance(spot, track):
    """Distance in millimetres from a spot to the middle line of a track, or to the middle of a via."""
    (ax, ay), (bx, by) = ((pcbnew.ToMM(p.x), pcbnew.ToMM(p.y)) for p in (track.GetStart(), track.GetEnd()))
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    along = min(1, max(0, ((spot[0] - ax) * dx + (spot[1] - ay) * dy) / length)) if length else 0
    return math.hypot(spot[0] - ax - along * dx, spot[1] - ay - along * dy)


def lock(source, target):
    """Locks every track and via."""
    board = pcbnew.LoadBoard(source)
    for track in board.GetTracks():
        # The router moves or removes only what is not locked.
        track.SetLocked(True)
    pcbnew.SaveBoard(target, board)


def gaps(board, name):
    """Two ends of each opening of a net: the nearest points of its pieces that are not joined, in millimetres.

    The report of KiCad gives points too, but it takes any item of each piece, and not the same one at each run: the repair then started
    from other places, and two runs gave two boards.
    """
    items = [t for t in board.GetTracks() if t.GetNetname() == name]
    items += [p for part in board.GetFootprints() for p in part.Pads() if p.GetNetname() == name]
    links, pieces, seen = board.GetConnectivity(), [], set()
    for item in items:
        if item.m_Uuid.AsString() in seen:
            continue
        # Everything that can be reached from this item, one contact after the other.
        piece, waiting = set(), [item]
        while waiting:
            one = waiting.pop()
            if one.m_Uuid.AsString() in seen:
                continue
            seen.add(one.m_Uuid.AsString())
            places = (one.GetPosition(),) if one.GetClass() in ("PAD", "PCB_VIA") else (one.GetStart(), one.GetEnd())
            piece.update((pcbnew.ToMM(p.x), pcbnew.ToMM(p.y)) for p in places)
            waiting += [near for near in links.GetConnectedItems(one) if near.GetNetname() == name]
        pieces.append(sorted(piece))
    ends, pieces = [], sorted(pieces)
    # Joins the nearest two pieces, then goes on with the result, as a person would draw the missing wires.
    while len(pieces) > 1:
        _, a, b, i, j = min((math.dist(a, b), a, b, i, j) for i in range(len(pieces)) for j in range(i) for a in pieces[i] for b in pieces[j])
        ends += [a, b]
        pieces[j] = sorted(pieces[j] + pieces.pop(i))
    return ends


def keep(source, former, target, areas):
    """Copies the signals of a former board that was good, for each net that is not complete yet.

    For a small change, such as one new connector: the router then draws a few wires and not three hundred, and the review of the board stays short.
    A net that is complete already comes from the rules or from the first stages: its former copper would only double it.
    """
    board, old = pcbnew.LoadBoard(source), pcbnew.LoadBoard(former)
    board.BuildConnectivity()
    nets = {str(name): net for name, net in board.GetNetsByName().items()}
    wanted = {name for name in {t.GetNetname() for t in old.GetTracks()} - areas if name in nets and gaps(board, name)}
    shape = lambda t: (t.GetClass(), t.GetLayer(), *sorted((p.x, p.y) for p in (t.GetStart(), t.GetEnd())))
    present = {shape(t) for t in board.GetTracks()}
    for track in old.GetTracks():
        if track.GetNetname() in wanted and shape(track) not in present:
            copy = track.Duplicate()
            copy.SetParent(board)
            copy.SetNet(nets[track.GetNetname()])
            copy.SetLocked(False)
            board.Add(copy)
    pcbnew.SaveBoard(target, board)
    print("nets kept:", len(wanted))


def clear(source, check, target):
    """Removes whole the unlocked nets named in a copper fault: a new part stands on their former way."""
    with open(check, encoding="utf-8") as file:
        faults = [v for v in json.load(file)["violations"] if v["type"] not in HARMLESS]
    names = {name for v in faults for item in v["items"] for name in re.findall(r"\[([^\]]+)\]", item["description"])}
    board = pcbnew.LoadBoard(source)
    # The report writes PA5/AIN5 and the board PA5{slash}AIN5: without this, such a net kept its former way through the new part.
    for track in [t for t in board.GetTracks() if not t.IsLocked() and plain(t.GetNetname()) in names]:
        board.Delete(track)
    pcbnew.SaveBoard(target, board)
    print("nets to draw again:", *sorted(names))


def rip(source, check, seed, target, areas):
    """Removes the open nets and some of their neighbours; prints the open ones on a line, the neighbours on the next one."""
    chance = random.Random(seed)
    board = pcbnew.LoadBoard(source)
    board.BuildConnectivity()
    # The report says which nets are open, the board says where.
    open_nets = open_ends(check, areas)
    ends = {name: gaps(board, name) for name in sorted({str(name) for name in board.GetNetsByName()}) if plain(name) in open_nets}
    spots = [spot for pairs in ends.values() for spot in pairs]
    reach = chance.choice((2.5, 3.5, 5, 7))
    if seed % 3 != 1:
        # The whole corridor between the two ends, and not only the ends: the wall may stand in the middle.
        reach = chance.choice((1.5, 2.5, 4))
        for pairs in ends.values():
            for (ax, ay), (bx, by) in zip(pairs[::2], pairs[1::2]):
                steps = int(math.dist((ax, ay), (bx, by))) + 1
                spots += [(ax + (bx - ax) * i / steps, ay + (by - ay) * i / steps) for i in range(1, steps)]
    near = {}
    for track in board.GetTracks():
        net = track.GetNetname()
        # Locked: drawn by rule or in the first stage, with a reason that the repair does not know.
        if track.IsLocked() or net in areas or net in ends:
            continue
        far = min(distance(spot, track) for spot in spots)
        if far < reach:
            near[net] = min(near.get(net, far), far)
    # The nearest ones first, with some chance: always the same choice would give always the same failure.
    neighbours = sorted(sorted(near), key=lambda net: near[net] * chance.uniform(0.6, 1.4))[:chance.choice((10, 18, 28, 40))]
    # The open nets go too, whole: what remains of them was drawn for a way that does not exist.
    for track in [t for t in board.GetTracks() if not t.IsLocked() and t.GetNetname() in {*ends, *neighbours}]:
        board.Delete(track)
    pcbnew.SaveBoard(target, board)
    print("\n".join(ends))
    print()
    print("\n".join(neighbours))


def main(words):
    """Reads the command line, described at the top of this file."""
    if len(words) < 3:
        raise SystemExit(__doc__)
    # The areas come first and not in a file: they are the only thing that this tool must know of the board.
    areas, tool, *rest = words
    areas = set(areas.split(","))
    if tool == "lock":
        lock(*rest)
    elif tool == "count":
        count(*rest, areas)
    elif tool == "rip":
        rip(rest[0], rest[1], int(rest[2]), rest[3], areas)
    elif tool == "keep":
        keep(*rest, areas)
    elif tool == "clear":
        clear(*rest)
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])

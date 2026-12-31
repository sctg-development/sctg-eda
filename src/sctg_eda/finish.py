# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Finishes a routed board: loose ends, useless vias, slits, and the vias that join the grounds.  Needs the Python of KiCad.

The usual order, because each step looks at the result of the former one:
1. `cut_loose_ends`, with the rule check of the routed board;
2. the areas of the project (`copper.area`), then a first filling;
3. `clean` and `join_neighbours`, then a new `Copper`: the former one still holds the pieces that were removed, and KiCad crashes on them;
4. a second filling, then the white texts, because a via has a thousand possible places and a text has few;
5. `stitch`, then a last filling around the new vias.
"""
import collections
import itertools
import json
import math

import pcbnew

from .copper import VIA, net


def cut_loose_ends(board, report):
    """Shortens the tracks that go too far and removes the vias that join nothing; returns how many.

    KiCad itself says which ones.  Nothing useful can be lost unseen: the last check counts the open connections.
    """
    with open(report, encoding="utf-8") as file:
        loose = {item["uuid"] for fault in json.load(file)["violations"] if fault["type"] in ("track_dangling", "via_dangling")
                 for item in fault["items"]}
    # The locked pieces wait for the areas, which do not exist yet at this moment: they only look loose.
    pieces = [t for t in board.GetTracks() if t.m_Uuid.AsString() in loose and not t.IsLocked()]
    shorten(board, pieces)
    return len(pieces)


def shorten(board, pieces):
    """Removes these vias, and keeps of these tracks only the part between their first and last contact with the net."""
    pads = [p for f in board.GetFootprints() for p in f.Pads()]
    # The vias first: a track that only led to one of them is loose as well.
    for piece in sorted(pieces, key=lambda t: t.GetClass() != "PCB_VIA"):
        if piece.GetClass() == "PCB_VIA":
            board.Delete(piece)
            continue
        same = [q for q in [*board.GetTracks(), *pads] if q.GetNetname() == piece.GetNetname() and q.IsOnLayer(piece.GetLayer())
                and q.m_Uuid != piece.m_Uuid]
        start, end = piece.GetStart(), piece.GetEnd()
        count = max(1, int(pcbnew.ToMM(piece.GetLength()) / 0.05))
        line = [pcbnew.VECTOR2I(round(start.x + (end.x - start.x) * k / count), round(start.y + (end.y - start.y) * k / count))
                for k in range(count + 1)]
        held = [p for p in line if any(q.HitTest(p) for q in same)]
        if len(held) < 2:
            board.Delete(piece)
        else:
            piece.SetStart(held[0])
            piece.SetEnd(held[-1])


def bridge(board, via):
    """Replaces a via that only joins tracks of the same layer by short tracks from their ends to its centre."""
    middle, name = via.GetPosition(), via.GetNetname()
    for track in [t for t in board.GetTracks() if t.GetClass() == "PCB_TRACK" and t.GetNetname() == name]:
        end = min((track.GetStart(), track.GetEnd()), key=lambda p: (p - middle).EuclideanNorm())
        # Farther than the radius of the via, the track did not touch it.
        if 0 < (end - middle).EuclideanNorm() <= via.GetWidth(pcbnew.F_Cu) // 2:
            piece = track.Duplicate()
            piece.SetStart(end)
            piece.SetEnd(middle)
            board.Add(piece)
    board.Delete(via)


def clean(board):
    """Removes the vias drawn by rule that the router did not need, then what led to them; returns how many vias.

    Each pin with fine pitch received its via before the routing.  Where the router found a way on the same layer, the via joins
    nothing: it only takes room and makes the check of the manufacturer talk.  To call once the areas are filled.

    One piece at a time, and each one is put back when a connection opens.  Both precautions come from real faults: some of these vias
    are the only contact between two tracks of the same layer, and two tracks shortened together each counted on the other one.
    """
    def links():
        """Connections of the board as it is now."""
        board.BuildConnectivity()
        return board.GetConnectivity()

    def attempt(piece, action):
        """Does `action` on the piece; when it opens a connection, puts the piece back and returns the new copy, otherwise None."""
        name, copy = piece.m_Uuid.AsString(), piece.Duplicate()
        action(piece)
        if links().GetUnconnectedCount(False) <= opened:
            return None
        for changed in [t for t in board.GetTracks() if t.m_Uuid.AsString() == name]:
            board.Delete(changed)
        board.Add(copy)
        return copy

    now = links()
    opened, removed, seen = now.GetUnconnectedCount(False), 0, set()
    for _ in range(500):                            # far more than there are loose pieces: only a guard against an endless loop
        loose = [t for t in board.GetTracks() if t.m_Uuid.AsString() not in seen and now.TestTrackEndpointDangling(t, False)]
        if not loose:
            return removed
        # The vias first: a track that only led to one of them is loose afterwards.
        piece = min(loose, key=lambda t: (t.GetClass() != "PCB_VIA", t.m_Uuid.AsString()))
        is_via = piece.GetClass() == "PCB_VIA"
        back = attempt(piece, board.Delete)
        removed += is_via and back is None
        if back is not None and is_via:
            seen.add(back.m_Uuid.AsString())
            back = attempt(back, lambda via: bridge(board, via))
            removed += back is None
        elif back is not None:
            # The middle of this track is useful, one of its ends is not.
            seen.add(back.m_Uuid.AsString())
            back = attempt(back, lambda track: shorten(board, [track]))
        if back is not None:
            seen.add(back.m_Uuid.AsString())
        now = links()
    raise RuntimeError("the cleaning does not end")


def join_neighbours(board, signals):
    """Fills the slits between two supply wires side by side, or two vias, of the same net; returns how many were filled.

    KiCad has nothing against such a slit: the net is the same.  But near 0.10 mm it is not etched cleanly, a hair of copper or of
    varnish may come off, and the check of the manufacturer refuses it.  Only the copper drawn by rule
    is read: the router keeps its own distances.  `signals` gives the layers of the tracks.
    """
    groups = collections.defaultdict(list)
    for piece in [t for t in board.GetTracks() if t.IsLocked()]:
        start, end = sorted((pcbnew.ToMM(p.x), pcbnew.ToMM(p.y)) for p in (piece.GetStart(), piece.GetEnd()))
        if piece.GetClass() == "PCB_VIA":
            # On the planes, the vias of the same net are inside the copper.
            for layer in signals:
                groups[layer, piece.GetNetname(), "via"].append((start, end, pcbnew.ToMM(piece.GetWidth(layer))))
        elif start[1] == end[1]:
            # Only the horizontal ones: the long supply wires that run in pairs were all drawn so.
            groups[piece.GetLayer(), piece.GetNetname(), "wire"].append((start, end, pcbnew.ToMM(piece.GetWidth())))
    count = 0
    for (layer, name, kind), pieces in groups.items():
        for one, other in itertools.combinations(pieces, 2):
            if kind == "via":
                gap, start, end, width = math.dist(one[0], other[0]) - one[2], one[0], other[0], one[2]
            else:
                # The part where both wires are side by side, and the line half-way between them.
                left, right = max(one[0][0], other[0][0]), min(one[1][0], other[1][0])
                gap = abs(one[0][1] - other[0][1]) - (one[2] + other[2]) / 2 if right > left else math.inf
                middle, width = (one[0][1] + other[0][1]) / 2, min(one[2], other[2])
                start, end = (left, middle), (right, middle)
            # Below zero the pieces overlap and there is no slit; exactly zero is the worst slit of all.
            if not -0.001 <= gap < 0.12:
                continue
            link = pcbnew.PCB_TRACK(board)
            link.SetNet(net(board, name))
            link.SetLayer(layer)
            link.SetWidth(pcbnew.FromMM(width))
            link.SetStart(pcbnew.VECTOR2I_MM(*start))
            link.SetEnd(pcbnew.VECTOR2I_MM(*end))
            board.Add(link)
            count += 1
    return count


def stitch(board, copper, owner, zones, box, refuse=None, pitch=5.0):
    """Adds the vias that join the grounds of the outer layers, in rows and columns `pitch` millimetres apart; returns how many.

    `zones` names the filled areas that a via must reach, all of them.  `box` gives the corners `(x0, y0, x1, y1)` of the region.
    `refuse(spot)` may keep a place empty, for example in a strip of copper that must stay whole.
    """
    # `Copper` knows the pieces of copper, not the places where a rule forbids a via: below a coil and in the signature.
    barred = [zone for zone in board.Zones() if zone.GetIsRuleArea() and zone.GetDoNotAllowVias()]
    grounds = [zone for zone in board.Zones() if zone.GetZoneName() in zones]
    x0, y0, x1, y1 = box
    count = 0
    for i in range(int((x1 - x0) / pitch)):
        for j in range(int((y1 - y0) / pitch)):
            # The exact place matters little: when it is taken, one of the neighbours at 1 mm does the same work.
            for dx, dy in ((0, 0), (1, 0), (0, 1), (-1, 0), (0, -1), (1, 1), (-1, -1)):
                x, y = x0 + pitch / 2 + i * pitch + dx, y0 + pitch / 2 + j * pitch + dy
                spot = pcbnew.VECTOR2I_MM(x, y)
                # A via is useful where every one of these areas has copper.
                useful = all(zone.HitTestFilledArea(zone.GetLayer(), spot, pcbnew.FromMM(-0.3)) for zone in grounds)
                # The radius of the via: its edge counts, not only its centre.
                closed = any(zone.Outline().Collide(spot, pcbnew.FromMM(VIA / 2)) for zone in barred)
                if useful and not closed and not (refuse and refuse(spot)) and copper.free((x, y), (x, y), VIA, None, owner.GetNetname(), hole=True):
                    copper.via(owner, x, y)
                    count += 1
                    break
    return count

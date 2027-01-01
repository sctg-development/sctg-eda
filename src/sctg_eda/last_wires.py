# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Draws the last open wires of a board, and moves only the few wires that stand in their way.

    python3 -m sctg_eda.last_wires <settings.json> <board> <rule check> <new board>          (Python of KiCad)
    python3 -m sctg_eda.last_wires <settings.json> <board> <rule check>                      says what closes the way, draws nothing

A router that has given up moves the neighbours of an open wire more or less by chance.  This program finds which ones are really in the
way, see the first lines of `last_wires.rs`.  It gives the same result at each run.

The settings are the fields of `Settings`; `{}` takes the usual ones.  `<rule check>` is the report of `kicad-cli pcb drc --format json`.

What it does not touch: the locked copper, the nets completed by the areas, and the nets that have a track wider than the new ones, because
a strong current needs this width.  New wires run on the two outer layers only, so the planes stay whole.

Without new board, it answers before the router: which nets have no way at all, and which fixed piece closes it.  No option of a router opens
such a way: move a part, or the copper drawn by rule.  A way for each net alone does not promise that they all pass together.

The search is in Rust, since it looks at some million cells for each wire; `rustc` must be installed.  Exit code 1: some wires are still
missing, and the new board has all the others.
"""
import dataclasses
import fnmatch
import json
import os
import shutil
import subprocess
import sys
import tempfile

try:
    import pcbnew
except ImportError:
    # The settings and the compilation need no board: `route` uses them without KiCad.
    pcbnew = None

from .repair import open_ends, plain

SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "last_wires.rs")


@dataclasses.dataclass
class Settings:
    """Sizes of the new wires and distances, in millimetres."""

    # Nets that the copper areas complete afterwards: open here is normal, and their copper does not move.
    areas: tuple = ()
    track: float = 0.2
    via: float = 0.6
    drill: float = 0.3
    # A little more than a rule of 0.15 mm: a wire at 45 degrees passes a little nearer than the cells say.
    clearance: float = 0.16
    edge: float = 0.5
    holes: float = 0.25
    # Nets that ask more distance, by name or with stars: {"/LINE*": 2.5}.  The rules of KiCad for two given classes are not read.
    rooms: dict = dataclasses.field(default_factory=dict)
    # Grid of the search: 0.1 mm passes between pins 0.4 mm apart, 0.2 mm loses half of the ways.
    step: float = 0.1
    # Detour in millimetres that is worth a via.
    via_price: float = 4.0
    # Two nets may want the same single passage: the number of trials must end.
    limit: int = 1500

    def room(self, name):
        """Distance that a net asks to all the others."""
        return max([self.clearance, *(far for pattern, far in self.rooms.items() if fnmatch.fnmatchcase(plain(name), pattern))])


def available():
    """True when the Rust compiler is on this computer."""
    return shutil.which("rustc") is not None


def compiled(folder):
    """Compiles the search in `folder` and returns its path.  One file without dependency does not deserve a project of its own."""
    if not available():
        raise FileNotFoundError("rustc not found: install Rust, https://rustup.rs")
    program = os.path.join(folder, "last_wires")
    subprocess.run(["rustc", "-O", "--edition", "2021", "-o", program, SOURCE], check=True)
    return program


def _layers(item):
    """Layers of a piece of copper as the Rust half counts them: 1 front, 2 rear, 4 any inner one."""
    inner = any(item.IsOnLayer(layer) for layer in item.GetBoard().GetEnabledLayers().CuStack() if layer not in (pcbnew.F_Cu, pcbnew.B_Cu))
    return item.IsOnLayer(pcbnew.F_Cu) + 2 * item.IsOnLayer(pcbnew.B_Cu) + 4 * inner


class _Frame:
    """Positions counted from the corner of the board: the grid of the Rust half begins at zero, a drawing may begin anywhere."""

    def __init__(self, board):
        """Keeps the corner, and the size in millimetres."""
        self.shape = pcbnew.SHAPE_POLY_SET()
        if not board.GetBoardPolygonOutlines(self.shape, False):
            raise RuntimeError("the edge of the board is not closed")
        box = self.shape.BBox()
        self.x, self.y = box.GetLeft(), box.GetTop()
        self.size = pcbnew.ToMM(box.GetWidth()), pcbnew.ToMM(box.GetHeight())

    def here(self, *points):
        """Flat list `x, y, x, y` in millimetres from the corner."""
        return [pcbnew.ToMM(v) for p in points for v in (p.x - self.x, p.y - self.y)]

    def there(self, x, y):
        """Position of KiCad, from the two words of an answer."""
        return pcbnew.VECTOR2I(self.x + pcbnew.FromMM(float(x)), self.y + pcbnew.FromMM(float(y)))

    def lines(self, poly):
        """Closed lines of a polygon, its holes included, each one as a list of points."""
        found = []
        for number in range(poly.OutlineCount()):
            found.append(poly.Outline(number))
            found += [poly.Hole(number, hole) for hole in range(poly.HoleCount(number))]
        return [[line.CPoint(k) for k in range(line.PointCount())] for line in found]


def _held(board, settings):
    """Identifiers of the tracks and vias that stay where they are.

    Asked by `describe` and by `change`: copper that one holds and the other removes leaves a net in pieces, which the search believes joined.
    """
    # A net with a wide track carries a current that the thin tracks of this program would not.
    strong = {t.GetNetname() for t in board.GetTracks() if t.GetClass() == "PCB_TRACK" and pcbnew.ToMM(t.GetWidth()) > settings.track + 0.01}
    strong |= {t.GetNetname() for t in board.GetTracks() if plain(t.GetNetname()) in settings.areas}
    return {t.m_Uuid.AsString() for t in board.GetTracks() if t.IsLocked() or t.GetNetname() in strong or not _layers(t) & 3}


def describe(board, frame, settings, wanted):
    """The board as the text that `last_wires.rs` reads, whose first lines describe the format.  wanted: names of the open nets."""
    one = settings
    rows = [("wire", one.step, one.track, one.via, one.drill, one.holes, one.via_price, one.clearance), ("size", *frame.size), ("limit", one.limit)]
    # The real edge, cuts and notches included: each side is a line that nothing may come near.
    for line in frame.lines(frame.shape):
        for a, b in zip(line, line[1:] + line[:1]):
            rows.append(("item", "-", "forbidden", 7, one.edge, 0, *frame.here(a, b)))
    # A net without name, such as an unused pin, still is an obstacle: each pad then needs a name of its own.
    for number, pad in enumerate(p for f in board.GetFootprints() for p in f.Pads()):
        name = pad.GetNetname() or f"?{number}"
        if pad.GetDrillSizeX():
            rows.append(("hole", *frame.here(pad.GetPosition()), pcbnew.ToMM(max(pad.GetDrillSizeX(), pad.GetDrillSizeY())) / 2))
        # Copper on the inner layers only: nothing of it is seen from the two layers that are used here.
        if not _layers(pad) & 3:
            continue
        # The real outline: with a rectangle around it, the round pads of a fine row would close every way out.
        poly = pcbnew.SHAPE_POLY_SET()
        side = pcbnew.F_Cu if pad.IsOnLayer(pcbnew.F_Cu) else pcbnew.B_Cu
        pad.TransformShapeToPolygon(poly, side, 0, pcbnew.FromMM(0.005), pcbnew.ERROR_OUTSIDE)
        # A hole without copper needs a little more: the drill may be 0.1 mm beside its place.
        more = 0.1 if pad.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH else 0
        rows.append(("item", name, "pad", _layers(pad), one.room(name) + more, 0, *frame.here(*frame.lines(poly)[0])))
    held = _held(board, one)
    for track in board.GetTracks():
        name, via = track.GetNetname(), track.GetClass() == "PCB_VIA"
        fixed = track.m_Uuid.AsString() in held
        width = pcbnew.ToMM(track.GetWidth(pcbnew.F_Cu) if via else track.GetWidth()) / 2
        # A via is one point, a track two: this is how the other half tells a round from a track.
        ends = frame.here(track.GetStart()) if via else frame.here(track.GetStart(), track.GetEnd())
        rows.append(("item", name, "fixed" if fixed else "loose", _layers(track), one.room(name), width, *ends))
        if via and fixed:
            rows.append(("hole", *ends, pcbnew.ToMM(track.GetDrill()) / 2))
    # Only the areas that forbid the tracks.  A copper area is filled again after this step and goes round the new wires by itself.
    for zone in board.Zones():
        if zone.GetIsRuleArea() and zone.GetDoNotAllowTracks():
            # A third of a step more: between two free cells, a wire at 45 degrees cuts a corner of the area by this much.
            rows += [("item", "-", "forbidden", _layers(zone), one.step * 0.36, 0, *frame.here(*line)) for line in frame.lines(zone.Outline())[:1]]
    rows += [("open", name) for name in wanted]
    return "".join("\t".join(str(value) for value in row) + "\n" for row in rows)


def change(board, frame, settings, text):
    """Puts the answer of `last_wires.rs` on the board; returns the names of the nets drawn again.

    These nets first lose all the copper that can move: the answer holds their complete drawing, not a difference.
    """
    nets, names, owner = {str(name): net for name, net in board.GetNetsByName().items()}, [], None
    lines = [line.split("\t") for line in text.splitlines()]
    again = {line[1] for line in lines if line[0] == "net"}
    # A list and not the board itself: KiCad loses its place when a track disappears during the walk.
    held = _held(board, settings)
    for track in [t for t in board.GetTracks() if t.m_Uuid.AsString() not in held and t.GetNetname() in again]:
        board.Delete(track)
    for kind, *values in lines:
        if kind == "net":
            owner = nets[values[0]]
            names.append(values[0])
            continue
        piece = pcbnew.PCB_TRACK(board) if kind == "track" else pcbnew.PCB_VIA(board)
        if kind == "track":
            piece.SetLayer(pcbnew.B_Cu if values[0] == "1" else pcbnew.F_Cu)
            piece.SetWidth(pcbnew.FromMM(settings.track))
            piece.SetStart(frame.there(*values[1:3]))
            piece.SetEnd(frame.there(*values[3:5]))
        else:
            piece.SetPosition(frame.there(*values))
            piece.SetWidth(pcbnew.FromMM(settings.via))
            piece.SetDrill(pcbnew.FromMM(settings.drill))
        piece.SetNet(owner)
        board.Add(piece)
    return names


def _search(board, frame, settings, check, more=""):
    """Runs the Rust half on the open nets of the report `check`; `more` is added to its input."""
    asked = open_ends(check, set(settings.areas))
    # The report writes PA5/AIN5 where the board writes PA5{slash}AIN5.
    wanted = [name for name in sorted(str(name) for name in board.GetNetsByName()) if plain(name) in asked]
    with tempfile.TemporaryDirectory() as folder:
        text = describe(board, frame, settings, wanted) + more
        answer = subprocess.run([compiled(folder)], input=text, capture_output=True, text=True, encoding="utf-8")
    # 1 is a normal end, with wires missing.  Anything else is a fault of the program, whose message matters.
    if answer.returncode not in (0, 1):
        raise RuntimeError(answer.stderr)
    return answer


def explain(board, settings, check):
    """What closes the way of the open nets: `[(net, x, y, side, blocker), ...]`, positions in millimetres of the board file.

    side: "front", "rear" or "via".  blocker: the fixed piece nearest to this place, in words.  An empty list: each net has a way, alone.
    """
    frame, found = _Frame(board), []
    fixed = [(pad, f"{part.GetReference()}.{pad.GetNumber()} ({pad.GetNetname() or 'no net'})") for part in board.GetFootprints() for pad in part.Pads()]
    fixed += [(track, f"locked copper of {track.GetNetname()}") for track in board.GetTracks() if track.IsLocked()]
    fixed += [(zone, f"forbidden area {zone.GetZoneName()}") for zone in board.Zones() if zone.GetIsRuleArea() and zone.GetDoNotAllowTracks()]
    for line in _search(board, frame, settings, check, "explain\n").stdout.splitlines():
        _, name, layer, x, y = line.split("\t")
        spot, sides = frame.there(x, y), [pcbnew.F_Cu, pcbnew.B_Cu] if layer == "2" else [(pcbnew.F_Cu, pcbnew.B_Cu)[int(layer)]]

        def far(item):
            """Distance from the place to a piece, in units of KiCad."""
            # The own copper of the net does not close its way, and a piece on the other side neither.
            if not any(item.IsOnLayer(side) for side in sides) or item.GetNetname() == name:
                return float("inf")
            box = item.GetBoundingBox()
            return max(box.GetLeft() - spot.x, spot.x - box.GetRight(), 0) ** 2 + max(box.GetTop() - spot.y, spot.y - box.GetBottom(), 0) ** 2

        near = min(fixed, key=lambda one: far(one[0]), default=None)
        # Nothing within 3 mm: the wall is the edge, or a net that asks a very large distance.
        known = near is not None and far(near[0]) < pcbnew.FromMM(3) ** 2
        found.append((name, round(pcbnew.ToMM(spot.x), 2), round(pcbnew.ToMM(spot.y), 2), ("front", "rear", "via")[int(layer)],
                      near[1] if known else "the edge of the board, or a large distance"))
    return found


def draw(board, settings, check):
    """Draws the open nets of the report `check` on the board.  Returns (names of the nets drawn again, names still missing)."""
    frame = _Frame(board)
    answer = _search(board, frame, settings, check)
    # The names of the missing nets come in the answer too, without copper: what is left of them lies under the new wires.
    missing = json.loads(answer.stderr.rstrip().rpartition("missing: ")[2])
    return [name for name in change(board, frame, settings, answer.stdout) if name not in missing], missing


def main(words):
    """Reads the command line, described at the top of this file."""
    if len(words) not in (3, 4):
        raise SystemExit(__doc__)
    settings, source, check, *target = words
    with open(settings, encoding="utf-8") as file:
        settings = Settings(**json.load(file))
    board = pcbnew.LoadBoard(source)
    if not target:
        closed = explain(board, settings, check)
        print("\n".join(f"{name}: closed at {x}, {y} ({side}) by {blocker}" for name, x, y, side, blocker in closed) or "each open net has a way, alone")
        raise SystemExit(1 if closed else 0)
    done, missing = draw(board, settings, check)
    pcbnew.SaveBoard(target[0], board)
    print("nets drawn again:", len(done), *(["missing:", *missing] if missing else []))
    raise SystemExit(1 if missing else 0)


if __name__ == "__main__":
    main(sys.argv[1:])

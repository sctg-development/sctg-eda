# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Routes a board in stages, judges each one with the rule check of KiCad, and repairs what stays open.

    from sctg_eda.route import Routing

    job = Routing("build/route", "build/prepared.kicad_pcb", areas=["GND", "+3V3"], clearance=0.16)
    job.stage("supplies", ["+5V", "+12V"], widths={"+5V": 0.5, "+12V": 0.6})
    job.stage("signals")                            # no list: everything that is still open
    job.repair()
    print(job.open, job.faults, job.board)

This replaces the shell script that each board copied from the former one.  A board now only says what belongs to it: its stages, its
widths, the nets that go first.  The rest is here, with its reasons, and a correction serves every board.

The router is KiCadRoutingTools, https://github.com/drandyhaas/KiCadRoutingTools, a separate program.  `KRT` is its folder and `KRT_PY` a
Python with its dependencies.  Runs on the usual Python: the tools that need `pcbnew` are started with the Python of KiCad.

Every stage is written in `journal.json` in the working folder: options, duration, open connections and faults.  Read it before you try
another option: it says what was tried already.
"""
import concurrent.futures
import dataclasses
import json
import os
import re
import shutil
import subprocess
import sys
import time

from . import kicad, last_wires
from .repair import HARMLESS, open_ends, plain

_UUID = re.compile(r'(?<=\(uuid ")[0-9a-f-]{36}(?="\))')
# Start of the identifiers given to the tracks of the router, so that they are recognised.
_OURS = "0b7a0000"


def number(before, after):
    """Replaces the random identifiers of the router by numbers: a difference between two boards is then a real one.

    before: the board that the router read, whose identifiers stay.  after: the board that it wrote, changed in place.
    """
    with open(before, encoding="utf-8") as file:
        known = set(_UUID.findall(file.read()))
    with open(after, encoding="utf-8") as file:
        text = file.read()
    new = {}
    # Tracks kept from an earlier stage have numbers already: start after the highest one.
    first = 1 + max((int(one[24:], 16) for one in known if one.startswith(_OURS)), default=-1)
    give = lambda found: found[0] if found[0] in known else new.setdefault(found[0], f"{_OURS}-0000-4000-8000-{first + len(new):012x}")
    with open(after, "w", encoding="utf-8") as file:
        file.write(_UUID.sub(give, text))


@dataclasses.dataclass
class State:
    """A board and what the rule check says of it."""

    board: str
    open: dict
    faults: int

    @property
    def count(self):
        """Number of open connections."""
        return sum(len(ends) // 2 for ends in self.open.values())

    def better(self, other):
        """True when this board may replace the other one: nothing worse.  An equal one is taken too: see `Routing.repair`."""
        return self.faults <= other.faults and self.count <= other.count


class Routing:
    """One board on its way.  `best` is the last good state; `open`, `faults` and `board` are its parts."""

    def __init__(self, work, board, areas=(), *, track=0.2, clearance=0.16, via=0.6, drill=0.3, edge=0.5, holes=0.25, rooms=None,
                 layers=("F.Cu", "B.Cu"), costs=None, options=(), environment=None):
        """work: working folder, which keeps the result of each stage.

        board: the prepared `.kicad_pcb`, with the copper drawn by rule.  Its `.kicad_pro` must stand beside it, and its `.kicad_dru` when
        it has one: every copy is judged with these rules, because the router writes its own notes in the project of its result.
        areas: nets that the copper areas complete afterwards.  Sizes in millimetres, for every stage.  rooms: see `last_wires.Settings`.
        layers, costs: layers of the router and the price of each one.  options: more words for the router.  environment: more variables.
        """
        self.work, self.areas = os.path.abspath(work), [*areas]
        os.makedirs(self.work, exist_ok=True)
        self.sizes = {"track": track, "clearance": clearance, "via": via, "drill": drill, "edge": edge, "holes": holes}
        self.rooms, self.layers, self.costs, self.options = rooms or {}, [*layers], costs and [*costs], [*options]
        # Python mixes the order of its sets at each start, unless told otherwise: two runs would then give two boards.
        self.environment = {**os.environ, "PYTHONHASHSEED": "0", **(environment or {})}
        self.rules = os.path.splitext(os.path.abspath(board))[0]
        if not os.path.exists(self.rules + ".kicad_pro"):
            raise FileNotFoundError(f"{self.rules}.kicad_pro: without it, KiCad would judge with its own rules")
        self.journal = []
        start = self._path("start")
        shutil.copyfile(board, start)
        with open(start, encoding="utf-8") as file:
            # Each net is named in the file by its pads and its areas.
            self.nets = sorted({found.replace('\\"', '"') for found in re.findall(r'\(net (?:\d+ )?"((?:[^"\\]|\\.)*)"\)', file.read())} - {""})
        self.best = self.judge(start)

    board = property(lambda self: self.best.board, doc="Path of the best board.")
    faults = property(lambda self: self.best.faults, doc="Copper faults of the best board.")
    open = property(lambda self: self.best.count, doc="Open connections of the best board, areas left out.")

    def _path(self, name):
        """Board file of a step, in the working folder."""
        return os.path.join(self.work, name + ".kicad_pcb")

    def _rules(self, board):
        """Puts the real rules beside a board."""
        for end in (".kicad_pro", ".kicad_dru"):
            if os.path.exists(self.rules + end):
                shutil.copyfile(self.rules + end, os.path.splitext(board)[0] + end)

    def _tool(self, *words):
        """Starts a module of this library with the Python of KiCad, and returns what it prints."""
        # Only for this program: with this variable, the router would find our modules in the place of its own.
        environment = {**os.environ, "PYTHONPATH": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}
        done = subprocess.run([kicad.python(), "-B", "-m", *words], env=environment, capture_output=True, text=True, encoding="utf-8")
        return done.returncode, done.stdout, done.stderr

    def _repair(self, tool, *words):
        """One tool of `repair`; its failure stops everything, since the next step would work on a former file."""
        code, text, fault = self._tool("sctg_eda.repair", ",".join(self.areas) or "-", tool, *map(str, words))
        if code:
            raise RuntimeError(f"repair {tool}: {fault}")
        return text

    def judge(self, board):
        """Rule check of KiCad with the real rules; returns a `State`."""
        self._rules(board)
        report = os.path.splitext(board)[0] + ".json"
        with open(board, encoding="utf-8") as file:
            # An area filled before the router still covers the places of the new tracks: each of them would be a fault.
            again = ["--refill-zones"] if "(filled_polygon" in file.read() else []
        subprocess.run([kicad.command(), "pcb", "drc", *again, "--severity-all", "--format", "json", "-o", report, board], check=True, capture_output=True)
        with open(report, encoding="utf-8") as file:
            faults = [one for one in json.load(file)["violations"] if one["type"] not in HARMLESS]
        return State(board, open_ends(report, set(self.areas)), len(faults))

    def _write(self, name, began, state, **more):
        """Adds a line to the journal and to the screen."""
        line = {"step": name, "seconds": round(time.time() - began), "open": state.count, "faults": state.faults, **more}
        self.journal.append(line)
        # After each step and not at the end: a run that is stopped must leave its trace too.
        with open(os.path.join(self.work, "journal.json"), "w", encoding="utf-8") as file:
            json.dump(self.journal, file, indent=1)
        print(f"{name}: {line['open']} open, {line['faults']} faults, {line['seconds']} s", flush=True)

    def _names(self, found):
        """Names as the board writes them, for the names of a report."""
        return [name for name in self.nets if plain(name) in found]

    def _router(self, source, target, nets, widths, first, ripup, layers, costs, options):
        """One run of the router.  Raises RuntimeError with the end of its messages when it fails."""
        home = os.environ.get("KRT") or self._neighbour()
        program = os.path.join(home, "py_router", "route.py")
        words = [os.environ.get("KRT_PY", sys.executable), "-X", "utf8", program, source, target, "--nets", *nets]
        if widths:
            words += ["--power-nets", *widths, "--power-nets-widths", *map(str, widths.values())]
        if first:
            words += ["--net-priority", *(f"{name}:{rank}" for name, rank in first.items())]
        if ripup is not None:
            words += ["--max-ripup", str(ripup)]
        # --keep-input-copper: without it, the router removes the copper drawn by rule.
        # --escalation board: a wide track may become narrow at a fine pin, never below the rules of the board.
        # --same-net-pad-clearance: no via in a pad, where the solder would flow away.
        for option, size in (("--clearance", "clearance"), ("--track-width", "track"), ("--via-size", "via"), ("--via-drill", "drill"),
                             ("--board-edge-clearance", "edge"), ("--hole-to-hole-clearance", "holes")):
            words += [option, str(self.sizes[size])]
        words += ["--same-net-pad-clearance", "0.1", "--escalation", "board", "--keep-input-copper", "--no-fix-drc-settings", "--layers", *layers]
        if costs:
            words += ["--layer-costs", *map(str, costs)]
        # The router reads the distances of each net in the project file beside the board.
        self._rules(source)
        if os.path.exists(target):
            os.remove(target)
        log = os.path.splitext(target)[0] + ".log"
        with open(log, "w", encoding="utf-8") as file:
            code = subprocess.run([*words, *self.options, *options], env=self.environment, stdout=file, stderr=subprocess.STDOUT).returncode
        if code or not os.path.exists(target):
            with open(log, encoding="utf-8") as file:
                raise RuntimeError("the router failed:\n" + "".join(file.readlines()[-20:]))
        number(source, target)

    def _neighbour(self):
        """Folder of the router beside one of the parents of the working folder, where a person usually clones it."""
        folder = self.work
        while folder != os.path.dirname(folder):
            folder = os.path.dirname(folder)
            if os.path.exists(os.path.join(folder, "KiCadRoutingTools", "py_router", "route.py")):
                return os.path.join(folder, "KiCadRoutingTools")
        raise FileNotFoundError("KiCadRoutingTools not found: set KRT to its folder")

    def stage(self, name, nets=None, *, widths=None, first=None, lock=False, ripup=None, layers=None, costs=None, options=()):
        """Routes some nets and keeps the result.

        nets: names, with stars as the router reads them, `!` before a name to leave it out.  Without list: all the nets still open, which
        saves the long list of what the former stages did.  widths: `{net: millimetres}` for the supplies.  first: `{net: rank}`, 9 before
        5.  lock: the next stages keep this copper as it is.  ripup: how many neighbours the router may move for one wire.

        Why stages: the router keeps, for a whole run, the largest distance and the widest track of its nets.  A supply of 0.6 mm in the
        same run as a fine processor closes all its pins.
        """
        began, target = time.time(), self._path(name)
        if nets is None:
            nets = self._names(self.best.open)
            if not nets:
                print(f"{name}: nothing is open")
                return self.best
        self._router(self.best.board, target, nets, widths, first, ripup, layers or self.layers, costs or self.costs, options)
        if lock:
            locked = self._path(name + "-locked")
            self._repair("lock", target, locked)
            target = locked
        self.best = self.judge(target)
        self._write(name, began, self.best, nets=[*nets], widths=widths, first=first, ripup=ripup, layers=layers or self.layers, costs=costs or self.costs)
        return self.best

    def _settings(self, more):
        """Writes the sizes of this board for `last_wires`, and returns the file."""
        settings = os.path.join(self.work, "last_wires.json")
        with open(settings, "w", encoding="utf-8") as file:
            json.dump({"areas": self.areas, "rooms": self.rooms, **self.sizes, **more}, file)
        return settings

    def closed(self, **more):
        """Nets that have no way at all, with what closes it, one line of text for each place.  An empty list is the good answer.

        Ask it before the first stage: it takes some seconds, and a router takes minutes to fail without a reason.  more: other fields of
        `last_wires.Settings`.  Needs the Rust compiler.
        """
        began = time.time()
        code, text, fault = self._tool("sctg_eda.last_wires", self._settings(more), self.best.board, os.path.splitext(self.best.board)[0] + ".json")
        if code not in (0, 1) or not text.strip():
            raise RuntimeError(f"closed ways: {fault}")
        lines = text.splitlines() if code else []
        self._write("closed ways", began, self.best, closed=lines)
        return lines

    def last_wires(self, **more):
        """Draws what is open with `last_wires`, which moves only the wires that are in the way.  Returns True when the board is better.

        more: other fields of `last_wires.Settings`.  Its result counts only when the rule check finds nothing worse.
        """
        began, target, settings = time.time(), self._path("last"), self._settings(more)
        code, text, fault = self._tool("sctg_eda.last_wires", settings, self.best.board, os.path.splitext(self.best.board)[0] + ".json", target)
        # 1 with a result: some wires are missing, the others are worth a look.
        if code not in (0, 1) or not text.startswith("nets drawn again"):
            raise RuntimeError(f"last wires: {fault}")
        number(self.best.board, target)
        state = self.judge(target)
        good = state.better(self.best)
        self._write("last wires" if good else "last wires, refused", began, state, said=text.strip())
        if good:
            self.best = state
        return good

    def repair(self, rounds=15, trials=3, seed=100, ripup=5, more_layers=None, more_costs=None):
        """Draws what is still open.  Returns True when nothing is left.

        First `last_wires`, which looks for the reason.  Then, only if something stays open, the router again: each trial removes other
        neighbours around the open wires, chosen by its seed, and the best one is the start of the next round.  An equal result replaces
        the former one: the next round then starts from another arrangement and does not turn in circles.

        more_layers, more_costs: layers allowed after the second round, such as a supply plane at four times the price.  Never a ground
        plane: it carries the return of every signal above it.
        """
        if self.open and last_wires.available():
            self.last_wires()
        for turn in range(1, rounds + 1):
            if not self.open:
                break
            began, late = time.time(), turn > 2 and more_layers
            plan = (more_layers, more_costs) if late else (self.layers, self.costs)
            with concurrent.futures.ThreadPoolExecutor(trials) as pool:
                results = list(pool.map(lambda k: self._trial(k, seed + turn * trials + k, ripup, *plan), range(1, trials + 1)))
            for state in results:
                if state and state.better(self.best):
                    self._keep(state)
            self._write(f"repair {turn}", began, self.best)
        return not self.open

    def _trial(self, k, seed, ripup, layers, costs):
        """One trial of a round, in files of its own; None when the router fails: the other trials go on."""
        ripped, target = self._path(f"trial{k}-ripped"), self._path(f"trial{k}")
        text = self._repair("rip", self.best.board, os.path.splitext(self.best.board)[0] + ".json", seed, ripped)
        # The open nets, an empty line, then their neighbours.
        opened, _, others = text.partition("\n\n")
        opened, others = ([line for line in part.splitlines() if line] for part in (opened, others))
        try:
            self._router(ripped, target, [*opened, *others], None, {name: 9 for name in opened}, ripup, layers, costs, ())
        except RuntimeError:
            return None
        return self.judge(target)

    def _keep(self, state):
        """Copies the board of a trial: the next round writes over its files."""
        target = self._path("best")
        for end in (".kicad_pcb", ".json"):
            shutil.copyfile(os.path.splitext(state.board)[0] + end, os.path.splitext(target)[0] + end)
        self._rules(target)
        self.best = dataclasses.replace(state, board=target)

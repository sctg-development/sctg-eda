# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Tests of the routing in stages.  The router and KiCad are replaced: what is tested is what we ask them, and what we do of the answer."""
import json
import os

import pytest

from sctg_eda import route
from sctg_eda.route import Routing, State, number

UUID = '(uuid "{}")'
# As KiCad 10 writes its nets; the third one has the slash that only the board file writes in this way.
BOARD = '(kicad_pcb (pad "1" (net "GND")) (pad "2" (net "A")) (pad "3" (net "PA5{slash}AIN5")) ' + UUID.format("1" * 8 + "-0000-4000-8000-" + "2" * 12) + ")"


@pytest.fixture
def job(tmp_path, monkeypatch):
    """A routing whose router adds one track, and whose rule check says what the test writes in `job.answers`."""
    # The two files that a real preparation leaves: the board, and the project with its rules.
    board = tmp_path / "prepared.kicad_pcb"
    board.write_text(BOARD, encoding="utf-8")
    (tmp_path / "prepared.kicad_pro").write_text("{}", encoding="utf-8")
    answers, asked = [], []

    def start(words, **_):
        """Instead of the programs: KiCad writes the next answer, the router copies its board."""
        words = [str(word) for word in words]
        done = route.subprocess.CompletedProcess(words, 0, "", "")
        if "drc" in words:
            # One fault of the white texts each time: the finish takes care of it, so it must never be counted.
            opened, faults = answers.pop(0)
            report = {"violations": [{"type": "clearance"}] * faults + [{"type": "silk_overlap"}],
                      "unconnected_items": [{"items": [{"description": f"[{name}]", "pos": {"x": 0, "y": 0}}] * 2} for name in opened]}
            with open(words[words.index("-o") + 1], "w", encoding="utf-8") as file:
                json.dump(report, file)
        elif "--nets" in words:
            asked.append(words)
            # One more identifier at each run, as the random ones of the real router.
            source, target = words[words.index("--nets") - 2:words.index("--nets")]
            with open(source, encoding="utf-8") as read, open(target, "w", encoding="utf-8") as write:
                write.write(read.read() + UUID.format(f"{len(asked):08x}-aaaa-4aaa-8aaa-aaaaaaaaaaaa"))
        return done

    monkeypatch.setattr(route.subprocess, "run", start)
    # No installed KiCad is needed, and no router either: only their paths are written in the command.
    monkeypatch.setattr(route.kicad, "command", lambda: "kicad-cli")
    monkeypatch.setenv("KRT", str(tmp_path))
    # Without Rust, the repair goes straight to the router: this is the path tested here.
    monkeypatch.setattr(route.last_wires, "available", lambda: False)
    # The first judgement is the one of the prepared board.
    answers.append((["GND", "A", "PA5/AIN5"], 0))
    made = Routing(tmp_path / "work", board, areas=["GND"])
    made.answers, made.asked = answers, asked
    return made


def option(words, name):
    """Words that follow an option, until the next one."""
    rest = words[words.index(name) + 1:]
    return rest[:next((i for i, word in enumerate(rest) if word.startswith("--")), len(rest))]


def test_open_nets_are_found_without_a_list(job):
    """The net of an area is left out, and the one with a slash has the name of the board, not the one of the report."""
    assert job.open == 2
    # The router closes everything.
    job.answers.append(([], 0))
    job.stage("signals")
    assert option(job.asked[0], "--nets") == ["A", "PA5{slash}AIN5"]
    # Nothing to do: the repair must not even start the router.
    assert job.open == 0 and job.repair() and len(job.asked) == 1


def test_options_and_journal(job):
    """What was asked is in the command of the router and in the journal: nobody then tries the same thing twice."""
    job.answers.append((["A"], 1))
    # Each kind of option once.
    job.stage("supplies", ["A"], widths={"A": 0.5}, first={"A": 9}, ripup=5, costs=[1, 3])
    words = job.asked[0]
    assert option(words, "--power-nets-widths") == ["0.5"] and option(words, "--net-priority") == ["A:9"] and option(words, "--layer-costs") == ["1", "3"]
    # Read from the disk, as a person would after a run that was stopped.
    with open(os.path.join(job.work, "journal.json"), encoding="utf-8") as file:
        line = json.load(file)[0]
    assert (line["step"], line["open"], line["faults"], line["widths"]) == ("supplies", 1, 1, {"A": 0.5})


def test_repair_never_takes_a_worse_board(job, monkeypatch):
    """A trial that closes a wire and adds a fault is refused; an equal one is taken, so that the next round starts elsewhere."""
    job.answers.append((["A"], 0))
    job.stage("signals")
    # The real tool needs a board of KiCad.  It prints the open nets, an empty line, then the neighbours.
    monkeypatch.setattr(job, "_repair", lambda tool, *words: route.shutil.copyfile(words[0], words[-1]) and "A\n\nPA5{slash}AIN5\n")
    # One trial for each round: the order of the answers is then known.
    job.answers += [([], 1), (["A"], 0), ([], 0)]
    assert job.repair(rounds=3, trials=1)
    assert [line["open"] for line in job.journal] == [1, 1, 1, 0] and job.faults == 0
    # The open net goes first, its neighbours after it.
    assert option(job.asked[-1], "--net-priority") == ["A:9"]


def test_better():
    """Nothing worse, on both counts."""
    # Two ends for each open connection, as in the report.
    state = lambda count, faults: State("x", {"A": [(0, 0)] * 2 * count}, faults)
    assert state(1, 0).better(state(1, 0)) and state(0, 0).better(state(1, 0))
    assert not state(0, 1).better(state(1, 0)) and not state(2, 0).better(state(1, 0))


def test_identifiers_are_numbers(tmp_path):
    """Known ones stay, new ones follow the highest number of the former stage."""
    # 0f is fifteen: the next number is sixteen, written 10.
    before, after = tmp_path / "before", tmp_path / "after"
    old = "0b7a0000-0000-4000-8000-00000000000f"
    before.write_text(UUID.format(old), encoding="utf-8")
    after.write_text("".join(UUID.format(one) for one in (old, "a" * 8 + "-aaaa-4aaa-8aaa-" + "a" * 12)), encoding="utf-8")
    number(before, after)
    assert after.read_text(encoding="utf-8") == UUID.format(old) + UUID.format("0b7a0000-0000-4000-8000-000000000010")


def test_rules_are_required(tmp_path):
    """Without the project file, KiCad would judge with its own rules and accept anything."""
    # The board alone, as when a person copies it without its project.
    board = tmp_path / "alone.kicad_pcb"
    board.write_text(BOARD, encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="kicad_pro"):
        Routing(tmp_path / "work", board)


def test_old_filling_is_not_judged(job, monkeypatch):
    """An area filled before the router lies under its new tracks: KiCad must fill it again, or it finds hundreds of false faults."""
    seen, start = [], route.subprocess.run
    monkeypatch.setattr(route.subprocess, "run", lambda words, **more: seen.append(words) or start(words, **more))
    # Seen on a real board: 542 faults, and none after a new filling.
    for text, wanted in ((BOARD, False), (BOARD[:-1] + "(zone (filled_polygon)))", True)):
        with open(job.board, "w", encoding="utf-8") as file:
            file.write(text)
        job.answers.append(([], 0))
        job.judge(job.board)
        assert ("--refill-zones" in seen[-1]) is wanted

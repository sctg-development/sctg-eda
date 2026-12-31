# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Tests of what only reads and writes files: the count of the faults, the files of a release, the 3D models.  Without KiCad."""
import json
import math
import re
import zipfile

from sctg_eda import export, packages, repair


def test_count_leaves_out_what_the_areas_complete(tmp_path, capsys):
    """One open signal, one open ground, one real fault and one harmless: `1 1`."""
    # Only the fields that are read; the real report has twenty more.
    ends = lambda net: {"items": [{"description": f"Track [{net}] on F.Cu", "pos": {"x": x, "y": 0}} for x in (0, 1)]}
    report = tmp_path / "drc.json"
    report.write_text(json.dumps({"unconnected_items": [ends("A"), ends("GND")],
                                  "violations": [{"type": "clearance"}, {"type": "via_dangling"}]}), encoding="utf-8")
    # By the command line, because a shell script reads these two numbers.
    repair.main(["GND,+3V3", "count", str(report)])
    assert capsys.readouterr().out.split() == ["1", "1"]
    # Without the list, the ground counts: a net is never left out by the library itself.
    repair.main(["", "count", str(report)])
    assert capsys.readouterr().out.split() == ["2", "1"]


def test_opening_without_a_name_counts(tmp_path):
    """An unknown message of KiCad must not hide an open connection."""
    report = tmp_path / "drc.json"
    report.write_text(json.dumps({"unconnected_items": [{"items": [{"description": "?", "pos": {"x": 0, "y": 0}}] * 2}], "violations": []}),
                      encoding="utf-8")
    assert list(repair.open_ends(report, {"GND"})) == ["?"]


def test_layers_follow_the_board(tmp_path):
    """The inner layers in their order, the tenth after the second: a manufacturer says nothing about an exchange."""
    # The order in which KiCad writes them: the back before the inner layers.
    names = ["F.Cu", "B.Cu", "In10.Cu", "In2.Cu", "In1.Cu"]
    listed = "\n".join(f'\t\t({i} "{name}" signal)' for i, name in enumerate(names))
    (tmp_path / "one.kicad_pcb").write_text(f"(kicad_pcb\n\t(layers\n{listed}\n\t)\n)", encoding="utf-8")
    assert export.layers(tmp_path / "one")[:5] == ["F.Cu", "In1.Cu", "In2.Cu", "In10.Cu", "B.Cu"]


def test_parts_left_out_and_accessories(tmp_path):
    """Only the parts to fit count; a cable has a line and no reference."""
    file = tmp_path / "bom.csv"
    # Two references in one cell, as KiCad groups equal parts.
    file.write_text('Designator,Fitted\n"R1, R2",yes\nC1,no\n,yes\n', encoding="utf-8")
    assert export.designators(file) == {"R1", "R2"}


def test_same_archive_twice(tmp_path):
    """The dates of the files must not enter the archive: its fingerprint would change at each release."""
    file = tmp_path / "a.gbr"
    archives = []
    for name in ("one.zip", "two.zip"):
        # Written again, so its date changes between the two archives.
        file.write_text("G04*", encoding="utf-8")
        export.pack(tmp_path / name, [file])
        archives.append((tmp_path / name).read_bytes())
    assert archives[0] == archives[1]
    assert zipfile.ZipFile(tmp_path / "one.zip").namelist() == ["a.gbr"]


def test_solids_are_closed(tmp_path):
    """Each edge belongs to two faces that turn in opposite ways, otherwise a face is lit from the wrong side."""
    packages.write(tmp_path, {"BUTTON": packages.ts1187a(), "CHIP": packages.rp2350b()})
    for file in tmp_path.glob("*.wrl"):
        for solid in re.findall(r"coordIndex \[ (.*?) \]", file.read_text(encoding="utf-8")):
            # In VRML, -1 ends each face.
            faces = [[int(n) for n in face.split()] for face in solid.split("-1") if face.strip()]
            # A face walks around its corners, back to the first one.
            edges = [(a, b) for face in faces for a, b in zip(face, face[1:] + face[:1])]
            assert len(set(edges)) == len(edges) and all((b, a) in edges for a, b in edges)


def test_dimensions_of_a_model():
    """The button is 1.5 mm high and 6.5 mm wide with its legs; VRML counts in tenths of an inch."""
    # All the corners of all the solids of the model, back in millimetres.
    points = [tuple(float(v) * packages.UNIT for v in p.split()) for text in packages.ts1187a()
              for p in re.search(r"point \[ (.*?) \]", text)[1].split(", ")]
    # 0.001 mm: the file has five digits after the point.
    assert math.isclose(max(p[2] for p in points), 1.5, abs_tol=1e-3)
    assert math.isclose(max(p[0] for p in points) - min(p[0] for p in points), 6.5, abs_tol=1e-3)

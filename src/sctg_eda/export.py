# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Makes the files of a release for one board: Gerber, drill, placement, parts list, schematic and layout.

    python3 -m sctg_eda.export <project> <folder> <name> [parts list]

<project>     path of the KiCad project, without its extension
<folder>      where the files are written; created if needed
<name>        start of the name of every file, with the version
[parts list]  CSV kept beside the project, with the columns Designator and Fitted. Without it, KiCad writes the list from the schematic

    <name>-gerbers.zip      Gerber and drill files, the only ones that a manufacturer of bare boards needs
    <name>-assembly.zip     parts list and placement, for the assembly
    <name>-schematic.pdf    all the sheets
    <name>-layout.pdf       parts and outline, one page for each side

Needs KiCad 10 and no other package. The variable KICAD_CLI gives another path to its program.

Nothing is written when a check fails: errors of KiCad, open connections, difference between the schematic and the board, or a part that is on the
board and not in the list. These checks replace neither the manufacturing analysis (DFM) nor the review by an engineer.
"""
import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from .kicad import command

# Fault of the electrical check that `project` accepts too: KiCad does not know that a net fed through a fuse, a coil or a diode has a supply.
ACCEPTED = {"power_pin_not_driven"}
# Holes, marks for the machines, test points and printed logos: they have a place on the board and nothing to buy.
NOT_BOUGHT = re.compile(r"(H|MH|FID|TP|G|LOGO)\d*")


def kicad(*words):
    """Runs `kicad-cli` with these words. Its messages are only shown when it fails: it writes hundreds of lines about fonts."""
    done = subprocess.run([command(), *map(str, words)], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"kicad-cli {' '.join(map(str, words))}\n{done.stdout}{done.stderr}")


def copied(source, folder):
    """Copy of the project in a temporary folder. Returns its path without extension.

    KiCad writes its own settings beside the files that it opens: the sources of git must not change because of a release.
    """
    copy = Path(folder) / "project"
    shutil.copytree(source.parent, copy, ignore=shutil.ignore_patterns("*-backups", "*.lck"))
    return copy / source.name


def electrical_errors(board, folder, accepted=frozenset(ACCEPTED)):
    """Errors of the two checks of KiCad, as texts. Warnings are left out: the scripts of the board already look at them one by one.

    accepted: types of fault of the schematic left out. Give an empty set for a board whose drawing has none.
    """
    rules, circuit = Path(folder) / "drc.json", Path(folder) / "erc.json"
    # The parity compares the board with its schematic: without it, a board that was not updated would pass.
    kicad("pcb", "drc", "--schematic-parity", "--severity-error", "--format", "json", "-o", rules, f"{board}.kicad_pcb")
    kicad("sch", "erc", "--severity-error", "--format", "json", "-o", circuit, f"{board}.kicad_sch")
    found = json.loads(rules.read_text(encoding="utf-8"))
    faults = found["violations"] + found["unconnected_items"] + found["schematic_parity"]
    for sheet in json.loads(circuit.read_text(encoding="utf-8"))["sheets"]:
        faults += [fault for fault in sheet["violations"] if fault["type"] not in accepted]
    return [f"{fault['type']}: {fault['description']}" for fault in faults]


def parts_list(board, folder):
    """Parts list written by KiCad, for a project that keeps none. Returns its path.

    The names of the columns are those of JLCPCB, so that the file is accepted as it is. An empty code means that the part is not chosen yet.
    """
    file = Path(folder) / "bom.csv"
    kicad("sch", "export", "bom", "--fields", "Value,Reference,Footprint,LCSC,MPN,${QUANTITY},${DNP}",
          "--labels", "Comment,Designator,Footprint,LCSC Part #,MPN,Quantity,Fitted", "--group-by", "Value,Footprint,LCSC,MPN,${DNP}",
          "--ref-range-delimiter", "", "-o", file, f"{board}.kicad_sch")
    with open(file, encoding="utf-8", newline="") as rows:
        table = list(csv.DictReader(rows))
    with open(file, "w", encoding="utf-8", newline="") as rows:
        writer = csv.DictWriter(rows, table[0].keys(), lineterminator="\n")
        writer.writeheader()
        for row in table:
            # KiCad writes "DNP" for the parts left out and nothing for the others: the other boards of the range say yes or no.
            writer.writerow(row | {"Fitted": "no" if row["Fitted"] else "yes"})
    return file


def designators(path):
    """References of the parts to fit, from a parts list. The lines without reference are the accessories bought apart, such as cables."""
    with open(path, encoding="utf-8-sig", newline="") as file:
        return {ref for row in csv.DictReader(file) if row["Fitted"] == "yes" for ref in re.split(r"[,\s]+", row["Designator"]) if ref}


def positions(board, folder):
    """Place of every fitted part, as rows of KiCad: Ref, Val, Package, PosX, PosY, Rot, Side. Lengths in mm."""
    file = Path(folder) / "positions.csv"
    # The parts marked "do not place" must be absent: an assembler would order them.
    kicad("pcb", "export", "pos", "--format", "csv", "--units", "mm", "--side", "both", "--exclude-dnp", "-o", file, f"{board}.kicad_pcb")
    with open(file, encoding="utf-8", newline="") as rows:
        return list(csv.DictReader(rows))


def layers(board):
    """Layers to plot: every copper layer of this board, from the front to the back, then those of both faces and the outline.

    They are read from the board and not written here: a manufacturer makes a board without a missing inner layer, and says nothing.
    """
    text = Path(f"{board}.kicad_pcb").read_text(encoding="utf-8")
    copper = re.findall(r'"([^"]+\.Cu)"', re.search(r"\(layers\s(.*?)\n\t\)", text, re.S)[1])
    # KiCad lists the back before the inner layers, whose number depends on the board.
    copper.sort(key=lambda name: 0 if name == "F.Cu" else 1000 if name == "B.Cu" else int(re.search(r"\d+", name)[0]))
    return copper + [f"{side}.{kind}" for kind in ("Mask", "Paste", "SilkS") for side in "FB"] + ["Edge.Cuts"]


def pack(archive, files):
    """Writes files in a zip, side by side: JLCPCB does not look in folders. The dates are fixed, so that two runs give the same archive."""
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as target:
        for file in sorted(files):
            target.writestr(zipfile.ZipInfo(file.name, (2020, 1, 1, 0, 0, 0)), file.read_bytes(), zipfile.ZIP_DEFLATED)


def plot(board, folder, archive):
    """Gerber and drill files of the board, in an archive. Raises SystemExit when a layer is missing."""
    plots = Path(folder) / "gerbers"
    plots.mkdir()
    wanted = layers(board)
    # Options asked by JLCPCB: names of layers in the extension, no print on the solder, holes with and without copper in two files.
    kicad("pcb", "export", "gerbers", "--layers", ",".join(wanted), "--subtract-soldermask", "--no-x2", "-o", f"{plots}/", f"{board}.kicad_pcb")
    # The job file is for other tools of KiCad: JLCPCB reports it as an unknown layer.
    for job in plots.glob("*.gbrjob"):
        job.unlink()
    written = len(list(plots.iterdir()))
    if written != len(wanted):
        raise SystemExit(f"{len(wanted)} layers expected, {written} written")
    kicad("pcb", "export", "drill", "--format", "excellon", "--excellon-separate-th", "--excellon-units", "mm", "--excellon-oval-format", "alternate",
          "-o", f"{plots}/", f"{board}.kicad_pcb")
    pack(archive, plots.iterdir())


def placement(rows, fitted, file):
    """Writes the placement of the references of `fitted`, for the assembler, from the rows of `positions`."""
    with open(file, "w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        # Column names of JLCPCB. The angles are those of KiCad: some packages are turned in its preview, to be corrected there.
        writer.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for row in sorted(rows, key=lambda r: r["Ref"]):
            if row["Ref"] in fitted:
                writer.writerow([row["Ref"], f"{float(row['PosX']):.4f}mm", f"{float(row['PosY']):.4f}mm", row["Side"].capitalize(), row["Rot"]])


def prints(board, out, name):
    """Writes the two PDF for a person: the schematic, and the places of the parts."""
    kicad("sch", "export", "pdf", "-o", out / f"{name}-schematic.pdf", f"{board}.kicad_sch")
    # One page for each side: outlines and references of the parts, on the edge of the board.
    kicad("pcb", "export", "pdf", "--mode-multipage", "--layers", "F.Fab,B.Fab", "--common-layers", "Edge.Cuts", "--include-border-title",
          "-o", out / f"{name}-layout.pdf", f"{board}.kicad_pcb")


def export(source, out, name, table=None):
    """Checks the board, then writes its four files in `out`. Returns the list of the faults; nothing is written when there is one."""
    with tempfile.TemporaryDirectory() as folder:
        board = copied(source, folder)
        faults = electrical_errors(board, folder)
        rows = positions(board, folder)
        # Always the same name in the archive, whatever the project calls its list.
        bom = Path(folder) / "bom.csv"
        if table:
            shutil.copyfile(table, bom)
        else:
            parts_list(board, folder)
        placed, listed = {row["Ref"] for row in rows if not NOT_BOUGHT.fullmatch(row["Ref"])}, designators(bom)
        faults += [f"{ref}: on the board, not in the parts list" for ref in sorted(placed - listed)]
        faults += [f"{ref}: in the parts list, not on the board" for ref in sorted(listed - placed)]
        if faults:
            return faults
        out.mkdir(parents=True, exist_ok=True)
        plot(board, folder, out / f"{name}-gerbers.zip")
        place = Path(folder) / "placement.csv"
        placement(rows, listed, place)
        pack(out / f"{name}-assembly.zip", [place, bom])
        prints(board, out, name)
    return []


def main():
    """Reads the command line. Returns the exit code: 1 when the board has a fault, 2 when the command is wrong."""
    if len(sys.argv) not in (4, 5):
        print(__doc__)
        return 2
    source, out, name = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3]
    faults = export(source, out, name, *sys.argv[4:])
    print(f"{name}: {'NOT exported' if faults else 'exported'}", *faults, sep="\n   ")
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())

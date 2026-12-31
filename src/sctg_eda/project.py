# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Writes a whole KiCad 10 project from its sheets, has KiCad read it again, and returns every fault found.

A board describes itself once, in a `Project`, then calls `make`.  The files are generated: the scripts of the board are the
source, and two builds give the same bytes.  This is what makes a change of the drawing visible in a review.
"""
import collections
import csv
import json
import os
import re
import subprocess
import sys

from . import kicad, symbols
from .schematic import GROUND_LIKE, Sheet, reset_uid, uid
from .sexp import dump, quote

# file: "power.kicad_sch".  name: shown on the index.  page: do not renumber it, checks made by hand on a printed drawing refer to it;
# 1 is the index.  parts: function that returns {reference: Part}.  draw: function that receives the `Sheet` and fills it.
Page = collections.namedtuple("Page", "file name page parts draw")


def title_block(title, date, revision, company, *comments):
    """Text of the title block, the same on each sheet.  The date is given and never read from the clock: two builds must be equal."""
    lines = "".join(f' (comment {i} {quote(words)})' if i > 1 else f'\n\t\t(comment 1 {quote(words)})'
                    for i, words in enumerate(comments, start=1))
    return f'\t(title_block (title {quote(title)}) (date {quote(date)}) (rev {quote(revision)}) (company {quote(company)}){lines})'


class Project:
    """One board: its sheets, its symbols and its footprints, and the folder where KiCad finds them."""

    def __init__(self, library, pages, title, folder, *, footprints=None, author="", grounds=GROUND_LIKE, accessories=()):
        """library: `symbols.Library`, whose name is also the name of the project.  pages: list of `Page`, in the order of the index.

        title: result of `title_block`.  folder: where the files go; it must exist.  footprints: {name: text} of the footprints of
        the board, for those that KiCad does not have.  author: text variable of the drawing sheet.
        grounds: rails whose symbol points downwards.  accessories: what is bought with the board and never drawn, such as a fuse for its
        holder, as (what, maker's number, LCSC code, quantity, remark).
        """
        self.library, self.pages, self.title, self.folder = library, list(pages), title, os.fspath(folder)
        self.name, self.footprints, self.author, self.grounds = library.name, footprints or {}, author, grounds
        self.accessories = list(accessories)

    def path(self, name):
        """Path of one file of the project."""
        return os.path.join(self.folder, name)

    def _write(self, name, text):
        """Writes one file of the project."""
        with open(self.path(name), "w", encoding="utf-8") as file:
            file.write(text)

    def _index(self, root_uuid, uuids):
        """Text of the root sheet: one box per functional sheet.

        The boxes have no pins: the sheets are joined by global labels only, so that a net has one single name everywhere.
        """
        out = [f'(kicad_sch (version 20260306) (generator "{self.name}_build") (generator_version "1.0") '
               f'(uuid "{root_uuid}") (paper "A3")', self.title, "\t(lib_symbols)"]
        for i, (page, sheet_uuid) in enumerate(zip(self.pages, uuids)):
            # Four boxes in a row: with three, the last pages fell under the bottom of the sheet.
            x, y = 20 + (i % 4) * 98, 50 + (i // 4) * 70
            out.append(f'\t(sheet (at {x} {y}) (size 90 50) (exclude_from_sim no) (in_bom yes) (on_board yes) (dnp no) '
                       f'(stroke (width 0.1524) (type solid)) (fill (color 0 0 0 0)) (uuid "{sheet_uuid}")\n'
                       f'\t\t(property "Sheetname" "{page.name}" (at {x} {y - 1} 0) '
                       f'(effects (font (size 1.8 1.8)) (justify left bottom)))\n'
                       f'\t\t(property "Sheetfile" "{page.file}" (at {x} {y + 51} 0) '
                       f'(effects (font (size 1.27 1.27)) (justify left top)))\n'
                       f'\t\t(instances (project "{self.name}" (path "/{root_uuid}" (page "{page.page}")))))')
        out.append('\t(sheet_instances (path "/" (page "1")))\n\t(embedded_fonts no)\n)\n')
        return "\n".join(out)

    def build(self):
        """Writes the project and returns the list of drawing errors.

        The files are written even when there are errors: the drawing is the easiest way to see where they are.
        """
        # The counter is reset and the sheets are named first, so that two builds give the same files.
        reset_uid()
        nodes = self.library.symbols()
        texts = {name: dump(node) for name, node in nodes.items()}
        shapes = {name: symbols.geometry(node) for name, node in nodes.items()}
        # The root first, then one per sheet, always in this order: the numbers of the parts on the board refer to them.
        root_uuid = uid()
        uuids = [uid() for _ in self.pages]
        errors, owners = [], {}
        for page, sheet_uuid in zip(self.pages, uuids):
            contents = page.parts()
            # KiCad accepts the same reference on two pages without a word here, then mixes both parts on the board.
            errors += [f"{page.file}: {ref} is already used in {owners[ref]}" for ref in contents if ref in owners]
            owners.update(dict.fromkeys(contents, page.file))
            sheet = Sheet(contents, shapes, texts, page.name, page.file, page.page, sheet_uuid, root_uuid, project=self.name,
                          grounds=self.grounds)
            page.draw(sheet)
            errors += [f"{page.file}: {error}" for error in sheet.build()]
            placed = {ref for ref, _ in sheet.units}
            errors += [f"{page.file}: {ref} is not placed" for ref in sorted(set(contents) - placed)]
            self._write(page.file, sheet.text(self.title))
        self._write(f"{self.name}.kicad_sch", self._index(root_uuid, uuids))
        self._write(f"{self.name}.kicad_sym", self.library.text())
        self._settings()
        self._tables()
        return errors

    def _settings(self):
        """Writes the project file.  The drawing sheet is only named when the folder has one, `<name>.kicad_wks`."""
        # KiCad reads the title block from the board section for the PCB and from the other one for the schematic.
        frame = {"page_layout_descr_file": f"{self.name}.kicad_wks"} if os.path.exists(self.path(f"{self.name}.kicad_wks")) else {}
        # The board shares this file and keeps its own rules in it: drawing the schematic again must not lose them.
        path, old = self.path(f"{self.name}.kicad_pro"), {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as file:
                old = json.load(file)
        rules = old.get("board", {}).get("design_settings", {})
        kept = {"net_settings": old["net_settings"]} if "net_settings" in old else {}
        self._write(f"{self.name}.kicad_pro", json.dumps({
            "board": {"design_settings": rules, **frame}, "meta": {"filename": f"{self.name}.kicad_pro", "version": 3}, **kept,
            "schematic": {**frame, "meta": {"version": 1}}, "sheets": [],
            "text_variables": {"AUTHOR": self.author} if self.author else {}}, indent=2, sort_keys=True) + "\n")

    def _tables(self):
        """Writes the footprints of the project, and the two tables that tell KiCad where the libraries are."""
        self._write("sym-lib-table", f'(sym_lib_table (version 7)\n  (lib (name "{self.name}")(type "KiCad")'
                    f'(uri "${{KIPRJMOD}}/{self.name}.kicad_sym")(options "")(descr "Project symbols"))\n)\n')
        os.makedirs(self.path(f"{self.name}.pretty"), exist_ok=True)
        for name, text in self.footprints.items():
            self._write(os.path.join(f"{self.name}.pretty", f"{name}.kicad_mod"), text)
        self._write("fp-lib-table", f'(fp_lib_table (version 7)\n  (lib (name "{self.name}")(type "KiCad")'
                    f'(uri "${{KIPRJMOD}}/{self.name}.pretty")(options "")(descr "Project footprints"))\n)\n')

    def export(self):
        """Writes the net list, the PDF and the ERC report with KiCad itself, so the drawn wires are what is checked.

        Raises RuntimeError when KiCad refuses the drawing.
        """
        source, running = self.path(f"{self.name}.kicad_sch"), []
        for verb, options, output in ((["sch", "export", "netlist"], ["--format", "kicadsexpr"], f"{self.name}.net"),
                                      (["sch", "export", "pdf"], [], f"{self.name}.pdf"),
                                      (["sch", "erc"], ["--format", "json", "--severity-all"], "erc.json")):
            running.append(subprocess.Popen([kicad.command(), *verb, *options, "-o", self.path(output), source],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        # The three only read the drawing and write different files: together they take the time of the slowest one.
        # A list and not a generator: every process is waited for, even after a failure.
        if any([process.wait() for process in running]):
            raise RuntimeError("KiCad could not export the drawing")
        # KiCad writes the full path of the project and the time in the net list: the path is private, and both would change
        # the file at each build.
        with open(self.path(f"{self.name}.net"), encoding="utf-8") as file:
            text = file.read()
        text = re.sub(r'\(source "[^"]*"\)', f'(source "{self.name}.kicad_sch")', text, count=1)
        self._write(f"{self.name}.net", re.sub(r'\(date "[^"]*"\)', '(date "")', text, count=1))

    def parts_list(self):
        """Writes the parts list for the assembler: one line for each ordered part, the parts left out in a last column."""
        # Grouped by code and not by value: two resistors of the same value but of another size are two lines of the order.
        lines = {}
        for page in self.pages:
            for ref, part in page.parts().items():
                # A screw hole or a printed logo has a place on the board and nothing to buy: the assembler would look for it.
                if not part.in_bom:
                    continue
                key = (part.value, part.footprint.split(":")[-1], part.fields.get("LCSC", ""), part.fields.get("MPN", ""), part.dnp)
                lines.setdefault(key, []).append(ref)
        with open(self.path(f"{self.name}-bom.csv"), "w", encoding="utf-8", newline="") as file:
            table = csv.writer(file, lineterminator="\n")
            table.writerow(["Comment", "Designator", "Footprint", "LCSC Part #", "MPN", "Quantity", "Fitted"])
            for (value, footprint, code, number, dnp), refs in sorted(lines.items(), key=lambda line: line[1][0]):
                table.writerow([value, ",".join(refs), footprint, code, number, len(refs), "no" if dnp else "yes"])
            # No reference: the assembler skips these lines, and the person who orders does not forget them.
            for what, number, code, quantity, remark in self.accessories:
                table.writerow([f"{what} ({remark})", "", "", code, number, quantity, "by hand"])

    def footprint_faults(self):
        """Compares the pins of each symbol with the pads of its footprint, by number, and returns the faults as sentences.

        A thermal pad without a pin, or a pin without a pad, is not seen by the ERC and would only show on the board.  Equal
        numbers do not prove that the functions are the same: that needs the datasheet.
        """
        pins = {name: set(re.findall(r'\(number "([^"]+)"', dump(node))) for name, node in self.library.symbols().items()}
        faults = []
        for page in self.pages:
            for ref, part in page.parts().items():
                if not part.footprint:
                    faults.append(f"{ref} has no footprint")
                    continue
                library, name = part.footprint.split(":")
                folder = self.folder if library == self.name else kicad.footprint_folder()
                path = os.path.join(folder, f"{library}.pretty", f"{name}.kicad_mod")
                if not os.path.exists(path):
                    faults.append(f"{ref}: unknown footprint {part.footprint}")
                    continue
                with open(path, encoding="utf-8") as file:
                    # Pads without a number only hold the part or carry solder paste.
                    pads = set(re.findall(r'\(pad "([^"]+)"', file.read()))
                if pins[part.sym] != pads:
                    faults.append(f"{ref}: pins and pads differ: {', '.join(sorted(pins[part.sym] ^ pads))}")
        return faults

    def wiring_faults(self, accepted=("power_pin_not_driven",)):
        """Returns the faults that KiCad found in its own reading of the drawing, as sentences.

        The checks of `build` trust our own idea of what is connected; KiCad decides in the end.  Example: a pin in the
        middle of a wire looks connected on the paper, and KiCad ignores it.
        accepted: types left out.  By default only one: KiCad does not know that a coil or a resistor lets a supply through.
        """
        with open(self.path("erc.json"), encoding="utf-8") as file:
            report = json.load(file)
        return [f"{sheet['path']} {fault['type']}: " + ", ".join(item["description"] for item in fault["items"])
                for sheet in report["sheets"] for fault in sheet["violations"] if fault["type"] not in accepted]

    def make(self):
        """Builds, exports and checks, and returns all the faults.

        Always all the steps: the list of the faults is more useful complete than stopped at the first one.
        """
        problems = self.build()
        self.export()
        self.parts_list()
        # After the export: these two read the files that KiCad has just written.
        return problems + self.wiring_faults() + self.footprint_faults()

    def main(self):
        """`make` for a command line: prints the faults and leaves with 1 when there is one."""
        problems = self.make()
        print("\n".join(problems) or "drawing complete")
        sys.exit(1 if problems else 0)

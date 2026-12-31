# Copyright (c) 2026 SCTG Development - Ronan Le Meillat
# SPDX-License-Identifier: MIT
"""Rules that every Python file of this repository follows: licence at the top, enough comments, a docstring on what others call.

A person who reads one file, copied alone into another project, must find who wrote it, under which licence, and why it is made that way.
"""
import ast
import io
import pathlib
import tokenize

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
HEADER = "# Copyright (c) 2026 SCTG Development - Ronan Le Meillat\n# SPDX-License-Identifier: MIT\n"
# Lines of comment for each line of code.
LEAST = 0.30
# `build` and `dist` hold copies, and the hidden folders belong to the tools.
FILES = sorted(p for p in ROOT.rglob("*.py") if not any(part.startswith(".") or part in ("build", "dist") for part in p.relative_to(ROOT).parts))


def docstrings(tree):
    """Nodes that hold a docstring, with the docstring, for a module and all that it defines."""
    kinds = ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef
    return [(node, node.body[0]) for node in ast.walk(tree) if isinstance(node, kinds) and ast.get_docstring(node, clean=False) is not None]


def ratio(text):
    """Lines of comment and docstring divided by the lines of code.

    The licence does not count: it explains nothing.  A line with code and a comment at its end counts on both sides.
    """
    text = text.replace(HEADER, "", 1)
    said = {n for _, doc in docstrings(ast.parse(text)) for n in range(doc.lineno, doc.end_lineno + 1)}
    # Empty lines inside a docstring say nothing.
    lines = text.splitlines()
    said = {n for n in said if lines[n - 1].strip()}
    remarks, code = set(), set()
    layout = {tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENDMARKER}
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            remarks.add(token.start[0])
        elif token.type not in layout:
            code |= set(range(token.start[0], token.end[0] + 1))
    return len(said | remarks) / max(1, len(code - said))


def name(path):
    """Name of a file in the report of the tests."""
    return str(path.relative_to(ROOT))


@pytest.mark.parametrize("path", FILES, ids=name)
def test_licence_comments_and_docstrings(path):
    """One file: its first two lines, its share of comments, and the docstring of each public class and function."""
    text = path.read_text(encoding="utf-8")
    # A script that is run directly may keep its `#!` line, which must be the first one.
    body = text.split("\n", 1)[1] if text.startswith("#!") else text
    assert body.startswith(HEADER), "the licence is missing at the top"
    assert ratio(text) >= LEAST, f"{ratio(text):.0%} of comments, at least {LEAST:.0%} is asked"
    tree = ast.parse(text)
    described = {node for node, _ in docstrings(tree)}
    public = [n for n in ast.walk(tree) if isinstance(n, (ast.ClassDef, ast.FunctionDef)) and not n.name.startswith("_")]
    assert tree in described and not [n.name for n in public if n not in described]


def test_ratio_sees_a_silent_file():
    """The measure itself: ten lines of code and one comment are not enough, and the licence does not help."""
    silent = HEADER + '"""One line."""\n' + "".join(f"a{k} = {k}\n" for k in range(10))
    assert abs(ratio(silent) - 0.1) < 1e-9

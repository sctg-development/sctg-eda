# sctg-eda: instructions for agents

Public library, MIT. Python 3.9 or later: the Python of KiCad on macOS is 3.9.

- English everywhere. No attribution line for an AI. Comments explain why; at least 30 % of comment and docstring lines per file.
- Docstring on every module, class and public function. Update `docs/` in the same commit.
- **Nothing from a private project**: no product name, no customer, no price, no address, no secret.
- Two builds give the same bytes. A new check comes with a test that makes the fault on purpose.
- A pin number comes from a data sheet, named beside it. Never guess one.
- Before a commit: `python3 -m pytest`, with KiCad 10 on the computer.
- Merge into `main`, tags and releases belong to the owner.

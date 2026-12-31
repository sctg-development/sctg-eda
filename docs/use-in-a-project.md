# Use it in a project

## One exact version

A board must give the same files in ten years. So its repository names one commit, in `requirements.txt`:

```
sctg-eda @ git+https://github.com/sctg-development/sctg-eda@<40 digits of the commit>
```

A new version is a change of this line, in a commit of its own. The proof is simple: build again, and look at the difference of the KiCad files.

## A computer where KiCad was never opened

On a server or in a container, KiCad has no table of footprints yet, and reports `footprint_link_issues` for each part. Copy the one it comes with:

```sh
mkdir -p ~/.config/kicad/10.0 && cp /usr/share/kicad/template/fp-lib-table ~/.config/kicad/10.0/
```

## Two Pythons

The scripts that open a board use `pcbnew`, which only works in the Python of KiCad. On macOS this one lives inside the application, and a package
installed there is lost at the next update. The library is pure Python, so install it beside the scripts instead, where both find it:

```sh
python3 -m pip install --no-deps --upgrade --target hardware/work -r hardware/requirements.txt
```

Add `sctg_eda/` and `sctg_eda-*.dist-info/` to `.gitignore`. `numpy` is needed too: KiCad already has it on macOS; on Linux, take the package of the
distribution.

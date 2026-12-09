# User guide (PDF)

`Omarchy-Enterprise-User-Guide.pdf` is built from the English documents in `docs/` plus two guide-only
chapters here (`00-introduction.md`, `99-limits.md`). `chapters.txt` lists the chapters in order, the
screenshots from `assets/` that follow each of them, and which chapters start a new page.

Build it from the repository root:

    tools/build-user-guide.sh Omarchy-Enterprise-User-Guide.pdf

The script uses the pinned packages in `requirements.txt` (WeasyPrint 62.3, markdown-it-py) in a temporary
virtual environment unless they are already installed, and needs the Liberation Sans and Mono fonts. Dates
are fixed, so two builds of the same sources give a byte-identical file. The PDF is not stored in the
repository; the released copy is attached to each GitHub release.

The version on the cover comes from `oe/__init__.py`; the package versions in `00-introduction.md` and the
status lists in `99-limits.md` are edited by hand for each release.

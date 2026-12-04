#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Stage the current package source from the repository's reviewed allowlist."""

import importlib.util
from pathlib import Path
import runpy


if __name__ == "__main__":
    directory = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("reviewed_export", directory / "export-phase10i.py")
    exporter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(exporter)
    version = runpy.run_path(directory.parent / "oe" / "__init__.py")["__version__"]
    exporter.main("packaging/phase15-source.txt", version, rewrite_version=False, compressed=True)

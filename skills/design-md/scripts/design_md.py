#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6,<7"]
# ///
# Usage: design_md.py check DESIGN.md [--pair FG:BG]... [--large FG:BG]... [--non-text FG:BG]...
#        design_md.py inventory PATH... [--design DESIGN.md]
# Exit codes: 0 ok; 1 FAIL lines (check) or off-scale values (inventory);
#             2 bad arguments, unreadable file, YAML error, unknown token, or missing PyYAML.
"""Entry point only: Python caches the bytecode of imported modules, never of the script it is given."""
import sys

if getattr(sys.flags, 'safe_path', False):  # python -P and -I leave this directory off sys.path
    sys.path.insert(0, __file__.rpartition('/')[0] or '.')
from design_md_impl import main  # noqa: E402
from fastcli import run  # noqa: E402

if __name__ == '__main__':
    run(main)

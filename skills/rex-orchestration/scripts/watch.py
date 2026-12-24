#!/usr/bin/env python3
"""Entry point only (Python caches the bytecode of imported modules, never of the script it is given).

Run with --help for usage, events, and exit codes; they live in watch_impl.py.
"""
import sys

if getattr(sys.flags, 'safe_path', False):  # python -P and -I leave this directory off sys.path
    sys.path.insert(0, __file__.rpartition('/')[0] or '.')
from fastcli import run  # noqa: E402
from watch_impl import main  # noqa: E402

if __name__ == '__main__':
    run(main)

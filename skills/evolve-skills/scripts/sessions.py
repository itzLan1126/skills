#!/usr/bin/env python3
# Usage: sessions.py scan   --since 30d [--source claude|codex|antigravity|all] [--project SUBSTR] [--include-automated]
#        sessions.py list   (--skill NAME | --without-skill NAME) --since ISO|Nd [--grep RE] [--tool-grep RE] [--source ...]
#        sessions.py digest PATH|SESSION_ID [--skill NAME] --out DIR
# Exit codes: 0 done, 2 invalid input or session not found. Results go to stdout as JSON, status lines to stderr.
"""Entry point only: Python caches the bytecode of imported modules, never of the script it is given."""
import sys

if getattr(sys.flags, 'safe_path', False):  # python -P and -I leave this directory off sys.path
    sys.path.insert(0, __file__.rpartition('/')[0] or '.')
from fastcli import run  # noqa: E402
from sessions_impl import main  # noqa: E402

if __name__ == '__main__':
    run(main)

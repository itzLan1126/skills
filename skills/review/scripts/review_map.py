#!/usr/bin/env python3
# Usage: review_map.py [TARGET] [--extract IDS | --check-coverage IDS] [--expect HASH]
#   TARGET: (none) worktree+index vs HEAD plus untracked | --staged | REV (vs worktree, plus untracked) | A..B | A...B
#   IDS: one comma-separated argument, e.g. H1,H2,U1
#   --expect HASH: exit 2 without output unless the map's global hash ("patch <hash>") still equals HASH
# Exit codes: 0 done (incl. coverage: complete), 1 empty diff or incomplete coverage, 2 usage error, bad ref, not a repo.
"""Entry point only: Python caches the bytecode of imported modules, never of the script it is given."""
import sys

if getattr(sys.flags, 'safe_path', False):  # python -P and -I leave this directory off sys.path
    sys.path.insert(0, __file__.rpartition('/')[0] or '.')
from fastcli import run  # noqa: E402
from review_map_impl import main  # noqa: E402

if __name__ == '__main__':
    run(main)

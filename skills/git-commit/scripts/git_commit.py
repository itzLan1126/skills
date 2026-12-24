#!/usr/bin/env python3
# Usage: git_commit.py lint [file] | hunks <path> | stage <path> <id>,<id> | commit [file]  (message: stdin by default)
# Exit codes: 0 done, 1 stopped (see message), 2 usage error; commit only: 3 created but a hook changed it, 4 merge, cherry-pick, revert, or conflict in progress.
"""Entry point only: Python caches the bytecode of imported modules, never of the script it is given."""
import sys

if getattr(sys.flags, 'safe_path', False):  # python -P and -I leave this directory off sys.path
    sys.path.insert(0, __file__.rpartition('/')[0] or '.')
from fastcli import run  # noqa: E402
from git_commit_impl import main  # noqa: E402

if __name__ == '__main__':
    run(main)

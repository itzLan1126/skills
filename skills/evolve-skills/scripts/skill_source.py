#!/usr/bin/env python3
# Usage: skill_source.py locate    NAME [--new] [--lock ~/.agents/.skill-lock.json] [--dirs DIR ...]
#        skill_source.py workspace NAME --run DIR [--path SKILL_DIR | --create PARENT_DIR]
#        skill_source.py apply     --run DIR
#        skill_source.py restore   NAME [--backup RUN_ID]
#        skill_source.py cleanup   --run DIR
# Exit codes: 0 done; 1 not supported (remote skill), name taken/invalid, changed since drafting or verification,
#             or interrupted part-way (run restore); 2 invalid input, symlinks, or not found.
"""Entry point only: Python caches the bytecode of imported modules, never of the script it is given."""
import sys

if getattr(sys.flags, 'safe_path', False):  # python -P and -I leave this directory off sys.path
    sys.path.insert(0, __file__.rpartition('/')[0] or '.')
from fastcli import run  # noqa: E402
import skill_source_impl  # noqa: E402

if __name__ == '__main__':
    run(skill_source_impl.main)
sys.modules[__name__] = skill_source_impl  # `import skill_source` gives the implementation, functions and all

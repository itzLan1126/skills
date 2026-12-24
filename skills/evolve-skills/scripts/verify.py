#!/usr/bin/env python3
# Usage: verify.py changes --run DIR [--self NAME]       # writes <run>/verified.json when there are no hard errors
#        verify.py blind   --run DIR          # reads <run>/t1/, writes blind_input.md and mapping.json
#        verify.py unblind --run DIR          # reads t1/mapping.json and t1/grades.json, writes t1/t1-result.json
#        verify.py trigger --run DIR --skill-md PATH --queries FILE [--runs 3] [--timeout 30]
# Exit codes: 0 done; 1 hard errors (changes), a regressed case (unblind), or launch errors (trigger);
#             2 invalid input, invalid grades, or `claude` not found.
"""Entry point only: Python caches the bytecode of imported modules, never of the script it is given."""
import sys

if getattr(sys.flags, 'safe_path', False):  # python -P and -I leave this directory off sys.path
    sys.path.insert(0, __file__.rpartition('/')[0] or '.')
from fastcli import run  # noqa: E402
import verify_impl  # noqa: E402

if __name__ == '__main__':
    run(verify_impl.main)
sys.modules[__name__] = verify_impl  # `import verify` gives the implementation, functions and all

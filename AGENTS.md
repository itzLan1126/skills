# AGENTS.md

This repo contains personal skills in the [Agent Skills](https://agentskills.io/specification) format.

## Layout

| Item        | Location                    |
| ----------- | --------------------------- |
| Skill entry | `skills/<name>/SKILL.md`    |
| References  | `skills/<name>/references/` |
| Scripts     | `skills/<name>/scripts/`    |
| Tests       | `tests/`                    |

## Skill Preferences

- **Intent vs. Execution**: Use AI to interpret intent and context (e.g., identify target PR from conversation). Prefer deterministic tools (scripts, CLIs, tests, linters) for execution and validation.
- **Fix the Tool First**: When changing a script would reduce agent uncertainty or improve efficiency, change the script instead of adding instructions to `SKILL.md`.
- **Scripts**: Put deterministic steps in `scripts/`, invoke them with relative paths, and add behavior tests in `tests/`.
- **Script layout**: `<script>.py` is a thin entry point and `<script>_impl.py` holds the code, because Python caches bytecode only for imported modules. Import slow standard-library modules (`argparse`, `subprocess`, `pathlib`, `hashlib`, `shutil`) only where needed. `fastcli.py` provides argument parsing and parallel commands; keep every copy identical (`tests/test_fastcli.py` checks).
- **Script output**: Print every status as one `[TAG] <content>` line, with `report()` or `fail()` from `fastcli.py` (`echo` in Bash). Shared tags: `ERROR` (the script stopped or failed), `USAGE`, `WARN`, `NOTE`, `PASS`/`FAIL` (result of one check), `SKIP`, `DONE`, `SUMMARY`. Add a script-specific tag only for an event or item these do not cover, such as `[STALLED]` or `[HUNK]`. Leave data (JSON, patches, tables) and `--help` untagged. Exit codes carry the overall result.
- **Links**: Keep every relative file path valid (unverified by tests).
- **Spec**: `tests/test_spec.py` is the source of truth for naming, frontmatter, and length rules. Read it before authoring a skill.

## Verification

After adding or modifying a skill, run tests until they pass:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

If `.venv` is missing, initialize it first:

```bash
uv venv && uv pip install -r requirements.txt
```

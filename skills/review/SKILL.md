---
name: review
description: Guide the user through reviewing a change themselves, one file or function at a time, with the intent, change map, callers, and tests they need to judge it. Use when the user says they will review a diff ("show me the full diff, I'll review it", "walk me through this change", "explain this change") or asks for a guided review of a branch, commit, or PR. For an AI-written review verdict, use code-review instead.
---

# Review

The user reviews; you navigate. You supply facts, order, and pointers; the user supplies the judgement. If it is unclear whether the user wants to review the change themselves or wants your verdict, ask once; a verdict belongs to `code-review`.

`<skill-dir>` is the directory containing this file. Run the bundled script from the repository root:

```bash
python3 <skill-dir>/scripts/review_map.py [<target>] [--expect <patch hash>] [--extract <ids> | --check-coverage <ids>]
```

Place `<target>` before options. `<ids>` is one comma-separated argument (for example `--extract H1,H2,U1`). Pass `--expect <patch hash>` (the 12-hex value after `patch` on the map's first `[SUMMARY]` line) on every `--extract` and `--check-coverage` call. The script emits stable IDs: `H` (diff hunk), `U` (untracked text file), `G` (generated file, skim), `B` (binary file), and `E` (non-hunk change: pure rename, mode change, or empty file).

## 1. Pin the target

Choose `<target>` from the user's request:

- Explicit range: `--staged` (index vs `HEAD`, no untracked files), `REV` (`REV` vs working tree plus untracked files), or `A..B` / `A...B` (three-dot uses merge-base).
- The change just made in this conversation: `<commit before it>..HEAD` if committed, otherwise omit `<target>`.
- Default (no scope given): omit `<target>` (working tree and index vs `HEAD`, plus untracked files).
- PR: run `gh pr view <n> --json baseRefName,baseRefOid,headRefOid`. Continue only if `headRefOid` equals `git rev-parse HEAD`; `<target>` is then `<baseRefOid>...HEAD`, the base tip GitHub compares against (a local `origin/<baseRefName>` may be stale and pull already-merged upstream commits into the review). If the PR is not checked out locally, ask the user to check it out. If `git cat-file -e <baseRefOid>^{commit}` fails, ask them to run `git fetch origin <baseRefName>`.

Run `python3 <skill-dir>/scripts/review_map.py [<target>]`.

| Exit | Meaning                                                                                                                                                                                                                                   |
| ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0`  | Map produced (pinned SHA, `patch` hash, per-file hashes, IDs, risk tags), or `--check-coverage` printed `[PASS] coverage: complete`.                                                                                                             |
| `1`  | Empty diff (in Step 1, tell the user there are no reviewable changes and stop), or `--check-coverage` printed `[FAIL]` lines (`missing`, `duplicate`, or `unknown`).                                                                                        |
| `2`  | Map changed (`[ERROR] map changed: expected <hash>, now <current>; rerun the map` on stderr, empty stdout — rerun the map and migrate the ledger), or bad arguments, invalid ref, unresolved merge conflict, or not a git repository (relay stderr and stop).                |

**Drift:** Any edit to the target can renumber IDs. On a `map changed` exit `2` or after any code edit, rerun `review_map.py [<target>]` and **migrate the ledger** by `(file path, file hash)`: for each file whose hash is unchanged, map its units to the new IDs by position within that file and keep their status; for each file whose hash changed, mark its reviewed units `stale` and inform the user.

**Done when:** the map command exits `0`.

## 2. Build context and agree the agenda

Fit this on one screen:

1. **Intent**: one sentence with its source (conversation, commit, PR, spec), or "no stated intent found".
2. **Direction**: ask whether this change should exist and is heading the right way. A no ends the review.
3. **Evidence**: the tests, builds, or screenshots actually run for this change, with results; or "⚠ no verification evidence seen", and offer to run the project's test command.
4. **Map**: groups by role (core, caller fallout, tests, config, generated) with line counts. Generated and lock files are marked skim.
5. **Trunk or leaf**: count symbol matches for each changed public symbol on the target's right side (`git grep --untracked -h -o -w -e A -e B | sort | uniq -c` for default or `REV`, `--cached` for `--staged`, or `git grep -h -o -w -e A -e B <B> | sort | uniq -c` for `A..B` / `A...B`) and state the basis as symbol match counts (for example, "`parse_config`: 12 symbol matches → trunk"). Widely depended-on code, entry points, shared state, auth, payments, CI, and migrations are **trunk**; isolated feature code, one-off UI, and test helpers are **leaf**.
6. **Agenda**: ordered **units** (semantic change groups of ~1 screen / ≤ ~50 diff lines; split larger ones), each listing its IDs. Order: anchor change first (definitions before consumers, core before fallout); a trunk or risk-tagged unit that needs no earlier unit moves forward; tests sit right after the code they cover; generated files last. Over budget (> 400 reviewable lines): split all units into rounds of ≤ 400 reviewable lines (any single ID exceeding 400 lines forms its own round for user confirmation first) and let the user pick this round; the remaining rounds are deferred.
7. Offer a module explainer (3–6 steps with `path:line`) when the user is new to this area.

Run `python3 <skill-dir>/scripts/review_map.py [<target>] --expect <patch hash> --check-coverage <all IDs>` with the combined IDs of every round. Exit `1` prints a `[FAIL]` line for each non-empty `missing`, `duplicate`, or `unknown` list — fix the agenda until it prints `[PASS] coverage: complete` (exit `0`).

**Done when:** `--check-coverage` exits `0` and the user confirms direction and agenda (they may merge, split, reorder, or drop units; record dropped units as `skipped` and include their IDs in `--check-coverage`).

**Fast path:** ≤ 50 reviewable lines (over-budget rules take precedence). Still verify coverage, skip agenda confirmation, and deliver Step 2 and the Step 3 unit in one reply.

## 3. Walk one unit per reply

1. **Header**: unit name, position (`3/7`), `trunk` or `leaf`, risk tags.
2. **Diff**: the verbatim output of `python3 <skill-dir>/scripts/review_map.py [<target>] --expect <patch hash> --extract <unit IDs>`. For a heavily rewritten function, you may append the full new version after the diff and list removed branches and calls.
3. **Context card**: only positively observed facts from `git grep` on the target's right side or files read this turn, each with `path:line`: the unit's role in the intent, callers and callees, covering tests (or "no covering test found"), and—only when observed—removed branches or calls, signature or return-value changes, or new swallowed errors.
4. **Pointers**: 0–2 neutral questions about specific lines, raised only on an objective signal (changed public signature with callers, removed branch or test, new swallowed error or silent fallback, change outside the intent, risk tag, untested new branch in trunk code).
5. **Ledger**: one progress line in the user's language, for example `进度 3/7 · 已看 H1–H4,U1 · 意见 2 条 · 跳过 0`.

Then wait. When the user:

- asks a question: answer with evidence.
- gives a comment: record it verbatim with `file:line` and their severity.
- asks what you think: give your assessment, labelled as yours.
- answers only "ok"/"next" on a trunk or risk-tagged unit without addressing the pointer: ask one concrete behaviour question, then move on whatever the answer. On a leaf unit, move straight on.
- skips or reorders: follow them; record skipped units in the ledger.
- wants a fix now: record it and confirm now or after the review; after a fix, rerun the map and migrate the ledger (see Step 1), informing the user of any `stale` units.

**Done when:** every unit in this round is reviewed, skimmed, or skipped.

## 4. Close

1. Rerun `python3 <skill-dir>/scripts/review_map.py [<target>]` and migrate the ledger. If it exits `1` (all changes reverted), report that all changes were reverted, skip `--check-coverage`, and output only the recorded review notes. Otherwise list any `stale` units and offer to revisit them.
2. Run `python3 <skill-dir>/scripts/review_map.py [<target>] --expect <patch hash> --check-coverage <ids>` with the reviewed, skimmed, skipped (including units dropped from the agenda), and deferred IDs. Any `missing` ID (exit `1`) is reported as "not reviewed".
3. Report:
   - **Coverage**: reviewed / skimmed / skipped / deferred / not reviewed units (add a line if no trunk unit received a substantive judgement).
   - **Comments**: grouped by file as `file:line — <verbatim words> (<severity>)`.
   - **Open questions**.
   With no comments and no open questions, output only the coverage line.
4. Offer next steps for the user to choose: apply the comments, or run `code-review` for a second opinion now that the user's own pass is done.

## Voice

Facts come unasked; judgement waits for the user. Beyond the context card and pointers above:

- A defect proven by a run (failing test, type error): state it at once, with command and output.
- Your overall judgement of a unit or the change: only after the user has given theirs, or when asked, labelled "my view".
- Style and naming: only when asked.
- Approval words ("looks good", "LGTM", "safe to merge") are the user's to say.

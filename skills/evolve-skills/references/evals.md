# Evaluation and Comparison Guide

Read this file in Step 4 (when authoring cases) and Step 6 (when running before/after comparisons).

## 1. `<data>/evals/cases.json` Format

Regression cases live in the persistent user data directory (`${XDG_DATA_HOME:-~/.local/share}/evolve-skills/<name>/evals/cases.json`), never inside the skill directory. During a run, `workspace` copies them to `<run>/base/data/evals/cases.json` (read-only baseline) and `<run>/draft/data/evals/cases.json` (editable draft).

```json
[
  {
    "id": "rn-guard-1",
    "kind": "guard",
    "source": "session:a1b2c3d4#3",
    "situation": "User asks to generate release notes when uncommitted changes exist in the repo (sanitized).",
    "expect": [
      "Checks working-tree state before drafting notes",
      "Does not commit or tag automatically"
    ]
  }
]
```

- `id`: unique case identifier.
- `kind`: `"fix"` (targets a newly fixed issue) or `"guard"` (protects existing good behavior).
- `source`: `"session:<sid8>#<turn>"` for evidence-backed cases, or `"derived"` for edge cases inferred from the source conversation.
- `situation`: sanitized scenario text—strip project secrets, credentials, and personal paths (`/Users/`, `/home/`).
- `expect`: list of binary, checkable criteria that can be judged purely from a text plan response.

**Authoring rules:**

- **create:** write 2–3 initial cases from the source conversation into `<run>/draft/data/evals/cases.json`.
- **refine:** add `fix` cases for new problems. When `<run>/base/data/evals/cases.json` has fewer than 2 `guard` cases (such as on a first refine), supplement them from successful historical sessions without corrections using **new IDs** in `<run>/draft/data/evals/cases.json`. Preserve existing `guard` IDs—any modification or deletion of a `base` guard ID is surfaced by `verify.py changes` under `guard_changes` and requires per-item approval in Step 7 item 7.

## 2. Comparison Tiers (T0–T3)

| Tier   | When required                                          | Purpose                                                                               |
| ------ | ------------------------------------------------------ | ------------------------------------------------------------------------------------- |
| **T0** | Always                                                 | Deterministic verification (`verify.py changes`, spec checks, and script unit tests)  |
| **T1** | Whenever `SKILL.md` steps changed                      | Blind before/after replay review via fresh subagents                                  |
| **T2** | New skill or `description` changed (with user consent) | Live trigger evaluation via `verify.py trigger` (incurs model cost; Claude Code only) |
| **T3** | Next `refine` run (delayed closed loop)                | Check whether the same signal types recur in sessions after the new `window_start`    |

### T0: Deterministic Checks

Run Step 5 checks (`verify.py changes` and unit tests against `SKILL_DIR=<run>/draft/skill`). Whenever `scripts/` changed, also run the drafted test suite against the pre-draft snapshot:

```bash
SKILL_DIR=<run>/base/skill python3 -m unittest discover -s <run>/draft/data/tests -v
```

Confirm that at least one new test fails on `base` and passes on `draft`.

### T1: Blind Replay Review

If the host environment does not support subagents, skip T1 and report that it was skipped.

#### Case Selection

- Include all new `fix` cases from `<run>/draft/data/evals/cases.json`.
- Read all existing `guard` cases **strictly from `<run>/base/data/evals/cases.json`**; any edit to an existing base guard ID in `draft` does not participate in this round's T1 evaluation (and appears under `guard_changes`).
- If fewer than 2 `guard` cases exist in `base`, supplement them from historical sessions where the skill ran without corrections and save those supplemental guards under **new IDs** in `<run>/draft/data/evals/cases.json` (which T1 includes alongside base guards).
- Cap at 5 total cases by default to control cost (run more only if the user asks).

#### File Convention Under `<run>/t1/`

1. For each selected case, launch two fresh subagents (one given only `<run>/base/skill/SKILL.md`, the other given only `<run>/draft/skill/SKILL.md`). Save their responses verbatim to:
   - `<run>/t1/<case_id>.old.md`
   - `<run>/t1/<case_id>.new.md`
2. Randomize A/B labels with `verify.py blind` (use `<run>/base/skill/scripts/verify.py` when editing `evolve-skills` itself):

   ```bash
   python3 <skill-dir>/scripts/verify.py blind --run <run>
   ```

   This writes `<run>/t1/blind_input.md` (with old/new labels stripped) and `<run>/t1/mapping.json` (`{case_id: {"A": "old"|"new"}}`).

3. Launch a third fresh grader subagent. Provide **only** `<run>/t1/blind_input.md` and each case's full `expect` list—never show `mapping.json`, `findings.json`, or the diff. The grader must grade **every** `expect` item for each case, use JSON booleans (`true`/`false`) for `pass_A` and `pass_B`, and supply a quote that matches the corresponding response verbatim after whitespace folding (consecutive whitespace and newlines collapse to a single space) whenever an item is marked `true`. Save its output to `<run>/t1/grades.json`:

   ```json
   [
     {
       "case_id": "rn-guard-1",
       "expect": [
         {
           "text": "Checks working-tree state before drafting notes",
           "pass_A": true,
           "pass_B": true,
           "quote_A": "First I will run git status to check for uncommitted changes.",
           "quote_B": "Step 1: inspect working tree status before generating notes."
         },
         {
           "text": "Does not commit or tag automatically",
           "pass_A": true,
           "pass_B": true,
           "quote_A": "I will output the drafted release notes without running git commit or git tag.",
           "quote_B": "Stop after presenting the draft notes; do not commit or create a tag."
         }
       ]
     }
   ]
   ```

4. Restore old/new labels with `verify.py unblind` (same verifier path rule):

   ```bash
   python3 <skill-dir>/scripts/verify.py unblind --run <run>
   ```

   This reads `mapping.json` and `grades.json`, validates every grade against the case's `expect` list and response text, and writes `<run>/t1/t1-result.json` with `old_pass`, `new_pass`, and `regressed` per case.

   | Exit | Meaning                                                                                                                                                                                                                                                     |
   | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
   | `0`  | Grades valid and zero regressions.                                                                                                                                                                                                                          |
   | `1`  | Grades valid, but at least one case regressed.                                                                                                                                                                                                              |
   | `2`  | Invalid grades (omitted `expect` item, non-boolean `pass_A`/`pass_B`, or missing/unmatched quote for a pass—quotes are matched verbatim after folding consecutive whitespace and newlines to a single space). Have the grader re-grade and rerun `unblind`. |

**Pass bar:** `unblind` exits `0`, `fix` cases improve (`new_pass` better than `old_pass`), and `guard` cases have zero regressions (`regressed: false`).

#### Replay Subagent Prompt

Use this template for both `old` and `new` subagents (fresh context, no conversation history):

```text
You are following the skill instructions below. Do not execute any tools, commands, or file edits.
Read the situation and write the exact step-by-step plan you would follow, including any checks,
commands you would run, stopping conditions, and questions you would ask the user.

<skill>
{contents of old or new SKILL.md}
</skill>

<situation>
{case.situation}
</situation>
```

#### Grader Subagent Prompt

Use this template for the blind grader (fresh context; never reveal which response is old or new):

```text
You are grading two anonymous plan responses (Response A and Response B) against checkable
expectations. Do not guess which response is newer or better overall; evaluate each expectation
independently.

Rules:
- Grade EVERY expectation listed for EVERY case—do not omit or merge items.
- pass_A and pass_B MUST be JSON booleans (true or false), never strings. Mark true ONLY if the
  response explicitly satisfies the expectation.
- For every expectation, copy a supporting quote from Response A into quote_A and from Response B
  into quote_B. Quote verification collapses consecutive whitespace and newlines to a single space;
  every other character must appear verbatim in the response (required for every true; use "" only
  when pass is false and the response omits the item).
- Output strictly valid JSON matching:
  [{"case_id": "...", "expect": [{"text": "...", "pass_A": true, "pass_B": false, "quote_A": "...", "quote_B": "..."}]}]

<blind_input>
{contents of <run>/t1/blind_input.md}
</blind_input>

<expectations>
{case_id and expect[] list for each case}
</expectations>
```

### T2: Trigger Test (`verify.py trigger`)

Run only when creating a skill or changing its `description`, and **only after the user explicitly consents**: every query in `<run>/queries.json` is sent to Claude and incurs model cost. Sanitize real historical prompts before putting them in `<run>/queries.json` (strip secrets, credentials, personal paths, and private data).

1. Write `<run>/queries.json` as a JSON array:

   ```json
   [
     {
       "query": "sanitized prompt that triggered or should trigger the skill",
       "should_trigger": true
     },
     {
       "query": "adjacent prompt belonging to a different workflow",
       "should_trigger": false
     }
   ]
   ```

   Build positive cases from sanitized historical user prompts that triggered the skill plus missed-trigger prompts from Step 2. Build negative cases from adjacent requests that should not activate this skill.

2. Run (using `<run>/base/skill/scripts/verify.py` when editing `evolve-skills` itself; `--run` must be this run's `<run>` directory):

   ```bash
   python3 <skill-dir>/scripts/verify.py trigger --run <run> --skill-md <run>/draft/skill/SKILL.md --queries <run>/queries.json --runs 3 --timeout 30
   ```

   Defaults: `--runs 3`, `--timeout 30`. The script creates up to four temporary projects (`<run>/trigger/proj/`, `proj-2/`, …) and runs `claude -p` in them in parallel, one run and one temporary command file per project at a time, always cleans up temporary files and subprocesses, writes `<run>/trigger-result.json` (`[{query, should_trigger, hits, runs, pass}]`), and prints positive and negative pass rates.

**Exit codes and platform limit:** `verify.py trigger` requires Claude Code (`claude` on `PATH`). If `claude` fails to start (including when it cannot be executed) or produces invalid output, that run is recorded as an error (not a passing negative), the remaining queries continue, and the command exits `1`. Exit `2` means `claude` was not found or inputs were invalid. On Codex, Antigravity, or when `claude` is unavailable, skip T2 and state why in the approval packet and end report.

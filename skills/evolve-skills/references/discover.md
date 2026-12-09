# Discover Workflows Rubric

Read this file only in the **discover** branch.

## Read-Only Contract

`discover` is strictly read-only:

- Do not create a `<run>` directory.
- Do not create or modify any skill, `AGENTS.md`, config, or data file.
- Stop after presenting the candidate table; enter **create** or **refine** only after the user explicitly picks a candidate.

## 1. Scan and Cluster

Run:

```bash
python3 <skill-dir>/scripts/sessions.py scan --since 30d
```

Optional flags only when requested by the user: `--source claude|codex|antigravity|all`, `--project SUBSTR`, `--include-automated`.

Inspect each session's `first_user_msg`, `skills`, `project`, `started_at`, `user_turns`, and `signal_counts`. Cluster sessions semantically by underlying workflow—group tasks with the same goal even when phrased differently or mixing languages. Compare clusters against existing skills so extensions are not proposed as duplicate new skills.

## 2. Four-Way Classification

Classify every cluster into exactly one category:

| Category                | Criteria                                                                                                                                                                                 | Action                                                            |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------- |
| **New skill**           | Repeatable multi-step workflow or judgment rubric appearing in ≥ 2 sessions (or a substantial confirmed workflow worth reusing), portable across tasks, not covered by an existing skill | Recommend for **create**; list scriptable parts                   |
| **Extend existing**     | Recurring steps, edge cases, or friction clearly inside an existing skill's scope (avoids splitting context load)                                                                        | Recommend for **refine** (note if remote-installed / unsupported) |
| **Not a skill**         | Project or environment setup: `AGENTS.md` / `CLAUDE.md` rules, lint/format configs, CI checks, permissions, local env                                                                    | List where it belongs; do not propose a skill or edit files       |
| **Not worth capturing** | One-off tasks, trivial single-command actions, pure conversation summaries, or behavior the model already handles well                                                                   | Omit from proposals (mention briefly only if obvious noise)       |

## 3. Candidate Table Format

Present actionable candidates (`New skill`, `Extend existing`) first in a table, followed by a brief section for `Not a skill` (and notable `Not worth capturing` items if helpful):

```markdown
| Candidate       | Category        | Evidence                                                                  | Workflow Summary                                   | Scriptable Parts                  |
| --------------- | --------------- | ------------------------------------------------------------------------- | -------------------------------------------------- | --------------------------------- |
| `release-audit` | New skill       | 3 sessions (2026-11-19, 12-02, 12-08; `a1b2c3d4`, `e5f6a7b8`, `90ab12cd`) | Pre-release check of links, secrets, and changelog | Path/secret scan, changelog check |
| `my-skill`      | Extend existing | 2 sessions (2026-11-25, 12-04; `11223344`, `55667788`)                    | Missing dry-run branch before writes               | Flag parsing and diff preview     |
```

- **Candidate:** proposed kebab-case name (`[a-z0-9]+(-[a-z0-9]+)*`) for new skills, or the existing skill name.
- **Evidence:** session count, dates, and `<sid8>` IDs.
- **Scriptable Parts:** deterministic parsing, checking, or state operations that belong in `scripts/` rather than prose (write `None` if purely judgment-based).

End by asking the user which candidate—if any—they want to turn into a new skill (**create**) or refine (**refine**).

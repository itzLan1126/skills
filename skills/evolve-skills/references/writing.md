# Skill Writing Rules

Read this file in Step 4 before drafting or editing a skill.

## Spec Limits

- `name`: lowercase alphanumeric with single hyphens (`[a-z0-9]+(-[a-z0-9]+)*`), 1–64 chars, identical to the skill directory name; avoid reserved names containing `claude` or `anthropic`.
- `description`: 1–1024 chars, non-empty string. `compatibility` (if used): 1–500 chars.
- `SKILL.md`: hard limit 500 lines; aim for ≤ 200 lines. Keep optional frontmatter fields (`license`, `compatibility`, `metadata`, `allowed-tools`) only when needed.

## Description (Always-Loaded Trigger)

- Write in third person. State **what** the skill does and **when** to use it.
- Front-load the leading action or domain term.
- Include one trigger phrase per distinct branch; collapse synonyms and cut filler.
- Add brief exclusions when adjacent tasks would cause false triggers.

## Steps and Completion Criteria

- Write the core workflow as ordered imperative steps.
- End every step with a checkable **Done when:** condition (a file, exit code, or observable state—never vague bounds like "understood").
- Phrase instructions positively (state what to do). Reserve prohibitions for hard guardrails and pair each with the positive alternative.
- Move deterministic parsing, validation, and state checks into `scripts/` invoked via relative paths rather than prose.

## Progressive Disclosure and Structure

- Inline only what every branch needs in `SKILL.md`; push branch-specific rubrics, templates, and schemas into `references/` behind explicit conditional links ("Read `references/foo.md` when...").
- Keep each rule in a single source of truth; co-locate a concept's rules and caveats under one heading.

## Pruning and Portability

- Delete no-op sentences (rules the model already follows by default); cut the entire sentence rather than trimming words.
- Before adding a new section, check whether an existing section can be merged, sharpened, or deleted.
- Strip project-specific names, personal absolute paths (`/Users/`, `/home/`), and credentials. Keep `evals/` and `tests/` out of the skill directory.

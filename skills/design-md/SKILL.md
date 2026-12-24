---
name: design-md
description: Create or improve a project's DESIGN.md, the design spec coding agents follow when building UI. Use when drafting a DESIGN.md from scratch or from existing CSS, auditing or updating one, migrating it to the DESIGN.md format, or turning design principles into tokens and rules. Not for writing UI code or reviewing screenshots.
compatibility: Requires uv and shell access. Initial dependency installation may require network access.
---

# DESIGN.md

Turn design intent into **tokens** (values an agent would otherwise guess) and **decidable rules** (which token serves which relationship). Follow the [DESIGN.md format](https://github.com/google-labs-code/design.md) with the conventions in [references/format.md](references/format.md).

**Documentation split:** `DESIGN.md` contains only design a visitor can see or feel. Build commands, tests, file paths, and implementation mechanics belong in `AGENTS.md`. A project-defined split rule in `AGENTS.md` or `CLAUDE.md` overrides this default.

`<skill-dir>` is the directory containing this file. Run the bundled script with:

```bash
uv run --script "<skill-dir>/scripts/design_md.py" <subcommand> ...
```

## 1. Locate

Inspect the repository for `DESIGN.md` (and variants such as `DESIGN.dark.md`), any documentation-split rule in `AGENTS.md` or `CLAUDE.md`, style sources (CSS, Tailwind v4 `@theme`, token files), and the target platform. Choose the mode:

| Situation                                                    | Mode                          |
| ------------------------------------------------------------ | ----------------------------- |
| No `DESIGN.md`, no meaningful styles                         | Create from scratch (Step 2b) |
| No `DESIGN.md`, styles exist                                 | Create from code (Step 2a)    |
| `DESIGN.md` exists, broad audit or format migration          | Optimize: full audit          |
| `DESIGN.md` exists, scoped change (new color, role, surface) | Optimize: targeted update     |

For native (non-web) projects, express logical points with `px` units and skip `inventory`.

**Done when:** the chosen mode and active documentation-split rule are stated to the user in one sentence.

## 2a. Create from Code: Inventory

```bash
uv run --script "<skill-dir>/scripts/design_md.py" inventory <style dirs>
```

Without `--design`, `inventory` prints a per-category frequency table with up to three `file:line` sites per value and exits `0` (including `calc()`/`clamp()`/`min()`/`max()` and unsupported color forms).

- Cluster near values into intentional scale steps and name each step by role.
- List one-off values (such as `13px` or `17px`) for the user to fold into the scale or keep.
- Converge existing defects (such as 18 near-identical grays) rather than enshrining them as the spec.

**Done when:** every value occurring twice or more maps to a token or appears on a "converge in code" list for the user (kept out of `DESIGN.md`).

## 2b. Create from Scratch: Direction

Ask, in a single round, only what changes the spec:

1. Product and audience.
2. One specific reference (a concrete object, publication, or craft tradition—not adjectives). Propose 2–3 concrete references if the user has none.
3. Light-only or dual light/dark themes.
4. Information density.
5. Fixed brand colors or typefaces, if any.

**Done when:** the Overview can name a specific reference, the audience, and the intended feeling without vague adjectives.

## 3. Draft

Read [references/format.md](references/format.md) and [references/principles.md](references/principles.md).

- Put tokens in YAML front matter by default; keep an existing file's layout when updating.
- In prose, cite tokens as `{colors.accent}` and state which token serves which relationship.
- Write every rule as `condition → choice` with a counter-example. A rule qualifies only if two independent agents facing a concrete element make the same choice from it.
- Include optional sections only for features the product actually has. Use front matter `omitted` only for the six token categories (`colors`, `typography`, `spacing`, `rounded`, `motion`, `components`).

**Done when:** `Overview`, `Colors`, `Typography`, `Layout`, and `Accessibility` exist; every optional section matches a real product need; and every item in [references/principles.md](references/principles.md) is either written or judged not applicable.

## 4. Verify

Run all three checks for both Create and Optimize:

1. **Contrast, theme parity, references, and high-precision leaks:** derive every foreground/background pair implied by prose—including inverse surfaces (dark code blocks, tooltips, dark footers)—and classify large text (`--large`) and UI borders/focus rings/icons (`--non-text`). Component `backgroundColor`/`textColor` pairs are checked automatically. Supported color forms: hex, `rgb()`/`rgba()`, `hsl()`/`hsla()`, `oklch()`, and CSS named colors; `color-mix()`, `var()`, and alpha backgrounds produce `[SKIP]`.

   ```bash
   uv run --script "<skill-dir>/scripts/design_md.py" check DESIGN.md \
     --pair text:background --pair muted:background \
     --large accent:background --non-text border:background
   ```

   Output lines begin with `[PASS]`, `[FAIL]`, `[SKIP]`, `[WARN]`, and end with `[SUMMARY]`.

   | Exit | Meaning                                                                                               |
   | ---- | ----------------------------------------------------------------------------------------------------- |
   | `0`  | No `FAIL`. Still resolve every `[SKIP]` (requested or automatic component pair) and review `[WARN]`.  |
   | `1`  | `FAIL`: contrast, theme parity, duplicate key, or broken ref. Fix and rerun.                          |
   | `2`  | Bad input: unknown token, no pairs or component pairs, YAML error, or missing PyYAML.                 |

   Exit `0` alone is not sufficient: every `[SKIP]` line—whether from a requested pair or an automatic component pair—must be resolved by converting the color to a supported form or recording a user-confirmed exception.

2. **Official linter (when Node is available):** run `npx @google/design.md lint DESIGN.md`. Require zero errors; resolve warnings or document why each is ignorable per [references/format.md](references/format.md). If Node is unavailable, skip this step and state so in the report.
3. **Manual checks:** inspect every section against the leak cases in [references/review.md](references/review.md), and verify all `{...}` references in prose by reading (no tool validates prose token references—only YAML token references are checked).

**Done when:** `check` exits `0` with every `[SKIP]` resolved (requested and automatic component pairs), lint has zero errors (when lint ran), prose `{...}` references and leak cases are checked, and any user-confirmed exceptions are recorded under "Acceptable differences" in `DESIGN.md`.

## Optimize

### Full Audit

1. Run Step 4 checks 1 and 2 to capture the baseline (`FAIL`, `WARN`, and lint error counts).
2. When style sources exist, run:

   ```bash
   uv run --script "<skill-dir>/scripts/design_md.py" inventory <style dirs> --design DESIGN.md
   ```

   With `--design`, `inventory` has three outcomes: `[OFF-SCALE] ...` lines then `[SUMMARY] <n> off-scale` (exit `0` if none, `1` if off-scale values exist); `[FAIL]` lines and exit `2` for a duplicate key or a broken ref in a scale token (broken refs solely inside `components` do not block `inventory`); or `[ERROR]` on stderr and exit `2` for a missing path or unreadable YAML. A category with no tokens in `DESIGN.md` reports every judgeable extracted value as off-scale (exposing spec gaps). `em` values compare only against `em` tokens; `motion` reads `motion.<name>.duration` plus legacy bare `motion.<name>: 160ms` strings (`delay` never sets a step). Never judged: offsets, standard Tailwind classes, `calc()`/`clamp()`/`min()`/`max()`, and unsupported colors (`color-mix()`, `var()`, Tailwind arbitrary colors with an opacity modifier such as `bg-[#f00]/50`)—listed in frequency tables but never flagged off-scale. Named colors are normalized to hex and judged like any color; `<style lang="scss|sass|less">` blocks are parsed with that language's comments; the `font` shorthand contributes its font size. Promote relied-on values into tokens; record off-scale values on the "converge in code" list without editing application code.
3. Audit every section against [references/review.md](references/review.md): decidability, tokens lacking usage guidance, adjectives substituting for a reference, implementation leaks, and the document-level Deletion Test (mandatory compression pass above ~300 lines).
4. Report findings ordered by severity:
   1. Makes agents guess or err
   2. Breaks the documentation split
   3. Redundant
   4. Wording
5. Edit `DESIGN.md` (an optimize request authorizes editing). Present a plan and wait for confirmation before large format migrations (renaming sections or properties, or merging `DESIGN.dark.md`). Preserve existing brand colors, typefaces, and character.
6. Rerun Step 4.

**Done when:** `check` exits `0` with every `[SKIP]` resolved (requested and automatic component pairs), lint has zero errors (when lint ran), every finding is resolved or carries a stated reason, and content to move to `AGENTS.md` is listed for the user.

### Targeted Update

Save a copy of the old `DESIGN.md` before editing (for `diff`), then edit only the affected tokens and rules. Rerun `check` with the affected pairs (theme parity still validates the full file). Verify affected prose `{...}` references and `motion` rules by reading. When Node is available, run `npx @google/design.md diff <old> <new>` (`diff` does not cover `motion` or prose) and rerun lint to confirm no unintended regressions.

**Done when:** `check` exits `0`, every affected pair `[PASS]`es and every `[SKIP]` (requested or automatic component pair) is resolved via conversion or confirmed exception, affected prose and `motion` are reviewed, and lint error/warning counts did not increase (when lint ran).

## Report

Summarize: mode, what changed and why, `check` and lint results (or that lint was skipped), confirmed exceptions, the "converge in code" list, and the "move to `AGENTS.md`" list.

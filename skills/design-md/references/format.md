# DESIGN.md Format Conventions

This skill follows the [google-labs-code/design.md](https://github.com/google-labs-code/design.md) format and adds conventions for dual themes, accessibility, and documentation boundaries.

Do not treat this file as a full copy of the specification—the spec evolves. Fetch the live spec with `npx @google/design.md spec` or read `docs/spec.md` in the upstream repository. For DTCG or Tailwind export, use `npx @google/design.md export --format dtcg DESIGN.md` (also `--format css-tailwind`).

## 1. Skeleton Example

New files place tokens in YAML front matter and reference them in prose with `{path.to.token}`. Existing files that use interleaved fenced blocks may keep that layout; `design_md.py` parses front matter plus fenced blocks whose info string's first word is exact lowercase `yaml` or `yml` (` ```yaml.example ` and ` ```YAML ` are treated as ordinary code, not token blocks). Each top-level YAML key may appear at most once across all blocks.

```markdown
---
version: alpha
name: Field Notes
description: Editorial note-taking app with restrained typographic hierarchy.
omitted:
  - section: motion
    reason: Instant state changes only; no animated transitions.
  - components
colors:
  accent: "#2563EB"
  on-accent: "#FFFFFF"
  light:
    background: "#FAF9F6"
    surface: "#F2EFE9"
    text: "#18181B"
    muted: "#52525B"
    border: "#87857F"
  dark:
    background: "#121214"
    surface: "#1B1B1F"
    text: "#F4F4F5"
    muted: "#A1A1AA"
    border: "#6E6E77"
typography:
  heading-lg:
    fontFamily: "Source Serif 4, Georgia, serif"
    fontSize: 28px
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: -0.01em
  body:
    fontFamily: "Inter, system-ui, sans-serif"
    fontSize: 16px
    fontWeight: 400
    lineHeight: 1.55
spacing:
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 40px
rounded:
  sm: 4px
  md: 8px
---

## Overview

A pocket field notebook for independent researchers reading and annotating long-form notes at a desk. Calm, editorial, and unhurried—the interface recedes so the notes carry the page.

## Colors

- **Canvas and text:** In light theme, pair `{colors.light.background}` with `{colors.light.text}` for primary reading copy and `{colors.light.muted}` for timestamps and metadata; in dark theme, pair `{colors.dark.background}` with `{colors.dark.text}` and `{colors.dark.muted}`.
- **Accent quota:** `{colors.accent}` appears only as the solid fill of the single primary action button per view (with `{colors.on-accent}` text) and as the active navigation indicator/focus ring—never on decorative badges or headings.

## Typography

- Use `{typography.body}` for all reading prose, constrained to 55–68 characters per line.
- Use `{typography.heading-lg}` for document titles; set section titles with weight rather than oversized jumps.

## Layout

- Group spacing follows a 1.5× minimum ratio: `{spacing.sm}` within a unit, `{spacing.md}` between related items, `{spacing.lg}` between groups, and `{spacing.xl}` between sections.
- Prefer `{spacing.lg}` or tonal surface separation (`{colors.light.surface}` in light, `{colors.dark.surface}` in dark) before adding border lines (`{colors.light.border}` in light, `{colors.dark.border}` in dark).

## Accessibility

- Body copy meets WCAG 2.2 AA (≥4.5:1); large headings and UI borders/focus rings meet ≥3:1 in both themes.
- Interactive elements always show a visible focus ring; status is never conveyed by color alone.
```

### Schema Constraints That Commonly Break Migrations

| Category     | Valid schema                                                                                                      | Common mistake                                      |
| ------------ | ----------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- |
| `Dimension`  | Units `px`, `em`, `rem` only                                                                                      | Using `ch`, `%`, or `vw` inside dimension tokens    |
| `typography` | `fontFamily`, `fontSize`, `fontWeight`, `lineHeight`, `letterSpacing`, `fontFeature`, `fontVariation` per role    | Top-level `family` string, or `size`/`weight`/`tracking` |
| `motion`        | Object with `duration` (`ms`), `delay` (`ms`), `timingFunction` (official format; `inventory` also reads legacy bare `motion.<name>: 160ms` strings as duration steps, and `delay` never sets a step) | Bare string like `feedback: 150ms` in new specs           |
| Grouping        | Flat (`primary-light`) or nested (`primary.light`), never both producing the same flattened key                                                                                                      | Defining colliding flat and nested paths                  |
| Component refs  | Inside `components`, `typography: "{typography.label}"` (a typography object) and motion entries may be referenced as a whole; other group references are errors                                      | Referencing a color or `rounded` group (e.g., `"{rounded.controls}"`) |
| YAML 1.1 keys   | Quote token names that YAML 1.1 parses as booleans (`"on"`, `"off"`, `"yes"`, `"no"`)                                                                                                                | Unquoted `on:` / `off:` keys (read as booleans by PyYAML) |

## 2. Section Order

Every section uses a `##` heading (an optional `#` document title is ignored by the parser). Omit sections that do not apply to the product. Keep the sections you include in this order:

1. `## Overview` *(alias: `Brand & Style`)* — **Core**
2. `## Colors` — **Core**
3. `## Typography` — **Core**
4. `## Layout` *(alias: `Layout & Spacing`)* — **Core**
5. `## Elevation & Depth` *(alias: `Elevation`)*
6. `## Shapes`
7. `## Motion & Micro-interaction` *(aliases: `Motion & Micro-interactions`, `Motion`)*
8. `## Voice & Content Strategy`
9. `## Components`
10. `## Accessibility` — **Core (skill convention)**
11. `## Do's and Don'ts`

The official linter's `section-order` rule resolves known aliases and filters out unknown section headings before checking sequence, so adding `## Accessibility` never triggers an order warning. Place `## Accessibility` after `## Components` and before `## Do's and Don'ts` (or after `## Voice & Content Strategy` when `## Components` is omitted).

## 3. Themes and Inverse Surfaces

### Light and Dark Themes in One File

Store both themes in one `DESIGN.md` using `colors.light` and `colors.dark` sub-maps. Keep mode-agnostic colors (such as a fixed brand accent) at the top level under `colors`.

- `colors.light` and `colors.dark` must expose the **exact same leaf key paths**. `design_md.py check` enforces this parity and fails if only one theme group exists or if any leaf key is missing in either theme.
- When resolving `--pair FG:BG`, `design_md.py check` checks `colors.<theme>.<name>` first and falls back to top-level `colors.<name>`.

### Inverse Surfaces

If a view contains an inverted region—such as a dark code block, tooltip, or dark footer inside a light theme—define explicit tokens for that surface and its foregrounds (for example `inverse-bg` and `inverse-text`, placed under `light` and `dark` if the inverse polarity flips per theme, or at the top level if fixed). Pass those pairs to `design_md.py check --pair` so contrast is verified explicitly.

## 4. The `omitted` Key

Front matter `omitted` only accepts the **six token categories**:

- `colors`
- `typography`
- `spacing`
- `rounded`
- `motion`
- `components`

Entries may be plain strings (`components`) or objects (`{ section: motion, reason: "..." }`). Do not list prose-only sections (such as `overview` or `voice`) in `omitted`—the official linter flags them as `unknown-omission`. Listing a category that also defines tokens triggers `redundant-omission`. Simply omit unneeded prose sections from the Markdown body.

## 5. Official Linter Warnings Safe to Ignore (With Reason)

Zero linter `error` findings are required. Two `warning` rules reflect Material Design 3 assumptions and may be acknowledged with a brief reason when your system intentionally diverges:

- **`missing-primary`:** Fires whenever `colors` is defined without any key segment named `primary`. Safe to ignore when your palette uses semantic role names (such as `text`, `background`, `accent`) instead of `primary`.
- **`orphaned-tokens`:** Runs **only when `components` is non-empty**. Flags color tokens not referenced by any component unless they match an MD3 standard family (`primary`, `secondary`, `tertiary`, `error`, `surface`, `background`, `outline`) or a sibling of a referenced family. With nested groups (such as `colors.dark.background` or `colors.light.surface`), the group prefix prevents the MD3 base-name exemption from matching, so warnings may still appear. Safe to ignore with a brief reason for theme-grouped tokens and page-level semantic tokens (such as `muted` or `rule`) used in prose and layout rather than component entries.

All other warnings should be resolved or explicitly justified.

## 6. Documentation Split (`DESIGN.md` vs `AGENTS.md`)

By default, `DESIGN.md` documents only what a visitor can see or feel:

- **Belongs in `DESIGN.md`:** visual reference and tone, color/type/spacing/shape/motion tokens, layout rhythm, interactive states, interface copy rules, visible assets (favicon, OG dimensions), accessibility requirements.
- **Belongs in `AGENTS.md`:** build/test/lint commands, repository layout and source file paths, framework or CSS tooling config, client storage mechanics, CI workflows, verification commands.

A project-specific split rule in `AGENTS.md` or `CLAUDE.md` overrides this default.

### Known Conflict With `web-ui-reviewer`

The external `web-ui-reviewer` skill's check script reports missing "Implementation mapping" (P1) and missing `DESIGN.dark.md` (P2). Both conflict with this skill's conventions (implementation mappings live in `AGENTS.md`, and dual themes live in one `DESIGN.md` under `colors.light` / `colors.dark`). Ignore those two findings when using this format.

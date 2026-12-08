# DESIGN.md Review Rubric

Use this rubric during Step 4 (judgment-based leak check) and Optimize (full audit).

## 1. Decidability Test

Ask of every rule: **if two independent agents apply this rule to the same concrete UI element, will they make the same choice?**

Flag and rewrite any rule that fails:

- **Adjectives standing in for a reference:** words like *clean*, *modern*, *sleek*, *minimal*, *intuitive*, or *polished* describe a vague region rather than a point. Replace with a concrete reference in Overview or a `condition → choice` rule.
- **Tokens without usage prose:** a color, spacing step, or type role defined in YAML with no prose stating *which relationship* it serves forces agents to guess. Either document its role or remove the token.
- **Prose without a boundary or counter-example:** rules like "use spacing carefully" or "keep buttons clear" cannot be verified. Rewrite as `condition → choice` plus one counter-example.
- **Missing inverse or state coverage:** check whether inverted surfaces (dark code blocks, tooltips, dark footers) and interactive states (`hover`, `focus`, `disabled`, `error`, `empty`) are specified whenever the UI uses them.

## 2. Implementation-Leak Cases

Apply the visitor test: **can a visitor—including keyboard, screen-reader, or reduced-motion users—see or feel this?** If yes, keep it (phrased as user-facing effect); if no, move it to `AGENTS.md` (unless a project-defined split rule says otherwise).

`design_md.py check` emits `[WARN]` only for: commands at the start of inline code or a fenced-code line, paths with recognized code file extensions (bare `name.js` only inside code), and known build config filenames. Plain-text commands in prose, 4-space indented code blocks, and extensionless paths (such as `src/components` or `scripts/deploy`) are not caught by the script and must be found by reading. Use this table for those manual checks and borderline judgment calls:

| Content in `DESIGN.md`                                                                                   | Verdict             | Action                                                                                                                                              |
| -------------------------------------------------------------------------------------------------------- | ------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------- |
| Build/test commands, source paths (`src/app.ts`, `src/components`), build config names (`vite.config.*`) | Leak                | Move to `AGENTS.md` (commands at code start, code-extension paths—bare `name.js` in code only—and config names auto-`[WARN]`; check the rest by reading). |
| Storage or runtime mechanics (e.g., "saved in `localStorage`", "SSR hydrated")      | Mechanism leak      | Rewrite as visitor-facing effect (e.g., "Theme choice persists across visits").    |
| `aria-pressed`, `prefers-reduced-motion`, focus/keyboard semantics                  | Visitor-perceptible | Keep. Lead with the user-facing behavior; add the attribute/query in parentheses.  |
| `<h1>`, `<h2>` used to name heading/typographic roles                               | Valid role naming   | Keep.                                                                              |
| `/favicon.svg`, OG image dimensions                                                 | Visitor-visible     | Keep.                                                                              |

## 3. Document-Level Deletion Test & Length Limit

Apply the Deletion Test to `DESIGN.md` itself: **if this sentence, bullet, or section is deleted, would an agent's UI output change?** If not, cut it.

Common bloat to prune:

- Restating defaults every agent already follows unless the project deviates.
- Prose tables that merely repeat YAML token values without adding usage conditions.
- Long, rambling "Don't" lists—usually a symptom that the Overview reference is too vague to carry negative constraints on its own.
- Sections or tokens for components and states the product does not have.

**Soft limit (~300 lines):** if `DESIGN.md` exceeds ~300 lines, run a mandatory compression pass. Merge overlapping rules, remove non-steering prose, and move exhaustive component markup to external `@path` files only if components genuinely require templates.

## 4. Schema & Format Migration Checks

When auditing an existing `DESIGN.md` for format compliance:

- Verify canonical section headings and order (with `## Accessibility` placed per [format.md](format.md)).
- Check `typography` tokens use standard properties (`fontFamily`, `fontSize`, `fontWeight`, `lineHeight`, `letterSpacing`), not shorthand aliases (`size`, `weight`, `tracking`) or a top-level `family` string.
- Check dimension units are `px`, `em`, or `rem` (replace invalid units such as `ch`).
- Check `motion` entries are structured objects (`duration` in `ms`, `delay`, `timingFunction`), not bare strings.
- Check dual themes live in one file (`colors.light` / `colors.dark`) rather than a split `DESIGN.dark.md`.

If fixing these requires a format migration (renaming sections/properties or merging files), present a short migration plan and get user confirmation before editing. Preserve the existing brand colors, typefaces, and visual character—do not replace them with a template aesthetic.

## 5. Finding Severities

Report every audit finding in this order:

1. **Makes agents guess or err** — failing contrast, missing theme parity, broken references, undecidable rules, missing roles or inverse surfaces, schema errors that break tooling.
2. **Breaks the documentation split** — build/test commands, source paths, config files, or internal storage/framework mechanics inside `DESIGN.md`.
3. **Redundant** — duplicated rules, tokens without usage guidance, off-scale or unused tokens, prose failing the document Deletion Test, length past ~300 lines.
4. **Wording** — adjective padding, inconsistent terminology, or verbose phrasing that still yields the right decision.

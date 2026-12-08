# Design Principles Coverage Checklist

Use this checklist while drafting (Step 3) or auditing coverage. Every item must either be translated into a decidable rule in `DESIGN.md` or explicitly judged not applicable to the product.

Format for each item: **Principle** → **Rule template (`condition → choice`)** → **Counter-example**.

## Overview

- **Anchor to a specific reference** `[GL]`
  - *Rule:* State one concrete object, publication, or craft tradition plus the audience and intended feeling so negative constraints follow naturally.
  - *Counter-example:* "Modern, clean, trustworthy, premium UI."
- **Align all four personality levers** `[RU]`
  - *Rule:* Match typeface style, palette mood, corner radius, and copy tone to one coherent register across every view.
  - *Counter-example:* Formal serif headings paired with pill-rounded candy buttons and playful slang.

## Colors

- **Define roles before raw values** `[VC][RU]`
  - *Rule:* Name color tokens by UI role (`background`, `surface`, `text`, `muted`, `border`, `accent`, `status.*`). For interactive-heavy apps, use state steps (e.g., 100–300 backgrounds default/hover/active, 400–600 borders, 700–800 solid fills, 900–1000 secondary/primary text); for small sites, keep 5–8 role tokens to avoid orphans.
  - *Counter-example:* Picking a 5-swatch generator palette and forcing raw hex codes onto unrelated states.
- **Establish hierarchy in grayscale first** `[RU][VC]`
  - *Rule:* Build layout, weight, and neutral contrast so hierarchy holds in monochrome; introduce chromatic color only to mark primary action, selection, status, or data encoding.
  - *Counter-example:* Coloring section headers, cards, and borders to create separation instead of fixing typography and spacing.
- **Enforce an accent quota** `[GL][RU]`
  - *Rule:* Reserve `{colors.accent}` for the single primary action per view and active selection state; use neutral ink elsewhere.
  - *Counter-example:* Applying the accent color to headings, icons, badges, and multiple competing buttons on one screen.
- **Use light tint + dark ink for status** `[RU]`
  - *Rule:* For badges, banners, and inline status alerts, pair a low-saturation tinted background with high-contrast dark text of the same hue rather than white text on a saturated fill.
  - *Counter-example:* Saturated red or yellow pill badges with white text that visually overpower the main CTA.
- **Never encode meaning by color alone** `[VC][RU][WC]`
  - *Rule:* Whenever color signals state (error, success, trend, active tab), pair it with a second cue—icon, shape, underline, or explicit text label.
  - *Counter-example:* Red vs. green numbers without `+`/`-` signs or directional arrows.
- **Keep theme token names identical** `[VC][GL]`
  - *Rule:* Mirror every leaf key between `colors.light.*` and `colors.dark.*` so rules reference semantic roles rather than theme-specific hex values.
  - *Counter-example:* Defining `light.border-subtle` without a matching `dark.border-subtle`.
- **Declare explicit contrast targets** `[WC][TY]`
  - *Rule:* Require ≥4.5:1 for normal text, ≥3:1 for large text (≥24px or ≥18.66px bold), and ≥3:1 for non-text UI boundaries, icons, and focus rings across every theme and inverse surface.
  - *Counter-example:* Specifying muted gray metadata without checking it against both page and elevated card backgrounds.

## Typography

- **Restrict to one family and 2–3 weights** `[TY][RU]`
  - *Rule:* Use one versatile typeface family with 2–3 weights (e.g., 400 body, 500/600 labels, 600/700 headings; avoid <400 at small sizes). Add a second family only when roles contrast clearly (e.g., serif editorial + sans UI, or mono for code/IDs).
  - *Counter-example:* Mixing two similar geometric sans-serifs across five weights.
- **Assign styles by semantic role, not raw size** `[VC][RU][TY]`
  - *Rule:* Pick typography from named role tokens (`display`, `heading`, `body`, `label`, `caption`) and build hierarchy with weight and color before escalating size.
  - *Counter-example:* Hand-picking `15px` or `19px` per element or shrinking secondary labels to `10px` instead of using `{colors.muted}`.
- **Draw sizes from a fixed type scale** `[TY]`
  - *Rule:* Every `fontSize` comes from a documented modular or curated scale so size steps remain distinct and repeatable.
  - *Counter-example:* Adjacent text roles at `14px`, `15px`, `16px`, and `17px`.
- **Set web body text to at least 16px** `[TY]`
  - *Rule:* Keep primary reading copy at `≥16px` on web surfaces; tighten copy or layout rather than shrinking body text to fit density.
  - *Counter-example:* `13px` body paragraphs to cram more cards above the fold.
- **Scale line height inversely with size and proportionally with measure** `[TY][RU][VC]`
  - *Rule:* Set body `lineHeight` around `1.4–1.6` (wider columns toward the upper end) and tighten large headings/display text to `1.1–1.2`.
  - *Counter-example:* Applying a global `1.5` line height to a 48px two-line hero headline so the lines drift apart.
- **Constrain measure to 45–75 characters and left-align prose** `[TY][RU]`
  - *Rule:* Cap prose column width to ~45–75 characters per line and left-align paragraphs; reserve centered text for short headings or single statements, and avoid web justification.
  - *Counter-example:* Full-bleed 120-character paragraphs spanning a 1440px viewport.
- **Default to sentence case; track only short ALL CAPS** `[TY][VC]`
  - *Rule:* Use sentence case for headings, buttons, and labels; leave body tracking at default; add positive `letterSpacing` only to short uppercase labels.
  - *Counter-example:* Adding wide letter spacing to lowercase body text or setting full paragraphs in ALL CAPS.
- **Use tabular numerals for aligned data** `[TY][VC]`
  - *Rule:* Enable tabular figures (`fontFeature: '"tnum"'`) on tables, prices, KPIs, and timers so digits align vertically without jitter.
  - *Counter-example:* Proportional digits in a pricing table where `111` and `888` misalign columns.
- **Align mixed text sizes on the baseline** `[RU][TY]`
  - *Rule:* When text of different sizes sits on the same row (title + timestamp, metric + unit), align on the text baseline rather than vertical center.
  - *Counter-example:* Vertically centering a 12px link next to a 28px heading so the small text floats mid-air.
- **Specify CJK and mixed-script rules when applicable** `[CL]`
  - *Rule:* If the product displays CJK or mixed CJK-Latin text, explicitly specify the CJK fallback font stack, the body line-height adjustment chosen for the script, and whether numeric columns enforce tabular width (do not hardcode a universal number across typefaces).
  - *Counter-example:* Listing only `"Inter"` with Latin-tight leading on a Chinese-English interface.

## Layout

- **Use a finite spacing scale with relational tiers** `[VC][RU][CR]`
  - *Rule:* Limit spacing to 6–10 scale steps and bind relationships: within-group < between-group < section break (each tier ≥1.5× the previous); space above a heading ≥2× space below it; container padding ≥ largest internal gap. Start generous and tighten only until balanced.
  - *Counter-example:* Equal 16px gaps above a subheading, below the subheading, and between form fields so grouping collapses.
- **Cap container width to content need** `[RU][TY]`
  - *Rule:* Give forms, settings, and reading columns an explicit max-width instead of stretching them across wide screens.
  - *Counter-example:* A login form whose email input stretches 1,100px wide because the navbar is full-width.
- **Scale large elements non-proportionally on small screens** `[RU]`
  - *Rule:* Compress large display sizes and section padding more aggressively than body text on mobile; keep small vector icons (e.g., 24px) at their native scale inside a padded badge/container rather than scaling them up to 64px.
  - *Counter-example:* Defining headings as a fixed `2.5em` so mobile headlines wrap into four oversized lines, or blowing up a 24px outline icon to hero size.
- **Distinguish physical and optical alignment** `[CR][TY][VC]`
  - *Rule:* Align rectangular edges to shared grid lines, and optically nudge visually receding forms (circles, play triangles, rounded display letters, opening quotation marks) so they read as aligned.
  - *Counter-example:* Centering a play triangle inside a circular button purely by bounding box so it looks shifted left.
- **Repeat treatment consistently across true peers** `[CR][VC]`
  - *Rule:* Equivalent items share the exact same type role, padding, alignment, and action slot; avoid forcing materially unequal content into identical peer tiles.
  - *Counter-example:* Three pricing or metric blocks where each card uses different label positions and font weights.
- **Separate with space or surface tone before borders** `[RU][VC]`
  - *Rule:* Try spacing, then a subtle background surface shift, before adding a 1px border; draw each shared divider once without overlapping translucent edges.
  - *Counter-example:* Wrapping every section, list row, and stat in 1px gray boxes until the screen resembles a spreadsheet.
- **Enforce a focal-point budget and de-emphasize competitors** `[DS][RU]`
  - *Rule:* Anchor hero and entry views to a single dominant subject by default; permit 2–3 equal-weight subjects only when the view's job is side-by-side comparison or a multi-item collection. When the subject fails to stand out, tone down competing neighbors (lighter color, regular weight) before boosting the subject.
  - *Counter-example:* Making every sidebar item bold dark text and then adding neon color to the active item so it can compete.
- **Preserve reading order and contain overflow responsively** `[RU][VC]`
  - *Rule:* Collapse multi-column layouts to match logical reading order on narrow screens; contain wide tables and code blocks with horizontal scrolling inside their own container rather than clipping or widening the page.
  - *Counter-example:* A data table that pushes the mobile viewport into horizontal page scroll or clips its right columns.

## Elevation & Shapes

- **Default to flat; make borders and elevation earn their place** `[VC][RU]`
  - *Rule:* Keep the page a continuous flat canvas; add a surface fill, border, subtle shadow, or single accent edge only to signal containment, selection, interaction, or warning.
  - *Counter-example:* Nesting shadowed cards inside shadowed containers on a flat content page.
- **Keep corner radii consistent and functional** `[GL][RU][VC]`
  - *Rule:* Choose corner radii strictly from `{rounded.*}` tokens matched to element scale, keep one radius vocabulary per view, and keep chart data marks sharp (`0px`) unless intentionally specified otherwise.
  - *Counter-example:* Mixing sharp 0px cards, 12px inputs, and full-pill dropdowns in the same toolbar.

## Motion

- **Default to stillness** `[VC]`
  - *Rule:* Use `0ms` for local, self-evident state changes (hover, press, focus) where instant feedback feels sharper; animate only to clarify spatial continuity or surface entry/exit.
  - *Counter-example:* Adding 300ms fade-and-scale transitions to every button hover and checkbox toggle.
- **Scale duration by size and distance of change** `[VC][GL]`
  - *Rule:* Name motion tokens by purpose (`state-change`, `surface-enter`, `surface-exit`) with shorter durations for small local transitions and slightly longer decelerating curves for panels or modals; avoid animating layout properties.
  - *Counter-example:* Using the same 400ms linear transition for a tooltip and a full-page drawer.
- **Honor reduced-motion preferences** `[GL][VC]`
  - *Rule:* Under `prefers-reduced-motion: reduce`, collapse non-essential movement to instant changes or subtle opacity fades while preserving full functionality.
  - *Counter-example:* Scroll-triggered slide-ins that stay invisible or still animate when reduced motion is enabled.
- **Forbid looping decorative motion** `[GL][VC]`
  - *Rule:* Never add continuous pulsing dots, auto-scrolling marquees, floating cards, or looping background motion except for genuine in-progress loading indicators.
  - *Counter-example:* A permanently pulsing status badge on a static "Online" label.

## Voice & Content Strategy

- **Name actions with Verb + Object** `[VC][GL]`
  - *Rule:* Every button and menu action uses a specific verb plus its object (e.g., "Delete workspace", "Save filter").
  - *Counter-example:* Generic "OK", "Submit", or bare "Delete" buttons.
- **Write errors as What happened + What to do next** `[VC][GL]`
  - *Rule:* State the specific failure cause in plain terms and provide the concrete recovery step or alternative.
  - *Counter-example:* "Operation failed. Please try again later."
- **State success as the outcome only** `[VC]`
  - *Rule:* Confirmation notices report the resulting state ("Project deleted", "Link copied") and omit redundant filler like "successfully".
  - *Counter-example:* "Your project was deleted successfully!"
- **Design empty states for first action** `[RU][GL]`
  - *Rule:* Explain what belongs in the view, surface one direct creation action, and hide filters, sort controls, or tabs that have nothing to act on.
  - *Counter-example:* Rendering an empty table header, five disabled filter dropdowns, and "No items found."
- **Maintain a single glossary and case convention** `[GL][VC]`
  - *Rule:* Define one canonical term per domain concept and ban synonyms; apply one casing rule consistently across headings, buttons, and menus.
  - *Counter-example:* Calling the same entity "Project", "Workspace", and "Repo" across adjacent screens.
- **Drop redundant `Label: Value` prefixes** `[RU]`
  - *Rule:* Omit field labels when format or context makes the value self-evident (email, price, role under a person's name); keep explicit labels for dense spec tables or dashboards where users scan by attribute name.
  - *Counter-example:* Listing `Name: Jane Doe`, `Email: jane@example.com`, `Phone: 555-0100` in a contact card.

## Components *(Include only when the product defines components)*

- **Specify the full state matrix** `[VC]`
  - *Rule:* Define visual treatment for every applicable interactive state: `default`, `hover`, `active`, `focus`, `disabled`, `loading`, `error`, and `empty`.
  - *Counter-example:* Defining only a button's resting fill and leaving hover, disabled, and loading to guesswork.
- **Separate actions into three visual tiers** `[RU]`
  - *Rule:* Match button prominence to page hierarchy, not semantic excitement: primary (solid high-contrast fill, max one per view), secondary (outlined or muted surface), tertiary (plain text link).
  - *Counter-example:* Placing three solid colored buttons side by side in one dialog footer.
- **De-escalate destructive actions until confirmation** `[RU]`
  - *Rule:* Style destructive actions on normal pages as secondary or tertiary; escalate to high-contrast destructive primary styling only inside the confirmation dialog.
  - *Counter-example:* A bright solid red "Delete account" button competing with "Save changes" on a settings form.

## Accessibility

- **Enforce WCAG 2.2 contrast ratios** `[WC]`
  - *Rule:* Verify ≥4.5:1 for normal text, ≥3:1 for large text, and ≥3:1 for non-text controls, borders, and icons in every theme via `design_md.py check`.
  - *Counter-example:* Light gray input borders at 1.8:1 contrast against white surfaces.
- **Pair color with non-color cues** `[WC][RU][VC]`
  - *Rule:* Every color-coded state or link within prose carries an additional visual cue (icon, pattern, underline, or text).
  - *Counter-example:* Distinguishing inline links from body text solely by a slight hue shift.
- **Keep keyboard focus visible** `[WC][VC]`
  - *Rule:* Every focusable element renders a high-contrast focus indicator (≥3:1) without suppressing browser focus outlines unless replaced by an equivalent ring.
  - *Counter-example:* Setting `outline: none` globally for a "cleaner" look.
- **Specify adequate target sizes** `[WC]`
  - *Rule:* Meet at least WCAG 2.2 AA minimum target size (`24×24px`, or larger on touch-primary surfaces) with clear spacing so adjacent controls do not collide.
  - *Counter-example:* `14×14px` icon-only close buttons packed 4px apart.
- **Respect reduced motion** `[WC][GL]`
  - *Rule:* Provide a complete, legible experience with transitions disabled when `prefers-reduced-motion: reduce` is active.
  - *Counter-example:* Essential state indicators that rely exclusively on motion to show progress.
- **Stabilize contrast for text over imagery** `[RU]`
  - *Rule:* Whenever text sits on a photo or variable background, place a protective scrim/overlay, lower background contrast, or add a soft halo so contrast holds across the entire glyph area.
  - *Counter-example:* White hero headline placed directly over an unscreened bright photograph.

## Restraint

- **Apply the Deletion Test to UI elements** `[DS]`
  - *Rule:* Cut any UI element whose absence leaves comprehension, visible system state, wayfinding, and the user's ability to finish the task intact.
  - *Counter-example:* Adding decorative corner icons, redundant summary banners, and divider rules to fill empty space.
- **Ban generic AI default styling** `[VC][RU][GL]`
  - *Rule:* Explicitly rule out unmotivated tropes that clash with the reference: decorative gradients, nested cards inside cards, all-caps tracked eyebrow tags on every section, glow/glass effects, and ornamental shadows.
  - *Counter-example:* Leaving decoration unconstrained so agents default to purple gradients and glowing 3-column card grids.

## Sources

- `[GL]` Google Labs `DESIGN.md` Specification & Philosophy (`docs/spec.md`, `PHILOSOPHY.md`)
- `[VC]` Vercel `DESIGN.md` / Geist Design System (`vercel.com/geist/colors`, Xiaogai review of June 2026 Vercel `DESIGN.md`)
- `[RU]` *Refactoring UI* principles (Longhai summary of 20 UI design rules)
- `[TY]` Isaac, *Typography for Beginners: the 25 terms every designer should know*
- `[CR]` Four Visual Design Principles: Contrast, Repetition, Alignment, Proximity (*Visual Design Basics*)
- `[DS]` *Design Spirit* (Deletion Test and focal-point discipline)
- `[WC]` W3C WCAG 2.2 (SC 1.4.1, 1.4.3, 1.4.11, 2.4.7, 2.5.8)
- `[CL]` W3C CLReq (Requirements for Chinese Text Layout)

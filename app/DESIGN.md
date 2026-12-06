# DESIGN.md — Champ Fleet desktop app

## 1. Visual Theme & Atmosphere
A calm control room for a fleet of AI workers. Operational, dense, quiet: the interface should feel like a
well-labelled instrument panel, not a marketing dashboard. Motion only signals live work. Precedence: Champions
Group brand (signature orange) → this file.

## 2. Color Palette & Roles
Warm-tinted neutrals (hue ~40) carry 90% of the surface; Champions orange means "in motion" (running work, primary
action). Status colours never rely on colour alone (always icon + word).

| Token | Light | Dark | Role |
|---|---|---|---|
| --bg | #F6F3EF | #161311 | app background |
| --surface | #FFFDFA | #1E1A17 | panels |
| --raised | #F0EBE5 | #27221E | hover, inputs, chips |
| --line | #E3DCD4 | #352E29 | dividers, borders |
| --ink | #221D19 | #F1ECE6 | primary text |
| --muted | #6E645C | #A89D93 | secondary text (≥4.5:1 on surface) |
| --accent | #D9530B | #F07A3A | Champions orange: running, primary buttons, focus |
| --accent-ink | #FFFDFA | #1A0F08 | text on accent |
| --ok | #2E7D52 | #62C08C | healthy / passed |
| --warn | #9A6512 | #E2AE55 | needs attention |
| --fail | #B3261E | #F2786D | failed / blocked (crimson, distinct from orange) |
| --info | #3E6A8A | #86B4D6 | informational |

## 3. Typography Rules
Native Windows desktop app: **Segoe UI Variable** (Text for UI, Display for headings), falling back to Segoe UI.
Monospace (**Cascadia Code** → Consolas) only where content is literally code: consoles, commands, ids, paths.

| Role | Size / weight |
|---|---|
| Page title | 26px / 600 Display, -0.01em |
| Section | 15px / 600 |
| Body | 15px / 400, line-height 1.5 (native Windows density; pointer device) |
| Meta / labels | 13px / 500, muted |
| Console | 13px Cascadia, line-height 1.55 |

## 4. Component Stylings
- Buttons: 34px tall, 8px radius. Primary = accent fill; secondary = surface + line border; ghost = text only.
  States: hover raises background one step, active presses (translateY 1px), disabled 45% opacity, focus 2px accent ring offset 2px.
- Status: leading SVG icon + word ("Healthy", "Blocked"), tinted chip background at 12% of the status colour. No side stripes.
- Kanban card: surface, 1px line border, 10px radius; title 2-line clamp; meta row of chips. Running cards show a thin
  animated accent progress bar at the top (the only looping animation; disabled for reduced motion).
- Drawer (card detail) slides from the right; modal dialog only for "New card".
- Console: mono list; tool calls muted with a chevron glyph, errors in warn colour, results in ok/fail.

## 5. Layout Principles
4px grid; spacing scale 4/8/12/16/24/32/48. Left rail 232px (collapses to icons < 1100px). Content max 1480px.
Tight groupings inside panels, generous gaps between sections. Left-aligned throughout. Panels are not nested.

## 6. Depth & Elevation
Flat by default; separation by surface tone + 1px lines. Only overlays (drawer, dialog, toasts) get a shadow:
0 12px 32px rgb(20 12 6 / .18). No glass, no glows.

## 7. Do's and Don'ts
Do: say what is happening and where (worker, card, folder). Show the next action next to every problem.
Don't: emoji, gradient text, decorative charts, colored border-left stripes, icon tiles above headings, spinners where a
status word fits, pure #000/#fff.

## 8. Responsive Behavior
Device class: **pointer surface (Windows desktop window, 1100–1920px)**. Min supported width 960px (rail collapses to
icons, board scrolls horizontally). Targets ≥34px with ≥8px spacing (pointer). Motion budget: 60fps, only transform/opacity;
`prefers-reduced-motion: reduce` removes the running bar animation and transitions. No expressive tier.

## 9. Agent Prompt Guide
Accent #D9530B (dark #F07A3A); bg #F6F3EF / #161311; ink #221D19 / #F1ECE6; fail #B3261E (never orange for errors).
"Build a dense, calm operations panel in Segoe UI Variable with warm neutrals, orange only for live work, status as icon+word chips."

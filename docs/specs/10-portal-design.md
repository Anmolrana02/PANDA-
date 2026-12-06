# Feature spec: 10 - new look for the review portal (colours, type, layout)

Save as `docs/specs/10-portal-design.md`.
Owner: Anmol. Status: draft v1 (2026-12-06 21:40). Checked against main @
9257c40 (P1, P2 and spec 09 merged).
One spec, **one PR per part**: A → B → C.
Visual reference: the design canvas "PANDA review portal - new look"
(https://claude.ai/artifact/KvMpbjamD9QtPSCwYBetnW): artboard "Review
workspace" (the target for Part C) and "Colours and badges" (the colours
below).

## Goal

The portal works but still has the starter look: body text forced to Arial,
a dark-mode block that clashes with the white header, grey borders and blue
links everywhere. After this spec it looks like a calm, professional
healthcare tool: a dark ink sidebar, teal for the main action, one soft
colour per outcome, clear cards and readable tables. **Nothing about
behaviour changes**: same pages, same API calls, same words, same tests
passing.

## Rules for every part

R1. **Look only.** No change to what the API is asked, what is saved, what a
    button does, or any text that tests look for. All existing tests pass
    without being edited (if one breaks, the change is wrong, not the test),
    except tests that check a CSS class, which may be updated.
R2. **No new packages.** Plain Tailwind (P2 fixed decision). Fonts come from
    `next/font/google`, which the app already uses.
R3. **Accessible.** Every text/background pair below passes 4.5:1 contrast
    (checked: lowest is muted text on the page colour, 5.05). Colour is
    never the only signal: every badge has words, the confidence bar always
    shows its number. Visible focus ring on everything clickable. Buttons
    at least 44 px tall.
R4. **One place for colours.** Colours are defined once as theme tokens in
    `app/globals.css`; components use the token names (`bg-teal`,
    `text-ink`), never raw hex codes.
R5. **Works narrow.** Below 1024 px wide the review screen's three columns
    stack; the sidebar becomes a top bar below 768 px.

## The colours (theme tokens)

| Token | Hex | Used for |
|---|---|---|
| `ink` | #0F1E2E | main text, sidebar background |
| `ink-2` | #1C3046 | active item in the sidebar |
| `teal` | #0B6E6E | main buttons, links, progress, selected marks |
| `teal-dark` | #085757 | hover on teal |
| `teal-soft` | #E3F2F1 | selected row/provider, "In progress", rule badges |
| `mint` | #5EEAD4 | small accents **on the ink sidebar only** |
| `mist` | #F4F6F8 | page background, group heading rows |
| `muted` | #5B6B7C | secondary text |
| `muted-on-ink` | #A9B8C6 | secondary text on the sidebar |
| `line` | #E2E8F0 | borders, empty part of bars |
| `line-strong` | #CBD5E1 | borders of secondary buttons and inputs |

Outcome colours (text on background):

| Meaning | Text | Background | Words already in labels.ts |
|---|---|---|---|
| confirmed / completed | #166534 | #DCFCE7 | No change recommended, Completed |
| discrepancy / needs review | #92400E | #FEF3C7 | Change recommended, Needs review |
| cannot be verified | #475569 | #EEF2F6 | Cannot be verified |
| fatal | #991B1B | #FEE2E2 | Fatal flaw |
| escalated / expert review | #5B21B6 | #EDE9FE | Escalated, Expert review needed |
| neutral teal | #0B6E6E | #E3F2F1 | Rule from client, In progress |

Confidence bar fill: teal at 80% and up, amber #D97706 at 65-79%, red
#B91C1C below 65% (the spec 05 bands); the number is always printed beside
it; unscored shows "Not scored" and no bar.

Type: **Space Grotesk** (600/700) for page and panel headings, **Inter**
(400/500/600) for everything else. Sizes: page title 24 px, panel title
18 px, body 14 px, small labels 12 px (uppercase, letter-spacing 0.06em
for section labels like "PROVIDERS", "SOURCES").

Shape: cards white with a 1 px `line` border and 14 px corners; buttons and
inputs 10 px corners; badges fully rounded; no shadows except the selected
row's 3 px teal mark on its left edge.

---

## Part A - tokens, fonts and shared pieces (app/globals.css, app/layout.tsx, components/ui/)

A1. `app/globals.css`: remove the starter `:root` colours, the
    `prefers-color-scheme: dark` block and `font-family: Arial`. Add the
    tokens above in Tailwind v4's `@theme` block (e.g.
    `--color-ink: #0F1E2E;`), outcome colours as `--color-ok`,
    `--color-ok-bg`, `--color-warn`, `--color-warn-bg`, `--color-unknown`,
    `--color-unknown-bg`, `--color-fatal`, `--color-fatal-bg`,
    `--color-expert`, `--color-expert-bg`; `--font-sans` = Inter,
    `--font-display` = Space Grotesk. Body: `bg-mist text-ink font-sans`.
    A global `:focus-visible` outline: 2 px teal, 2 px offset.
A2. `app/layout.tsx`: load Inter and Space Grotesk with `next/font/google`
    (replacing Geist), as CSS variables used by A1.
A3. `components/ui/`, small components with typed props:
    - `Button` - `variant`: `primary` (teal, white text), `secondary`
      (white, `line-strong` border), `expert` (white, violet text and
      border); `size` default 44 px tall; disabled = 50% opacity and
      `cursor-not-allowed`; always a real `<button>` (or `<a>` via an
      `href` prop for links styled as buttons).
    - `Badge` - `tone`: `ok`, `warn`, `unknown`, `fatal`, `expert`, `teal`,
      plus `outline` (border only, for staged-kind badges); children = the
      words.
    - `Card` - white, border, 14 px corners; optional `title` (Space
      Grotesk 18 px) and `actions` slot.
    - `SectionLabel` - the small uppercase label.
    - `ProgressBar` - `value`, `max`, an accessible label ("7 of 20
      providers done"), `role="progressbar"` with `aria-valuenow/min/max`.
    - `ConfidenceBar` - `score: number | null`; colour by band (above);
      always prints the percent from `lib/labels.ts`; null → "Not scored".
    - `Notice` - `tone`: `info` (teal-soft), `warn`, `error` (fatal colours),
      `expert`, `ok`; for banners and error messages; `role="status"` for
      info/ok, `role="alert"` for error.
A4. `lib/labels.ts`: add tone helpers next to the existing words (words
    unchanged): `outcomeTone(outcome)`, `reviewStateTone(state)`,
    `routeTone(route)`, `stagedKindTone()` (`outline`),
    `batchStateTone(state)` (OPEN unknown, ASSIGNED/IN_PROGRESS teal,
    REVIEWER_DECIDED warn, EXPERT_REVIEW expert, CLOSED ok),
    `confidenceBand(score)` → `high` / `medium` / `low` / `none`.
A5. Tests (Vitest): every tone helper for every value (an unknown value
    falls back to `unknown`, never throws); `ConfidenceBar` shows "84%" and
    the teal fill for 0.835, amber for 0.70, red for 0.50, "Not scored" for
    null; `Button` disabled can't be clicked; `ProgressBar` has the right
    aria values. All existing tests still pass.

---

## Part B - the frame and the simple pages (layout, home, new audit, audit page)

B1. **App shell** (`app/layout.tsx`): left sidebar 240 px, `ink`
    background: a teal rounded square with "P", "PANDA" (Space Grotesk 18
    px, white) and "Directory review" (`muted-on-ink`); nav links "Audits"
    (`/`) and "New audit" (`/audits/new`), the current page shown with
    `ink-2` background and white bold text, others `muted-on-ink`; at the
    bottom "Demo reviewer" in `muted-on-ink`. Main area `mist`, padding
    24-28 px, content max width 1440 px. Below 768 px the sidebar becomes a
    top bar with the same links.
B2. **Home** (`AuditList`): page title "Audits" with a primary "New audit"
    button on the right. Each audit is a `Card`: name, created time and
    number of cases in `muted`, then its batches as small rows: "Batch 1",
    a state `Badge` (`batchStateTone`), number of cases, and an "Open" link.
    Empty list: a `Card` with "No audits yet" and the "New audit" button.
B3. **New audit** (`NewAuditForm`): two columns on wide screens. Left
    `Card` "Find providers": search box (44 px, `line-strong` border, teal
    focus), results table with zebra-free rows, `line` dividers, and a
    secondary "Add" button per row. Right `Card` "This audit": the audit
    name box, the cart list with "Remove" per provider, the count ("3 of 100
    providers"), and a full-width primary "Create audit" button (disabled
    state per P2). API errors appear in a `Notice tone="error"` above the
    button.
B4. **Audit page** (`AuditDetail`): title = audit name; batches as `Card`s
    in a grid (2-3 per row): "Batch N", state badge, number of cases, a
    primary "Open" button.
B5. Tests: existing ones pass; new: the sidebar marks the current page
    (`aria-current="page"`); the empty home shows "No audits yet".

---

## Part C - the review workspace, waiting states and finish banners

Match the canvas artboard "Review workspace".

C1. **Top card**: small `muted` line "<audit name> · Batch N of M", title
    "Review batch" (24 px Space Grotesk), state badge, the `ProgressBar`
    with "Providers done 7 of 20", "Take batch" (primary, only when OPEN)
    and "Finish batch" (primary) on the right.
C2. **Three columns** (stack below 1024 px):
    - **Providers** `Card` (about 260 px): `SectionLabel` "Providers"; each
      provider a full-width button: name (14 px, 600 when selected), "Type ·
      NPI ••<last 4>" in `muted` 12 px (show only the last four digits on
      screen; the API still gets the full NPI); selected = `teal-soft`
      background and a 3 px teal left edge; a `Badge tone="ok"` "Done" when
      fully actioned; "Working…" in `muted` while pending.
    - **Findings** `Card` (widest): header row with the provider name (18 px
      Space Grotesk), route `Badge` (`routeTone`), "Case score 70%",
      "Coverage 85%", "5 findings need a decision" (spec 09 P2-2, now
      styled). Table: header row `muted` 12 px; group rows ("Provider
      details", "Location 1 · <address>") on `mist`, 12 px 600; each finding
      row 44 px+ tall, `line` divider, field label 500; outcome `Badge`;
      review state as text or `Badge` (`reviewStateTone`); staged-kind
      `Badge` with `outline`; `ConfidenceBar`. Selected row: `#F0F8F7`
      background and 3 px teal mark on the left. Wide table scrolls inside
      the card.
    - **Evidence and decision** `Card`: field name title + rule-origin
      `Badge tone="teal"`; two tiles "In directory" (`mist`) and
      "Recommended" (`warn-bg`, only when there is a recommendation);
      `SectionLabel` "Sources" with one row per source (bold source name,
      value, last updated in `muted`, "Open" link in teal); rationale text
      14 px, line height 1.55; the four decision buttons in a 2×2 grid
      (Accept = primary, Modify and Flag for outreach = secondary, Escalate
      = `expert`), disabled per `allowed_decisions` / `editable` as today;
      the Modify value box and the feedback box with labels; history as a
      small timeline (dot, decision words, reviewer, time).
C3. **Waiting states** (P2 C1): inside the findings card, a `Notice
    tone="info"` with a small pulsing teal dot and the existing words
    ("The agent is working on it", ...); failed → `Notice tone="error"` with
    the reason and a secondary "Retry" button; not in directory →
    `Notice tone="warn"`. Respect `prefers-reduced-motion` (no pulse).
C4. **Read-only and errors** (P2 C5, C6): read-only message as
    `Notice tone="info"` "Take this batch to start reviewing"; API errors as
    `Notice tone="error"` near the form.
C5. **Finish banners** (P2 D): BATCH_INCOMPLETE → `Notice tone="warn"` with
    the missing providers as teal links; EXPERT_REVIEW → `Notice
    tone="expert"` "Expert review: N findings to settle" with its links;
    CLOSED → `Notice tone="ok"` "This batch is closed". The confirmation
    step stays as it is.
C6. Tests: all existing review/finish tests pass unchanged; new: the selected
    provider shows only the last four NPI digits; a fully actioned provider
    shows "Done"; the route badge shows the route words; the escalated
    review state uses the expert tone.

---

## After Part C

- Rebuild the web image (`docker compose --profile app up -d --build`) and
  redeploy (`deploy.ps1`) so the Azure site gets the new look.
- Screenshots for the poster and README: home with an audit, the review
  workspace with a finding selected, the Expert Review banner.
- Tick a "Portal design (spec 10)" line in plan.md and add a session log
  line.

## Files

- A: `app/globals.css`, `app/layout.tsx`, `components/ui/*.tsx` (+ tests),
  `lib/labels.ts` (+ tests)
- B: `app/layout.tsx`, `components/audits/AuditList.tsx`,
  `NewAuditForm.tsx`, `AuditDetail.tsx` (+ tests)
- C: `components/review-batch/BatchCaseWorkspace.tsx`,
  `AuditCaseReviewTable.tsx`, `CaseDetailEvidencePanel.tsx` (+ tests)

## Out of scope

- Dark mode (removed on purpose: one well-checked light theme).
- A logo or brand beyond the "P" mark.
- New screens or new data on screen beyond spec 09's case header.

## Open (Claude's defaults: change before building if you disagree)

1. Ink + teal scheme with Inter and Space Grotesk.
2. NPI shown as last four digits on screen (privacy on screenshots and
   posters); the full NPI is still used behind the scenes.
3. Sidebar instead of the current top header.
# Plan: spec 10 - new look for the review portal (Parts A -> B -> C)

Repo copy (first action after approval): `docs/plan/2026-12-06-day10-portal-design.md`.
Work dir: `portal_plane/web`. One branch + one PR per part (A, then B, then C), each branched from the tip of the previous one. Never commit to main. Stop after each part until "commit, push".

## Context
The portal works but has the starter look (Arial, a dark-mode block, grey borders, blue links). Spec 10 gives it an ink sidebar, teal main action, one soft colour per outcome. **Look only (R1)**: same pages, API calls, words and tests. No new packages (R2); fonts via `next/font/google`. Colours only as tokens in `globals.css` (R4).

## Findings from exploring the code
- `app/globals.css` has the starter `:root`, dark block, Arial. `app/layout.tsx` loads Geist and has a white header.
- `lib/labels.ts` has word maps + `lookup()` (unknown value falls back to itself), `percentLabel`, `confidenceLabel`. Tone helpers go here beside them.
- No existing test checks a CSS class (grep found none), so no test edits are expected.
- Components are Tailwind-class inline today; no `components/ui/` yet.
- Vitest: node env by default, jsdom per file; alias `@` = web root; `npm run check` = lint + typecheck + prettier + test.

## Part A - tokens, fonts, shared pieces
Tests first (show they fail), then code.
1. `lib/labels.test.ts` additions: every tone helper for every value, unknown -> `unknown` and never throws; `confidenceBand` boundaries (>=0.80 high, 0.65-0.79 medium, <0.65 low, null none).
2. `components/ui/*.test.tsx` (jsdom): `ConfidenceBar` 0.835 -> "84%" + teal fill, 0.70 amber, 0.50 red, null "Not scored" and no bar; disabled `Button` not clickable; `ProgressBar` aria-valuenow/min/max + label; Notice roles (status/alert); Badge tones.
3. `lib/labels.ts`: `outcomeTone`, `reviewStateTone`, `routeTone`, `stagedKindTone` (-> `outline`), `batchStateTone`, `confidenceBand`. Export a `Tone` type. Words unchanged.
4. `app/globals.css`: delete starter `:root`, dark block, Arial; add `@theme` tokens (ink, ink-2, teal, teal-dark, teal-soft, mint, mist, muted, muted-on-ink, line, line-strong; ok/warn/unknown/fatal/expert + `-bg`; amber/red bar colours as tokens too; `--font-sans`, `--font-display`); body `bg-mist text-ink font-sans`; global `:focus-visible` 2 px teal outline, 2 px offset; reduced-motion rule.
5. `app/layout.tsx`: Inter (400/500/600) + Space Grotesk (600/700) via `next/font/google` as CSS variables (replacing Geist). Keep the existing header until Part B so the PR stays small.
6. `components/ui/`: `Button` (primary/secondary/expert, 44 px, real `<button>` or `<a>`/Link via `href`), `Badge`, `Card` (title + actions), `SectionLabel`, `ProgressBar`, `ConfidenceBar`, `Notice`. Typed props, token class names only.

## Part B - frame and simple pages
1. App shell in `layout.tsx` + a small client `SideNav` (uses `usePathname`; `aria-current="page"` on the current link; "Audits" `/`, "New audit" `/audits/new`; bottom "Demo reviewer"). Sidebar 240 px ink; below 768 px becomes a top bar. Main: mist, 24-28 px padding, max width 1440.
2. `AuditList`: title + primary "New audit" link-button; each audit a `Card` (name link, created time, "N providers" in muted, batch rows with `Badge` via `batchStateTone`); empty -> Card "No audits yet" + button. Keep the existing wording ("N providers", `aria-label="Audit <name>"`, batch `title`) so current tests pass.
3. `NewAuditForm`: two-column Cards "Find providers" / "This audit"; 44 px inputs; secondary "Add"/"Remove"; full-width primary "Create audit"; errors in `Notice tone="error"` above the button. Logic untouched.
4. `AuditDetail`: batches as Cards in a 2-3 col grid with badge + primary "Open" (keep `aria-label="Open batch N"`).
5. New tests: sidebar marks current page; empty home shows "No audits yet".

## Part C - review workspace
Match canvas artboard "Review workspace" (https://claude.ai/artifact/KvMpbjamD9QtPSCwYBetnW).
1. `BatchCaseWorkspace`: top Card (muted audit/batch line, 24 px title, state badge, `ProgressBar`, Take/Finish buttons); 3 columns stacking below 1024 px; provider list buttons (selected = teal-soft + 3 px teal left edge, "Done" ok badge, "Working…" muted); NPI shown as `••` + last 4 only on screen (API still gets full NPI).
2. `AuditCaseReviewTable`: header row, mist group rows, 44 px+ rows, outcome/review-state/staged-kind badges, `ConfidenceBar`, selected row `#F0F8F7` + 3 px teal mark (needs a one-off token, not a raw hex in components), horizontal scroll inside the card.
3. `CaseDetailEvidencePanel`: title + teal rule badge, "In directory"/"Recommended" tiles, Sources rows, rationale 14 px / 1.55, 2x2 decision buttons (Accept primary, Modify/Outreach secondary, Escalate `expert`), disabled logic unchanged, history timeline.
4. Waiting states, read-only message, errors, finish banners -> `Notice` tones; pulsing dot honours `prefers-reduced-motion`.
5. New tests: only last four NPI digits shown; "Done" on fully actioned provider; route badge shows route words; ESCALATED review state uses expert tone.

## Points to confirm / risks
- **R1 vs B2**: the spec says each batch row has "number of cases" and an "Open" link on Home, but today's Home shows "N providers" and no batch Open link. Plan: keep the existing words, and add the Open link only if it does not clash with existing tests (otherwise stop and ask, per project rule).
- **NPI last-four (C2)** changes visible text; check `BatchCaseWorkspace.test.tsx` for assertions on the full NPI. If a current test breaks, stop and propose the test change (spec lists it as intended) rather than editing silently.
- The selected-row colour `#F0F8F7` is not in the token table; add it as a token (`--color-teal-row`) to keep R4.
- Contrast: verify with a small throwaway script in the scratchpad, not committed.

## Verification (each part)
- `cd portal_plane/web && npm run check` (lint, typecheck, prettier, vitest) - all existing tests pass unedited.
- `npm run dev` and look at Home, New audit, Audit page, Review at 1440, 1000 and 700 px; tab through for focus rings.
- After C: rebuild the web image (`docker compose --profile app up -d --build`); deploy (`deploy.ps1`) and screenshots are Anmol's step (Azure/money - stop and ask).
- Close-out per part: tick spec tasks, add session-log line in `docs/plan.md` (tick "Portal design (spec 10)" after C), update CLAUDE.md "Current phase" line when spec 10 starts.

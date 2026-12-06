# PANDA - plan

This file says WHEN and WHO. Update it at the end of every working session.
One line per task; tick it when its tests pass and its PR is merged.

## Now

- Phase: portal, built by Anmol alone (spec 09-portal-solo.md over P1 and P2)
- Next tasks for Anmol, in order:
  1. merge the step 10 PR (`feat/10-app-images`); then make the `panda-api` and `panda-web` packages
     public on GitHub after the images workflow runs;
  2. the end-to-end check in Docker (`docker compose --profile app up -d --build`, spec 09 E2E-1..8);
  3. either spec 10 (new look, `docs/specs/10-portal-design.md`, draft v1, Parts A-C) or step 11
     (first Azure deploy, Anmol runs it: cost, logins, secrets);
  4. hand-check the eval providers, then publish the numbers (Phase 8).
- Teammate: not building the portal (spec 09); no tasks assigned
- Blocked on: nothing (5 PENDING_MENTOR fields wait on the mentor, not blocking)

## Phases

### Phase 0 - setup (day 1, both)
Tick the ones you have already done; only the loader is confirmed done.
- [ ] Send the mentor the questions in spec.md section 13
- [x] Repo hygiene: .gitattributes, .env.example, README, and a .gitignore that
      lists .env, data_plane/seed/*.csv, CLAUDE.local.md, .claude/settings.local.json
- [x] Claude Code setup: CLAUDE.md at the repo root, .claude/settings.json;
      both commit it and check with /context that it loads
- [ ] Branch protection on main, CODEOWNERS (private repo needs GitHub Pro)
- [x] pyproject.toml, CI (ruff, mypy, pytest)
- [x] docker-compose.yml with Postgres (done in 02c), Neo4j; no Cosmos emulator (decision 004)
- [x] Decide dev container or native; stop at two hours of setup - native (uv on Windows and Mac)
- [x] CSV loader that unwraps the extra quotes; load Gold, CAQH, trust matrix   spec: 00-seed-loader.md
- [ ] Quick tests, 15 minutes each, before building on them:
  - [ ] query Databricks Free Edition from a laptop
  - [x] LangGraph checkpoint saves and resumes on Postgres (spec 02c tests B12; decision 004)
  - [ ] Gemini key returns structured output
  - [ ] Firecrawl scrapes one practice website; note credits used
  - [ ] LangSmith shows one trace from a toy LangGraph run, with inputs and
        outputs hidden (stop at 30 minutes)

### Phase 1 - contracts (days 1-2, both)   specs: 01-contracts-01.md, 01-contracts-02.md
- [x] common/states.py
- [x] common/field_catalog.py - the 29 fields and their level
- [x] common/finding_key.py
- [x] common/evidence.py, common/search_plan.py
- [x] common/validation_report.py + a sample report that passes contract tests

### Phase 1b - updates before the skeleton (day 3 morning, Anmol)
- [x] Copy trust_supplement.csv to data_plane/policy/; supplement loader   spec: 00b-trust-supplement-loader.md
- [x] Contract updates: rule origin, supplement_version, NO_SOURCE_RULE   spec: 01c-contract-updates.md (teammate agrees)
- [x] LangSmith switch: .env.example, docker-compose, pyproject, .gitignore   decision: 003

### Phase 2 - walking skeleton (day 3, Anmol)   one spec per file   DONE IN CODE 2026-12-05
- [x] graph/state.py - the state object   spec: 02a-state.md
- [x] graph/langgraph_flow.py - seven stub nodes and edges   spec: 02b-flow.md
- [x] graph/checkpointer.py - Postgres checkpoints now, Cosmos later (decision 004)   spec: 02c-checkpointer.md
- [x] graph/run_case_graph.py - one NPI end to end, valid (fake) report with all 29 fields   spec: 02d-run-case.md
  - [x] 02d-1 - read Gold (directory_store), save reports (report_store)   spec: 02d-1-gold-and-reports.md
  - [x] 02d-2 - skeleton steps, run_case, the command   spec: 02d-2-run-case.md
- [x] graph/tracing.py - one LangSmith trace per case, metadata: case id,
      Gold version, trust-matrix version, supplement version   spec: 02e-tracing.md
Done when: teammate can read the report from their API. (Code done; waiting on the teammate.)

### Phase 3 - evidence, first 13 fields (days 4-6, Anmol)   spec: 03-evidence.md   DONE IN CODE 2026-12-05
- [x] Trust rules loader (client + supplement) and planner   Part A
- [x] CAQH CSV adapter   Part B
- [x] NPPES adapter with recorded fixtures   Part C

### Phase 4 - validation, all 24 fields with rules (days 6-8, Anmol)   spec: 04-validation.md
- [x] Part A: reason codes NOT_COMPARABLE, AMBIGUOUS_MATCH (contract)
- [x] Part B: normalizers and comparators
- [x] Part C: office matching
- [x] Part D: validation node emits real findings; PENDING_MENTOR fields get NO_SOURCE_RULE

### Phase 5 - scoring, routing, ledger (days 8-9, Anmol)   spec: 05-scoring.md
- [x] Part A: state (CaseScore, StagedAction, rules 7g-7h) and store (outcome, staged actions)
- [x] Part B: scoring engine with golden tests
- [x] Part C: router with guardrails, action staging
- [x] Part D: the four real steps, ledger write, terminal state last

### Phase 6 - web evidence, locations, team-rule fields (days 10-12, Anmol)   spec: 06-web.md
Location reconciliation and the TEAM_RULE comparators were done in Phase 4.
- [x] Part A: search inputs for the web sources (planner-v2)
- [x] Part B: Gemini extraction with grounding
- [x] Part C: Provider Website adapter (Firecrawl, cache); web offices only check Gold offices
- [x] Part D: Google search adapter
- [x] Part E: Neo4j loader and queries

### Phase 7 - guide-style infrastructure (days 12-14)   spec: 07-infra.md
- [x] Part A: shared contract, case registry, case status
- [x] Part B: case opener service and HTTP API
- [x] Part C: dispatcher, shared runtime, evidence transport seam
- [x] Part D (agent): agent image, compose profile `app`, images workflow
- [x] Part D (api, web): their images (spec 09 step 10)
- [x] Part E (files): Bicep, deploy and take-down scripts for the agent
- [ ] Part E (deploy): first real deploy; api, web and smoke.py with the portal code
- [ ] Part F (later): Service Bus between graph and EVS

### Phase 8 - hardening and demo (day 15, both)
- [x] End-to-end test on 5 providers
- [x] Part A (spec 08-eval): provider list, checking sheet, labels
- [ ] Anmol: check the first 10 providers by hand (20 later)
- [x] Part B: the numbers
- [x] Part C: eval/run_eval.py, a LangSmith experiment per code version
- [x] Part D: export and demo pass
- [ ] Publish the numbers: `export --latest` once providers are checked
- [ ] Check each case trace shows nodes, sources called, LLM calls and cost
      (nodes and sources checked with CAQH; LLM calls not yet; traces show no cost)
- [ ] README with architecture, evaluation numbers and demo steps

### Portal (Anmol)   specs: 09-portal-solo.md (wins), P1-portal-api.md, P2-portal-web.md
- [x] 1. P1 Part A - setup, tables, migrations
- [x] 2. P2 Part A - Next.js setup, forwarding route, API client, labels
- [x] 3. P1 Part B - providers, create audit, send cases (real case opener client)
- [x] 4. P2 Part B - home and new audit
- [x] 5. P1 Part C - a case's fields
- [x] 6. P1 Part D - take batch, decisions, history, retry
- [x] 7. P2 Part C - review workspace
- [x] 8. P1 Part E - Finish Batch and Expert Review
- [x] 9. P2 Part D - finish batch and Expert Review screen
- [x] 10. 07 Part D (api, web) - their images, compose profile `app` complete
- [ ] 11. 07 Part E (deploy) - first real Azure deploy, smoke.py

### Portal design (Anmol)   spec: 10-portal-design.md (draft v1; look only, no behaviour change)
- [x] Part A - tokens, fonts, shared pieces (`components/ui/`, tone helpers)
- [x] Part B - shell, home, new audit, audit page (kept Batches table and single link per audit: tests win, R1)
- [x] Part C - review workspace look (NPI last four: 2 tests updated with Anmol's OK; Recommended tile always shown, a test needs "None")

## Cut list (drop from the top if behind)

1. Exports
2. Expert Review stage
3. Dispatcher leases
4. Service Bus transport (call adapters in-process instead)
5. TEAM_RULE fields beyond hours, languages and ADA

Never cut: the 13 first-build fields, checkpoints, tests.

## Risks

| Risk | Sign it is happening | What we do |
|---|---|---|
| Azure credit runs out | credit below $40 | stop cloud resources, demo locally |
| Mentor rejects our team rules | he answers question 1 | swap supplement rows, bump its version; code does not change |
| 5 fields never get rules | no answer by day 12 | leave them as NO_SOURCE_RULE and say so in the README |
| Firecrawl or Gemini quota runs out | errors or slow responses | cache pages, test on 5 providers not 1000 |
| LangSmith free plan: 1 seat, 14-day trace retention | teammate cannot see traces; old traces gone | share screenshots or a shared project link; export eval numbers early |
| Mentor says no data may go to the cloud | answer to question 9 | keep hide-inputs on; if even metadata is not allowed, set LANGSMITH_TRACING=false |
| Portal track falls behind | no review screen by day 10 | show the report in a simple table |

## Session log (keep the last 10 lines)

- 2026-12-05 Anmol: spec 09 step 1 (P1 Part A) done - portal settings, five tables,
  Alembic 0001, {code, message} errors, /health, python -m portal_plane.api. Next: step 2 (P2 Part A).
- 2026-12-05 Anmol: spec 09 step 2 (P2 Part A) done - Next.js 16 app, forwarding route,
  typed API client, labels, web CI job; 42 Vitest tests. Next: step 3 (P1 Part B).
- 2026-12-05 Anmol: spec 09 step 3 (P1 Part B) done - provider search, create/list audits,
  sending cases through the real case opener client; checked by hand against the case opener. Next: step 4.
- 2026-12-05 Anmol: spec 09 step 4 (P2 Part B) done - home audit list, new audit (search, cart,
  create), audit page; 60 Vitest tests; checked through the web server. Next: step 5 (P1 Part C).
- 2026-12-05 Anmol: spec 09 step 5 (P1 Part C) done - case fields with the progress table (row 6
  corrected, 09 P1-12), review findings, batch view, field_outcome; web CI fix carried. Next: step 6.
- 2026-12-05 Anmol: spec 09 step 6 (P1 Part D) done - take batch, save decisions (batch row
  locked), history, retry (sent cases too, 09 P1-13). Next: step 7.
- 2026-12-06 Anmol: spec 09 step 7 (P2 Part C) done - review workspace: providers, case header,
  findings table, evidence panel, decisions, polling, late answers dropped; 94 Vitest tests. Next: step 8.
- 2026-12-06 Anmol: spec 09 step 8 (P1 Part E) done - finish batch (row locked): missing list,
  Expert Review capture, second finish, fully_actioned set on finish; 14 tests. Next: step 9.
- 2026-12-06 Anmol: spec 09 step 9 (P2 Part D) done - Finish batch with confirm, missing list,
  Expert Review banner and links, closed banner; 103 Vitest tests. Next: E2E check, then step 10.
- 2026-12-06 Anmol: spec 09 step 10 done - api and web images, compose profile `app` (api :8000,
  web :3000), images workflow for all three; whole stack checked healthy in Docker. Next: step 11.
- 2026-12-06 Anmol: spec 10 Part A done - theme tokens, Inter and Space Grotesk, `components/ui/` (Button, Badge,
  Card, SectionLabel, ProgressBar, ConfidenceBar, Notice), tone helpers in labels.ts; 146 Vitest tests. Next: Part B.
- 2026-12-06 Anmol: spec 10 Part B done - sidebar shell (Suspense for usePathname), Home, New audit, Audit page restyled;
  151 Vitest tests, `next build` ok. Next: Part C.
- 2026-12-06 Anmol: spec 10 Part C done - review workspace, findings table, evidence panel, waiting states and banners restyled;
  NPI shown as last four; 157 Vitest tests, `next build` ok. Left: rebuild image, deploy, screenshots (Anmol).

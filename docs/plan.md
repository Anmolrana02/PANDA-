# PANDA - plan

This file says WHEN and WHO. Update it at the end of every working session.
One line per task; tick it when its tests pass and its PR is merged.

## Now

- Phase: 4 - validation, all 24 fields with rules (Phase 3 done in code 2026-12-05)
- Next task for Anmol: spec 04-validation.md Part B (normalizers and comparators),
  after the Part A PR merges; also the LangSmith real-key trial left from 02e
- Next task for <TEAMMATE>: read a saved report from the API (closes Phase 2); agree to
  common/aio.py (02c) and the validation_reports table (02d-1); review the 02e PR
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
- [ ] docker-compose.yml with Postgres (done in 02c), Neo4j; no Cosmos emulator (decision 004)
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
- [ ] Part B: normalizers and comparators
- [ ] Part C: office matching
- [ ] Part D: validation node emits real findings; PENDING_MENTOR fields get NO_SOURCE_RULE

### Phase 5 - scoring, routing, ledger (days 8-9, Anmol)   spec: 05-scoring.md
- [ ] Scoring engine with golden tests
- [ ] Router with guardrails
- [ ] Ledger write, terminal state last

### Phase 6 - web evidence, locations, team-rule fields (days 10-12, Anmol)   spec: 06-web.md
- [ ] Firecrawl adapter with LLM extraction; cache scraped pages
- [ ] Google search adapter
- [ ] Location reconciliation, by-location fields
- [ ] Normalizers and comparators for the 11 TEAM_RULE fields (hours parser first)
- [ ] Neo4j loader and queries

### Phase 7 - guide-style infrastructure (days 12-14)   spec: 07-infra.md
- [ ] Case opener and dispatcher
- [ ] Service Bus between graph and EVS
- [ ] Deploy to Azure

### Phase 8 - hardening and demo (day 15, both)
- [ ] End-to-end test on 5 providers
- [ ] Evaluation: hand-check 20 providers; eval/run_eval.py runs them as a
      LangSmith experiment (one per code version) with per-field agreement
      as feedback scores; export the numbers to the README
- [ ] Check each case trace shows nodes, sources called, LLM calls and cost
- [ ] README with architecture, evaluation numbers and demo steps

### Portal track (<TEAMMATE>, in parallel)
- [ ] <Postgres models and migrations>
- [ ] <API: create audit, get case fields, record action>
- [ ] <Next.js review screen; show "rule from client" vs "rule from PANDA team">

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

- 2026-12-05 Anmol: spec 02c done (Part A common/aio.py run_async; Part B checkpointer:
  memory/postgres/cosmos-refused, AsyncPostgresSaver on a pool, docker Postgres 16, CI service).
  496 tests pass with Postgres (B15 limit 20 s on Windows). Teammate to agree on aio.py. Next: 02d.
- 2026-12-05 Anmol: spec 02d-1 done - get_gold_record (gold_version = file SHA-256), report_store on
  Postgres (validation_reports.sql shared, teammate to agree); PANDA_TEST_POSTGRES_URL. 523 tests pass. Next: 02d-2.
- 2026-12-05 Anmol: spec 02d-2 done - skeleton_steps (29-field report from real Gold, all
  CANNOT_BE_VERIFIED), run_case (new/resume/finished), command; tried on a real NPI with Postgres. Next: 02e.
- 2026-12-05 Anmol: spec 02e done - tracing.py (own client, hiding forced, anonymizer keeps only
  error type), wired into run_case + command. 567 tests pass. Phase 2 done once teammate reads a report.
- 2026-12-05 Anmol: Phase 2 done in code (02a-02e). CI fixed: scaffold_panda.py marked executable
  (ruff EXE001 on Linux had failed every PR since 02a). Handoff: docs/phase-3-handoff.md. Next: 03a planner.
- 2026-12-05 Anmol: spec 03 Part A done - eva_planner (PANDA_ENABLED_SOURCES, build_search_plan,
  plan step with RuleVersionMismatch), wired into run_case + command. 587 tests pass with Postgres. Next: Part B.
- 2026-12-05 Anmol: spec 03 Part B done - evs/adapters/base.py (EvidenceRequest, SourceAdapter,
  SourceUnavailable, field_text, bundles) + CaqhAdapter; real run matches fact 1. 611 tests pass. Next: Part C.
- 2026-12-05 Anmol: spec 03 Part C done - NppesAdapter (httpx, retries 1 s/3 s, cache, C5 table),
  record_nppes tool (made-up values + leftover check); 4 fixtures recorded. 641 tests pass. Next: Part D.
- 2026-12-05 Anmol: spec 03 Part D done - retrieve_core + collect step (semaphore, plan order,
  UNAVAILABLE on source failure), wired into run_case + command; real NPI end to end. 662 tests pass.
  Phase 3 done in code. Next: write 04-validation.md.
- 2026-12-05 Anmol: spec 04 Part A done - ReasonCode NOT_COMPARABLE + AMBIGUOUS_MATCH (CANNOT_BE_VERIFIED);
  mentor questions 12-13; "hand-written" notes removed (decision 12). 667 tests pass. Next: Part B.

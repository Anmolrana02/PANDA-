# PANDA - project spec

Status: draft v0.3 - 2026-12-04. Owners: Anmol, <TEAMMATE>. Mentor: <NAME>.

This file says WHAT the system must do. It changes rarely. Day-to-day progress
lives in `plan.md`; the detail of one feature lives in `docs/specs/`.

Changes in v0.3: our own source rules for 12 fields (decision 002), LangSmith
instead of MLflow (decision 003), mentor questions updated.

## 1. Problem

A provider directory tells members which doctor exists, where they practise and
how to reach them. These facts go stale. PANDA checks each published fact
against approved sources and tells a human reviewer what looks wrong, with
evidence and a confidence score.

## 2. Goal and non-goals

Goal: for one provider NPI, produce a validation report covering all 29 audit
fields, and show it on a review screen where a human records a decision.

Non-goals (we will not build these):
- Updating the published directory.
- <e.g. user login with Azure identity>
- <e.g. reports and dashboards>

## 3. Users

- Reviewer: reads findings, accepts / modifies / flags for outreach / escalates.
- <Lead: queues audits - in or out of scope?>

## 4. The four records that must never be mixed

| Record | What it is | Who writes it |
|---|---|---|
| Directory Baseline | Published value at the pinned Gold version | nobody (read-only) |
| Evidence Assertion | What one source returned, with provenance | EVS adapters |
| Validation Finding | Outcome, recommendation, confidence for one field | agent graph |
| Audit Action | The reviewer's decision | portal API |

## 5. Audit fields (29)

Checked against the four CSVs on 2026-11-15 and 2026-12-04.

"Rule origin" says where a field's source rules come from:
- CLIENT_RULE - active rows in the client's `trust.csv`.
- TEAM_RULE - our rows in `data_plane/policy/trust_supplement.csv` (decision 002).
- PENDING_MENTOR - no rule yet. Reported as CANNOT_BE_VERIFIED, reason
  NO_SOURCE_RULE, so the report always lists all 29 fields.

Build order: first the 13 "first build" fields (CLIENT_RULE + npi_type), then
the other 11 TEAM_RULE fields.

| Field | Level | Gold column(s) | Rule origin | Sample report | First build | Done |
|---|---|---|---|---|---|---|
| npi_type | provider | npi_type | TEAM_RULE (client rows inactive) | no | yes | [ ] |
| provider_name | provider | first_name, middle_name, last_name | CLIENT_RULE | yes | yes | [ ] |
| provider_suffix | provider | suffix | CLIENT_RULE | yes | yes | [ ] |
| gender | provider | gender | CLIENT_RULE | yes | yes | [ ] |
| degree | provider | degree | CLIENT_RULE | yes | yes | [ ] |
| specialty | provider | primary_specialty, additional_specialties | CLIENT_RULE | yes | yes | [ ] |
| role | provider | role | CLIENT_RULE | yes | yes | [ ] |
| practice_locations | location SET | practice_location_id + address columns | CLIENT_RULE | yes | yes | [ ] |
| practice_address | by location | provider_address_line_1/2, provider_city, provider_state, provider_zip | CLIENT_RULE | yes | yes | [ ] |
| location_name | by location | location_name | CLIENT_RULE | yes | yes | [ ] |
| phone | by location | phone_number | CLIENT_RULE | yes | yes | [ ] |
| website | by location | web_address | CLIENT_RULE | yes | yes | [ ] |
| accepting_new_patients | by location | panel_status_accepting_new_patients | CLIENT_RULE | yes | yes | [ ] |
| board_certifications | provider | board_certifications | TEAM_RULE | no | no | [ ] |
| medical_school | provider | provider_medical_school | TEAM_RULE | no | no | [ ] |
| languages | provider | provider_languages | TEAM_RULE | no | no | [ ] |
| office_hours | by location | office_hours | TEAM_RULE | no | no | [ ] |
| weekend_hours | by location | weekend_hours | TEAM_RULE | no | no | [ ] |
| patient_age_restrictions | by location | patient_age_restrictions | TEAM_RULE | no | no | [ ] |
| office_languages | by location | office_languages | TEAM_RULE | no | no | [ ] |
| accommodations | by location | office_services_ada | TEAM_RULE | no | no | [ ] |
| interpreter_services | by location | office_services_interpreter | TEAM_RULE | no | no | [ ] |
| telehealth | by location | remote_service_type | TEAM_RULE | no | no | [ ] |
| practice_organization | by location | org_name (filled for 7 providers) | TEAM_RULE | no | no | [ ] |
| accreditation_status | provider | accreditation_status (empty in all 1000 rows) | PENDING_MENTOR | no | no | [ ] |
| network_participation | provider | unclear (pd_offer_cd? lob_source?) | PENDING_MENTOR | yes | no | [ ] |
| license_status | provider | none found | PENDING_MENTOR | no | no | [ ] |
| license_number | provider | none found (CAQH `licence` is a licence type) | PENDING_MENTOR | no | no | [ ] |
| expiration_date | provider | none found | PENDING_MENTOR | no | no | [ ] |

Totals: 12 CLIENT_RULE, 12 TEAM_RULE, 5 PENDING_MENTOR.

## 6. Agent graph

One case = one NPI. Nodes run in this order; each returns additive state and is
checkpointed.

| Node | Input | Output | LLM? |
|---|---|---|---|
| plan evidence | case, trust rules | Search Plan | no |
| collect evidence | Search Plan | Evidence Bundles | only inside adapters |
| validate | Gold record, evidence | findings (CONFIRMED / DISCREPANCY / CANNOT_BE_VERIFIED / FATAL_FLAW) | no |
| score | findings | field and case confidence | no |
| route | scores | next action (vocabulary: see section 13) | no |
| write ledger | everything above | saved validation report | no |
| outreach | route | reviewer task or email; terminal state | no |

Agent case states: CREATED -> PLANNED -> RETRIEVING -> VALIDATING -> SCORING ->
ROUTING -> CLOSED or HITL_PENDING (CANCELLED on failure).

## 7. Scoring policy

Read the policy from the trust rules; never hard-code it.
- Client matrix: `trust.csv`, version `client-v2.0-caqh-nppes-web-google-2026-10-21`
  (59 rows, 55 active). Never edited.
- Our supplement: `data_plane/policy/trust_supplement.csv`, version
  `panda-supplement-v0.1-2026-12-04` (29 rows, 12 fields). Same columns.
- A client rule always beats ours (same field + source). A field with any
  active client row uses only client rows.
- Pin BOTH versions on every case.
- Source trust score by rank: rank 1 = 0.85, rank 2 = 0.60, rank 3 = 0.30.
- Five factors: authority, recency, quality, reliability, corroboration. The
  weights are stored per row in `acl_effective_weights`; there are five
  different weight sets, not one.
- Sensitivity tier per row: tier_1, tier_2, tier_3, tier_3_fatal.
- Allowed actions per row: `acl_allowed_actions`.
- Freshness limit per row: `freshness_days`. Human review flag per row:
  `human_review_required`.
- Our numbers live in `agent_plane/graph/scoring/confidence_policy.json`
  (`policy-v1`, spec 05): bands, thresholds, factor tables, deductions. Never
  weights or trust scores.
- A finding is scored when it has a winning source (CONFIRMED, DISCREPANCY,
  FATAL_FLAW); CANNOT_BE_VERIFIED findings are unscored and count against
  coverage. Factors: authority = trust score; recency = 1.0 inside
  `freshness_days`, falling to a floor of 0.5 at twice that, 0.5 with no date;
  quality = 1.0 STATED / 0.8 TRANSFORMED; reliability = claims support
  High 1.0 / Medium 0.7 / Low 0.4; corroboration = share of other sources that
  agree (0.5 with none).
- Deduction: 0.10 for a tier_3 / tier_3_fatal field whose winner isn't rank 1.
  A DISCREPANCY on a tier_3_fatal field (npi_type) becomes FATAL_FLAW.
- Case score = average of the scored findings; coverage = scored findings /
  findings of planned fields. Bands: high >= 0.80, medium >= 0.65, low below.
- Routes, first match wins: fatal, expert, provider_outreach, auto_confirm
  (band high, coverage >= 0.80, no discrepancy), needs_review (high or
  medium), escalate. Only auto_confirm closes the case; every other route
  waits for a reviewer with staged actions.

## 8. Sources (the four in the trust matrix)

| Source in trust.csv | Adapter | Runs where | Notes |
|---|---|---|---|
| CAQH | `caqh.py` | in-process | reads `caqh_.csv` |
| NPPES | `nppes.py` | EVS | public registry |
| Provider Website | `firecrawl_web.py` | EVS | LLM extraction, untrusted text |
| Google Searches | <`google_search.py`> | EVS | needs a search API - decide which |

## 9. Contracts (defined in `common/`)

Search Plan, Evidence Assertion, Evidence Bundle, Validation Report (schema-7),
FindingKey = (field_name, representation, location_key). Changing any of these
needs both owners. The sample reports use one representation only: "HPHC".
Plan, bundle and report all carry `trust_matrix_version` and
`supplement_version`; each report entry carries `rule_origin`.

## 10. Data notes

- `gold_.csv`: 1000 providers, 46 columns. Location fields hold a JSON array in
  one cell, one element per location. Missing values are the text "null".
- `caqh_.csv`: 832 providers, all of them also in Gold; 168 Gold providers have
  no CAQH record. CAQH has values for most TEAM_RULE fields (e.g. ADA 825,
  interpreter 775, telehealth 513, office hours 624 providers).
- All four client files wrap every line in an extra pair of quotes. A normal
  CSV reader sees one column; the loader must unwrap first. Our supplement is
  a normal CSV.
- `trust.csv`: all `npi_type` rows are inactive.
- `validation.csv`: real schema-7 reports, 13 field entries each. It has stray
  line breaks inside values; only part of it parses. Use it as a format
  example and ask the mentor for a clean export.
- The client files look like real internal data. Do not commit them until the
  mentor says they may be published.

## 11. Stores and services

| Store | Holds | Local | Cloud |
|---|---|---|---|
| PostgreSQL (checkpoints) | LangGraph checkpoints, database `panda_checkpoints` (Cosmos DB later, decision 004) | container | Azure |
| Cosmos DB | agent case state (Phase 7) | none yet (decision 004) | Azure |
| PostgreSQL | portal audits, cases, actions | container | Azure |
| Databricks | Gold, trust rules, reports | <decide: see decisions/> | <decide> |
| Service Bus | evidence requests, ledger writes | emulator | Azure |
| Neo4j | provider - office - source graph | container | <decide> |
| LangSmith | case traces, evaluation experiments | none (cloud service) | LangSmith cloud, free Developer plan |

## 12. Quality rules and definition of done

- Same inputs and rule versions always give the same score.
- Re-running a finished case does not create duplicates.
- One failed source never fails the whole case.
- Every case run produces one LangSmith trace named after the case id, with
  metadata: case id, Gold version, trust-matrix version, supplement version.
  Inputs and outputs are hidden; no provider data leaves our machines through
  tracing.
- [ ] One NPI runs end to end and all 29 fields appear in the report.
- [ ] Every finding can be traced to its evidence and rule version.
- [ ] Evaluation: on 10 hand-checked providers (20 later, spec 08), per-field
      agreement is logged as a LangSmith experiment and reported in the README.
- [ ] A reviewer can record a decision on the screen and it is saved.
- [ ] Tests, ruff and mypy pass in CI.
- [ ] Runs on Azure from a clean deploy.

## 13. Open questions for the mentor

1. ~~16 fields have no trust-matrix row.~~ Partly answered by us (decision 002):
   we wrote rules for 11 fields + npi_type. Please check them
   (`trust_supplement.csv`). Still open: accreditation_status,
   network_participation and the three license fields.
2. The three license fields have no Gold column, and none of our four sources
   holds status or expiry. Evidence-only (show, don't judge), or a new source?
3. Three action vocabularies exist: the guide (auto_confirm, needs_review,
   escalate...), trust.csv (AUTO_CLOSE, RECOMMEND_UPDATE, HITL,
   PROVIDER_OUTREACH, EXPERT) and the sample reports (NO_CHANGE,
   ANALYST_REVIEW, KEEP_CREATE_LEAD, IGNORE...). Our proposal: guide bands for
   the case, trust.csv for each field, report words only when writing the
   report. Is that right, and is there a mapping table?
4. Can he give a clean export of `validation.csv`?
5. May the CSVs be committed to the repo?
6. Which graph store does he use?
7. Does the earlier Blueprint document still apply, or only the guide?
8. All `npi_type` rows in trust.csv are inactive. On purpose? (We use our own
   copy for now.)
9. We trace to LangSmith (cloud) with inputs and outputs hidden. Is any
   provider data allowed in traces, or is hidden-only correct?
10. Each report entry has a data_group. Our catalog and trust rules have none,
    and the client's reports use different groups for the same field (e.g.
    degree: attestation 91 times, identity 26 times). How is it chosen? For
    now we use IDENTITY for provider fields and LOCATION for location fields
    (spec 02d-2).
11. Is 'HPHC' the right representation name for our reports, and are there
    others? (Setting `PANDA_REPRESENTATION`, spec 02d-2.)
12. Gold's `degree` holds licences (LICSW, LMHC...) where CAQH holds degrees
    (MSW, MA...). May they be compared, or is there a licence-to-degree list? For
    now: equal after cleanup = confirmed, different = CANNOT_BE_VERIFIED /
    NOT_COMPARABLE (spec 04 decision 1).
13. CAQH `npi_type` is "Individual" or "Both". What does "Both" mean? For now it
    is NOT_COMPARABLE (spec 04 decision 3).

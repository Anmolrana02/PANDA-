# Feature spec: 03 - evidence (planner, CAQH, NPPES, collect step)

Save as `docs/specs/03-evidence.md`.
Owner: Anmol. Phase in plan.md: 3 (evidence, first 13 fields). Status:
draft v1 (2026-12-05).
**One spec per phase, one PR per part** (Anmol, 2026-12-05). Build the parts
in order: A → B → C → D, each on its own branch and PR. This file replaces
`03a-planner.md`; Part A is that spec, unchanged in substance.
Start after 02e is merged: Parts A and D change `run_case` and the command.
Checked against the real trust rules, all 1000 Gold providers, all 832 CAQH
providers, the real contracts, and a live NPPES reply. See "Checked facts"
in each part.

## What Phase 3 delivers

For each case, the plan step writes a real search plan from the trust
rules. The collect step then asks CAQH (local file) and NPPES (public
registry) for the planned fields, and saves their answers as Evidence
Bundles in the case state. Every value keeps where it came from and when.
The report is still the skeleton's until Phase 4 (validation) uses this
evidence.

## Decisions (Anmol, 2026-12-05)

Planner (Part A):
1. Enabled sources come from the setting `PANDA_ENABLED_SOURCES` (e.g.
   `caqh,nppes`). A source that is not listed is skipped, reason NOT_ALLOWED.
2. Tasks are grouped by field level: provider fields go in IDENTITY,
   location fields in LOCATION (mentor question 10).
3. Search inputs exist for CAQH and NPPES only (NPI). Website and Google
   inputs come in Phase 6.
4. The plan step reads the rule files itself and refuses if their versions
   differ from the case's pinned ones.
5. Every requested field with active rules is planned. The adapters decide
   what they can fill.
6. Task order: IDENTITY then LOCATION. Within a group, sources go CAQH,
   NPPES, Provider Website, Google Searches.
7. `plan_version` is the constant `PLANNER_VERSION = "planner-v1"`, raised by
   hand.

Adapters (Parts B, C):

8. CAQH returns every planned field it has a column for, as raw values,
   with no parsing. A field CAQH doesn't list per office comes back
   AMBIGUOUS.
9. A field made of several columns is written as JSON of those columns
   (the same rule as the skeleton's `gold_value`). One column is written as
   its plain value.
10. CAQH offices are reported as CAQH sees them, with CAQH's own id, name
    and address. Matching them to Gold offices is Phase 4.
11. CAQH identifier: `"caqh:<attestation_number>"`. Source date: the
    attestation date.
12. NPPES is called with `httpx` (async).
13. NPPES test replies are recorded once from the live registry, then names,
    numbers and addresses are replaced with made-up values before they are
    committed.
14. NPPES: 10-second timeout; on a timeout, a 5xx reply or a 429 reply,
    retry twice (after 1 s, then 3 s). After that the fields come back
    UNAVAILABLE.
15. NPPES evidence covers only the planned fields. The whole raw reply is
    also saved in a local cache folder per NPI (gitignored) for later
    phases.

Collect step (Part D):

16. Tasks run at the same time, at most `PANDA_EVIDENCE_CONCURRENCY` at
    once (default 4). Results are kept in plan order.
17. A source failure (timeout, bad reply, file missing) does not stop the
    case. That task's fields come back UNAVAILABLE, with the reason. A bug
    in our own code still stops the case (resumable).

---

## Part A - the planner (agent_plane/graph/eva/eva_planner.py)

### Goal

For each case, the plan step reads the trust rules and writes a real
`SearchPlan`: which source to ask for which field, with what trust weight
and search inputs, and which sources and fields are left out and why. Every
choice comes from the rule files; nothing is typed in.

### Inputs and outputs

- `build_search_plan(state, rules, enabled_sources) -> SearchPlan`: pure, no
  I/O. `rules` comes from `load_active_rules(trust_path, supplement_path)`
  (00b). `enabled_sources` is a frozenset of `SourceId`.
- `make_plan_step(enabled_sources, trust_path, supplement_path) -> Step`: the
  async PLAN_EVIDENCE step for `build_case_graph` (02b).
- `PlannerSettings.from_env(environ=os.environ)`: a frozen Pydantic model
  holding `enabled_sources`.
- `PLANNER_VERSION`, `SEARCH_INPUT_SOURCES` (CAQH, NPPES),
  `PlannerConfigError` (a `ValueError`), `RuleVersionMismatch` (an `Exception`).

### Rules

Settings:
A-S1. `PANDA_ENABLED_SOURCES` is a comma-separated list of `SourceId`
      values. Spaces around the names are ignored.
A-S2. `from_env` raises `PlannerConfigError` when the setting:
      - is missing or empty (see "Open");
      - names something that is not a `SourceId` (the error lists the valid
        values);
      - repeats a name;
      - names a source that is not in `SEARCH_INPUT_SOURCES` (the message
        says its search inputs come in Phase 6).

The plan:
A-P1. The plan copies case_id, npi, case_type, gold_version, both rule
      versions and requested_fields from the state.
      `plan_version = PLANNER_VERSION`.
A-P2. For each requested field, in requested order:
      - a PENDING_MENTOR field goes to `unplanned_fields`, reason
        PENDING_MENTOR;
      - otherwise its rule sources are the active rules whose
        `canonical_field_name` is one of the field's `trust_fields`. Each
        `source_system` is matched to a `SourceId` through
        `SourceId.trust_matrix_name`; an unknown one raises `ValueError`
        naming it;
      - no rule sources: unplanned, reason NO_TRUST_ROWS;
      - each enabled rule source gets the field in its (source, group)
        task;
      - each rule source that is not enabled goes to `skipped_sources`, once
        per (source, group), reason NOT_ALLOWED;
      - rule sources but none enabled: unplanned, reason NO_ALLOWED_SOURCE.
A-P3. The trust weight for a (field, source) is that rule's `trust_score`
      as a number. A field with several trust names must get the same score
      from a source for every name. If the scores differ, raise
      `ValueError` naming the field and source; never guess.
A-P4. Each task:
      - `task_id = task_id_for(source, group)`;
      - fields in requested order, one trust weight per field;
      - `origin` TRUST_MATRIX;
      - `search_params = {"npi": state.npi}` for CAQH and NPPES.
A-P5. Tasks and skipped sources are sorted by group (IDENTITY, LOCATION),
      then source (CAQH, NPPES, Provider Website, Google Searches).
A-P6. The same inputs always give an equal plan.
A-P7. No file, network or database access. The plan holds no Gold values.

The step:

A-T1. The step:
      1. reads `rule_versions(trust_path, supplement_path)`;
      2. if either version differs from the state's, raises
         `RuleVersionMismatch` naming it;
      3. otherwise loads the active rules and builds the plan;
      4. returns `{"status": move_to(state, PLANNED), "search_plan": plan}`.

Wiring:

A-W1. `run_case` gets a keyword parameter `enabled_sources`. It builds
      `make_skeleton_steps(...)` as today, then replaces PLAN_EVIDENCE with
      `make_plan_step(...)`.
A-W2. The command reads `PlannerSettings.from_env()` before opening
      anything.
A-W3. `.env.example`: add `PANDA_ENABLED_SOURCES=caqh,nppes`, with a comment
      that `provider_website` and `google_search` come in Phase 6.

### Acceptance tests (agent_plane/tests/test_planner.py)

**New fixture:** `agent_plane/tests/fixtures/rules_planner/trust.csv`, a
made-up client matrix:
- client format (every line in extra quotes), the same columns as our
  supplement, `matrix_version` `client-planner-test-v1`;
- active rows:
  - degree: CAQH rank 1 / 0.85, Provider Website rank 2 / 0.60, NPPES
    rank 3 / 0.30;
  - first_name, middle_name and last_name: CAQH 0.85, NPPES 0.30;
  - phone_number: CAQH 0.85, Google Searches 0.30;
  - org_name: Provider Website 0.85, Google Searches 0.60;
- one inactive npi_type row (NPPES).
Use it with the committed `data_plane/policy/trust_supplement.csv`. Build
states with versions from `rule_versions` on these two files.

| # | Given | When | Then |
|---|---|---|---|
| A1 | no PANDA_ENABLED_SOURCES (and empty) | PlannerSettings.from_env | PlannerConfigError naming it |
| A2 | "caqh, nppes" | from_env | {CAQH, NPPES} |
| A3 | "caqh,banana" / "caqh,caqh" / "caqh,provider_website" | from_env | refused (lists valid values / repeated / mentions Phase 6) |
| A4 | fixture rules, enabled {CAQH, NPPES}, requested degree + provider_name + phone | build_search_plan | tasks caqh:identity (degree, provider_name), nppes:identity (degree, provider_name), caqh:location (phone), in that order; weights 0.85, 0.85 / 0.30, 0.30 / 0.85 |
| A5 | same | skipped_sources | provider_website:IDENTITY, google_search:LOCATION, NOT_ALLOWED |
| A6 | license_number / practice_organization / gender | build_search_plan | unplanned PENDING_MENTOR / NO_ALLOWED_SOURCE / NO_TRUST_ROWS |
| A7 | npi_type (client row inactive, supplement has NPPES 0.85 and CAQH 0.60) | build_search_plan | in caqh:identity and nppes:identity with those scores |
| A8 | every task | search_params | exactly {"npi": <case NPI>} |
| A9 | same inputs twice | build_search_plan | equal; plan_version "planner-v1" |
| A10 | CAQH first_name 0.85 but last_name 0.60 / a rule with source_system "Fax" | build_search_plan | ValueError naming provider_name and caqh / naming "Fax" |
| A11 | make_plan_step, CREATED state | run the step | status PLANNED, plan equal to build_search_plan's |
| A12 | a state pinned to another trust_matrix_version | run the step | RuleVersionMismatch |
| A13 `seed` | real trust.csv + supplement, all 29 fields, enabled {CAQH, NPPES} | build_search_plan | caqh:identity 10 fields, nppes:identity 5, caqh:location 13; unplanned: 5 pending + practice_organization (NO_ALLOWED_SOURCE); Website and Google skipped for both groups |

### Checked facts

1. `load_active_rules` gives 84 active rows: CAQH 30, Provider Website 30,
   Google Searches 17, NPPES 7. Rank 1 = 0.85, rank 2 = 0.60, rank 3 = 0.30.
2. For every field, a source has the same rank and score for all of the
   field's trust names, so rule A-P3's check passes on real data.
3. The real plan (enabled {CAQH, NPPES}, all 29 fields) passed the
   `SearchPlan` contract with the tasks in A13. With all four sources
   enabled, there were 7 tasks.
4. The 00b test rule files have no `trust_score` column, hence the new
   fixture.

---

## Part B - adapter interface and the CAQH adapter

Files: `agent_plane/evs/adapters/base.py`, `agent_plane/evs/adapters/caqh.py`.

### The interface (base.py)

- `EvidenceRequest`: a frozen Pydantic model: case_id, npi, gold_version,
  trust_matrix_version, supplement_version, correlation_id and `task` (a
  `SourceTask`). It is everything an adapter may know about the case, and
  later the message sent to EVS over Service Bus (Phase 7). The adapter
  never sees `CaseState` or Gold.
- `SourceAdapter`: a `Protocol` with `source_id: SourceId`,
  `adapter_version: str` and `async def fetch(self, request) ->
  EvidenceBundle`.
- `SourceUnavailable(Exception)`: raised by an adapter when the **source**
  fails (timeout, bad reply, file missing). Any other exception means a bug
  in our code.
- `field_text(columns, values) -> str | None` (decision 9):
  - None when every value is empty (None, `""` or `[]`);
  - one column: the value if it is text, else its JSON;
  - several columns: JSON of `{column: value}` in the given order.
  Shared by all adapters.
- `unavailable_bundle(request, source_id, adapter_version, detail) ->
  EvidenceBundle`: one UNAVAILABLE assertion per task field, with
  `status_detail = detail` and `url_or_identifier = "<source_id>:unavailable"`.

### CAQH rules (caqh.py)

B1. `CaqhAdapter(seed_dir=SEED_DIR)` loads `caqh_.csv` with `load_caqh` when
    it is created, and keeps the rows indexed by NPI. If the file is missing,
    `fetch` raises `SourceUnavailable`. `adapter_version = "caqh-v1"`.
B2. A field's CAQH columns are its catalog `trust_fields`, matched to
    CAQH's column names ignoring case (e.g. `office_hours` →
    `OFFICE_HOURS`). Nothing is typed in per field.
B3. For each field of `request.task`, in task order:
    - NPI not in CAQH: NOT_FOUND, `url_or_identifier "caqh:not-found"`;
    - a trust name with no CAQH column (today: `role`): UNAVAILABLE,
      `status_detail "CAQH has no column for this field"`;
    - provider field: one assertion; FOUND with
      `raw_value = field_text(...)`, or NO_VALUE when it is None;
    - location field: one assertion per CAQH office, in CAQH order, each
      with a `LocationRef`:
      - `display_address` follows the skeleton's rule (lines 1 and 2, city,
        state, zip; else location_name; else "Location <id>");
      - `location_name`;
      - `practice_location_id` = **CAQH's** office id;
      - if a column of the field is not a list with one item per office
        (today: office_languages for 674 providers, and
        patient_age_restrictions, which CAQH stores once per provider):
        AMBIGUOUS, `status_detail "CAQH does not list this field per
        office"`, for every office;
      - otherwise FOUND / NO_VALUE from that office's values;
    - the provider is in CAQH but lists no offices: one NO_VALUE assertion
      per location field, no `LocationRef`,
      `status_detail "CAQH lists no offices"`.
B4. Every assertion has:
    - `url_or_identifier = "caqh:<attestation_number>"` (except NOT_FOUND);
    - `source_last_update` = the date part of `attenstation_date` (CAQH's
      spelling);
    - `retrieved_at` = now (UTC); `quality_label` STATED;
      `adapter_version` "caqh-v1";
    - no `normalized_value` (Phase 4).
    A `raw_value` longer than 2,000 characters is refused by the contract
    (it never happened in the real data); the adapter raises
    `SourceUnavailable` naming the field rather than cutting it.
B5. The bundle copies the request's case fields and versions,
    `source_id` CAQH, the task's `data_group`, `correlation_id`, and
    `created_at` = now. Assertions are in task-field order.
B6. Raw values are kept exactly as CAQH has them (e.g. npi_type "Both",
    gender "Female"). No mapping to Gold's words (Phase 4).

### Acceptance tests (agent_plane/tests/test_caqh_adapter.py)

**New fixture:** `agent_plane/tests/fixtures/caqh_mini/caqh_.csv`, made up,
in the client format, with all 39 CAQH columns. It holds:
- provider 1: 2 offices, office_languages with 3 items (not per office);
- provider 2: no offices;
- a third NPI that is absent from the file (used for not-found).

| # | Given | When | Then |
|---|---|---|---|
| B1 | field_text(["a"], ["x"]) / (["a","b"], ["x", None]) / (["a"], [None]) / (["a"], [["p","q"]]) | call | "x" / '{"a": "x", "b": null}' / None / '["p", "q"]' |
| B2 | provider 1, a caqh:identity task (degree, provider_name, role) | fetch | degree FOUND plain text; provider_name FOUND JSON with first_name, middle_name, last_name; role UNAVAILABLE "CAQH has no column for this field" |
| B3 | provider 1, a caqh:location task (phone, office_languages) | fetch | phone: 2 assertions, one per office, with CAQH office ids in LocationRef; office_languages: 2 AMBIGUOUS |
| B4 | provider 2, location task | fetch | one NO_VALUE per field, "CAQH lists no offices", no LocationRef |
| B5 | the absent NPI | fetch | every field NOT_FOUND |
| B6 | any FOUND assertion | inspect | url "caqh:<attestation_number>", source_last_update = attestation date, STATED, "caqh-v1", normalized_value None |
| B7 | a seed folder without caqh_.csv | fetch | SourceUnavailable |
| B8 | every bundle above | contract | valid `EvidenceBundle`; assertion order = task order (then office order) |
| B9 `seed` | the real caqh_.csv and the real plan for every Gold provider | fetch every CAQH task | every bundle valid (checked fact 1) |

### Checked facts

1. A draft of these rules, run for all 1000 Gold providers (real plan,
   enabled {CAQH}), gave 0 contract failures after the "no offices" rule was
   added (6 CAQH providers list no offices). Totals: 28,359 FOUND, 11,428
   NO_VALUE, 3,864 NOT_FOUND (the 168 providers not in CAQH), 832
   UNAVAILABLE (role), 2,876 AMBIGUOUS patient_age_restrictions, 2,213
   AMBIGUOUS office_languages.
2. CAQH has 832 providers (unique NPIs), 39 columns, 1-6+ offices each, all
   offices `location_status` ACTIVE. **No CAQH office id equals a Gold office
   id** (0 of 2,876), hence decision 10.
3. CAQH's words differ from Gold's (npi_type "Both"/"Individual" vs
   "INDIVIDUAL"/"ORGANIZATION"; gender "Female", "Prefer not to say"...).
   Normalizing them is Phase 4.
4. CAQH has no `role` column, so `role` (a first-13 field) gets no CAQH
   evidence; its rank-1 source is Provider Website (Phase 6).

---

## Part C - the NPPES adapter (agent_plane/evs/adapters/nppes.py)

### Rules

C1. `NppesAdapter(base_url, cache_dir, client=None)`; `adapter_version =
    "nppes-v1"`. Settings: `NPPES_API_URL` (default
    `https://npiregistry.cms.hhs.gov/api/`), `PANDA_CACHE_DIR` (default
    `.cache/panda`, added to `.gitignore`). `client` is an
    `httpx.AsyncClient`, created when not given. Tests pass one built on
    `httpx.MockTransport`, so they never touch the network.
C2. The call: `GET <base_url>?version=2.1&number=<npi>`, with a 10-second
    timeout. On a timeout, a connection error, a 5xx reply or a 429 reply,
    retry twice, after 1 s and then 3 s (decision 14; the wait is injectable
    so tests don't sleep). Still failing → `SourceUnavailable("NPPES:
    <reason>")`.
C3. A 200 reply whose JSON has an `Errors` key, or isn't JSON →
    `SourceUnavailable`. `result_count` 0 → every task field NOT_FOUND.
C4. The raw reply text is saved to `<cache_dir>/nppes/<npi>.json`,
    overwriting, for every 200 reply (decision 15). The cache is never read
    back in Phase 3.
C5. Field mapping. NPPES's names differ from ours, so this one table is
    written in code (the only per-field table in Phase 3):

    | Field | NPPES reply | Written as |
    |---|---|---|
    | npi_type | `enumeration_type` ("NPI-1" / "NPI-2") | plain |
    | provider_name | `basic.first_name`, `basic.middle_name`, `basic.last_name` | JSON with keys first_name, middle_name, last_name |
    | provider_suffix | `basic.name_suffix` | plain |
    | gender | `basic.sex` | plain |
    | degree | `basic.credential` | plain |

    A missing or empty key gives NO_VALUE. An organization (NPI-2) has no
    person names, so it gets NO_VALUE for those. A task field not in the
    table → UNAVAILABLE, "NPPES adapter has no mapping for this field"
    (planner rules allow only the five above today).
C6. Every assertion:
    - `url_or_identifier` = the request URL (no API key exists);
    - `source_last_update` = the date in `basic.last_updated` when present;
    - STATED; no normalized_value.
    The bundle follows Part B rule B5. NPPES evidence is provider-level
    only (no `LocationRef`).
C7. Recording tool: `agent_plane/evs/adapters/record_nppes.py --npi <NPI>
    --out <file>`, run by hand (marked `live` in its own test). It saves a
    live reply, then replaces with made-up values:
    - every name;
    - every telephone and fax number;
    - every address line, city and postal code;
    - the NPI (`number`).
    Keys, structure, codes and dates are kept. Recorded files go to
    `agent_plane/tests/fixtures/nppes/`.

### Acceptance tests (agent_plane/tests/test_nppes_adapter.py)

Fixtures (recorded with the tool, then made up):
- `nppes_individual.json`: NPI-1 with credential and middle name;
- `nppes_organization.json`: NPI-2;
- `nppes_not_found.json`: result_count 0;
- `nppes_error.json`: has an `Errors` key.

| # | Given | When | Then |
|---|---|---|---|
| C1 | individual fixture, task (npi_type, provider_name, provider_suffix, gender, degree) | fetch | npi_type FOUND "NPI-1"; provider_name JSON with the 3 keys; degree = the credential; gender = sex |
| C2 | organization fixture | fetch | npi_type "NPI-2"; provider_name, gender NO_VALUE |
| C3 | not-found fixture | fetch | every field NOT_FOUND |
| C4 | error fixture / a non-JSON reply | fetch | SourceUnavailable |
| C5 | transport: two 503 replies, then the individual fixture | fetch | succeeds; 3 requests made; waits of 1 and 3 seconds were asked for (fake wait) |
| C6 | transport: always times out | fetch | SourceUnavailable after 3 attempts |
| C7 | a 200 reply | fetch | `<tmp cache>/nppes/<npi>.json` holds the reply text |
| C8 | a task field not in the table (e.g. phone) | fetch | UNAVAILABLE "NPPES adapter has no mapping for this field" |
| C9 | every fixture | inspect | no real names or numbers: the made-up values from the tool |
| C10 `live` | the real registry, one known NPI | fetch | a valid bundle (skipped by default) |

### Checked facts

1. A live reply from `https://npiregistry.cms.hhs.gov/api/?version=2.1&number=<npi>`
   has `result_count` and `results[]`. Each result has `basic`
   (first_name, last_name, name_prefix, name_suffix, sex, status,
   sole_proprietor, enumeration_date, last_updated), `enumeration_type`,
   `number`, `addresses[]` (address_1, address_2, city, state,
   postal_code, telephone_number, fax_number, address_purpose,
   address_type, country_code, country_name), `taxonomies[]` (code, desc,
   license, primary, state, taxonomy_group), plus `endpoints`,
   `identifiers`, `other_names` and `practiceLocations`. That reply had no
   `middle_name` or `credential`, so those can be missing (rule C5:
   missing → NO_VALUE).
2. `httpx` 0.29.0 is already installed (it comes with langchain-core).
   Adding it to `pyproject.toml` only pins it.

---

## Part D - the collect step (agent_plane/evs/retrieve_core.py, agent_plane/graph/eva/evidence_agent.py)

### Rules

D1. `retrieve(adapter, request) -> EvidenceBundle` (retrieve_core.py):
    - calls `adapter.fetch(request)`;
    - on `SourceUnavailable`, returns `unavailable_bundle(...)` with
      `status_detail = str(error)` (decision 17);
    - any other exception goes up unchanged (a bug in our code stops the
      case; it stays resumable, 02b).
    It also checks the returned bundle is for the request's case, source,
    group and correlation id, and raises `ValueError` if not.
D2. `make_collect_step(adapters: Mapping[SourceId, SourceAdapter],
    concurrency: int) -> Step` (evidence_agent.py). The step:
    1. needs `state.search_plan`; none → `ValueError`;
    2. builds one `EvidenceRequest` per task, with
       `correlation_id = "<case_id>:<task_id>"`;
    3. a task whose source has no adapter → `ValueError` naming the source
       (the command checks this up front, D5);
    4. runs `retrieve` for all tasks at the same time, at most
       `concurrency` at once (`asyncio.Semaphore`), and gathers the results
       **in plan task order**;
    5. returns `{"status": move_to(state, RETRIEVING), "evidence_bundles":
       tuple(bundles)}`.
    A plan with no tasks returns no bundles.
D3. Settings: `PANDA_EVIDENCE_CONCURRENCY`, a whole number ≥ 1, default 4;
    anything else is refused (`CollectConfigError`).
D4. The state's rule 7b (02a) then checks each bundle belongs to the case
    and its versions.
D5. Wiring:
    - `run_case` gets a keyword parameter `adapters` and replaces
      COLLECT_EVIDENCE with `make_collect_step(adapters, concurrency)`. The
      skeleton VALIDATE step still ignores the evidence (Phase 4).
    - The command builds `CaqhAdapter(seed_dir)` and
      `NppesAdapter(NPPES_API_URL, PANDA_CACHE_DIR)` for the enabled sources
      only, and refuses to start if an enabled source has no adapter.
    - It closes the NPPES client at the end.
    - `.env.example`: add `PANDA_EVIDENCE_CONCURRENCY=4`, `NPPES_API_URL=`
      (empty = the default) and `PANDA_CACHE_DIR=.cache/panda`.

### Acceptance tests (agent_plane/tests/test_collect.py)

Use fake adapters in the test file (they can wait, fail or return fixed
bundles), plus the real CAQH adapter on caqh_mini.

| # | Given | When | Then |
|---|---|---|---|
| D1 | a plan with 3 tasks; fake adapters that finish in reverse order | run the step | bundles in plan task order; status RETRIEVING |
| D2 | 6 tasks, concurrency 2, fake adapters that record how many run at once | run | never more than 2 at once |
| D3 | one fake adapter raises SourceUnavailable("NPPES: timeout") | run | its fields come back UNAVAILABLE with that detail; the other bundles are normal; the case continues |
| D4 | one fake adapter raises KeyError | run the case | KeyError reaches the caller; saved status PLANNED (resumable, 02b) |
| D5 | state with no search_plan | run the step | ValueError |
| D6 | a task for a source with no adapter | run | ValueError naming it |
| D7 | an adapter returning a bundle with another correlation_id | run | ValueError |
| D8 | PANDA_EVIDENCE_CONCURRENCY unset / "0" / "x" | settings | 4 / refused / refused |
| D9 | run_case with the real planner (Part A), real CAQH adapter on caqh_mini, a fake NPPES adapter, gold_mini | run a new case | HITL_PENDING; the saved state has one bundle per plan task, in plan order |

---

## Files (all parts)

- A: `agent_plane/graph/eva/eva_planner.py`, `agent_plane/tests/test_planner.py`,
  `agent_plane/tests/fixtures/rules_planner/trust.csv`
- B: `agent_plane/evs/adapters/base.py`, `agent_plane/evs/adapters/caqh.py`,
  `agent_plane/tests/test_caqh_adapter.py`, `agent_plane/tests/fixtures/caqh_mini/caqh_.csv`
- C: `agent_plane/evs/adapters/nppes.py`, `agent_plane/evs/adapters/record_nppes.py`,
  `agent_plane/tests/test_nppes_adapter.py`, `agent_plane/tests/fixtures/nppes/*.json`;
  `pyproject.toml` (+ `httpx`; **Anmol approves it by accepting this
  spec**), `.gitignore` (`.cache/`)
- D: `agent_plane/evs/retrieve_core.py`, `agent_plane/graph/eva/evidence_agent.py`,
  `agent_plane/tests/test_collect.py`
- A and D: `agent_plane/graph/run_case_graph.py` and its tests, `.env.example`
- Every part: tick its line in `docs/plan.md` Phase 3, add a session log
  line. Part D also updates `README.md` (the new settings) and
  `docs/architecture.md` if a file moved.
- Delete `docs/specs/03a-planner.md` if it was copied into the repo (this
  spec replaces it).

## Tasks (one PR per part)

- [x] Part A: fixture, tests A1-A13 failing, eva_planner.py, wiring; PR
- [x] Part B: fixture, tests B1-B9 failing, base.py + caqh.py; PR
- [x] Part C: record 4 NPPES replies with the tool, made-up check, tests
      C1-C10 failing, nppes.py; PR
- [x] Part D: tests D1-D9 failing, retrieve_core.py + evidence_agent.py,
      wiring; try one real NPI end to end; PR
- [x] Each part: ruff, ruff format, mypy (strict), pytest pass

## Out of scope

- Comparing evidence with Gold, normalizing words, matching CAQH offices to
  Gold offices (Phase 4).
- Website and Google adapters, their search inputs, discovery tasks (Phase 6).
- Service Bus between the graph and EVS (Phase 7): adapters run in-process
  now, through `retrieve_core`.
- Reading the NPPES cache, the knowledge graph (later phases).

## Open (Anmol: say if you want them different)

- `PANDA_ENABLED_SOURCES` not set: refused (same as `CHECKPOINT_BACKEND`).
  The other option is a default of `caqh,nppes`.
- `RuleVersionMismatch` is its own class in the planner (reusing
  `PinnedVersionChanged` would make the planner import run_case).
- CAQH trust name with no column (`role`): UNAVAILABLE. The other option is
  NO_VALUE.
- `EvidenceRequest` lives in `agent_plane/evs/adapters/base.py`, not in
  `common/` (only the agent plane uses it until Phase 7).
- The CAQH adapter loads the file once when it is created (one load per
  command run), not on every fetch.
- Cache folder default `.cache/panda`; NPPES reply files are overwritten
  each time.

## Notes for the next session

- Part A done 2026-12-05 (branch `feat/03a-planner`). Agreed during the build:
  - The `run_case` and tracing tests (C2-C10, T17) moved from the 00b rule
    fixtures (no `trust_score` column) to `rules_planner/trust.csv` plus the
    committed supplement; C9/C10 set `PANDA_ENABLED_SOURCES`. No assertion changed.
  - A missing or non-numeric `trust_score` raises `ValueError`
    ("<field>: <source> trust_score is not a number: <value>"), test A10c.
  - `run_case(enabled_sources=...)` is required, no default.
  - Extra test A14: `run_case` saves the planner's plan.
  - `build_search_plan` also refuses an enabled source outside
    `SEARCH_INPUT_SOURCES`, so no task is made without search inputs.
  - The planner keeps its own level -> group mapping instead of importing
    the skeleton's `DATA_GROUP_BY_LEVEL`.
  - Tried on one real Gold NPI with Postgres: HITL_PENDING, saved plan as in A13.
- Part B done 2026-12-05 (branch `feat/03b-caqh-adapter`, stacked on Part A). Agreed:
  - Number of offices = length of `practice_location_id`; a column is per office
    when it is a list of exactly that length.
  - `SourceUnavailable` (never a guess) for: a bad attestation date (B12), an NPI
    on two CAQH rows (B13), a missing attestation number (B14), a value over
    2,000 characters (B11).
  - Extra tests B3b (per-provider column, empty office value, 5-column field),
    B10 (`unavailable_bundle`).
  - `base.py` also has `make_bundle` (rule B5), for every adapter.
  - `field_text` and the office address rule are written in `evs/adapters/`, not
    imported from the skeleton (same rule, duplicated until the skeleton goes).
  - Real run, all 1000 Gold providers, enabled {CAQH}: FOUND 28,359, NOT_FOUND 3,864,
    UNAVAILABLE 832 (role), AMBIGUOUS 2,876 patient_age_restrictions + 2,213
    office_languages, as in checked fact 1. NO_VALUE is 11,506, not 11,428: the
    difference is 6 no-office providers x 13 location fields (78), so fact 1's
    number was counted before the "no offices" rule.
- Part C done 2026-12-05 (branch `feat/03c-nppes-adapter`). Agreed:
  - The recording tool also makes up endpoint addresses, other identifiers and
    taxonomy license numbers; names are every key ending in `name` or holding
    `name_`, except `country_name` (so `name_suffix` too). Fixed made-up values;
    the made-up NPI is given with `--as-npi`. Before writing, the tool checks no
    replaced value is left anywhere in the output (tests C11-C11c).
  - Recorded by Claude with Anmol's permission: individual and organization from
    two Gold NPIs (the individual has credential and middle name), not-found
    `1999999876`, error `12345`. Checked: the real NPIs appear in no fixture.
  - Extra rules: more than one result, `last_updated` not a date, or a value over
    2,000 characters -> `SourceUnavailable` (C13); a non-200 reply that is not
    5xx/429 is not retried (C6b); the reply's `number` is not checked.
  - `NppesSettings.from_env` (C12) and `NppesAdapter.aclose()` (C14) added here;
    `.env.example` waits for Part D. C10 `live` reads `PANDA_LIVE_NPPES_NPI`; it
    passed once against the real registry.
  - `.cache` was already in `.gitignore`. `httpx>=0.29.0` added to pyproject.
- Part D done 2026-12-05 (branch `feat/03d-collect`). Agreed:
  - `run_case(adapters=..., concurrency=4)`: adapters required, concurrency
    defaults to `DEFAULT_CONCURRENCY`.
  - `PANDA_EVIDENCE_CONCURRENCY` unset or empty = 4; otherwise ASCII digits >= 1.
  - D5's "refuses an enabled source with no adapter" is `build_adapters` in
    run_case_graph.py (test D10); it cannot happen through the setting today.
    The adapters are built before the saver and store open; NPPES is closed in a
    `finally`.
  - When one task raises a bug, the other running tasks are cancelled and the error
    goes up unchanged.
  - Shared fake adapter `agent_plane/tests/fake_adapters.py`. Existing tests pass
    `adapters=fake_adapters()`; C9 (command end to end) uses
    `PANDA_ENABLED_SOURCES=caqh` so no test calls the real NPPES.
  - Extra tests D10 (`build_adapters`), D11 (`retrieve` refuses a bundle for another
    case, source, group or correlation id).
  - Real trial, one Gold NPI, CAQH + NPPES, Postgres: HITL_PENDING; caqh:identity
    5 FOUND / 4 NO_VALUE / 1 UNAVAILABLE (role), nppes:identity 5 FOUND,
    caqh:location 30 FOUND / 6 NO_VALUE / 3 AMBIGUOUS (3 offices).
  - `[project].version` not bumped: Phase 2 has not closed yet.
- **Phase 3 is done in code.** Next: Phase 4, `docs/specs/04-validation.md` (not written).

- Phase 4 (04-validation.md) uses these bundles: normalizers and comparators
  for the first 13 fields, office matching (CAQH offices to Gold offices, by
  address), real findings in the report.
- Mentor question 10 (data groups) also covers the task grouping here.
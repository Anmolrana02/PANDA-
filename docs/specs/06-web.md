# Feature spec: 06 - web evidence (Provider Website, web search, Gemini extraction) and the knowledge graph

Save as `docs/specs/06-web.md`.
Owner: Anmol (solo). Phase in plan.md: 6. Status: **draft v2 (2026-12-05 10:05)**,
re-checked against the real Gold data and repo (main @ 91eb506).
One spec per phase, **one PR per part**: A → B → C → D → E.
Can start once spec 04 is merged (web evidence flows through the same
comparators and office matching). Spec 05 is not needed first.
External facts were checked on 2026-12-05 (see "Checked facts").

## Changes in v2 (re-check, 2026-12-05)

1. **Yes/no and pick-list values are grounded by a quote, not by the value**
   (D3). Measured: Gold stores these as `Y` / `N` (ADA, interpreter,
   telehealth) and `PCP` / `Specialist` / `Dual` (role). The letter "y"
   appears on every web page, so v1's "the value must appear on the page"
   check would keep every made-up Y/N; and "PCP" rarely appears literally,
   so real roles would be dropped. Now Gemini must give a short quote from
   the page for those values, and the quote is what gets checked.
2. **Right-person check** (new D11). Measured: Gold names include very
   common ones (e.g. "Jennifer Murphy"), so a search can return another
   doctor. A page is used only if it names the provider and, for search
   results, also shows the NPI or one of the provider's Gold office cities
   or zips.
3. **Web offices only check Gold offices** [Anmol] (D9). A hospital page can
   list 20-30 locations; v1 would have made each unknown one a new
   "reported-only" office for the reviewer. Now web offices that match a
   Gold office confirm or dispute it; the rest are dropped and counted.
   Only CAQH can add offices.
4. Checked, no change needed: Gold NPIs all pass the NPI check digit and the
   names look like real people, so web search will find real pages (this
   matters: fake names would find nothing).

## What Phase 6 delivers

The two remaining trust-matrix sources start working:
- **Provider Website:** Firecrawl fetches the office web pages listed in
  Gold; Gemini reads them and pulls out the provider's details.
- **Google Searches:** a web search for the provider (Firecrawl search,
  because Google's own search API is closed to new users); Gemini reads the
  results the same way.
Their values become evidence like CAQH's, so `role` and
`practice_organization` finally get evidence. Every fact the model returns
must be backed by the page text, or it is thrown away.
Part E loads the results into a Neo4j knowledge graph linking providers,
offices and sources.

## API keys you need in `.env`

| Key | Needed from | Where to get it |
|---|---|---|
| `FIRECRAWL_API_KEY` | Part C | firecrawl.dev, dashboard → API keys. Firecrawl also works without a key at lower rate limits, but use one for the demo. |
| `GEMINI_API_KEY` | Part B | the professor's paid key; the free-tier key from aistudio.google.com is the fallback |
| `GEMINI_MODEL` | Part B | a model name your key can use (check in Google AI Studio). Kept as a setting because the model names change often. |
| `NEO4J_PASSWORD` (+ `NEO4J_URI`, `NEO4J_USER`) | Part E | you choose it; the local Neo4j container uses it |

Tests never need any of these keys. Only `live` tests do, and they are
skipped by default.

## Decisions (Claude's defaults unless marked [Anmol]; change any before building)

- D1. **Gemini does the extraction, not Firecrawl.** Firecrawl only fetches
  pages as markdown; our `llm_extract.py` asks Gemini for structured output.
  The LLM call is then ours: it shows in LangSmith with its cost, it uses
  the professor's Gemini key, and the prompt is under our control (a better
  AI-engineer story than "Firecrawl did it").
- D2. **"Google Searches" is served by Firecrawl search** (`/v2/search`),
  because Google's Custom Search JSON API is closed to new customers. The
  source keeps its trust-matrix name. Recorded in decision 005.
- D3. **Grounding check** (two kinds of value):
  - *text values* (names, degree, specialties, school, certifications,
    languages, phone, address parts, website, office name, organization,
    office hours): kept only if the value's `clean_text` appears in the
    page's `clean_text` (phones by digits);
  - *yes/no and pick-list values* (accepting_new_patients, ada_accessible,
    interpreter_services, telehealth, role, gender,
    patient_age_restrictions): Gemini returns the value **plus a short quote
    copied from the page** (at least 3 words). Kept only if the quote's
    `clean_text` appears in the page. Yes/no values use Gold's words `Y` /
    `N`; role must be one of `PCP` / `Specialist` / `Dual`.
  Values that fail are dropped. Every kept value is `quality_label`
  TRANSFORMED (worth 0.8 in spec 05's quality factor).
- D4. **Page text is untrusted.** The prompt says the page is data, not
  instructions; the model may only fill the schema; nothing from the page
  can change what the code does next (CLAUDE.md, guide 10.2).
- D5. **Website inputs:** the unique Gold `web_address` values of the
  provider's offices, cleaned, at most 3 per case. A provider without any
  gets SkipReason NO_SEARCH_INPUT for Provider Website.
- D6. **Search input:** one query, "<first> <last> <degree> <city> <state>",
  from Gold (first office's city and state), with the top 5 results'
  pages fetched.
- D7. **Caching** (plan.md risk: credits): every fetched page and search
  result is stored in `<PANDA_CACHE_DIR>/web/<sha256 of url or query>.json`
  and reused for `PANDA_WEB_CACHE_DAYS` (default 7) days. A cache hit costs
  no credits.
- D8. **Source date:** web pages give none, so `source_last_update` is empty
  (spec 05 recency → 0.5).
- D9. **Web offices** get their own office ids, `"web-<n>"` in page order,
  and an address. Office matching (spec 04 Part C) ties them to Gold
  offices. **An unmatched web office is dropped, never turned into a
  reported-only office** [Anmol]: only CAQH may add offices. The number
  dropped is recorded (see C4).
- D10. **Knowledge graph:** a separate command loads saved reports into
  Neo4j after cases run. The agent graph itself never writes to Neo4j.
- D11. **Right person.** Before extraction, each page is checked:
  - every page must contain the provider's Gold last name (`clean_text`);
  - a *search result* page must also contain the NPI, or one of the
    provider's Gold office zip-5s, or one of the Gold office cities.
  Pages that fail are skipped and counted; if every page fails, the source's
  task fields are NOT_FOUND (status_detail "provider not named on page").

- D12. **The adapters get the right-person facts from the plan** [Anmol].
  Adapters never see Gold, so the planner puts what D11 and the prompt hint
  need into `search_params`: `provider_name` and `last_name` for both web
  sources, plus `zips` and `cities` (JSON lists over all Gold offices) for
  Google. The Search Plan therefore holds these Gold values for web tasks.
  `right_person` takes these plain values, not a GoldRecord.

---

## Part A - search inputs for the web sources (eva_planner.py)

A1. `SEARCH_INPUT_SOURCES` becomes all four sources, and
    `PANDA_ENABLED_SOURCES` may list any of them (spec 03 rule A-S2's
    Phase 6 refusal is removed).
A2. `build_search_plan(state, rules, enabled_sources, gold)` gets the Gold
    record. `make_plan_step` and `run_case` pass it in (they already have
    it).
A3. Search params:
    - Provider Website: `{"urls": "<JSON list>"}` (D5);
    - Google Searches: `{"query": "..."}` (D6). If first name, last name or
      city is missing, the source is skipped, NO_SEARCH_INPUT.
    A source skipped this way for a field it would serve is recorded once
    per (source, group). If no other enabled source serves the field, the
    field is unplanned: NO_ALLOWED_SOURCE.
A4. `PLANNER_VERSION` becomes "planner-v2".
A5. `.env.example`: `PANDA_ENABLED_SOURCES` gains `provider_website` in Part C
    and `google_search` in Part D, when each adapter exists (the command
    refuses an enabled source with no adapter).
A6. Tests:
    - website URLs collected, cleaned and deduplicated (at most 3);
    - a provider with no web address → website skipped, NO_SEARCH_INPUT;
    - the query text built from gold_mini;
    - with all four sources enabled, the real plan (`seed`) has 7 tasks and
      `practice_organization` is planned;
    - the earlier planner tests pass with their expected values unchanged,
      apart from the version string.

---

## Part B - Gemini extraction (agent_plane/evs/llm_extract.py)

B1. `ProviderFacts`, a Pydantic model: the schema Gemini must fill. Every
    field is optional.
    - `Quoted[T]` = `{value: T, quote: str}`, used for the D3 yes/no and
      pick-list values;
    - first_name, middle_name, last_name, suffix, degree;
      gender: `Quoted[str]`;
    - specialties (list); role: `Quoted[Literal["PCP", "Specialist", "Dual"]]`;
    - board_certifications (list), medical_school, languages (list);
    - offices (list of `OfficeFacts`): name, address_line_1,
      address_line_2, city, state, zip, phone, website, office_hours,
      weekend_hours, languages (list), organization;
      accepting_new_patients, ada_accessible, interpreter_services,
      telehealth: `Quoted[Literal["Y", "N"]]`;
      patient_age_restrictions: `Quoted[str]`.
B2. `Extractor` is a `Protocol` with `async def extract(page_text: str,
    hint: str) -> ProviderFacts`. `hint` is the provider's name, to say whose
    facts to pull out. There are two implementations:
    - `GeminiExtractor(api_key, model)`: the `google-genai` SDK, structured
      output with `ProviderFacts`' JSON schema, temperature 0. Page text is
      cut to `PANDA_LLM_MAX_CHARS` (default 30,000). The system prompt
      carries the D4 sentence, says to fill only facts about the named
      provider, and says each quote must be copied word for word;
    - `FakeExtractor(facts)`: for tests.
B3. `ground(facts, page_text) -> (ProviderFacts, GroundingStats)`: applies
    D3. Text values: the value must appear. Quoted values: the quote must
    have at least 3 words and appear. For lists, each item is checked on its
    own. `GroundingStats(kept, dropped)` counts both.
B4. `right_person(page_text, gold, is_search_result) -> bool`: D11.
B5. Errors: an SDK error, a reply that isn't valid for the schema, or a
    quota error → `SourceUnavailable("gemini: <type>")` (spec 03: one failed
    source never fails the case).
B6. Settings: `GEMINI_API_KEY` (SecretStr) and `GEMINI_MODEL`, both required
    when a web source is enabled (`ExtractConfigError` otherwise, raised
    before the case starts); `PANDA_LLM_MAX_CHARS`.
B7. The LLM call is traced. It sits under the case's LangSmith trace with
    inputs and outputs hidden (02e), so its timing and token cost show, but
    not the page. GroundingStats and the D11 skip count go into the trace
    metadata (numbers only).
B8. Tests (FakeExtractor; no network):
    - grounding keeps "401-432-1000" when the page has "(401) 432-1000" (via
      phone digits; the same cleanup rule per field kind as the
      comparators);
    - grounding drops a phone that isn't on the page, and keeps 1 of 2
      languages when only one is on the page;
    - accepting_new_patients `Y` with quote "Accepting new patients" on the
      page → kept; `Y` with a quote not on the page → dropped; a 2-word
      quote → dropped;
    - role `PCP` with quote "primary care physician in Portland" on the page
      → kept; a role outside the three words → schema-invalid;
    - right_person: page without the last name → False; search page with
      the name but no NPI / zip / city → False; with the name and a Gold
      city → True;
    - schema-invalid reply → SourceUnavailable;
    - text cut at the limit;
    - the prompt contains the untrusted-data sentence;
    - `live` (skipped by default): one real Gemini call on a saved test page
      returns valid `ProviderFacts`.

---

## Part C - Provider Website adapter (agent_plane/evs/adapters/firecrawl_web.py)

C1. `FirecrawlWebAdapter(api_key, cache_dir, extractor, client=None)`;
    `source_id` PROVIDER_WEBSITE; `adapter_version` "firecrawl-web-v1".
    httpx, like NPPES.
C2. For each URL in the task's `urls`: use the cache (D7), or call
    `POST https://api.firecrawl.dev/v2/scrape` with
    `{"url": ..., "formats": ["markdown"], "onlyMainContent": true}`,
    bearer key, 60-second timeout, 2 retries on timeout / 5xx / 429 (same
    rule as NPPES).
C3. Pages that fail `right_person` (D11, website rule) are skipped. The
    remaining pages' markdown is joined (with a separator line per URL),
    passed to `extractor.extract(..., hint=<provider name from Gold>)`, then
    `ground`-ed against the same text.
C4. Facts → assertions for the task's fields only:
    - provider fields: FOUND with `raw_value` written by the spec 03 rule
      (one column → plain, several → JSON with the **Gold column names** as
      keys, e.g. provider_name → first_name/middle_name/last_name), or
      NO_VALUE;
    - location fields: one assertion per `OfficeFacts`, office id
      `"web-<n>"` (D9), a `LocationRef` built from the office's address, and
      a `practice_address` value as JSON of the 5 address columns, so office
      matching works;
    - `url_or_identifier` = the URL of the page where the value was found
      (the first URL if more than one);
    - `quality_label` TRANSFORMED; no source date (D8).
C5. **Office matching change (spec 04 Part C code, `office_audit.py`):** a
    constant `OFFICE_ADDING_SOURCES = frozenset({SourceId.CAQH})`. An
    unmatched office from any other source is left out of the location rows
    (no `addr:` group); `office_audit` returns the dropped count per source,
    which the validation step puts in the trace metadata. CAQH behaviour is
    unchanged, so spec 04's tests still pass.
C6. All URLs fail → `SourceUnavailable("firecrawl: <reason>")`. Some fail →
    use the rest; the failures go in `status_detail` of the NO_VALUE
    assertions.
C7. Tests: Firecrawl replies recorded with `record_nppes.py`'s approach (a
    small `record_web.py --url`, made-up values written in by hand afterwards,
    no real people), httpx `MockTransport`, FakeExtractor:
    - one page → name, phone and an office matched to gold_mini's office
      (end to end through spec 04's office matching);
    - a page listing 25 offices, 1 matching a Gold office → one web row on
      that Gold office, no `addr:` group, dropped count 24;
    - a page that doesn't name the provider → skipped, fields NOT_FOUND;
    - a cache hit makes no HTTP call;
    - retries;
    - all URLs failing → UNAVAILABLE bundle;
    - an ungrounded phone is not in the bundle;
    - `live`: one real scrape of a test page.

---

## Part D - web search adapter (agent_plane/evs/adapters/google_search.py)

D1. `WebSearchAdapter(api_key, cache_dir, extractor, client=None)`;
    `source_id` GOOGLE_SEARCH; `adapter_version` "firecrawl-search-v1".
D2. Cache (D7) or `POST https://api.firecrawl.dev/v2/search` with
    `{"query": ..., "limit": 5, "scrapeOptions": {"formats": ["markdown"],
    "onlyMainContent": true}}`. The same timeout and retry rule as C2.
D3. Each result page goes through `right_person` with the search-result rule
    (D11); the pages that pass (each with its URL) go through the extractor
    and grounding as in C3-C6. `url_or_identifier` = the result URL where
    the value was found. Everything else follows C4; unmatched offices are
    dropped by C5.
D4. No results, or no result passes D11 → every task field NOT_FOUND.
D5. Tests: recorded made-up search reply; values found; a result about a
    different person with the same name (other city, no NPI) is skipped;
    no results → NOT_FOUND; cache hit; `live` skipped by default.

### Wiring (Parts C and D)

- The command builds these adapters only for enabled sources, with one
  shared `GeminiExtractor`. A missing key for an enabled web source is
  refused before the case starts.
- `.env.example` gains `FIRECRAWL_API_KEY=`, `GEMINI_API_KEY=`,
  `GEMINI_MODEL=`, `PANDA_WEB_CACHE_DAYS=7`, `PANDA_LLM_MAX_CHARS=30000`.
- `pyproject.toml`: add `google-genai` (**Anmol approves by accepting this
  spec**).
- `docs/decisions/005-web-search-through-firecrawl.md`: D2, with the date and
  the reason (Google's API closed to new customers on 2026-01-20).

---

## Part E - knowledge graph (data_plane/kg/)

E1. docker-compose gains `neo4j:5` (ports 7474/7687, auth from
    `NEO4J_USER`/`NEO4J_PASSWORD`, a named volume). `.env.example`:
    `NEO4J_URI=bolt://localhost:7687`, `NEO4J_USER=neo4j`, `NEO4J_PASSWORD=`.
E2. `schema.cypher`: unique keys for `(:Provider {npi})`,
    `(:Office {key})` (Gold `practice_location_id`, or the `addr:` key for
    reported-only offices) and `(:Source {id})`.
E3. `loader.py` (command `uv run python -m data_plane.kg.loader --all` or
    `--case <id>`): reads saved reports from `validation_reports` (spec
    02d-1 store) and MERGEs:
    - `(Provider)-[:PRACTICES_AT {status}]->(Office)` for every location
      group (status = the practice_locations row status);
    - `(Source)-[:REPORTED {field, status, case_id}]->(Provider|Office)` for
      every row with evidence sources;
    - `(Office)-[:AT_ADDRESS]->(:Address {key})` using the cleaned address
      key.
    It is idempotent: loading the same case twice changes nothing. Values
    are not copied into the graph, only keys, statuses and field names (no
    names or phones).
E4. `queries.py`, three ready queries for the demo and README:
    - addresses shared by many providers;
    - offices only CAQH knows about (reported-only; after C5 only CAQH can
      create them);
    - providers whose offices disagree across sources.
E5. Python driver: `neo4j` (**approved with this spec**). Tests: `neo4j`
    marker (skipped without `NEO4J_TEST_URI`); the MERGE statements unit
    tested with a fake session; one real load of two sample reports when
    Neo4j is up.

---

## Checked facts (2026-12-05)

1. Google's Custom Search JSON API has been closed to new customers since
   2026-01-20 and stops for everyone on 2027-01-01 (Google's overview page,
   quoted by Firecrawl's and Apify's migration guides). Hence D2.
2. Firecrawl's current API is v2:
   - `POST /v2/scrape` (formats include markdown; JSON extraction moved
     into the `formats` objects);
   - `POST /v2/search` returns results plus each result's page content in
     one call;
   - Firecrawl says requests work without an API key at lower rate limits.
3. Gemini supports structured output from a JSON Schema, and the
   `google-genai` Python SDK accepts Pydantic models. Model names change
   often, hence `GEMINI_MODEL`.
4. Gold `web_address` is filled for only 458 of 3,177 offices; 207 of 1000
   providers have at least one, and none has more than 3 different URLs
   (so D5's limit of 3 never cuts anything today). CAQH's is mostly empty.
   So **about 80% of providers get no Provider Website task**
   (NO_SEARCH_INPUT), and web search is their only web source.
5. (v2) Gold value words: ADA `Y` 2509 / `N` 105; interpreter `Y` 226;
   telehealth `Y` 127; role `Specialist` 2599 / `PCP` 515 / `Dual` 29
   (office rows). Hence the quote rule in D3.
6. (v2) All 1000 Gold NPIs pass the NPI check digit; names include common
   ones, hence D11.

## Files

- A: `agent_plane/graph/eva/eva_planner.py`, `run_case_graph.py`, tests
- B: `agent_plane/evs/llm_extract.py`, `agent_plane/tests/test_llm_extract.py`
- C: `agent_plane/evs/adapters/firecrawl_web.py`, `agent_plane/evs/adapters/record_web.py`,
  `agent_plane/graph/validation/office_audit.py` (C5),
  `agent_plane/tests/test_firecrawl_web.py`, `agent_plane/tests/fixtures/web/*`
- D: `agent_plane/evs/adapters/google_search.py`, `agent_plane/tests/test_web_search.py`
- C/D: `run_case_graph.py` (adapters), `.env.example`, `pyproject.toml`,
  `docs/decisions/005-web-search-through-firecrawl.md`
- E: `docker-compose.yml`, `data_plane/kg/schema.cypher`, `loader.py`, `queries.py`,
  `data_plane/tests/test_kg.py`
- Each part: tick its line in `docs/plan.md`; README gets "how to turn on
  web sources" (keys, cost, cache) and the three graph queries.

## Clarifications found while planning (Claude's defaults)

For Parts B-D:
- Each web adapter fetches and extracts once per input, even though the
  identity and location tasks run at the same time (no double credits).
- Grounding checks each page's own markdown, never the separator lines; the
  page that holds the value gives `url_or_identifier`.
- "The value appears on the page" means whole words, not a substring; phones
  compare the digits of phone-shaped text.
- A dropped web office is also left out of the entry's `sources` list. A web
  office with no usable address counts as dropped.
- The LLM call is a child run of the case's own trace (never a separate
  default client); token counts go in the metadata as numbers.
- A value over 2,000 characters is dropped (NO_VALUE with a detail).

## Progress

- Part A done (2026-12-05): planner-v2, search params for all four sources
  (D12), NO_SEARCH_INPUT skips; `build_search_plan` and `make_plan_step` take
  the Gold record. 969 tests pass with Postgres. Real data (1,000 providers,
  all four sources): website tasks for 205 providers (182 with 1 URL, 23 with
  2), Google tasks for 935; skipped for missing inputs: website 795, Google 65.
  Details filled in: URLs get `https://` when they have no scheme, the host is
  lower-cased and a trailing `/` dropped; the website also needs a Gold last
  name; a missing degree or state is left out of the query. Until Parts C and D,
  enabling a web source is refused by `build_adapters`.
- Part B done (2026-12-05): `agent_plane/evs/llm_extract.py` (schema,
  `GeminiExtractor`, `FakeExtractor`, `ground`, `right_person`,
  `ExtractSettings`); adds `google-genai` 3.7.0. Not yet called by any case run.
  Defaults filled in:
  - A website value matches by host; a one-character middle name or suffix must
    sit next to the first or last name; blank strings count as absent; an office
    with nothing left is removed.
  - The traced runs have no input and no output at all, so page text never
    reaches tracing even with hiding off. Token counts are a `gemini-tokens`
    child run's metadata (`record_numbers`); LangSmith's cost column stays empty.
  - The SDK does not retry; its default API version is `v1`
    (`GOOGLE_GENAI_API_VERSION=beta` switches).
  - Limit: a quote proves the words are on the page, not that they support the
    value.
  - `live` test passed 2026-12-05 with `gemini-3.8-flash` on API `v1`
    (`gemini-1.5-turbo` gives 404: not available):
    `uv run --env-file .env pytest -m live agent_plane/tests/test_llm_extract.py`

- Part C done (2026-12-05): `adapters/web_common.py` (settings, cache,
  Firecrawl call, facts-to-evidence table, shared with Part D),
  `firecrawl_web.py`, `record_web.py`, office dropping, wiring.
  - C5 changed [Anmol]: only `PROVIDER_WEBSITE` and `GOOGLE_SEARCH` offices are
    dropped (`OFFICE_DROPPING_SOURCES`). A literal "only CAQH adds offices"
    would break a spec 04 test that uses NPPES offices; NPPES reports none today.
  - `record_numbers` moved to `graph/tracing.py`.
  - Defaults: `provider_name` needs first and last name; evidence
    `retrieved_at` is the page's fetch time; failures are not cached.
  - Known limits: a partial address on a page can show as a mismatch; office
    hours worded unlike our parsers are NOT_COMPARABLE; Gemini reads only the
    first 30,000 characters of the joined pages.
  - Fixtures are hand-written from Firecrawl's documented reply shape. `live`
    scrape of example.com passed.
  - One real case: the provider's web address was a home page that never names
    them, so all 23 website fields were NOT_FOUND (route needs_review, score
    0.7009). In Gold 449 of 458 web addresses are home pages, so Provider
    Website is likely to give little evidence.
- Part D done (2026-12-05): `google_search.py` (`firecrawl-search-v1`),
  decision 005, README "Web sources", `record_web.py --query`. Both web adapters
  now share the `WebAdapter` flow in `web_common.py` and one Gemini extractor.
  - Beyond this spec [Anmol, plan]: each page gets an equal share of the
    `PANDA_LLM_MAX_CHARS` limit, starting shortly before the first mention of the
    surname (`page_shares`), instead of cutting the joined text at the end.
  - Search results are cached, empty ones too; a search whose every page failed
    is not. No results is NOT_FOUND "no search results".
  - Existing test changed: `test_d10_build_adapters` now expects a web source
    without web settings to be refused.
  - Reply fixture is hand-written from Firecrawl's documented `data.web` shape.
    `live` search passed.
  - Trial, 5 real providers: search found 6 to 15 values each (1 to 4 pages);
    of the compared values 10 agreed and 3 differed; 4 web offices matched Gold
    and 7 were dropped. Provider Website had a task for 3 and found nothing. No
    route changed; case scores moved by 0.015 or less. Values were not checked
    against the pages by hand.
- Part E done (2026-12-05): `data_plane/kg/` (schema, loader, queries), neo4j
  in docker-compose (this machine only), `neo4j==6.4.1`,
  `ReportStore.list_case_ids()`.
  - `Provider.case_id` is the newest report's case; relationships are keyed by
    case, so an older load never overwrites. Queries read the newest case only.
  - Compose sets only the password (the image's first user is always `neo4j`),
    with a local fallback so `docker compose up -d` works without one.
  - Gold office addresses come from Gold, and only while its version equals the
    report's; 'addr:' offices use their own key.
  - "Offices only CAQH knows about" lists every reported-only office with its
    sources. "Disagree" means: an office reported by one source but not by
    another that reported offices for the provider.
  - `neo4j` test passed locally (not run in CI). Real load: 6 local reports, 3
    providers, same counts after a second load; reported-only 1 row, the other
    two queries 0 rows.

## Out of scope

- Crawling whole sites; only the listed URLs and the top 5 search results.
- Email to reviewers (cut list).
- Showing the graph in the portal (the Neo4j browser on :7474 is enough for
  the demo).
# Plan - spec 03 Part C: the NPPES adapter (day 4, 2026-12-05)

## Context

Part C of `docs/specs/03-evidence.md`. NPPES is the public provider registry. The
adapter calls it with `httpx` (async) and returns evidence for 5 provider fields.
Tests never touch the network: they use replies recorded once from the live
registry, with names, numbers and addresses replaced by made-up values.
**Anmol runs the recording tool** (decided 2026-12-05), so the tool is built and
tested first, and the adapter after the 4 recordings exist.

Branch `feat/03c-nppes-adapter`, stacked on `feat/03b-caqh-adapter` (uses
`base.py`). Rebase on main once Part B merges.

## Checked before planning

- `httpx` 0.29.0 is installed (comes with langchain-core) but is not in
  `pyproject.toml`. The spec's Files list approves adding it (`uv add httpx`).
- `.gitignore` already ignores `.cache` (line 45): no change needed.
- Pytest already has the `live` marker, skipped by default (`addopts = -m 'not live'`).

## Spec gaps - my proposal (say if you want them different)

1. **More private data than the spec lists.** An NPPES reply can also hold:
   - Direct-messaging emails/URLs in `endpoints[].endpoint`;
   - other ids in `identifiers[].identifier` (e.g. Medicaid numbers);
   - license numbers in `taxonomies[].license`.
   The spec keeps "codes", but these identify a person. The tool replaces them
   too. Taxonomy `code`, `desc`, `state` and `primary` are kept.
2. **Which keys count as names:** every key ending in `name` or containing `name_`
   (first/middle/last name, prefix, suffix, organization name, authorized official
   names, other_names), **except `country_name`**. So `name_suffix` becomes made up
   too, and C1 checks the made-up suffix.
3. **Made-up values are fixed constants**, so C9 can check them:
   - names `MADEUP <KEY>` (e.g. `MADEUP FIRST_NAME`);
   - phone/fax `555-555-0100`;
   - address lines `1 MADEUP STREET` / `SUITE 0`, city `MADEUPVILLE`, postal code `000000000`;
   - emails/ids/licenses `MADEUP-<KEY>`.
4. **The made-up NPI** is given to the tool (`--as-npi`, e.g. `1000000101`), so
   tests can ask for it. Every `number` key is replaced, including inside `Errors`.
5. **A safety check in the tool:** after replacing, it looks for every replaced
   original text (3+ characters) anywhere in the output. If it finds one, it
   refuses to write the file. It prints only the path, `result_count` and how
   many values it replaced, never a reply value. The NPI shows only its last 4 digits.
6. **Adapter edge cases the spec does not cover:**
   - more than one result → `SourceUnavailable("NPPES: more than one result")`;
   - a non-200 reply that is not retried (e.g. 400, 404) → `SourceUnavailable("NPPES: HTTP <code>")`;
   - `basic.last_updated` present but not a date → `SourceUnavailable` (never a guess);
   - a raw value over 2,000 characters → `SourceUnavailable`, as for CAQH;
   - the reply's `number` is not checked against the request.
7. **`NppesSettings.from_env`** (frozen Pydantic) reads `NPPES_API_URL` (empty
   means the default) and `PANDA_CACHE_DIR`. It is added here and tested (C12).
   `.env.example` waits for Part D, as the spec says.
   **`NppesAdapter.aclose()`** closes the client only if the adapter created it.
8. **C10 `live`** reads the NPI from `PANDA_LIVE_NPPES_NPI` and is skipped when it is
   unset, so no real NPI is written in the repo.

## Step 1 - the recording tool, tests first (then stop)

- `agent_plane/tests/test_nppes_adapter.py`, first part:
  - **C11:** `make_up(reply, as_npi)` on a hand-written made-up reply (individual,
    with endpoints, identifiers, other_names, practiceLocations and an `Errors` case).
    Every listed key is replaced with its constant; other keys, structure, codes and
    dates stay as they were; the input is not changed.
  - **C11b:** the safety check refuses when an original value is still there.
  - **C10-tool `live`:** `record` against the real registry, skipped by default.
- Show them failing, then write `agent_plane/evs/adapters/record_nppes.py`:
  - `make_up(reply, as_npi) -> (new_reply, replaced_texts)`, pure;
  - `check_made_up(text, replaced)`;
  - `main(argv)` with `--npi`, `--as-npi`, `--out`: one live GET (10 s timeout),
    make up, check, write pretty JSON.
- `uv add httpx`. Run the tests, ruff, mypy. **Stop: Anmol records 4 replies:**

```
uv run python -m agent_plane.evs.adapters.record_nppes --npi <individual NPI with credential and middle name> --as-npi 1000000101 --out agent_plane/tests/fixtures/nppes/nppes_individual.json
uv run python -m agent_plane.evs.adapters.record_nppes --npi <organization NPI> --as-npi 1000000202 --out agent_plane/tests/fixtures/nppes/nppes_organization.json
uv run python -m agent_plane.evs.adapters.record_nppes --npi <valid NPI that does not exist> --as-npi 1999999876 --out agent_plane/tests/fixtures/nppes/nppes_not_found.json
uv run python -m agent_plane.evs.adapters.record_nppes --npi 12345 --as-npi 1000000303 --out agent_plane/tests/fixtures/nppes/nppes_error.json
```

## Step 2 - adapter tests C1-C9, C12, failing (then stop)

- I check the 4 files hold only made-up names, numbers and addresses before using them.
- C1-C9 as in the spec, plus C12 (settings), all on `httpx.MockTransport` with a fake
  wait that records the waits it was asked for. Error tests match exact text.

## Step 3 - code (then stop)

`agent_plane/evs/adapters/nppes.py`:
- `NppesAdapter(base_url, cache_dir, client=None, wait=asyncio.sleep)`,
  `adapter_version = "nppes-v1"`, `NppesSettings`, `aclose()`.
- `_get`: up to 3 attempts. It retries on a timeout, a connection error, a 5xx or a
  429, waiting 1 s and then 3 s. Otherwise it raises `SourceUnavailable("NPPES: <reason>")`.
- Every 200 reply is cached. Then: parse, refuse `Errors` or non-JSON; `result_count` 0
  → NOT_FOUND; otherwise one assertion per task field from the C5 table, with
  `field_text`, `make_bundle` and the C6 values.

## Step 4 - verify and close out (then stop)

- pytest (with Postgres), ruff, ruff format, mypy.
- If you want, run C10 yourself with `PANDA_LIVE_NPPES_NPI` set: `uv run pytest -m live -k c10`.
- Tick Part C in the spec, notes, plan.md + session log, CLAUDE.md phase line.
  Stop for "commit, push".

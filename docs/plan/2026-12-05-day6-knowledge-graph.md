# Plan: spec 06 Part E, knowledge graph (Neo4j)

## Context

Last part of Phase 6. A separate command loads saved reports into Neo4j, linking
providers, offices, addresses and sources. The agent graph never writes to it
(D10), and no values, names or phones are copied in.

Branch `feat/06e-knowledge-graph`, from `main` once Part D is merged (else
stacked on it). **First step after approval:** copy this plan to
`docs/plan/2026-12-05-day6-knowledge-graph.md`.

## Files

- `docker-compose.yml`: `neo4j:5`, named volume, ports 7474/7687 on
  127.0.0.1 only.
- `pyproject.toml` / `uv.lock`: `neo4j` driver (approved with the spec).
- `data_plane/kg/schema.cypher`: unique keys for `Provider.npi`, `Office.key`,
  `Address.key`, `Source.id`.
- `data_plane/kg/loader.py`: `python -m data_plane.kg.loader --all | --case <id>`.
  A pure `graph_rows(report, gold)`, then parameterised `MERGE`s, one
  transaction per case. Settings from `NEO4J_URI/USER/PASSWORD`. Prints counts
  and the NPI's last four digits only.
- `data_plane/stores/report_store.py`: add `list_case_ids()`, oldest first.
- `data_plane/kg/queries.py`: the three queries, runnable as
  `python -m data_plane.kg.queries <name>`.
- README: how to start, load and query. `.env.example` already has the settings.

## What goes into the graph

- `(Provider)-[:PRACTICES_AT {status, case_id}]->(Office)` for every location
  group, from the `practice_locations` rows.
- `(Source)-[:REPORTED {field, status, case_id}]->(Provider|Office)` for every
  row that has evidence sources.
- `(Office)-[:AT_ADDRESS]->(Address)`: from the `addr:` key, or for a Gold
  office from its Gold street and zip using the matching code's `address_key`
  (127 of 3,177 Gold offices have no usable address and get no link).

## Choices the spec leaves open

- **A provider with several cases:** `Provider.case_id` holds the newest report
  (by `validated_at`); loading an older one never overwrites it, and queries use
  only the newest case's links.
- **Query 1, shared addresses:** addresses with at least 5 providers.
- **Query 2, reported-only offices:** lists them with the sources that reported
  them (today that is only CAQH).
- **Query 3, sources disagree:** a provider where some office was reported by
  one source but not by another source that reported offices for them.
- Query output shows only the NPI's last four digits.

## Differences from the spec

- The Neo4j image only allows the first user to be `neo4j`, so compose sets the
  password only; `NEO4J_USER` is read by the loader.
- Compose falls back to a local-only password when `NEO4J_PASSWORD` is empty (as
  Postgres uses `panda`), so `docker compose up -d` keeps working for anyone.
  The loader itself requires the variable.

## Tests first (`data_plane/tests/test_kg.py`)

Made-up reports only. Rows built from a report (offices, statuses, addresses, no
values or names anywhere); the statements sent to a fake session; missing
settings refused; older case never overwrites newer; CLI errors.
`neo4j` marker (skipped without `NEO4J_TEST_URI`, so skipped in CI): load two
sample reports, load again with no change in counts, run the three queries,
then delete only the test's own nodes.

## Verification

- `pytest` with Postgres and Neo4j, `ruff`, `ruff format --check`, `mypy`.
- Real run (approving this approves it): start the Neo4j container (downloads
  the image), load the 6 reports already in your local database (3 providers),
  load twice, run the three queries. Everything stays on your machine. With only
  3 providers the shared-address query will likely return nothing.

**You need:** `NEO4J_PASSWORD` (at least 8 characters) in `.env` before the
first start; the container keeps the first password it was given.

Close-out: spec notes, `plan.md` tick and session log, CLAUDE.md (Phase 6 done
in code).

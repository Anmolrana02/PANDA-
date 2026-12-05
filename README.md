<!-- Project overview, architecture, evaluation numbers and demo steps. -->

# PANDA

Audits a health insurer's provider directory: one case per provider NPI,
evidence from approved sources, deterministic scoring, human review.
See `docs/spec.md` and `docs/architecture.md`.

## Local setup

```
uv sync                     # Python dependencies
cp .env.example .env        # then fill in the values
docker compose up -d        # local Postgres 16 (portal + checkpoints)
uv run pytest               # all tests
```

### Run one case (specs 02d-2 to 05)

```
docker compose exec -T postgres psql -U panda -d panda < data_plane/stores/sql/validation_reports.sql
# set CHECKPOINT_BACKEND, CHECKPOINT_POSTGRES_URL, DATABASE_URL, PANDA_REPRESENTATION,
# PANDA_ENABLED_SOURCES (e.g. caqh,nppes); optional: PANDA_EVIDENCE_CONCURRENCY,
# NPPES_API_URL, PANDA_CACHE_DIR (see .env.example)
uv run python -m agent_plane.graph.run_case_graph --npi <NPI> [--case-id <id>] [--case-type COVERAGE]
```

The same `--case-id` again continues a crashed case, or returns a finished
one as saved. The case asks CAQH (the local `caqh_.csv`) and the
public NPPES registry for evidence (spec 03-evidence); a source that fails comes
back as UNAVAILABLE evidence and the case goes on. Gold is compared with the
evidence (spec 04), every finding with a winning source is scored, and the case
gets a route (spec 05). The output shows the status, route, case score and
coverage, and only the last four digits of the NPI. Re-run the table file above
after pulling spec 05: it adds the route, score, coverage and staged-action
columns.

Routes (spec 05 D8, first match wins):

| Route | When | Final status |
|---|---|---|
| `fatal` | a FATAL_FLAW finding (npi_type disagrees) | HITL_PENDING |
| `expert` | a finding whose action is EXPERT | HITL_PENDING |
| `provider_outreach` | a finding that needs the provider asked | HITL_PENDING |
| `auto_confirm` | band high (>= 0.80), coverage >= 0.80, no discrepancy | CLOSED |
| `needs_review` | band high or medium (>= 0.65) | HITL_PENDING |
| `escalate` | low band, or nothing could be scored | HITL_PENDING |

CLOSED means the case needs nobody. HITL_PENDING means a reviewer must look:
the row's `staged_actions` lists one task per finding that isn't CONFIRMED
(ESCALATE, OUTREACH, REVIEW or VERIFY). PANDA never changes the directory.
With CAQH and NPPES only, most real cases land in `needs_review` (spec 05 D8).

### Tracing (LangSmith, decision 003 and spec 02e)

- Off unless `LANGSMITH_TRACING=true`. Then `LANGSMITH_API_KEY` is required
  (the command refuses to start without it). `LANGSMITH_PROJECT` defaults
  to `panda`.
- Each case run makes one trace, `case-<case_id>`, with the 7 steps, their
  timing and our metadata (case id, the three pinned versions, code version,
  case type, the NPI's last four digits, representation).
- Never sent: step inputs and outputs (hidden in code), error messages (only
  the error type, e.g. `RuntimeError: message hidden`), secrets from the
  environment. Tests never send to LangSmith.

### Postgres and checkpoints (decision 004)

- One `postgres:16` container serves both planes: portal tables in database
  `panda`, LangGraph checkpoints in `panda_checkpoints`.
- `infra/docker/postgres-init/01-checkpoints.sql` creates `panda_checkpoints`.
  Postgres runs it **only on the first start with an empty data volume**. If
  the volume already existed, create the database once by hand:

  ```
  docker compose exec postgres createdb -U panda panda_checkpoints
  ```

- Validation reports are saved in the table defined in
  `data_plane/stores/sql/validation_reports.sql` (database `panda`, setting
  `DATABASE_URL`). The teammate's first Alembic migration runs that file.
- `CHECKPOINT_BACKEND` must be set to `memory`, `postgres` or `cosmos`
  (cosmos is not set up yet). The checkpoint tables are created automatically
  when the checkpointer opens.
- The tests marked `postgres` run only when `PANDA_TEST_POSTGRES_URL` is
  set (CI sets it):

  ```
  PANDA_TEST_POSTGRES_URL=postgresql://panda:panda@localhost:5432/panda_checkpoints uv run pytest -m postgres
  ```

# Decision 004 - Checkpoint store is switchable: Postgres now, Cosmos DB later

Date: 2026-12-05. Status: accepted (Anmol). v2 (same day): details settled
while writing spec 02c.
Save as `docs/decisions/004-switchable-checkpoint-store.md`.
Changes the "Cosmos DB" row of the stores table (spec.md section 11, architecture.md).

## Why

- Cosmos DB is not available to us for free as students, and time is short.
- LangGraph checkpointers all follow the same interface, so the graph does not
  care which database sits behind it. Only the code that builds the saver changes.
- Postgres is already in our stack (the portal uses it), so it adds no new service.

## What we decide

1. `agent_plane/graph/checkpointer.py` opens the checkpointer chosen by the
   setting `CHECKPOINT_BACKEND`:
   - `memory`: LangGraph `InMemorySaver`. Used by tests. Nothing is kept
     after the process ends.
   - `postgres`: LangGraph `AsyncPostgresSaver` (package
     `langgraph-checkpoint-postgres`) on a connection pool, connection string
     in `CHECKPOINT_POSTGRES_URL`. The value in `.env.example` for local
     runs and the demo.
   - `cosmos`: refused with a clear "not set up yet" error until we have
     access. It is then built with the official `langchain-azure-cosmosdb`
     package (`CosmosDBSaverSync`, listed in the LangChain checkpointer
     docs). Not installed now.
   - **Not set: refused** with a clear error naming the three values. No
     silent default.
2. Every backend gets the same serializer, built with
   `CHECKPOINT_ALLOWED_TYPES` from `graph/state.py` (spec 02a).
3. Nothing outside `checkpointer.py` knows which backend is in use.
4. Locally, one Postgres 16 container serves both owners: portal tables in
   database `panda`, checkpoints in their own database `panda_checkpoints`.
   The portal never reads checkpoints.
5. The checkpoint tables are created (if missing) every time the checkpointer
   is opened. This is safe to repeat.
6. The Postgres tests run locally and in CI (a Postgres service in ci.yml).
7. The graph is async (spec 02b), and async Postgres refuses Windows' default
   event loop. Async code is started with `common/aio.py: run_async`, which
   uses the Windows-safe loop on Windows.

## What we give up

| Cost | How we handle it |
|---|---|
| The guide uses Cosmos for agent state | Same interface. Switching is one setting plus one new branch in `checkpointer.py`. The README says so. |
| The Cosmos saver may handle the serializer differently (it wraps it in its own `cosmos_serde`) | Check this in its own spec when we switch; the round-trip tests must pass on it. |
| Agent case state and dispatch leases (guide section 8) were also planned for Cosmos | Decided in Phase 7 (`cosmos_store.py`); this decision covers checkpoints only. |

## What changes

- docker-compose.yml: a `postgres:16` service, plus a start-up script that
  creates the `panda_checkpoints` database (spec 02c). No Cosmos emulator.
- `.env.example`: `CHECKPOINT_BACKEND=postgres`, `CHECKPOINT_POSTGRES_URL`,
  `CHECKPOINT_POOL_MAX_SIZE`. Cosmos lines kept, commented "later, decision 004".
- ci.yml: a Postgres 16 service for the checkpoint tests.
- plan.md: 02c line and the Phase 0 quick test say Postgres, not Cosmos.
- spec.md section 11, architecture.md stores table, CLAUDE.md layout comment
  for `checkpointer.py`: "Postgres now, Cosmos later (decision 004)".

## How to undo / switch

Get Cosmos access. Add `langchain-azure-cosmosdb`, fill in the `cosmos`
branch and its spec, run the checkpointer tests against it, then set
`CHECKPOINT_BACKEND=cosmos`.
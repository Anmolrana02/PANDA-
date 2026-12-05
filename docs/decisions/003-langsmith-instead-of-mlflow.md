# Decision 003 - LangSmith instead of MLflow for tracing and evaluation

Date: 2026-12-04. Status: accepted. Reverses the earlier choice of MLflow.
Save as `docs/decisions/003-langsmith-instead-of-mlflow.md`.

## Why

- LangSmith shows every LangGraph node, LLM call, token count and cost with
  no extra code. `tracing.py` becomes a few lines.
- Evaluation (datasets + experiments) lives in the same place as the traces.
- No MLflow server to run in docker-compose or deploy to Azure.

## What we give up, and how we handle it

| Cost | How we handle it |
|---|---|
| Traces go to a cloud service, and the CSVs look like real data | `LANGSMITH_HIDE_INPUTS=true` and `LANGSMITH_HIDE_OUTPUTS=true` always on. Only the structure, timings, token counts and our own metadata are sent. Mentor question 9 asks whether this is enough. |
| Free Developer plan has 1 seat | Only Anmol logs in. Share screenshots or exported numbers with the teammate. |
| Free plan: 5k traces a month, kept 14 days | Plenty for 20-50 test cases a day. Export evaluation numbers to the README before the demo. |
| Evaluation datasets would normally hold inputs and expected outputs | Dataset examples hold only a case reference (e.g. `eval-07`). The expected values stay in a local file; evaluators run locally and send back only the agreement scores. |

## What changes

- `.env.example`: remove `MLFLOW_TRACKING_URI`; add `LANGSMITH_TRACING`,
  `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT=panda`, `LANGSMITH_HIDE_INPUTS=true`,
  `LANGSMITH_HIDE_OUTPUTS=true`.
- `docker-compose.yml`: remove the MLflow service.
- `pyproject.toml`: remove `mlflow` if added; `langsmith` comes with LangChain
  (add it explicitly so the version is pinned).
- `.gitignore`: remove the `mlruns/` and `mlartifacts/` lines.
- `agent_plane/graph/tracing.py`: build the run config for one case: run name
  `case-<case_id>`, tags `["panda"]`, metadata `case_id`, `gold_version`,
  `trust_matrix_version`, `supplement_version`, `code_version` (from
  pyproject.toml), `case_type`, `npi_last4`, `representation`.
  *Changed by spec 02e (2026-12-05): the `"skeleton"` tag is dropped and the
  code version moves to metadata.*
- Error messages are hidden too (spec 02e): `tracing.py` builds its own
  LangSmith client with `hide_inputs=True`, `hide_outputs=True` forced in
  code (whatever `.env` says), and an `anonymizer` that turns every error
  into `"<ErrorType>: message hidden"`. Input/output hiding alone does not
  hide error text.
- `agent_plane/eval/run_eval.py`: run the hand-checked set with LangSmith's
  `evaluate`, one experiment per code version.
- CLAUDE.md, spec.md, plan.md, architecture.md updated on 2026-12-04.

## How to undo

Set `LANGSMITH_TRACING=false`. Nothing in the graph depends on LangSmith; only
`tracing.py` and `run_eval.py` import it.

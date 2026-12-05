# Feature spec: 02e - tracing each case in LangSmith (graph/tracing.py)

Save as `docs/specs/02e-tracing.md`.
Owner: Anmol. Phase in plan.md: 2. Status: draft v1 (2026-12-05).
Builds on decision 003 (LangSmith) and 02d-2 (`run_case`, the command):
build 02d-2 first. The LangSmith behaviour below was checked by sending real
traces from the real 02b graph to a fake LangSmith server on this machine,
which recorded every upload (langsmith 0.16.8, langchain-core 1.9.1). See
"Checked facts".

## Goal

Every case run makes one LangSmith trace, named after the case. It shows
each step, its timing and our metadata, and it never sends provider data,
error messages or secrets.

## Decisions (Anmol, 2026-12-05)

1. Errors in traces show the error type only, e.g. `"RuntimeError: message
   hidden"`.
2. The code forces hiding: `tracing.py` builds its own LangSmith client with
   inputs and outputs always hidden, whatever `.env` says.
3. `LANGSMITH_TRACING=true` without `LANGSMITH_API_KEY`: the run is refused
   with a clear error.
4. Tags: `["panda"]`. The code version goes in the metadata as
   `code_version`.
5. Metadata also carries `case_type`, the NPI's last four digits and
   `representation`.
6. `code_version` is read from `pyproject.toml` (`[project].version`) with
   Python's built-in `tomllib`.

This changes decision 003 in two places: the tags lose `"skeleton"`, and
error messages are hidden. Update decision 003's "What changes" list.

## Inputs and outputs

- `TraceSettings.from_env(environ=os.environ)`: a frozen Pydantic model.
- `make_tracer(settings) -> LangChainTracer | None`: None when tracing is off.
- `case_run_config(state, representation, tracer) -> dict`: the run name,
  tags, metadata and callbacks for one case. `run_case` merges it with the
  thread id.
- `code_version(pyproject_path=...) -> str`.
- `flush_tracer(tracer)`: waits until the tracer's uploads are done.
- `TraceConfigError` (a `ValueError`).

## Settings

| Setting | Field | Rule |
|---|---|---|
| `LANGSMITH_TRACING` | enabled: bool | `"true"` turns tracing on. Not set or `"false"`: off (LangSmith's own default). Any other value: refused. |
| `LANGSMITH_API_KEY` | api_key: `SecretStr` or None | needed when enabled; never in `repr`, logs or errors |
| `LANGSMITH_PROJECT` | project: `NonEmptyStr` | default `"panda"` |
| `LANGSMITH_ENDPOINT` | endpoint: str or None | optional; LangSmith's default when not set (tests point it at a fake server) |

`LANGSMITH_HIDE_INPUTS` and `LANGSMITH_HIDE_OUTPUTS` stay in `.env.example`
as a second guard, but the code does not depend on them (decision 2).

## Rules

T1. `from_env` raises `TraceConfigError` when:
    - `LANGSMITH_TRACING` is not "true", "false" or unset;
    - tracing is on and `LANGSMITH_API_KEY` is missing or empty. The message
      says "set LANGSMITH_API_KEY or LANGSMITH_TRACING=false".
    No message, `repr` or `str` contains the API key.
T2. `make_tracer(settings)`:
    - returns None when tracing is off;
    - otherwise builds `langsmith.Client(api_url=endpoint, api_key=...,
      hide_inputs=True, hide_outputs=True, anonymizer=hide_error_message)`
      and returns `LangChainTracer(client=client, project_name=project)`.
T3. `hide_error_message(data: dict) -> dict` is the anonymizer. LangSmith
    calls it for errors and also for metadata (checked fact 3).
    - When the dict's only key is `"error"`, it returns
      `{"error": "<type>: message hidden"}`. `<type>` is the leading name
      in the error text (letters, digits, `_` and `.`, up to the first other
      character), e.g. `"RuntimeError"` from `"RuntimeError('...')Traceback
      ..."`. If no name is found, `<type>` is `"Error"`. The traceback is
      dropped too.
    - Any other dict is returned unchanged, so our metadata still arrives.
T4. `case_run_config(state, representation, tracer)` returns:
    - `run_name`: `"case-<case_id>"`;
    - `tags`: `["panda"]`;
    - `metadata`: case_id, gold_version, trust_matrix_version,
      supplement_version, code_version, case_type (text), npi_last4 (the
      last 4 digits) and representation. Nothing else: no full NPI, name,
      address, Gold value or CSV row (CLAUDE.md);
    - `callbacks`: `[tracer]`, or no `callbacks` key when the tracer is None.
    It does not set `configurable`; `run_case` adds the thread id.
T5. `code_version(pyproject_path)` returns `[project].version` from the file,
    read with `tomllib`. The default path is the repo's `pyproject.toml`,
    found from the file's own location. A missing file or missing version
    raises `TraceConfigError` naming the path.
T6. `flush_tracer(tracer)`: does nothing for None; otherwise
    `tracer.wait_for_futures()` then `tracer.client.flush()`. Errors while
    flushing are logged as one warning line and do not fail the run.
T7. Changes to 02d-2's code:
    - `run_case(...)` gets a keyword parameter `tracer: LangChainTracer |
      None = None`. It merges `case_run_config(...)` into the config of every
      graph call (new case and resume). Reading the saved state does not
      need tracing.
    - The command (`main`) reads `TraceSettings.from_env()` **before**
      opening anything, builds the tracer, passes it to `run_case`, and calls
      `flush_tracer` in a `finally` block.
    - A finished case that is only returned as saved (02d-2 rule C1.4) makes
      no trace, because no graph call runs.
T8. Exactly one trace per case run. Passing our own `LangChainTracer` stops
    LangChain from adding its default one (checked fact 4).
T9. Tests never send to the real LangSmith. The root `conftest.py` already
    sets `LANGSMITH_TRACING=false`. Tests that need a trace use a fake
    server on `127.0.0.1` (a small helper in the test file, standard library
    `http.server`) and pass its address as the endpoint.

## Acceptance tests (agent_plane/tests/test_tracing.py)

Use the 02b graph with small fake steps (as in `test_flow.py`), the sample
report, `InMemorySaver`, and a fake LangSmith server on 127.0.0.1 that
records every upload. Search the recorded bytes for the values in "Then".
Run async code with `run_async`.

| # | Given | When | Then |
|---|---|---|---|
| T1 | environ without LANGSMITH_TRACING | from_env | enabled False, no error |
| T2 | LANGSMITH_TRACING=yes | from_env | TraceConfigError |
| T3 | LANGSMITH_TRACING=true, no API key (and an empty one) | from_env | TraceConfigError, message mentions LANGSMITH_API_KEY and LANGSMITH_TRACING=false |
| T4 | API key "lsv2_S3cret" | from_env, then repr / str | the key appears in neither |
| T5 | tracing off | make_tracer | None |
| T6 | `{"error": "RuntimeError('NPI 1000000004 at 100 Main St')Traceback ..."}` | hide_error_message | `{"error": "RuntimeError: message hidden"}` |
| T7 | `{"error": "???"}` | hide_error_message | `{"error": "Error: message hidden"}` |
| T8 | `{"case_id": "c1", "gold_version": "g"}` | hide_error_message | unchanged |
| T9 | a state (NPI 1000000004), representation "HPHC", a tracer | case_run_config | run_name "case-<case_id>"; tags ["panda"]; metadata has exactly the 8 keys of rule T4, npi_last4 "0004"; callbacks [tracer]; no "configurable" key |
| T10 | same, tracer None | case_run_config | no "callbacks" key |
| T11 | a tmp pyproject.toml with version "9.9.9" / with no version | code_version | "9.9.9" / TraceConfigError |
| T12 | the repo's pyproject.toml | code_version | equals `[project].version` in it |
| T13 | fake server; a full run with the sample report in VALIDATE; tracer from make_tracer | run, then flush_tracer | the server got uploads containing the run name, supplement_version, "VALIDATE" and "panda"; it did NOT get the full NPI, "LMHC" (a report value) or the API key |
| T14 | fake server; VALIDATE raises `RuntimeError(f"bad row for NPI {npi}")` | run (crash), then flush_tracer | uploads contain "RuntimeError: message hidden"; they do NOT contain the full NPI or "bad row" |
| T15 | fake server; environment has DATABASE_URL and CHECKPOINT_POSTGRES_URL with passwords | a full run, flush | neither password is in the uploads |
| T16 | fake server; a full run | count runs named "case-<case_id>" in the uploads | exactly one |
| T17 | run_case (02d-2) with a tracer, a new case | run, flush | one trace; its metadata has the case's gold_version and code_version |
| T18 | `main` with LANGSMITH_TRACING=true and no API key (memory backend) | run | exit code 1, one "error: TraceConfigError: ..." line, nothing saved in the checkpointer |

## Checked facts (run 2026-12-05, langsmith 0.16.8, langchain-core 1.9.1, the real 02b graph)

1. **Hiding works for inputs and outputs.** Without hiding, the upload held
   the full NPI, report values and addresses. With hiding, none of them were
   sent. Still sent: the run name, our metadata (versions), step names
   (`VALIDATE` ...), tags and LangGraph's own `thread_id`.
2. **Errors are not hidden by input/output hiding.** A step raising an error
   with a full NPI in its message: the NPI was sent, as part of the error text
   `"RuntimeError('...')Traceback ..."`. LangSmith only cleans error text
   through a client `anonymizer`.
3. **The anonymizer fixes it.** With `anonymizer=` returning
   `{"error": "<type>: message hidden"}` for error dicts, the NPI was no
   longer sent. LangSmith also passes metadata dicts and a dict of its own
   `LANGSMITH_*` settings through the anonymizer, so the anonymizer must
   leave those unchanged (rule T3).
4. **One trace, not two.** Passing our own `LangChainTracer` in `callbacks`
   gave one upload; LangChain's default tracer was not added on top.
5. **No secrets from the environment.** With `DATABASE_URL`,
   `CHECKPOINT_POSTGRES_URL` and `GEMINI_API_KEY` set (with fake passwords),
   none of them were sent. LangSmith attaches only its own `LANGSMITH_*`
   settings, and not the API key.
6. **Short commands keep their traces.** A process that exited right after
   the run still delivered its trace (LangSmith uploads on exit). The command
   flushes anyway (rule T6), so it doesn't depend on that.
7. **The project is not an installed package**, so
   `importlib.metadata.version("panda")` fails. Hence rule T5.

## Files

- Changed: `agent_plane/graph/tracing.py` (one-line placeholder today)
- New: `agent_plane/tests/test_tracing.py`
- Changed: `agent_plane/graph/run_case_graph.py` (rule T7), with its tests
  still passing
- Changed: `docs/decisions/003-langsmith-instead-of-mlflow.md` (tags
  `["panda"]` + code_version; error messages hidden by the anonymizer),
  `docs/plan.md` (tick 02e; Phase 2 done when the teammate reads the report),
  `README.md` (how to turn tracing on)
- No new dependency (`langsmith` is already a dependency; `langchain-core`
  comes with LangGraph).

## Tasks

- [x] Tests T1-T18 failing, then tracing.py
- [x] Wire it into run_case and the command (rule T7)
- [ ] Try once with a real LangSmith key: one case, check in the LangSmith
      website that inputs, outputs and the error text are hidden (this is
      plan.md Phase 0's "LangSmith quick test")
- [x] ruff, ruff format, mypy (strict), pytest all pass
- [x] Docs from the Files list; tick 02e in docs/plan.md, session log line

## Out of scope

- Evaluation experiments (`agent_plane/eval/run_eval.py`, Phase 8).
- Tracing inside EVS adapters or LLM calls (they will appear under the case
  trace on their own when they are added).
- LangSmith datasets.

## Open (Anmol: say if you want them different)

- When `LANGSMITH_PROJECT` is not set, the project is `"panda"`.
- `run_case` gets the tracer as a parameter (rule T7), the same way it gets
  the checkpointer and the report store, so tests can leave it out.
- A finished case returned as saved makes no trace.
- Flushing errors only print a warning; they don't fail the run (rule T6).

## Notes for the next session

- Built 2026-12-05. 567 tests pass with Postgres. The real-key trial (task
  above) is done by Anmol in their own shell, so the key never reaches Claude.

- After 02e, Phase 2 (walking skeleton) is complete once the teammate reads
  a report from their API. Next is Phase 3 (evidence, first 13 fields): spec
  03-evidence.md.
- Bump `[project].version` in pyproject.toml at the end of each phase, so
  traces and later evaluation experiments show which code made them.
# Day 3 session plan: 02e - tracing each case in LangSmith (`graph/tracing.py`) (2026-12-05)

Spec: `docs/specs/02e-tracing.md` (draft v1). Untracked; it gets committed on
the new branch.

## Context

This is the last piece of Phase 2. Every case run should make one LangSmith
trace named `case-<case_id>`, showing each step, its timing and our metadata.
It must never send provider data, error messages or secrets. The spec's
checked facts show that input/output hiding is not enough on its own: error
text leaks unless a client `anonymizer` cleans it. So `tracing.py` builds its
own client with hiding forced on and an anonymizer that keeps only the error
type. `run_case` and the command then use it.

Repo facts checked:
- PR #14 (02d-2) is merged into `origin/main` (`66bb4f6`).
  `agent_plane/graph/tracing.py` is a one-line placeholder.
- Installed: langsmith 0.16.8 and langchain-core 1.9.1, the versions the spec
  checked.
  - `langsmith.Client` takes `api_url`, `api_key`, `hide_inputs`,
    `hide_outputs` and `anonymizer`.
  - `langchain_core.tracers.langchain.LangChainTracer(project_name=, client=)`
    has `wait_for_futures()`.
- LangSmith only compresses uploads (zstd) when the server's `/info` says so.
  The fake server answers `{}`, so it receives plain bytes. It also fails the
  test loudly if a compressed upload ever arrives.
- The root `conftest.py` sets `LANGSMITH_TRACING=false`, so tests never send
  traces by default (rule T9).
- **Reuse:**
  - `run_case`, `main` and `_summary` in `agent_plane/graph/run_case_graph.py` (02d-2);
  - `build_case_graph`, `CaseState`, `move_to`, `NodeName`;
  - `make_serializer`, `run_async`;
  - the fake-step pattern from `test_flow.py` and the fake store from
    `test_run_case.py` (copied, because test files don't import each other).

**Approving this plan also accepts** the spec's 4 "Open" defaults:
- the project defaults to `"panda"`;
- the tracer is a `run_case` parameter;
- a finished case returned as saved makes no trace;
- a failed flush only logs a warning.

## 0. Branch

```
git checkout -b feat/02e-tracing origin/main
```

## 1. Tests first: `agent_plane/tests/test_tracing.py` (T1-T18)

- **Fake LangSmith server:** a fixture `fake_langsmith`.
  - It runs `http.server.ThreadingHTTPServer` on `127.0.0.1:0` in a daemon
    thread.
  - The handler records the method, path and body of every GET, POST, PATCH
    and PUT, and answers `200 {}`.
  - It asserts that no request has `Content-Encoding: zstd`.
  - It yields `(endpoint_url, uploads)`, where `uploads()` joins every
    recorded body into bytes, and it shuts down afterwards.
- **Helpers:**
  - `_tracer(endpoint)` calls `make_tracer(TraceSettings.from_env({...true, key "lsv2_S3cret", endpoint}))`.
  - Fake async steps follow the 02b table. VALIDATE returns the sample report
    (made-up NPI `1000000004` and value "LMHC").
  - `_run_graph(steps, tracer, state)` compiles with
    `InMemorySaver(serde=make_serializer())`. The config is
    `{**case_run_config(state, "HPHC", tracer), "configurable": {"thread_id": ...}}`.
    It runs with `run_async`, then `flush_tracer`.
- **Per test:**
  - T1-T4 test the settings, using plain dicts.
  - T5 checks that tracing off gives None.
  - T6-T8 test the anonymizer on its own.
  - T9 and T10 check `case_run_config`'s keys exactly, and that `npi_last4`
    is "0004".
  - T11 uses a tmp `pyproject.toml`. T12 reads the repo's version with
    `tomllib` and compares.
  - T13-T16 use the fake server and search the uploaded bytes:
    - T14's VALIDATE raises `RuntimeError(f"bad row for NPI {npi}")`. The
      test expects `RuntimeError`, then flushes.
    - T15 uses `monkeypatch.setenv` for `DATABASE_URL` and
      `CHECKPOINT_POSTGRES_URL`, with fake passwords.
    - T16 counts `rb'"name":\s*"case-<id>"'` and expects exactly one.
  - T17 calls `run_case(..., tracer=...)` with gold_mini, the rule fixtures
    and a fake store. The uploads contain the run name, the case's
    gold_version and `code_version()`.
  - T18 sets `LANGSMITH_TRACING=true` with no key and calls `main` with
    factories that record whether they were called. It expects exit code 1,
    one `error: TraceConfigError:` line, and no factory called (so nothing
    was saved).
- Show that they fail (ImportError).

## 2. Code: `agent_plane/graph/tracing.py`

- `TraceConfigError(ValueError)`.
- `TraceSettings`, frozen, `extra="forbid"`, `hide_input_in_errors=True`:
  - fields `enabled: bool`, `api_key: SecretStr | None`,
    `project: NonEmptyStr = "panda"`, `endpoint: str | None`;
  - `from_env` parses `LANGSMITH_TRACING` by hand (unset, "true" or "false";
    anything else is refused);
  - when tracing is on with no key, it raises "set LANGSMITH_API_KEY or
    LANGSMITH_TRACING=false".
- `hide_error_message(data)`:
  - if the dict's keys are exactly `{"error"}`, it returns
    `{"error": f"{name}: message hidden"}`, with
    `name = re.match(r"[A-Za-z0-9_.]+", text)` or `"Error"`;
  - anything else is returned unchanged.
- `make_tracer(settings)`:
  - None when tracing is off;
  - otherwise `Client(api_url=endpoint, api_key=secret, hide_inputs=True, hide_outputs=True, anonymizer=hide_error_message)`
    and `LangChainTracer(client=client, project_name=project)`.
- `code_version(pyproject_path=_REPO_PYPROJECT)`:
  - uses `tomllib`, and the path is `Path(__file__).parents[2] / "pyproject.toml"`;
  - a missing file or version raises `TraceConfigError` naming the path.
- `case_run_config(state, representation, tracer) -> dict[str, Any]`, with
  exactly the keys in rule T4.
- `flush_tracer(tracer)`:
  - `wait_for_futures()`, then `tracer.client.flush()`;
  - `except Exception` logs one warning line with the exception type only.
    It carries `# noqa: BLE001` with the spec rule, because rule T6 requires
    it.
- Imports only: the standard library, Pydantic, langsmith,
  `langchain_core.tracers`, `state.py` and `common/`.

## 3. Wire it into `run_case_graph.py` (rule T7)

- `run_case(..., tracer: LangChainTracer | None = None)`.
  - The config for each `ainvoke` (new case and resume) is
    `{**case_run_config(state_for_trace, representation, tracer), "configurable": {"thread_id": ...}}`.
  - For a new case, `state_for_trace` is the start state; when resuming, it
    is the saved state.
  - `aget_state` uses the plain thread config.
- `main`:
  - `trace_settings = TraceSettings.from_env()` is the first thing inside the
    `try`, before any factory is called;
  - then `tracer = make_tracer(...)`, which is passed to `run_case`;
  - `flush_tracer(tracer)` runs in a `finally`. `tracer` is set to None
    before the `try` so the `finally` works even when settings fail.
- The existing 02d-2 tests (`test_run_case.py`) must still pass unchanged.
  The tracer defaults to None, and the conftest turns tracing off for C9 and
  C10's `main`.

## 4. Docs and close-out

- `docs/decisions/003-langsmith-instead-of-mlflow.md`, "What changes": tags
  become `["panda"]`, metadata gains `code_version`, `case_type`,
  `npi_last4` and `representation`, and error messages are hidden by the
  client `anonymizer`, with hiding forced in code (spec 02e).
- `README.md`: a "Tracing (LangSmith)" section. It explains how to turn
  tracing on (`LANGSMITH_TRACING=true` plus `LANGSMITH_API_KEY`), what is
  sent and what isn't.
- `docs/plan.md`: tick 02e and add a session-log line, trimmed to 10.
  "Done when" stays unticked until the teammate reads a report. The Phase 0
  "LangSmith quick test" is ticked only after your real-key trial.
- Tick the spec tasks, apart from the real-key trial (unless it is done).
- Checks: pytest without and with `PANDA_TEST_POSTGRES_URL`, ruff, ruff
  format, mypy.
- One commit:
  `feat(agent_plane): one hidden LangSmith trace per case (spec 02e)`.

## 5. Real LangSmith trial (needs your key; I never see it)

I'll give you one command to run yourself, with the `!` prefix, so the key
stays in your shell. It runs the command with `LANGSMITH_TRACING=true` and
your `LANGSMITH_API_KEY` on a real NPI (memory backend is fine). You then
check on the LangSmith website that the trace `case-<id>` shows the 7 steps
and the metadata, and that inputs, outputs and any error text are hidden.
After you confirm, I'll tick the spec task and the Phase 0 quick test.

## Risks (if one happens: stop and report, never change a test)
- With `LANGSMITH_TRACING=false` from the conftest, an explicitly passed
  `LangChainTracer` might skip uploading. The spec's checked facts used a
  fake server, so I expect uploads. If none arrive, I'll report it before
  touching any test or env handling.
- mypy may want `tracer.client` typed. I'd use a small, commented cast if
  needed.

## Stop
Push and the PR come only when you say so.

## Files
- New: `agent_plane/tests/test_tracing.py`, `docs/plan/2026-12-05-day3-tracing.md`
- Changed: `agent_plane/graph/tracing.py`, `agent_plane/graph/run_case_graph.py`,
  `docs/decisions/003-langsmith-instead-of-mlflow.md`, `README.md`,
  `docs/plan.md`, `docs/specs/02e-tracing.md`

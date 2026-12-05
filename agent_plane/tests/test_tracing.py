"""Tests for LangSmith tracing (spec 02e): settings, anonymizer, run config, real uploads.

Nothing here talks to the real LangSmith. Tests that need a trace send it to a
fake server on 127.0.0.1 that records every upload (rule T9).
"""

import json
import re
import threading
import tomllib
from collections.abc import AsyncGenerator, Callable, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from langchain_core.tracers.langchain import LangChainTracer
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver

from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.langgraph_flow import Step, build_case_graph
from agent_plane.graph.run_case_graph import CaseRequest, main, run_case
from agent_plane.graph.state import CaseState, NodeName, move_to
from agent_plane.graph.tracing import (
    TraceConfigError,
    TraceSettings,
    case_run_config,
    code_version,
    flush_tracer,
    hide_error_message,
    make_tracer,
)
from agent_plane.tests.fake_adapters import fake_adapters
from common.aio import run_async
from common.evidence import AssertionStatus, SourceId
from common.search_plan import CaseType
from common.states import AgentCaseState
from common.validation_report import ValidationReport
from data_plane.seed.load_seed import SUPPLEMENT_PATH, load_gold
from data_plane.stores.report_store import CaseOutcome, SaveResult

REPO = Path(__file__).parents[2]
SAMPLE_REPORT = REPO / "common" / "tests" / "fixtures" / "sample_report.json"
FIXTURES = REPO / "data_plane" / "tests" / "fixtures"
GOLD_MINI = FIXTURES / "gold_mini"
TRUST = REPO / "agent_plane" / "tests" / "fixtures" / "rules_planner" / "trust.csv"
SUPPLEMENT = SUPPLEMENT_PATH
API_KEY = "lsv2_S3cret"
REPRESENTATION = "HPHC"
METADATA_KEYS = {
    "case_id",
    "gold_version",
    "trust_matrix_version",
    "supplement_version",
    "code_version",
    "case_type",
    "npi_last4",
    "representation",
}
_S = AgentCaseState
_N = NodeName


# --- the fake LangSmith server ---


class _Recorder:
    def __init__(self) -> None:
        self.bodies: list[bytes] = []
        self.compressed = False
        self.lock = threading.Lock()

    def uploads(self) -> bytes:
        with self.lock:
            assert not self.compressed, "an upload was compressed; the test cannot read it"
            return b"\n".join(self.bodies)


def _handler(recorder: _Recorder) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            with recorder.lock:
                recorder.bodies.append(body)
                if self.headers.get("Content-Encoding"):
                    recorder.compressed = True
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        do_GET = do_POST = do_PATCH = do_PUT = _answer

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


@pytest.fixture
def fake_langsmith() -> Iterator[tuple[str, _Recorder]]:
    recorder = _Recorder()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(recorder))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", recorder
    finally:
        server.shutdown()
        server.server_close()


# --- helpers ---


def _report() -> ValidationReport:
    data: dict[str, Any] = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
    return ValidationReport.model_validate(data)


def _state(case_id: str = "trace-case") -> CaseState:
    report = _report()
    return CaseState(
        case_id=case_id,
        npi=report.practitioner_npi,
        case_type=CaseType.TARGETED,
        gold_version=report.gold_version,
        trust_matrix_version=report.trust_matrix_version,
        supplement_version=report.supplement_version,
    )


def _on_env(endpoint: str) -> dict[str, str]:
    return {
        "LANGSMITH_TRACING": "true",
        "LANGSMITH_API_KEY": API_KEY,
        "LANGSMITH_ENDPOINT": endpoint,
    }


def _tracer(endpoint: str) -> LangChainTracer:
    tracer = make_tracer(TraceSettings.from_env(_on_env(endpoint)))
    assert tracer is not None
    return tracer


def _mover(target: AgentCaseState, **extra: Any) -> Step:
    async def step(state: CaseState) -> dict[str, Any]:
        return {"status": move_to(state, target), **extra}

    return step


def _steps(validate: Step | None = None) -> dict[NodeName, Step]:
    async def write_ledger(state: CaseState) -> dict[str, Any]:
        return {"report_saved": True}

    return {
        _N.PLAN_EVIDENCE: _mover(_S.PLANNED),
        _N.COLLECT_EVIDENCE: _mover(_S.RETRIEVING),
        _N.VALIDATE: validate or _mover(_S.VALIDATING, report=_case_report()),
        _N.SCORE: _mover(_S.SCORING),
        _N.ROUTE: _mover(_S.ROUTING, route="needs_review"),
        _N.WRITE_LEDGER: write_ledger,
        _N.OUTREACH: _mover(_S.HITL_PENDING),
    }


def _case_report() -> ValidationReport:
    """The sample report moved to the test case, so the state rules accept it."""
    data: dict[str, Any] = json.loads(SAMPLE_REPORT.read_text(encoding="utf-8"))
    data.update(case_id="trace-case", report_id="report-trace-case")
    return ValidationReport.model_validate(data)


def _run_graph(steps: dict[NodeName, Step], tracer: LangChainTracer) -> None:
    state = _state()
    graph = build_case_graph(steps).compile(checkpointer=InMemorySaver(serde=make_serializer()))
    config: Any = {
        **case_run_config(state, REPRESENTATION, tracer),
        "configurable": {"thread_id": state.case_id},
    }
    try:
        run_async(graph.ainvoke(state, config))
    finally:
        flush_tracer(tracer)


class FakeStore:
    def __init__(self) -> None:
        self.staged: dict[str, tuple[dict[str, Any], ...]] = {}

    async def save(
        self, report: ValidationReport, outcome: CaseOutcome | None = None
    ) -> SaveResult:
        return SaveResult.SAVED

    async def save_staged_actions(self, case_id: str, actions: Sequence[Mapping[str, Any]]) -> None:
        self.staged[case_id] = tuple(dict(a) for a in actions)


# --- T1-T5: settings and the tracer ---


def test_t1_tracing_is_off_by_default() -> None:
    assert TraceSettings.from_env({}).enabled is False


def test_t2_an_unknown_tracing_value_is_refused() -> None:
    with pytest.raises(TraceConfigError):
        TraceSettings.from_env({"LANGSMITH_TRACING": "yes"})


@pytest.mark.parametrize("key", [None, ""])
def test_t3_tracing_on_needs_an_api_key(key: str | None) -> None:
    env = {"LANGSMITH_TRACING": "true"}
    if key is not None:
        env["LANGSMITH_API_KEY"] = key
    with pytest.raises(TraceConfigError) as caught:
        TraceSettings.from_env(env)
    assert "LANGSMITH_API_KEY" in str(caught.value)
    assert "LANGSMITH_TRACING=false" in str(caught.value)


def test_t4_the_api_key_never_shows() -> None:
    settings = TraceSettings.from_env(_on_env("http://127.0.0.1:1"))
    assert API_KEY not in repr(settings)
    assert API_KEY not in str(settings)


def test_t5_no_tracer_when_tracing_is_off() -> None:
    assert make_tracer(TraceSettings.from_env({"LANGSMITH_TRACING": "false"})) is None


# --- T6-T8: the anonymizer ---


def test_t6_error_text_keeps_only_the_type() -> None:
    data = {"error": "RuntimeError('NPI 1000000004 at 100 Main St')Traceback ..."}
    assert hide_error_message(data) == {"error": "RuntimeError: message hidden"}


def test_t7_error_without_a_name() -> None:
    assert hide_error_message({"error": "???"}) == {"error": "Error: message hidden"}


def test_t8_other_dicts_are_unchanged() -> None:
    data = {"case_id": "c1", "gold_version": "g"}
    assert hide_error_message(data) == data


# --- T9-T12: run config and code version ---


def test_t9_run_config_for_one_case(fake_langsmith: tuple[str, _Recorder]) -> None:
    tracer = _tracer(fake_langsmith[0])
    state = _state()
    config = case_run_config(state, REPRESENTATION, tracer)

    assert config["run_name"] == f"case-{state.case_id}"
    assert config["tags"] == ["panda"]
    assert set(config["metadata"]) == METADATA_KEYS
    assert config["metadata"]["npi_last4"] == "0004"
    assert config["metadata"]["case_type"] == "TARGETED"
    assert config["metadata"]["representation"] == REPRESENTATION
    assert config["callbacks"] == [tracer]
    assert "configurable" not in config
    flush_tracer(tracer)  # while the fake server is still up


def test_t10_no_callbacks_without_a_tracer() -> None:
    assert "callbacks" not in case_run_config(_state(), REPRESENTATION, None)


def test_t11_code_version_from_a_pyproject(tmp_path: Path) -> None:
    good = tmp_path / "good.toml"
    good.write_text('[project]\nname = "x"\nversion = "9.9.9"\n', encoding="utf-8")
    assert code_version(good) == "9.9.9"
    bad = tmp_path / "bad.toml"
    bad.write_text('[project]\nname = "x"\n', encoding="utf-8")
    with pytest.raises(TraceConfigError):
        code_version(bad)


def test_t12_code_version_of_this_repo() -> None:
    with (REPO / "pyproject.toml").open("rb") as handle:
        expected = tomllib.load(handle)["project"]["version"]
    assert code_version() == expected


# --- T13-T16: what is uploaded ---


def test_t13_a_run_sends_structure_and_metadata_only(
    fake_langsmith: tuple[str, _Recorder],
) -> None:
    endpoint, recorder = fake_langsmith
    _run_graph(_steps(), _tracer(endpoint))

    sent = recorder.uploads()
    assert b"case-trace-case" in sent
    assert _state().supplement_version.encode() in sent
    assert b"VALIDATE" in sent
    assert b"panda" in sent
    assert _state().npi.encode() not in sent
    assert b"LMHC" not in sent
    assert API_KEY.encode() not in sent


def test_t14_an_error_sends_its_type_only(fake_langsmith: tuple[str, _Recorder]) -> None:
    endpoint, recorder = fake_langsmith
    npi = _state().npi

    async def validate(state: CaseState) -> dict[str, Any]:
        raise RuntimeError(f"bad row for NPI {npi}")

    with pytest.raises(RuntimeError):
        _run_graph(_steps(validate), _tracer(endpoint))

    sent = recorder.uploads()
    assert b"RuntimeError: message hidden" in sent
    assert npi.encode() not in sent
    assert b"bad row" not in sent


def test_t15_environment_secrets_are_not_sent(
    fake_langsmith: tuple[str, _Recorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    endpoint, recorder = fake_langsmith
    monkeypatch.setenv("DATABASE_URL", "postgresql://panda:DbPassw0rd@localhost:5432/panda")
    monkeypatch.setenv("CHECKPOINT_POSTGRES_URL", "postgresql://panda:CpPassw0rd@localhost/x")

    _run_graph(_steps(), _tracer(endpoint))

    sent = recorder.uploads()
    assert b"DbPassw0rd" not in sent
    assert b"CpPassw0rd" not in sent


def test_t16_exactly_one_case_trace(fake_langsmith: tuple[str, _Recorder]) -> None:
    endpoint, recorder = fake_langsmith
    _run_graph(_steps(), _tracer(endpoint))

    named = re.findall(rb'"name":\s*"case-trace-case"', recorder.uploads())
    assert len(named) == 1


# --- T17-T18: run_case and the command ---


def test_t17_run_case_traces_a_new_case(fake_langsmith: tuple[str, _Recorder]) -> None:
    endpoint, recorder = fake_langsmith
    tracer = _tracer(endpoint)
    request = CaseRequest(npi="1000000101", case_id="case-t17")

    try:
        final = run_async(
            run_case(
                request,
                saver=InMemorySaver(serde=make_serializer()),
                store=FakeStore(),
                representation=REPRESENTATION,
                seed_dir=GOLD_MINI,
                trust_path=TRUST,
                supplement_path=SUPPLEMENT,
                enabled_sources=frozenset({SourceId.CAQH, SourceId.NPPES}),
                adapters=fake_adapters(),
                tracer=tracer,
            )
        )
    finally:
        flush_tracer(tracer)

    sent = recorder.uploads()
    assert len(re.findall(rb'"name":\s*"case-case-t17"', sent)) == 1
    assert final.gold_version.encode() in sent
    assert code_version().encode() in sent


def test_t18_the_command_refuses_tracing_without_a_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.delenv("LANGSMITH_API_KEY", raising=False)
    monkeypatch.setenv("PANDA_REPRESENTATION", REPRESENTATION)
    opened: list[str] = []

    def recording(name: str, value: Any) -> Callable[[], Any]:
        @asynccontextmanager
        async def factory() -> AsyncGenerator[Any]:
            opened.append(name)
            yield value

        return factory

    saver: BaseCheckpointSaver[Any] = InMemorySaver(serde=make_serializer())
    code = main(
        ["--npi", "1000000101", "--seed-dir", str(GOLD_MINI)],
        open_saver=recording("saver", saver),
        open_store=recording("store", FakeStore()),
    )

    captured = capsys.readouterr()
    errors = [
        line for line in (captured.out + captured.err).splitlines() if line.startswith("error")
    ]
    assert code == 1
    assert len(errors) == 1
    assert errors[0].startswith("error: TraceConfigError: ")
    assert opened == []
    assert list(saver.list(None)) == []


# --- T19: what a reviewer of a trace sees (spec 08-eval D3) ---


def test_t19_a_case_trace_shows_versions_and_sources_and_no_provider_data(
    fake_langsmith: tuple[str, _Recorder],
) -> None:
    endpoint, recorder = fake_langsmith
    tracer = _tracer(endpoint)
    npi = "1000000101"

    try:
        final = run_async(
            run_case(
                CaseRequest(npi=npi, case_id="case-t19"),
                saver=InMemorySaver(serde=make_serializer()),
                store=FakeStore(),
                representation=REPRESENTATION,
                seed_dir=GOLD_MINI,
                trust_path=TRUST,
                supplement_path=SUPPLEMENT,
                enabled_sources=frozenset({SourceId.CAQH, SourceId.NPPES}),
                adapters=fake_adapters(),
                tracer=tracer,
            )
        )
    finally:
        flush_tracer(tracer)

    sent = recorder.uploads()
    for key in (*METADATA_KEYS, "policy_version"):
        assert f'"{key}"'.encode() in sent, key
    for value in (final.gold_version, final.trust_matrix_version, final.supplement_version):
        assert value.encode() in sent
    assert re.findall(rb'"name":\s*"evidence-sources"', sent)
    for source in ("caqh", "nppes"):
        answers = sum(
            a.status is not AssertionStatus.UNAVAILABLE
            for bundle in final.evidence_bundles
            if bundle.source_id.value == source
            for a in bundle.assertions
        )
        assert re.search(rf'"{source}_answers":\s*{answers}\b'.encode(), sent), source
        assert re.search(rf'"{source}_unavailable":\s*0\b'.encode(), sent), source
    gold = next(row for row in load_gold(GOLD_MINI) if row["npi"] == npi)
    for hidden in (npi, str(gold["first_name"]), str(gold["last_name"])):
        assert hidden.encode() not in sent, hidden

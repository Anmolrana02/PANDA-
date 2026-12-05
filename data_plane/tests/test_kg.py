"""Tests for the knowledge graph (spec 06-web Part E): rows, statements, commands, queries.

Tests marked `neo4j` need NEO4J_TEST_URI (and NEO4J_PASSWORD). Not set: skipped.
Every report here is made up; the test NPIs start with 0, which no real NPI does.
"""

import json
import os
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Self

import pytest
from neo4j import GraphDatabase
from neo4j.exceptions import ServiceUnavailable

from agent_plane.graph.validation.normalizers import address_key
from common.validation_report import ValidationReport
from data_plane.kg import loader, queries
from data_plane.kg.loader import (
    Neo4jConfigError,
    Neo4jSettings,
    OfficeLink,
    SourceReport,
    apply_schema,
    graph_rows,
    schema_statements,
    write_case,
)
from data_plane.stores.directory_store import CATALOG_COLUMNS, LOCATION_COLUMNS, GoldRecord
from data_plane.stores.report_store import report_id_for

SAMPLE = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"
NPI_A, NPI_B = "0000000001", "0000000002"
OFFICE = "TEST-PL-1"
NEW_OFFICE = "addr:99 test st|00000"
LINE, ZIP = "5 Test Street Suite 2", "00000"
GOLD_ADDRESS = address_key(LINE, ZIP)
WHEN = datetime(2026, 11, 20, 15, tzinfo=UTC)
SECRET = "S3cretPassword"
ENV = {"NEO4J_URI": "bolt://localhost:7687", "NEO4J_USER": "neo4j", "NEO4J_PASSWORD": SECRET}
TEST_URI = os.environ.get("NEO4J_TEST_URI", "")


def _report(
    case_id: str = "case-kg-test-a", npi: str = NPI_A, when: datetime = WHEN
) -> ValidationReport:
    text = SAMPLE.read_text(encoding="utf-8")
    text = text.replace("PL-0001", OFFICE).replace(
        "addr:22 elm st|springfield ma 01103", NEW_OFFICE
    )
    data = json.loads(text)
    data.update(
        case_id=case_id,
        report_id=report_id_for(case_id),
        practitioner_npi=npi,
        validated_at=when.isoformat(),
    )
    return ValidationReport.model_validate(data)


def _gold(npi: str = NPI_A, line: str = LINE, version: str = "gold-2026-11-01") -> GoldRecord:
    values: dict[str, Any] = {column: None for column in CATALOG_COLUMNS}
    values.update({column: [None] for column in LOCATION_COLUMNS})
    values.update(
        npi=npi,
        practice_location_id=[OFFICE],
        provider_address_line_1=[line],
        provider_zip=[ZIP],
    )
    return GoldRecord(npi=npi, gold_version=version, values=values)


# --- the rows built from one report ---


def test_e3_offices_carry_the_practice_locations_status_and_an_address() -> None:
    rows = graph_rows(_report(), _gold())

    assert (rows.npi, rows.case_id) == (NPI_A, "case-kg-test-a")
    assert rows.validated_at == WHEN.isoformat()
    assert rows.offices == (
        OfficeLink(OFFICE, "CONFIRMED", GOLD_ADDRESS),
        OfficeLink(NEW_OFFICE, "CANNOT_BE_VERIFIED", "99 test st|00000"),
    )
    assert not rows.gold_changed


def test_e3_every_row_with_sources_becomes_one_report_per_source() -> None:
    reports = graph_rows(_report(), _gold()).reports

    assert set(reports) == {
        SourceReport("caqh", "degree", "CONFIRMED", None),
        SourceReport("nppes", "degree", "CONFIRMED", None),
        SourceReport("caqh", "practice_locations", "CONFIRMED", OFFICE),
        SourceReport("provider_website", "practice_locations", "CANNOT_BE_VERIFIED", NEW_OFFICE),
        SourceReport("caqh", "phone", "DISCREPANCY", OFFICE),
    }


@pytest.mark.parametrize(
    ("gold", "changed"),
    [(None, False), (_gold(line=""), False), (_gold(version="gold-other"), True)],
)
def test_e3_no_usable_gold_address_means_no_address_link(
    gold: GoldRecord | None, changed: bool
) -> None:
    rows = graph_rows(_report(), gold)

    assert rows.offices[0] == OfficeLink(OFFICE, "CONFIRMED", None)
    assert rows.offices[1].address_key == "99 test st|00000"  # from its own key
    assert rows.gold_changed is changed


def test_e3_no_values_or_names_reach_the_graph() -> None:
    report = _report()
    session = _FakeSession()

    write_case(session, graph_rows(report, _gold()))

    sent = json.dumps([parameters for _, parameters in session.runs])
    values = {
        value
        for entry in report.validations
        for row in entry.validation_rows
        for value in (row.gold_value, row.evidence_value, row.recommended_value)
        if value
    }
    names = {
        row.location_context.location_name
        for entry in report.validations
        for row in entry.validation_rows
        if row.location_context and row.location_context.location_name
    }
    assert values and names
    assert not [text for text in values | names if text in sent]
    assert LINE not in sent  # only the cleaned address key


# --- statements ---


class _FakeSession:
    def __init__(self) -> None:
        self.runs: list[tuple[str, dict[str, Any]]] = []
        self.transactions = 0

    def run(self, query: str, parameters: dict[str, Any] | None = None) -> list[Any]:
        self.runs.append((str(query), dict(parameters or {})))
        return []

    def execute_write(self, work: Callable[..., Any], *args: Any) -> Any:
        self.transactions += 1
        return work(self, *args)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class _FakeDriver:
    def __init__(self, session: _FakeSession, error: Exception | None = None) -> None:
        self._session, self._error = session, error
        self.closed = False

    def verify_connectivity(self) -> None:
        if self._error:
            raise self._error

    def session(self) -> _FakeSession:
        return self._session

    def close(self) -> None:
        self.closed = True


def test_e3_one_case_is_one_transaction_of_parameterised_merges() -> None:
    session = _FakeSession()

    write_case(session, graph_rows(_report(), _gold()))

    assert session.transactions == 1
    statements = [query for query, _ in session.runs]
    assert all("MERGE" in query for query in statements)
    assert not [q for q in statements if "CREATE " in q or NPI_A in q or OFFICE in q]
    provider = statements[0]
    assert "p.validated_at <= datetime($validated_at)" in provider  # older never overwrites
    assert "PRACTICES_AT {case_id: $case_id}" in statements[1]


def test_e2_the_schema_makes_the_four_keys_unique() -> None:
    statements = schema_statements()

    assert len(statements) == 4
    assert all("IF NOT EXISTS" in s and "IS UNIQUE" in s for s in statements)
    session = _FakeSession()
    apply_schema(session)
    assert [query for query, _ in session.runs] == list(statements)


# --- settings and the load command ---


@pytest.mark.parametrize("missing", sorted(ENV))
def test_e1_every_setting_is_required(missing: str) -> None:
    env = {name: value for name, value in ENV.items() if name != missing}

    with pytest.raises(Neo4jConfigError, match=missing):
        Neo4jSettings.from_env(env)


def test_e1_the_password_never_shows() -> None:
    assert SECRET not in repr(Neo4jSettings.from_env(ENV))


def _load(
    argv: list[str],
    reports: list[ValidationReport],
    capsys: pytest.CaptureFixture[str],
    environ: dict[str, str] = ENV,
    error: Exception | None = None,
) -> tuple[int, str, _FakeSession]:
    session = _FakeSession()
    driver = _FakeDriver(session, error)
    code = loader.main(
        argv,
        environ=environ,
        read_reports=lambda case_id: [r for r in reports if case_id in (None, r.case_id)],
        read_gold=_gold,
        open_driver=lambda settings: driver,
    )
    out = capsys.readouterr()
    assert SECRET not in out.out + out.err
    return code, out.out + out.err, session


def test_e3_load_all_reports(capsys: pytest.CaptureFixture[str]) -> None:
    reports = [_report(), _report("case-kg-test-b", NPI_B)]

    code, text, session = _load(["--all"], reports, capsys)

    assert code == 0
    assert session.transactions == 2
    assert "...0001" in text and NPI_A not in text
    assert "2 offices, 5 source reports" in text
    assert "loaded 2 cases" in text


def test_e3_load_one_case(capsys: pytest.CaptureFixture[str]) -> None:
    reports = [_report(), _report("case-kg-test-b", NPI_B)]

    code, text, session = _load(["--case", "case-kg-test-b"], reports, capsys)

    assert (code, session.transactions) == (0, 1)
    assert "case-kg-test-a" not in text


@pytest.mark.parametrize(
    ("argv", "environ", "error", "message"),
    [
        (["--case", "case-unknown"], ENV, None, "no saved report"),
        (["--all"], {}, None, "set NEO4J_URI"),
        (["--all"], ENV, ServiceUnavailable("down"), "Neo4j"),
    ],
)
def test_e3_load_errors_are_one_line(
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    environ: dict[str, str],
    error: Exception | None,
    message: str,
) -> None:
    code, text, session = _load(argv, [_report()], capsys, environ, error)

    assert code == 1
    assert message in text and len(text.strip().splitlines()) == 1
    assert session.transactions == 0


# --- a real Neo4j ---


def _cleanup(session: Any) -> None:
    session.run("MATCH (p:Provider) WHERE p.npi IN $npis DETACH DELETE p", npis=[NPI_A, NPI_B])
    session.run("MATCH (o:Office) WHERE o.key IN $keys DETACH DELETE o", keys=[OFFICE, NEW_OFFICE])
    session.run(
        "MATCH (a:Address) WHERE a.key IN $keys DETACH DELETE a",
        keys=[GOLD_ADDRESS, "99 test st|00000"],
    )
    session.run("MATCH (s:Source) WHERE NOT (s)--() DELETE s")


def _counts(session: Any) -> tuple[int, int]:
    nodes = session.run("MATCH (n) RETURN count(n) AS n").single(strict=True)["n"]
    links = session.run("MATCH ()-[r]->() RETURN count(r) AS n").single(strict=True)["n"]
    return int(nodes), int(links)


@pytest.mark.neo4j
@pytest.mark.skipif(not TEST_URI, reason="NEO4J_TEST_URI not set")
def test_e5_two_sample_reports_load_once_and_answer_the_queries() -> None:
    auth = (os.environ.get("NEO4J_USER", "neo4j"), os.environ["NEO4J_PASSWORD"])
    # The second provider's newer case has the same offices.
    reports = [
        graph_rows(_report(), _gold()),
        graph_rows(_report("case-kg-test-b", NPI_B), _gold(NPI_B)),
    ]
    with GraphDatabase.driver(TEST_URI, auth=auth) as driver, driver.session() as session:
        apply_schema(session)
        _cleanup(session)
        try:
            for rows in reports:
                write_case(session, rows)
            first = _counts(session)
            for rows in reports:
                write_case(session, rows)
            assert _counts(session) == first

            older = _report("case-kg-test-old", when=WHEN - timedelta(days=1))
            write_case(session, graph_rows(older, _gold()))
            newest = session.run(
                "MATCH (p:Provider {npi: $npi}) RETURN p.case_id AS c", npi=NPI_A
            ).single(strict=True)["c"]
            assert newest == "case-kg-test-a"

            shared = queries.shared_addresses(session, min_providers=2, limit=1000)
            assert {"address": GOLD_ADDRESS, "providers": 2} in shared
            only = queries.reported_only_offices(session, limit=1000)
            ours = [r for r in only if r["office"] == NEW_OFFICE]
            assert sorted(r["npi_last4"] for r in ours) == ["0001", "0002"]
            assert ours[0]["sources"] == ["provider_website"]
            differ = queries.disagreeing_providers(session, limit=1000)
            mine = [r for r in differ if r["npi_last4"] == "0001"]
            assert mine[0]["sources"] == ["caqh", "provider_website"]
            assert sorted(mine[0]["offices"]) == sorted([OFFICE, NEW_OFFICE])
        finally:
            _cleanup(session)

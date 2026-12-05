"""Loads saved validation reports into the Neo4j knowledge graph (spec 06-web Part E).

    uv run python -m data_plane.kg.loader --all | --case <case id>

    (Provider)-[:PRACTICES_AT {status, case_id}]->(Office)-[:AT_ADDRESS]->(Address)
    (Source)-[:REPORTED {field, status, case_id}]->(Provider or Office)

Only keys, statuses and field names are copied, never values, names or phones.
Loading a case again changes nothing. A provider's `case_id` is the case of
their newest report; queries read only that case's links. The agent graph never
calls this (D10). Output shows an NPI's last four digits only.
"""

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Self

import psycopg
from neo4j import Driver, GraphDatabase
from neo4j.exceptions import DriverError, Neo4jError
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, SecretStr, ValidationError

from agent_plane.graph.validation.normalizers import address_key, street_key, zip5
from common.aio import run_async
from common.field_catalog import ComparisonMode
from common.finding_key import REPORTED_ONLY_PREFIX
from common.validation_report import ValidationReport
from data_plane.stores.directory_store import GoldRecord, ProviderNotInDirectory, get_gold_record
from data_plane.stores.report_store import (
    ReportStoreConfigError,
    ReportStoreSettings,
    open_report_store,
)

__all__ = [
    "GraphRows",
    "Neo4jConfigError",
    "Neo4jSettings",
    "OfficeLink",
    "SourceReport",
    "apply_schema",
    "graph_rows",
    "main",
    "open_neo4j",
    "schema_statements",
    "write_case",
]

SCHEMA_FILE = Path(__file__).with_name("schema.cypher")
_SETTINGS = ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD")

# An older report never takes over a provider: only an equal or newer one does.
_PROVIDER = """
MERGE (p:Provider {npi: $npi})
WITH p
WHERE p.validated_at IS NULL OR p.validated_at <= datetime($validated_at)
SET p.case_id = $case_id, p.validated_at = datetime($validated_at)
"""
_OFFICES = """
MATCH (p:Provider {npi: $npi})
UNWIND $rows AS row
MERGE (o:Office {key: row.key})
MERGE (p)-[r:PRACTICES_AT {case_id: $case_id}]->(o)
SET r.status = row.status
"""
_ADDRESSES = """
UNWIND $rows AS row
MATCH (o:Office {key: row.key})
MERGE (a:Address {key: row.address_key})
MERGE (o)-[:AT_ADDRESS]->(a)
"""
_PROVIDER_REPORTS = """
MATCH (p:Provider {npi: $npi})
UNWIND $rows AS row
MERGE (s:Source {id: row.source})
MERGE (s)-[r:REPORTED {field: row.field, case_id: $case_id}]->(p)
SET r.status = row.status
"""
_OFFICE_REPORTS = """
UNWIND $rows AS row
MATCH (o:Office {key: row.office_key})
MERGE (s:Source {id: row.source})
MERGE (s)-[r:REPORTED {field: row.field, case_id: $case_id}]->(o)
SET r.status = row.status
"""


class Neo4jConfigError(ValueError):
    """A Neo4j setting is missing. Never contains the password."""


class Neo4jSettings(BaseModel):
    """Where the graph database is."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    uri: str
    user: str
    password: SecretStr

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read NEO4J_URI, NEO4J_USER and NEO4J_PASSWORD; all are required."""
        for name in _SETTINGS:
            if not environ.get(name):
                raise Neo4jConfigError(f"set {name} to use the knowledge graph")
        uri, user, password = (environ[name] for name in _SETTINGS)
        return cls(uri=uri, user=user, password=SecretStr(password))


def open_neo4j(settings: Neo4jSettings) -> Driver:
    """A driver for the settings; the caller closes it."""
    auth = (settings.user, settings.password.get_secret_value())
    return GraphDatabase.driver(settings.uri, auth=auth)


# --- one report to rows ---


@dataclass(frozen=True)
class OfficeLink:
    """One office of the provider, with its practice_locations status."""

    key: str
    status: str
    address_key: str | None


@dataclass(frozen=True)
class SourceReport:
    """One source reported one field, at an office or (None) about the provider."""

    source: str
    field: str
    status: str
    office_key: str | None


@dataclass(frozen=True)
class GraphRows:
    """What one case adds to the graph."""

    npi: str
    case_id: str
    validated_at: str
    offices: tuple[OfficeLink, ...]
    reports: tuple[SourceReport, ...]
    gold_changed: bool = False
    """True: Gold is newer than the case, so Gold offices got no address."""


def graph_rows(report: ValidationReport, gold: GoldRecord | None) -> GraphRows:
    """The offices and source reports of one case. Pure; copies no values."""
    gold_changed = gold is not None and gold.gold_version != report.gold_version
    addresses = _gold_addresses(None if gold_changed else gold)
    offices: dict[str, OfficeLink] = {}
    reports: dict[SourceReport, None] = {}
    for entry in report.validations:
        for row in entry.validation_rows:
            office = row.location_group_id
            if office is not None and entry.comparison_mode is ComparisonMode.SET:
                address: str | None
                if office.startswith(REPORTED_ONLY_PREFIX):
                    address = office.removeprefix(REPORTED_ONLY_PREFIX)
                else:
                    address = addresses.get(office)
                offices[office] = OfficeLink(office, row.validation_status.value, address)
            for source in row.evidence_sources:
                found = SourceReport(source.value, entry.field, row.validation_status.value, office)
                reports[found] = None
    return GraphRows(
        npi=report.practitioner_npi,
        case_id=report.case_id,
        validated_at=report.validated_at.isoformat(),
        offices=tuple(offices.values()),
        reports=tuple(reports),
        gold_changed=gold_changed,
    )


def _gold_addresses(gold: GoldRecord | None) -> dict[str, str]:
    """Gold office id to the cleaned address key, where street and zip are usable."""
    if gold is None:
        return {}
    found: dict[str, str] = {}
    for office, line, code in zip(
        gold.values["practice_location_id"],
        gold.values["provider_address_line_1"],
        gold.values["provider_zip"],
        strict=True,
    ):
        street, postcode = str(line or ""), str(code or "")
        if office and street_key(street) and zip5(postcode) is not None:
            found[str(office)] = address_key(street, postcode)
    return found


# --- writing ---


def schema_statements() -> tuple[str, ...]:
    """The statements of schema.cypher, without comment lines."""
    lines = SCHEMA_FILE.read_text(encoding="utf-8").splitlines()
    text = "\n".join(line for line in lines if not line.startswith("//"))
    return tuple(part.strip() for part in text.split(";") if part.strip())


def apply_schema(session: Any) -> None:
    """Create the unique keys if they are missing."""
    for statement in schema_statements():
        session.run(statement)


def write_case(session: Any, rows: GraphRows) -> None:
    """MERGE one case in one transaction."""
    session.execute_write(_merge_case, rows)


def _merge_case(tx: Any, rows: GraphRows) -> None:
    case = {"npi": rows.npi, "case_id": rows.case_id}
    tx.run(_PROVIDER, {**case, "validated_at": rows.validated_at})
    steps: Sequence[tuple[str, Sequence[OfficeLink | SourceReport]]] = (
        (_OFFICES, rows.offices),
        (_ADDRESSES, [o for o in rows.offices if o.address_key is not None]),
        (_PROVIDER_REPORTS, [r for r in rows.reports if r.office_key is None]),
        (_OFFICE_REPORTS, [r for r in rows.reports if r.office_key is not None]),
    )
    for statement, items in steps:
        if items:
            tx.run(statement, {**case, "rows": [asdict(item) for item in items]})


# --- the command ---

ReadReports = Callable[[str | None], list[ValidationReport]]
ReadGold = Callable[[str], GoldRecord | None]


def _saved_reports(case_id: str | None) -> list[ValidationReport]:
    """One saved report, or all of them oldest first, from the report store."""
    settings = ReportStoreSettings.from_env()

    async def read() -> list[ValidationReport]:
        async with open_report_store(settings) as store:
            ids = [case_id] if case_id else await store.list_case_ids()
            found = [await store.get(one) for one in ids]
        return [report for report in found if report is not None]

    return run_async(read())


def _gold_or_none(npi: str) -> GoldRecord | None:
    try:
        return get_gold_record(npi)
    except (ProviderNotInDirectory, OSError):
        return None


def main(
    argv: Sequence[str] | None = None,
    *,
    environ: Mapping[str, str] = os.environ,
    read_reports: ReadReports = _saved_reports,
    read_gold: ReadGold = _gold_or_none,
    open_driver: Callable[[Neo4jSettings], Any] = open_neo4j,
) -> int:
    """Load saved reports into the graph. Returns 0, or 1 with one error line."""
    parser = argparse.ArgumentParser(description="Load saved reports into Neo4j.")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--all", action="store_true")
    which.add_argument("--case")
    args = parser.parse_args(argv)
    try:
        settings = Neo4jSettings.from_env(environ)
        reports = read_reports(args.case)
        if args.case and not reports:
            raise LookupError(f"no saved report for case {args.case}")
        driver = open_driver(settings)
        try:
            driver.verify_connectivity()
            _load(driver, reports, read_gold)
        finally:
            driver.close()
    except (Neo4jConfigError, ReportStoreConfigError, LookupError) as error:
        print(error, file=sys.stderr)
        return 1
    except (DriverError, Neo4jError) as error:
        print(f"Neo4j failed: {type(error).__name__}", file=sys.stderr)
        return 1
    except (psycopg.Error, PoolTimeout) as error:
        print(f"report database failed: {type(error).__name__}", file=sys.stderr)
        return 1
    except ValidationError:
        print("a saved report does not match the report contract", file=sys.stderr)
        return 1
    return 0


def _load(driver: Any, reports: Sequence[ValidationReport], read_gold: ReadGold) -> None:
    with driver.session() as session:
        apply_schema(session)
        for report in reports:
            rows = graph_rows(report, read_gold(report.practitioner_npi))
            write_case(session, rows)
            note = " (Gold has changed: no addresses for Gold offices)" if rows.gold_changed else ""
            print(
                f"case {rows.case_id}: NPI ...{rows.npi[-4:]}, {len(rows.offices)} offices, "
                f"{len(rows.reports)} source reports{note}"
            )
    print(f"loaded {len(reports)} cases")


if __name__ == "__main__":
    sys.exit(main())

"""Three ready questions for the knowledge graph (spec 06-web E4).

    uv run python -m data_plane.kg.queries shared-addresses | reported-only | disagreements

Only the links of each provider's newest case count. NPIs are shown as their
last four digits.
"""

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any, LiteralString

from neo4j.exceptions import DriverError, Neo4jError

from data_plane.kg.loader import Neo4jConfigError, Neo4jSettings, open_neo4j

__all__ = ["disagreeing_providers", "main", "reported_only_offices", "shared_addresses"]

_SHARED_ADDRESSES: LiteralString = """
MATCH (p:Provider)-[r:PRACTICES_AT]->(:Office)-[:AT_ADDRESS]->(a:Address)
WHERE r.case_id = p.case_id
WITH a.key AS address, count(DISTINCT p) AS providers
WHERE providers >= $min_providers
RETURN address, providers
ORDER BY providers DESC, address
LIMIT $limit
"""

_REPORTED_ONLY: LiteralString = """
MATCH (p:Provider)-[r:PRACTICES_AT]->(o:Office)
WHERE r.case_id = p.case_id AND o.key STARTS WITH 'addr:'
OPTIONAL MATCH (s:Source)-[e:REPORTED]->(o)
WHERE e.case_id = p.case_id
WITH p, o, collect(DISTINCT s.id) AS sources
RETURN right(p.npi, 4) AS npi_last4, o.key AS office, sources
ORDER BY office, npi_last4
LIMIT $limit
"""

# Offices a source reported for the provider, but another such source did not.
_DISAGREEING: LiteralString = """
MATCH (p:Provider)-[r:PRACTICES_AT]->(o:Office)
WHERE r.case_id = p.case_id
MATCH (s:Source)-[e:REPORTED]->(o)
WHERE e.case_id = p.case_id AND e.field = 'practice_locations'
WITH p, o, collect(DISTINCT s.id) AS here
WITH p, collect({office: o.key, sources: here}) AS offices
UNWIND offices AS one
UNWIND one.sources AS source
WITH p, offices, collect(DISTINCT source) AS sources
WITH p, sources, [x IN offices WHERE size(x.sources) < size(sources) | x.office] AS partial
WHERE size(partial) > 0
RETURN right(p.npi, 4) AS npi_last4, sources, partial AS offices
ORDER BY npi_last4
LIMIT $limit
"""


def _rows(session: Any, query: LiteralString, **parameters: Any) -> list[dict[str, Any]]:
    def read(tx: Any) -> list[dict[str, Any]]:
        return [dict(record) for record in tx.run(query, parameters)]

    return list(session.execute_read(read))


def shared_addresses(session: Any, min_providers: int = 5, limit: int = 20) -> list[dict[str, Any]]:
    """Addresses with at least `min_providers` providers, busiest first."""
    return _rows(session, _SHARED_ADDRESSES, min_providers=min_providers, limit=limit)


def reported_only_offices(session: Any, limit: int = 20) -> list[dict[str, Any]]:
    """Offices Gold doesn't have, with the sources that reported them."""
    rows = _rows(session, _REPORTED_ONLY, limit=limit)
    return [{**row, "sources": sorted(row["sources"])} for row in rows]


def disagreeing_providers(session: Any, limit: int = 20) -> list[dict[str, Any]]:
    """Providers whose sources don't report the same offices."""
    rows = _rows(session, _DISAGREEING, limit=limit)
    return [{**row, "sources": sorted(row["sources"])} for row in rows]


_QUERIES: Mapping[str, Callable[[Any], list[dict[str, Any]]]] = {
    "shared-addresses": shared_addresses,
    "reported-only": reported_only_offices,
    "disagreements": disagreeing_providers,
}


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] = os.environ) -> int:
    """Run one query and print its rows. Returns 0, or 1 with one error line."""
    parser = argparse.ArgumentParser(description="Ask the knowledge graph.")
    parser.add_argument("name", choices=sorted(_QUERIES))
    args = parser.parse_args(argv)
    try:
        with open_neo4j(Neo4jSettings.from_env(environ)) as driver, driver.session() as session:
            rows = _QUERIES[args.name](session)
    except Neo4jConfigError as error:
        print(error, file=sys.stderr)
        return 1
    except (DriverError, Neo4jError) as error:
        print(f"Neo4j failed: {type(error).__name__}", file=sys.stderr)
        return 1
    for row in rows:
        print("  ".join(f"{name}={value}" for name, value in row.items()))
    print(f"{len(rows)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())

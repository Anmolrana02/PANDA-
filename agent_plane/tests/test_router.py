"""Tests for routing and action staging (spec 05-scoring Part C).

Reports come from the spec 04 builders; row status and confidence are then set
directly, so each test shows exactly the case it needs.
"""

from typing import Any

import pytest

from agent_plane.graph.action.action_staging import stage_actions
from agent_plane.graph.routing.router import Route, choose_route, terminal_status
from agent_plane.graph.scoring.acl_engine import ConfidencePolicy, load_policy
from agent_plane.graph.state import CaseScore, ScoreBand, StagedAction, StagedActionKind
from agent_plane.graph.validation.validation_agent import build_report
from agent_plane.tests.test_validation import (
    CAQH,
    LOCATION_WEIGHTS,
    _gold,
    _gold_office,
    _plan,
    _state,
    _task,
)
from common.finding_key import FindingKey
from common.states import AgentCaseState
from common.validation_report import (
    Confidence,
    ReasonCode,
    ValidationReport,
    ValidationRow,
    ValidationStatus,
)

V, K, R = ValidationStatus, StagedActionKind, ReasonCode
REPRESENTATION = "HPHC"
HIGH = CaseScore(score=0.85, coverage=0.85, band=ScoreBand.HIGH)
MEDIUM = CaseScore(score=0.70, coverage=0.90, band=ScoreBand.MEDIUM)
LOW = CaseScore(score=0.50, coverage=0.90, band=ScoreBand.LOW)
NO_SCORE = CaseScore(score=None, coverage=0.0, band=None)
_REASON = {
    V.CONFIRMED: R.VALUE_MATCH,
    V.DISCREPANCY: R.VALUE_MISMATCH,
    V.FATAL_FLAW: R.VALUE_MISMATCH,
    V.CANNOT_BE_VERIFIED: R.MISSING_EVIDENCE_VALUE,
}


def _policy() -> ConfidencePolicy:
    return load_policy()


def _base() -> ValidationReport:
    """A report with provider fields and one Gold office (PL-1)."""
    gold = _gold(None, _gold_office("PL-1", "1 Hoppin St", "02903"))
    weights = {"degree": 0.85, "gender": 0.85, "npi_type": 0.85}
    plan = _plan([_task(CAQH, weights), _task(CAQH, LOCATION_WEIGHTS)])
    return build_report(_state(plan), gold, REPRESENTATION)


def _with_row(row: ValidationRow, status: ValidationStatus, action: str) -> ValidationRow:
    scored = status is not V.CANNOT_BE_VERIFIED
    confidence = Confidence(scored=scored, score=0.9 if scored else None, action=action)
    return row.model_copy(
        update={
            "validation_status": status,
            "reason_code": _REASON[status],
            "confidence": confidence,
        }
    )


def _report(
    changes: dict[str, tuple[ValidationStatus, str]] | None = None,
    default: ValidationStatus = V.CONFIRMED,
) -> ValidationReport:
    """Every row `default` (action HITL) except the rows named by row id in `changes`."""
    changes = changes or {}
    entries = []
    for entry in _base().validations:
        rows = tuple(
            _with_row(row, *changes.get(row.validation_row_id, (default, "HITL")))
            for row in entry.validation_rows
        )
        entries.append(entry.model_copy(update={"validation_rows": rows}))
    return _base().model_copy(update={"validations": tuple(entries)})


def _route(report: ValidationReport, score: CaseScore = HIGH) -> Route:
    return choose_route(report, score, _policy())


# --- D8, one line at a time, in priority order ---


def test_route_values_match_the_spec() -> None:
    assert [r.value for r in Route] == [
        "auto_confirm",
        "needs_review",
        "escalate",
        "fatal",
        "provider_outreach",
        "expert",
    ]


def test_fatal_beats_everything() -> None:
    report = _report(
        {
            "npi_type:provider": (V.FATAL_FLAW, "EXPERT"),
            "gender:provider": (V.DISCREPANCY, "PROVIDER_OUTREACH"),
        }
    )

    assert _route(report) is Route.FATAL


def test_expert_beats_outreach() -> None:
    report = _report(
        {
            "degree:provider": (V.DISCREPANCY, "EXPERT"),
            "gender:provider": (V.DISCREPANCY, "PROVIDER_OUTREACH"),
        }
    )

    assert _route(report) is Route.EXPERT


def test_outreach_beats_a_high_band() -> None:
    report = _report({"gender:provider": (V.DISCREPANCY, "PROVIDER_OUTREACH")})

    assert _route(report) is Route.PROVIDER_OUTREACH


def test_high_band_full_coverage_no_discrepancy_auto_confirms() -> None:
    assert _route(_report()) is Route.AUTO_CONFIRM


def test_auto_confirm_even_when_a_confirmed_row_says_hitl() -> None:
    # Anmol's D8 rule: row actions need not be AUTO_CLOSE (npi_type never allows it).
    report = _report({"npi_type:provider": (V.CONFIRMED, "HITL")})
    score = CaseScore(score=0.85, coverage=0.85, band=ScoreBand.HIGH)

    assert _route(report, score) is Route.AUTO_CONFIRM


def test_cannot_be_verified_rows_do_not_block_auto_confirm() -> None:
    report = _report({"degree:provider": (V.CANNOT_BE_VERIFIED, "HITL")})

    assert _route(report) is Route.AUTO_CONFIRM


def test_auto_confirm_refused_below_the_coverage_line() -> None:
    score = CaseScore(score=0.85, coverage=0.79, band=ScoreBand.HIGH)

    assert _route(_report(), score) is Route.NEEDS_REVIEW


def test_auto_confirm_refused_with_one_discrepancy() -> None:
    report = _report({"degree:provider": (V.DISCREPANCY, "RECOMMEND_UPDATE")})

    assert _route(report) is Route.NEEDS_REVIEW


def test_medium_band_needs_review() -> None:
    assert _route(_report(), MEDIUM) is Route.NEEDS_REVIEW


@pytest.mark.parametrize("score", [LOW, NO_SCORE])
def test_low_band_or_no_score_escalates(score: CaseScore) -> None:
    assert _route(_report(), score) is Route.ESCALATE


@pytest.mark.parametrize("route", list(Route))
def test_terminal_status(route: Route) -> None:
    expected = AgentCaseState.CLOSED if route is Route.AUTO_CONFIRM else AgentCaseState.HITL_PENDING

    assert terminal_status(route) is expected


# --- D9: staged actions ---


def _changes() -> dict[str, tuple[ValidationStatus, str]]:
    return {
        "npi_type:provider": (V.FATAL_FLAW, "EXPERT"),
        "degree:provider": (V.DISCREPANCY, "PROVIDER_OUTREACH"),
        "gender:provider": (V.DISCREPANCY, "HITL"),
        "phone:PL-1": (V.CANNOT_BE_VERIFIED, "HITL"),
    }


def _expected(row_id: str, kind: StagedActionKind, report: ValidationReport) -> StagedAction:
    field, location = row_id.split(":")
    key = FindingKey(field, REPRESENTATION, location)
    row = next(
        r for e in report.validations for r in e.validation_rows if r.validation_row_id == row_id
    )
    return StagedAction(
        finding_key=key.to_str(),
        field=field,
        location_key=location,
        kind=kind,
        reason=row.reason_code,
    )


def test_each_row_type_gets_its_kind_in_report_order() -> None:
    report = _report(_changes())

    staged = stage_actions(report, Route.FATAL)

    kinds = {
        "npi_type:provider": K.ESCALATE,
        "degree:provider": K.OUTREACH,
        "gender:provider": K.REVIEW,
        "phone:PL-1": K.VERIFY,
    }
    order = [
        r.validation_row_id
        for e in report.validations
        for r in e.validation_rows
        if r.validation_row_id in kinds
    ]
    assert staged == tuple(_expected(row_id, kinds[row_id], report) for row_id in order)


def test_location_row_key_carries_its_office() -> None:
    report = _report({"phone:PL-1": (V.CANNOT_BE_VERIFIED, "HITL")})

    (action,) = stage_actions(report, Route.NEEDS_REVIEW)

    assert (action.field, action.location_key) == ("phone", "PL-1")
    assert FindingKey.from_str(action.finding_key) == FindingKey("phone", REPRESENTATION, "PL-1")


def test_confirmed_rows_stage_nothing() -> None:
    assert stage_actions(_report(), Route.NEEDS_REVIEW) == ()


def test_fatal_row_escalates_whatever_its_action() -> None:
    report = _report({"npi_type:provider": (V.FATAL_FLAW, "HITL")})

    (action,) = stage_actions(report, Route.FATAL)

    assert action.kind is K.ESCALATE


def test_auto_confirm_stages_nothing() -> None:
    report = _report({"degree:provider": (V.CANNOT_BE_VERIFIED, "HITL")})

    assert stage_actions(report, Route.AUTO_CONFIRM) == ()


def test_escalate_route_still_stages() -> None:
    report = _report({"degree:provider": (V.CANNOT_BE_VERIFIED, "HITL")})

    assert [a.kind for a in stage_actions(report, Route.ESCALATE)] == [K.VERIFY]


def test_staged_actions_round_trip_as_json() -> None:
    staged = stage_actions(_report(_changes()), Route.FATAL)
    dumped: list[dict[str, Any]] = [action.model_dump(mode="json") for action in staged]

    assert tuple(StagedAction.model_validate(item) for item in dumped) == staged
    assert all(isinstance(item["kind"], str) for item in dumped)

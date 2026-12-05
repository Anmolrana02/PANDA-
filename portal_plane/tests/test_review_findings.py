"""Tests for building the review screen's findings (spec P1 C3-C5). Pure: no I/O."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from common.states import PortalBatchState
from common.validation_report import ValidationReport
from portal_plane.api.schemas import LatestActionItem
from portal_plane.api.services.review_findings import build_review_findings

SAMPLE = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"
ADDR = "addr:22 elm st|springfield ma 01103"


def _report() -> ValidationReport:
    data: dict[str, Any] = json.loads(SAMPLE.read_text(encoding="utf-8"))
    return ValidationReport.model_validate(data)


def staged_for(report: ValidationReport) -> list[dict[str, Any]]:
    """One staged action per row that isn't CONFIRMED (spec 05 D9), as the store keeps them."""
    actions = []
    for entry in report.validations:
        for row, key in zip(entry.validation_rows, entry.finding_keys(), strict=True):
            if row.validation_status.value != "CONFIRMED":
                kind = "REVIEW" if row.validation_status.value == "DISCREPANCY" else "VERIFY"
                actions.append(
                    {
                        "finding_key": key.to_str(),
                        "field": key.field_name,
                        "location_key": key.location_key,
                        "kind": kind,
                        "reason": row.reason_code.value,
                    }
                )
    return actions


def _action(decision: str, minute: int) -> LatestActionItem:
    return LatestActionItem(
        decision=decision,
        decided_value=None,
        feedback=None,
        reviewer="tester",
        created_at=datetime(2026, 12, 5, 10, minute, tzinfo=UTC),
    )


def _build(
    latest: dict[str, LatestActionItem] | None = None,
    state: PortalBatchState = PortalBatchState.ASSIGNED,
    expert: frozenset[str] = frozenset(),
) -> list[Any]:
    report = _report()
    return build_review_findings(report, staged_for(report), latest or {}, expert, state)


def _keys(findings: list[Any]) -> list[tuple[str, str]]:
    return [(finding.field, finding.location_key) for finding in findings]


def test_c1_order_provider_then_locations() -> None:
    findings = _build()
    assert _keys(findings) == [
        ("degree", "provider"),
        ("license_number", "provider"),
        ("practice_locations", "PL-0001"),
        ("phone", "PL-0001"),
        ("practice_locations", ADDR),
        ("phone", ADDR),
    ]
    assert [finding.location_number for finding in findings] == [None, None, 1, 1, 2, 2]
    assert [finding.scope for finding in findings] == ["provider"] * 2 + ["location"] * 4
    assert findings[2].location is not None
    assert findings[2].location.display_address == "100 Main St, Springfield MA 01103"
    assert findings[0].location is None


def test_c2_review_states_without_actions() -> None:
    states = {(f.field, f.location_key): f.review_state for f in _build()}
    assert states[("degree", "provider")] == "NO_ACTION_NEEDED"
    assert states[("practice_locations", "PL-0001")] == "NO_ACTION_NEEDED"
    others = [state for key, state in states.items() if state != "NO_ACTION_NEEDED"]
    assert others == ["NEEDS_REVIEW"] * 4


def test_c3_unscored_row_stays_unscored() -> None:
    license_row = next(f for f in _build() if f.field == "license_number")
    assert license_row.confidence.scored is False
    assert license_row.confidence.score is None
    degree = next(f for f in _build() if f.field == "degree")
    assert degree.confidence.score == 0.73


def test_c4_latest_action_wins() -> None:
    key = next(
        f.finding_key for f in _build() if f.field == "phone" and f.location_key == "PL-0001"
    )
    # the caller passes the latest action per key: here OUTREACH, after an earlier MODIFY
    findings = _build(latest={key: _action("OUTREACH", 5)})
    phone = next(f for f in findings if f.finding_key == key)
    assert phone.latest_action is not None
    assert phone.latest_action.decision == "OUTREACH"
    assert phone.review_state == "FLAGGED_FOR_OUTREACH"


def test_other_review_states() -> None:
    keys = {(f.field, f.location_key): f.finding_key for f in _build()}
    latest = {
        keys[("degree", "provider")]: _action("ACCEPT", 1),
        keys[("license_number", "provider")]: _action("ESCALATE", 2),
        keys[("phone", ADDR)]: _action("MODIFY", 3),
    }
    states = {(f.field, f.location_key): f.review_state for f in _build(latest=latest)}
    assert states[("degree", "provider")] == "COMPLETED"
    assert states[("license_number", "provider")] == "ESCALATED"
    assert states[("phone", ADDR)] == "COMPLETED"


def test_c5_rule_origin() -> None:
    origins = {f.field: f.rule_origin for f in _build()}
    assert origins["license_number"] == "PENDING_MENTOR"
    assert origins["degree"] == "CLIENT_RULE"


def test_sources_are_the_rows_evidence_sources_only() -> None:
    findings = {(f.field, f.location_key): f for f in _build()}
    assert [s.source_id for s in findings[("practice_locations", "PL-0001")].sources] == ["caqh"]
    assert [s.source_id for s in findings[("practice_locations", ADDR)].sources] == [
        "provider_website"
    ]
    assert findings[("phone", ADDR)].sources == []


def test_staged_kind_and_needs_decision() -> None:
    findings = {(f.field, f.location_key): f for f in _build()}
    assert findings[("phone", "PL-0001")].staged_kind == "REVIEW"
    assert findings[("license_number", "provider")].staged_kind == "VERIFY"
    assert findings[("degree", "provider")].staged_kind is None
    assert findings[("degree", "provider")].needs_decision is False
    assert findings[("phone", "PL-0001")].needs_decision is True


def test_editable_and_allowed_decisions_follow_the_batch() -> None:
    assert not any(f.editable for f in _build(state=PortalBatchState.OPEN))
    assert all(f.editable for f in _build(state=PortalBatchState.ASSIGNED))
    assert not any(f.editable for f in _build(state=PortalBatchState.CLOSED))
    findings = _build(state=PortalBatchState.IN_PROGRESS)
    license_row = next(f for f in findings if f.field == "license_number")
    assert license_row.allowed_decisions == ["MODIFY", "OUTREACH", "ESCALATE"]


def test_expert_review_only_the_captured_keys_are_editable_and_no_escalate() -> None:
    first = _build()
    captured = first[3].finding_key
    findings = _build(state=PortalBatchState.EXPERT_REVIEW, expert=frozenset({captured}))
    assert [f.editable for f in findings] == [f.finding_key == captured for f in findings]
    assert all("ESCALATE" not in f.allowed_decisions for f in findings)


def test_values_and_rationale_come_from_the_report() -> None:
    phone = next(f for f in _build() if f.field == "phone" and f.location_key == "PL-0001")
    assert phone.outcome == "DISCREPANCY"
    assert phone.reason_code == "VALUE_MISMATCH"
    assert phone.gold_value == "(413) 555-0100"
    assert phone.recommended_value == "(413) 555-0199"
    assert phone.representation == "HPHC"
    assert phone.rationale

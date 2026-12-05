"""Tests for which reviewer decisions are allowed (spec P1 D3; built in Part C, step 5 plan)."""

import json
from pathlib import Path
from typing import Any

import pytest

from common.validation_report import ValidationReport, ValidationRow, ValidationStatus
from portal_plane.api.services.field_outcome import (
    Decision,
    DecisionNotAllowed,
    Stage,
    allowed_decisions,
    decided_value,
    is_final,
)

SAMPLE = Path(__file__).parents[2] / "common" / "tests" / "fixtures" / "sample_report.json"


def _rows() -> dict[str, ValidationRow]:
    data: dict[str, Any] = json.loads(SAMPLE.read_text(encoding="utf-8"))
    report = ValidationReport.model_validate(data)
    return {
        row.validation_row_id: row for entry in report.validations for row in entry.validation_rows
    }


ROWS = _rows()
PHONE = ROWS["phone:PL-0001"]  # DISCREPANCY
DEGREE = ROWS["degree:provider"]  # CONFIRMED
LICENSE = ROWS["license_number:provider"]  # CANNOT_BE_VERIFIED


def test_d1_accept_on_discrepancy_saves_the_recommendation() -> None:
    row = PHONE.model_copy(update={"recommended_value": "555-0199"})
    assert Decision.ACCEPT in allowed_decisions(row, Stage.REVIEW)
    assert decided_value(Decision.ACCEPT, row, "ignored by the API") == "555-0199"


def test_accept_on_confirmed_saves_the_gold_value() -> None:
    assert Decision.ACCEPT in allowed_decisions(DEGREE, Stage.REVIEW)
    assert decided_value(Decision.ACCEPT, DEGREE, None) == DEGREE.gold_value


def test_d2_cannot_be_verified_has_no_accept() -> None:
    assert allowed_decisions(LICENSE, Stage.REVIEW) == frozenset(
        {Decision.MODIFY, Decision.OUTREACH, Decision.ESCALATE}
    )


def test_no_accept_on_discrepancy_without_a_recommendation_or_on_fatal_flaw() -> None:
    no_value = PHONE.model_copy(update={"recommended_value": None})
    assert Decision.ACCEPT not in allowed_decisions(no_value, Stage.REVIEW)
    fatal = PHONE.model_copy(update={"validation_status": ValidationStatus.FATAL_FLAW})
    assert Decision.ACCEPT not in allowed_decisions(fatal, Stage.REVIEW)


@pytest.mark.parametrize("given", ["   ", "", None])
def test_d3_modify_needs_a_value(given: str | None) -> None:
    with pytest.raises(DecisionNotAllowed):
        decided_value(Decision.MODIFY, PHONE, given)


def test_modify_saves_the_trimmed_value() -> None:
    assert decided_value(Decision.MODIFY, PHONE, "  (413) 555-0111 ") == "(413) 555-0111"


def test_d4_no_escalate_in_expert_review() -> None:
    assert Decision.ESCALATE not in allowed_decisions(PHONE, Stage.EXPERT)
    assert Decision.ESCALATE in allowed_decisions(PHONE, Stage.REVIEW)


def test_outreach_and_escalate_save_no_value() -> None:
    assert decided_value(Decision.OUTREACH, PHONE, "x") is None
    assert decided_value(Decision.ESCALATE, PHONE, "x") is None


def test_accept_not_allowed_raises() -> None:
    with pytest.raises(DecisionNotAllowed):
        decided_value(Decision.ACCEPT, LICENSE, None)


def test_final_decisions() -> None:
    assert {d for d in Decision if is_final(d)} == {
        Decision.ACCEPT,
        Decision.MODIFY,
        Decision.OUTREACH,
    }

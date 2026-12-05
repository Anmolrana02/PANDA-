"""Which reviewer decisions are allowed for each finding (spec P1 D3, guide 6.3). Pure.

| Decision | Allowed when                                              | decided_value saved          |
|----------|-----------------------------------------------------------|------------------------------|
| ACCEPT   | CONFIRMED, or DISCREPANCY with a recommended value        | gold value / recommendation  |
| MODIFY   | always                                                    | the given value, trimmed     |
| OUTREACH | always                                                    | none                         |
| ESCALATE | stage REVIEW only (not inside Expert Review)              | none                         |

ACCEPT, MODIFY and OUTREACH are final; ESCALATE is not.
"""

from enum import StrEnum

from common.validation_report import ValidationRow, ValidationStatus

__all__ = [
    "DECISION_ORDER",
    "Decision",
    "DecisionNotAllowed",
    "Stage",
    "allowed_decisions",
    "decided_value",
    "is_final",
]


class Decision(StrEnum):
    ACCEPT = "ACCEPT"
    MODIFY = "MODIFY"
    OUTREACH = "OUTREACH"
    ESCALATE = "ESCALATE"


class Stage(StrEnum):
    REVIEW = "REVIEW"
    EXPERT = "EXPERT"


DECISION_ORDER: tuple[Decision, ...] = tuple(Decision)
_FINAL = frozenset({Decision.ACCEPT, Decision.MODIFY, Decision.OUTREACH})


class DecisionNotAllowed(ValueError):
    """The decision cannot be saved for this finding. The message never holds a value."""


def _can_accept(row: ValidationRow) -> bool:
    if row.validation_status is ValidationStatus.CONFIRMED:
        return True
    return row.validation_status is ValidationStatus.DISCREPANCY and bool(row.recommended_value)


def allowed_decisions(row: ValidationRow, stage: Stage) -> frozenset[Decision]:
    """The decisions a reviewer may save for this row in this stage."""
    allowed = {Decision.MODIFY, Decision.OUTREACH}
    if _can_accept(row):
        allowed.add(Decision.ACCEPT)
    if stage is Stage.REVIEW:
        allowed.add(Decision.ESCALATE)
    return frozenset(allowed)


def decided_value(decision: Decision, row: ValidationRow, given: str | None) -> str | None:
    """The value saved with the decision. A value sent for ACCEPT is ignored."""
    if decision is Decision.ACCEPT:
        if not _can_accept(row):
            raise DecisionNotAllowed("this finding has nothing to accept")
        if row.validation_status is ValidationStatus.CONFIRMED:
            return row.gold_value
        return row.recommended_value
    if decision is Decision.MODIFY:
        value = (given or "").strip()
        if not value:
            raise DecisionNotAllowed("Modify needs a value")
        return value
    return None


def is_final(decision: Decision) -> bool:
    """ACCEPT, MODIFY and OUTREACH settle a finding; ESCALATE sends it to Expert Review."""
    return decision in _FINAL

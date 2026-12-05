"""The state object passed from node to node. Each node only adds to it (spec 02a).

`CaseState` is a frozen Pydantic model. LangGraph rebuilds it before every node,
so the consistency rules (7a-7h) run between nodes. What the last node returns
is a plain dict that LangGraph does not check: whoever reads the final result
turns it back into a model with `CaseState.model_validate` (rule 9).
"""

import operator
import re
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from enum import StrEnum
from types import ModuleType
from typing import Annotated, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

import common.evidence
import common.field_catalog
import common.finding_key
import common.search_plan
import common.states
import common.validation_report
from common.evidence import EvidenceBundle, NonEmptyStr, Npi
from common.field_catalog import all_fields, get_field
from common.search_plan import CaseType, SearchPlan
from common.states import AgentCaseState, require_transition
from common.validation_report import ReasonCode, ValidationReport

__all__ = [
    "CHECKPOINT_ALLOWED_TYPES",
    "CaseScore",
    "CaseState",
    "NodeError",
    "NodeName",
    "ScoreBand",
    "StagedAction",
    "StagedActionKind",
    "move_to",
]

MAX_MESSAGE_LENGTH = 500
_FULL_NPI_LIKE = re.compile(r"\d{10}")
_VERSION_KEYS = ("gold_version", "trust_matrix_version", "supplement_version")
_ROUTE_STATUSES = frozenset(
    {AgentCaseState.ROUTING, AgentCaseState.CLOSED, AgentCaseState.HITL_PENDING}
)
_FINISHED_STATUSES = frozenset({AgentCaseState.CLOSED, AgentCaseState.HITL_PENDING})
_SCORED_STATUSES = frozenset(
    {
        AgentCaseState.SCORING,
        AgentCaseState.ROUTING,
        AgentCaseState.CLOSED,
        AgentCaseState.HITL_PENDING,
        AgentCaseState.CANCELLED,
    }
)
Fraction = Annotated[float, Field(ge=0.0, le=1.0)]


class _Frozen(BaseModel):
    # hide_input_in_errors keeps a full NPI (or a whole state) out of error text, logs and traces.
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class NodeName(StrEnum):
    """The 7 graph nodes, in graph order."""

    PLAN_EVIDENCE = "PLAN_EVIDENCE"
    COLLECT_EVIDENCE = "COLLECT_EVIDENCE"
    VALIDATE = "VALIDATE"
    SCORE = "SCORE"
    ROUTE = "ROUTE"
    WRITE_LEDGER = "WRITE_LEDGER"
    OUTREACH = "OUTREACH"


class NodeError(_Frozen):
    """What went wrong in one node. The message never holds a full NPI."""

    node: NodeName
    error_type: NonEmptyStr
    message: Annotated[str, Field(min_length=1, max_length=MAX_MESSAGE_LENGTH)]
    at: AwareDatetime

    @field_validator("message")
    @classmethod
    def _no_full_npi(cls, value: str) -> str:
        if _FULL_NPI_LIKE.search(value):
            raise ValueError(
                "message must not contain 10 or more digits in a row "
                "(log only the last four digits of an NPI)"
            )
        return value

    @field_validator("at")
    @classmethod
    def _in_utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)


class ScoreBand(StrEnum):
    """The case's confidence band (spec 05 D7)."""

    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class CaseScore(_Frozen):
    """The case's score, coverage and band, set by SCORE (spec 05 Part A)."""

    score: Fraction | None
    coverage: Fraction
    band: ScoreBand | None

    @model_validator(mode="after")
    def _band_needs_score(self) -> Self:
        if (self.score is None) != (self.band is None):
            raise ValueError("band must be set exactly when score is set")
        return self


class StagedActionKind(StrEnum):
    """What a reviewer is asked to do with one finding (spec 05 D9)."""

    REVIEW = "REVIEW"
    VERIFY = "VERIFY"
    OUTREACH = "OUTREACH"
    ESCALATE = "ESCALATE"


class StagedAction(_Frozen):
    """One follow-up task for a finding, staged by OUTREACH."""

    finding_key: NonEmptyStr
    field: NonEmptyStr
    location_key: NonEmptyStr
    kind: StagedActionKind
    reason: ReasonCode


def _all_field_names() -> tuple[str, ...]:
    return tuple(spec.name for spec in all_fields())


class CaseState(_Frozen):
    """Everything about one case as it moves through the graph."""

    case_id: NonEmptyStr
    npi: Npi
    case_type: CaseType
    requested_fields: tuple[str, ...] = Field(default_factory=_all_field_names)
    gold_version: NonEmptyStr
    trust_matrix_version: NonEmptyStr
    supplement_version: NonEmptyStr
    # No merge function on status: nodes write it only through move_to (checked fact 1).
    status: AgentCaseState = AgentCaseState.CREATED
    search_plan: SearchPlan | None = None
    evidence_bundles: Annotated[tuple[EvidenceBundle, ...], operator.add] = ()
    report: ValidationReport | None = None
    route: NonEmptyStr | None = None
    report_saved: bool = False
    case_score: CaseScore | None = None
    # Replaced by OUTREACH, never added to: no merge function.
    staged_actions: tuple[StagedAction, ...] = ()
    errors: Annotated[tuple[NodeError, ...], operator.add] = ()

    @field_validator("requested_fields")
    @classmethod
    def _known_unique_fields(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value:
            raise ValueError("requested_fields must not be empty")
        repeated = sorted(name for name, count in Counter(value).items() if count > 1)
        if repeated:
            raise ValueError(f"repeated requested fields: {repeated}")
        for name in value:
            try:
                get_field(name)
            except LookupError:
                raise ValueError(f"unknown requested field: {name!r}") from None
        return value

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        for rule in _RULES:
            rule(self)
        return self


def _broken(rule: str, what: str) -> ValueError:
    return ValueError(f"state rule {rule}: {what}")


def _mismatched_versions(
    item: SearchPlan | EvidenceBundle | ValidationReport, state: CaseState
) -> list[str]:
    return [key for key in _VERSION_KEYS if getattr(item, key) != getattr(state, key)]


def _rule_7a_plan(state: CaseState) -> None:
    plan = state.search_plan
    if plan is None:
        return
    keys = ("case_id", "npi", "case_type", "requested_fields")
    bad = [key for key in keys if getattr(plan, key) != getattr(state, key)]
    bad += _mismatched_versions(plan, state)
    if bad:
        raise _broken("7a", f"search plan {', '.join(bad)} does not match the case")


def _rule_7b_bundles(state: CaseState) -> None:
    for index, bundle in enumerate(state.evidence_bundles):
        bad = [key for key in ("case_id", "npi") if getattr(bundle, key) != getattr(state, key)]
        bad += _mismatched_versions(bundle, state)
        if bad:
            raise _broken("7b", f"evidence bundle {index} {', '.join(bad)} does not match the case")


def _rule_7c_report(state: CaseState) -> None:
    report = state.report
    if report is None:
        return
    bad = [] if report.case_id == state.case_id else ["case_id"]
    if report.practitioner_npi != state.npi:
        bad.append("practitioner_npi")
    bad += _mismatched_versions(report, state)
    if bad:
        raise _broken("7c", f"report {', '.join(bad)} does not match the case")


def _rule_7d_saved_needs_report(state: CaseState) -> None:
    if state.report_saved and state.report is None:
        raise _broken("7d", "report_saved is True but there is no report")


def _rule_7e_finished_needs_saved_report(state: CaseState) -> None:
    if state.status in _FINISHED_STATUSES and not state.report_saved:
        raise _broken("7e", f"status {state.status} needs report_saved=True")


def _rule_7f_route_timing(state: CaseState) -> None:
    if state.route is not None and state.status not in _ROUTE_STATUSES:
        raise _broken("7f", f"route is set but status is {state.status}")


def _rule_7g_score_timing(state: CaseState) -> None:
    if state.case_score is not None and state.status not in _SCORED_STATUSES:
        raise _broken("7g", f"case_score is set but status is {state.status}")


def _rule_7h_staged_only_when_finished(state: CaseState) -> None:
    if state.staged_actions and state.status not in _FINISHED_STATUSES:
        raise _broken("7h", f"staged_actions are set but status is {state.status}")


_RULES: tuple[Callable[[CaseState], None], ...] = (
    _rule_7a_plan,
    _rule_7b_bundles,
    _rule_7c_report,
    _rule_7d_saved_needs_report,
    _rule_7e_finished_needs_saved_report,
    _rule_7f_route_timing,
    _rule_7g_score_timing,
    _rule_7h_staged_only_when_finished,
)


def move_to(state: CaseState, new: AgentCaseState) -> AgentCaseState:
    """Return `new` if the case may move there from its current status, else raise."""
    require_transition(state.status, new)
    return new


def _classes_defined_in(module: ModuleType) -> list[tuple[str, str]]:
    """(module, class name) for every class the module itself defines."""
    return [
        (module.__name__, name)
        for name, obj in vars(module).items()
        if isinstance(obj, type) and obj.__module__ == module.__name__
    ]


_CONTRACT_MODULES: tuple[ModuleType, ...] = (
    common.states,
    common.evidence,
    common.search_plan,
    common.field_catalog,
    common.validation_report,
    common.finding_key,
    sys.modules[__name__],
)

# Our classes that a checkpoint may load back. 02c passes this to the serializer.
CHECKPOINT_ALLOWED_TYPES: tuple[tuple[str, str], ...] = tuple(
    sorted(pair for module in _CONTRACT_MODULES for pair in _classes_defined_in(module))
)

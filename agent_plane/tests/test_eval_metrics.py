"""Tests for the evaluation numbers (spec 08-eval Part B). Small made-up cases, hand-worked."""

import pytest

from agent_plane.eval.labels import Label, Truth
from agent_plane.eval.metrics import (
    EvalResult,
    Finding,
    Provider,
    Rate,
    evaluate,
    recommended_match,
    wilson,
)
from agent_plane.graph.routing.router import Route
from common.finding_key import FindingKey
from common.validation_report import ValidationStatus

CONFIRMED = ValidationStatus.CONFIRMED
DISCREPANCY = ValidationStatus.DISCREPANCY
FATAL = ValidationStatus.FATAL_FLAW
SILENT = ValidationStatus.CANNOT_BE_VERIFIED
RIGHT, WRONG, UNKNOWN = Truth.RIGHT, Truth.WRONG, Truth.UNKNOWN
_FIELDS = ("npi_type", "provider_name", "gender", "degree", "specialty", "role")


def _key(field: str) -> str:
    if field in ("phone", "website"):
        return FindingKey.for_location(field, "HPHC", "loc-1").to_str()
    return FindingKey.for_provider(field, "HPHC").to_str()


def _provider(
    *rows: tuple[str, Truth, ValidationStatus],
    eval_id: str = "eval-01",
    route: Route = Route.NEEDS_REVIEW,
    scores: dict[str, float] | None = None,
    matches: dict[str, bool] | None = None,
) -> Provider:
    return Provider(
        eval_id=eval_id,
        labels={_key(field): Label(truth=truth) for field, truth, _status in rows},
        findings={
            _key(field): Finding(
                status=status,
                score=(scores or {}).get(field),
                recommended_match=(matches or {}).get(field),
            )
            for field, _truth, status in rows
        },
        route=route,
    )


def _six(last_two: tuple[ValidationStatus, ValidationStatus]) -> Provider:
    rows = [(field, RIGHT, CONFIRMED) for field in _FIELDS[:4]]
    rows += [(field, WRONG, status) for field, status in zip(_FIELDS[4:], last_two, strict=True)]
    return _provider(*rows)


def test_b5_one_wrong_value_caught_and_one_missed() -> None:
    numbers = evaluate([_six((DISCREPANCY, SILENT))]).everyone.overall

    assert numbers.labelled == 6
    assert numbers.answered == Rate(count=5, total=6)
    assert numbers.accuracy == Rate(count=5, total=5)
    assert numbers.confirm_precision == Rate(count=4, total=4)
    assert numbers.catch_rate == Rate(count=1, total=2)
    assert numbers.flag_precision == Rate(count=1, total=1)


def test_b5_confirming_a_wrong_value_costs_precision_and_accuracy() -> None:
    numbers = evaluate([_six((DISCREPANCY, CONFIRMED))]).everyone.overall

    assert numbers.accuracy == Rate(count=5, total=6)
    assert numbers.confirm_precision == Rate(count=4, total=5)
    assert numbers.catch_rate == Rate(count=1, total=2)


def test_b2_a_fatal_flaw_is_a_flag_and_a_flag_on_a_right_value_is_wrong() -> None:
    provider = _provider(("gender", WRONG, FATAL), ("degree", RIGHT, DISCREPANCY))

    numbers = evaluate([provider]).everyone.overall

    assert numbers.accuracy == Rate(count=1, total=2)
    assert numbers.catch_rate == Rate(count=1, total=1)
    assert numbers.flag_precision == Rate(count=1, total=2)


def test_b5_the_phone_comparator_counts_the_fix() -> None:
    assert recommended_match("phone", "(401) 432-1000", "401-432-1000") is True
    assert recommended_match("phone", "(401) 432-1000", "401-432-9999") is False


def test_b2_what_counts_as_a_fix() -> None:
    gold = '{"first_name": "Ada", "middle_name": null, "last_name": "Example"}'
    with_middle = '{"first_name": "Ada", "middle_name": "B", "last_name": "Example"}'

    assert recommended_match("provider_name", with_middle, gold) is True
    assert recommended_match("degree", "DO", "MD") is False  # not comparable is not a fix
    assert recommended_match("phone", None, "401-432-1000") is False  # nothing recommended
    assert recommended_match("phone", "401-432-1000", None) is None  # nothing to compare with
    assert recommended_match("practice_locations", "12 Elm Street", "other") is None


def test_b2_fix_accuracy_counts_flagged_wrong_rows_with_a_right_value() -> None:
    provider = _provider(
        ("phone", WRONG, DISCREPANCY),
        ("website", WRONG, DISCREPANCY),
        ("gender", WRONG, DISCREPANCY),  # no right value: not counted
        ("degree", WRONG, SILENT),  # not flagged: not counted
        matches={"phone": True, "website": False, "degree": True},
    )

    assert evaluate([provider]).everyone.overall.fix_accuracy == Rate(count=1, total=2)


def test_b5_an_auto_confirmed_case_with_a_wrong_value_is_unsafe() -> None:
    unsafe = _provider(("gender", WRONG, CONFIRMED), route=Route.AUTO_CONFIRM)
    safe = _provider(("gender", RIGHT, CONFIRMED), eval_id="eval-02", route=Route.AUTO_CONFIRM)
    reviewed = _provider(("gender", WRONG, CONFIRMED), eval_id="eval-03")

    result = evaluate([unsafe, safe, reviewed])

    assert result.everyone.overall.unsafe_auto_confirms == 1
    assert result.everyone.by_field["gender"].unsafe_auto_confirms == 1


def test_b2_score_gap_is_right_answers_minus_wrong_answers() -> None:
    provider = _provider(
        ("gender", RIGHT, CONFIRMED),
        ("degree", WRONG, DISCREPANCY),
        ("role", WRONG, CONFIRMED),
        ("specialty", WRONG, SILENT),  # not answered: no part of the gap
        scores={"gender": 0.9, "degree": 0.7, "role": 0.5, "specialty": 0.1},
    )

    assert evaluate([provider]).everyone.overall.score_gap == pytest.approx(0.8 - 0.5)


def test_b5_unknown_labels_change_nothing() -> None:
    without = _six((DISCREPANCY, SILENT))
    unknown = {_key("phone"): Label(truth=UNKNOWN)}  # needs no finding either
    with_unknown = without.model_copy(update={"labels": {**without.labels, **unknown}})

    before, after = evaluate([without]), evaluate([with_unknown])

    assert after.everyone.overall.unknown == 1
    assert after.everyone.overall.model_copy(update={"unknown": 0}) == before.everyone.overall
    assert "phone" in after.everyone.by_field


def test_b5_a_zero_denominator_is_not_a_zero() -> None:
    numbers = evaluate([_provider(("gender", RIGHT, SILENT))]).everyone.overall

    assert numbers.accuracy == Rate(count=0, total=0)
    assert (numbers.accuracy.value, numbers.accuracy.text) == (None, "n/a")
    assert numbers.catch_rate.text == "n/a"
    assert numbers.accuracy_interval is None
    assert numbers.score_gap is None
    assert numbers.answered.text == "0 of 1"
    assert numbers.answered.value == 0.0


def test_b3_each_field_has_its_own_numbers() -> None:
    by_field = evaluate([_six((DISCREPANCY, SILENT))]).everyone.by_field

    assert list(by_field) == list(_FIELDS)  # catalog order
    assert by_field["specialty"].catch_rate == Rate(count=1, total=1)
    assert by_field["role"].catch_rate == Rate(count=0, total=1)
    assert by_field["gender"].catch_rate.text == "n/a"


@pytest.mark.parametrize(
    ("count", "total", "low", "high"), [(5, 5, 0.5655, 1.0), (50, 60, 0.7197, 0.9069)]
)
def test_b5_wilson_interval(count: int, total: int, low: float, high: float) -> None:
    interval = wilson(count, total)

    assert interval is not None
    assert list(interval) == pytest.approx([low, high], abs=5e-4)


def test_b3_accuracy_has_the_interval() -> None:
    assert evaluate([_six((DISCREPANCY, SILENT))]).everyone.overall.accuracy_interval == wilson(
        5, 5
    )
    assert wilson(0, 0) is None


def test_b5_the_first_10_use_only_eval_01_to_10() -> None:
    providers = [
        _provider(("gender", RIGHT, CONFIRMED if n <= 10 else DISCREPANCY), eval_id=f"eval-{n:02d}")
        for n in range(1, 13)
    ]

    result = evaluate(providers)

    assert (result.providers, result.first10_providers) == (12, 10)
    assert result.everyone.overall.accuracy == Rate(count=10, total=12)
    assert result.first10.overall.accuracy == Rate(count=10, total=10)


def test_b1_a_labelled_finding_the_agent_did_not_report_is_an_error() -> None:
    provider = _provider(("gender", RIGHT, CONFIRMED)).model_copy(update={"findings": {}})

    with pytest.raises(ValueError, match="eval-01: no finding for a labelled field: gender"):
        evaluate([provider])


def test_a_provider_listed_twice_is_an_error() -> None:
    provider = _provider(("gender", RIGHT, CONFIRMED))

    with pytest.raises(ValueError, match="eval-01 is listed twice"):
        evaluate([provider, provider])


def test_b4_the_same_input_gives_the_same_result_in_any_order() -> None:
    first = _six((DISCREPANCY, SILENT))
    second = _provider(("phone", WRONG, DISCREPANCY), eval_id="eval-02")

    one, other = evaluate([first, second]), evaluate([second, first])

    assert one == other
    assert EvalResult.model_validate_json(one.model_dump_json()) == one

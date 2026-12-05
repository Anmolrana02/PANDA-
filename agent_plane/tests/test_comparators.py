"""Tests for normalizers and comparators (spec 04-validation Part B).

All values are made up in the shapes measured on the real data; no seed data.
"""

import json

import pytest
from pydantic import ValidationError

from agent_plane.graph.validation.comparators import Comparison, ComparisonOutcome, compare
from agent_plane.graph.validation.normalizers import (
    address_key,
    clean_text,
    parse_week_hours,
    parse_weekend_hours,
    phone_digits,
    split_list,
    street_key,
    words,
    words_overlap,
    yes_no,
    zip5,
)

O = ComparisonOutcome
MATCH, MISMATCH, NOT_COMPARABLE, GOLD_MISSING = (
    O.MATCH,
    O.MISMATCH,
    O.NOT_COMPARABLE,
    O.GOLD_MISSING_PART,
)


def _name(first: str, middle: str | None, last: str) -> str:
    return json.dumps({"first_name": first, "middle_name": middle, "last_name": last})


def _address(
    line1: str, zip_code: str, line2: str | None = None, city: str = "Providence", state: str = "RI"
) -> str:
    return json.dumps(
        {
            "provider_address_line_1": line1,
            "provider_address_line_2": line2,
            "provider_city": city,
            "provider_state": state,
            "provider_zip": zip_code,
        }
    )


def _gold_hours(mon: str = "0800;1700", rest: str = "0800;1700") -> str:
    days = [f"MON: {mon}", f"TUE: {rest}", f"WED: {rest}", f"THUR: {rest}", f"FRI: {rest}"]
    weekday = f"{mon};{rest};{rest};{rest};{rest}"
    return " | ".join([*days, f"WEEKDAY: {weekday}"])


CAQH_BRACES_8_TO_5 = "{" + ", ".join(["8:00 AM, 5:00 PM"] * 5) + "}"
NINE_TO_FIVE = (540, 1020)
EIGHT_TO_FIVE = (480, 1020)
WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI")


def _outcome(field: str, gold: str, evidence: str) -> ComparisonOutcome:
    return compare(field, gold, evidence).outcome


# --- the spec's acceptance pairs ---


@pytest.mark.parametrize(
    ("field", "gold", "evidence", "expected"),
    [
        ("provider_name", _name("JANE", None, "ROE"), _name("Jane", "Ryan", "Roe"), GOLD_MISSING),
        ("provider_name", _name("JANE", "R", "ROE"), _name("Jane", "Ryan", "Roe"), MATCH),
        ("gender", "non-binary / third gender", "Non-binary/third gender", MATCH),
        ("gender", "female", "Prefer not to say", NOT_COMPARABLE),
        ("npi_type", "INDIVIDUAL", "Both", NOT_COMPARABLE),
        ("npi_type", "INDIVIDUAL", "NPI-1", MATCH),
        ("npi_type", "INDIVIDUAL", "Individual", MATCH),
        ("degree", "LICSW", "MSW", NOT_COMPARABLE),
        ("degree", "MD", "M.D.", MATCH),
        ("provider_suffix", "JR", "Jr", MATCH),
        (
            "specialty",
            json.dumps({"primary_specialty": ["Social Work"], "additional_specialties": [None]}),
            json.dumps(
                {
                    "primary_speciality": "Social Worker, Clinical",
                    "additional_specialities": "Counselor, Mental Health",
                }
            ),
            MATCH,
        ),
        ("specialty", json.dumps(["Psychiatry"]), "Psychology", MISMATCH),
        ("specialty", json.dumps(["Internal Medicine"]), "Family Medicine", MISMATCH),
        (
            "specialty",
            json.dumps(["Obstetrics & Gynecology"]),
            "Radiology, Diagnostic Radiology",
            MISMATCH,
        ),
        (
            "practice_address",
            _address("1 HOPPIN ST STE 204", "02903", city="PROVIDENCE"),
            _address("1 Hoppin St Ste 204", "029034141"),
            MATCH,
        ),
        ("phone", "4014321000", "(401) 432-1000", MATCH),
        ("accepting_new_patients", "YES", "Yes", MATCH),
        ("office_hours", _gold_hours(), CAQH_BRACES_8_TO_5, MATCH),
        ("office_hours", _gold_hours(mon="0830;1700"), CAQH_BRACES_8_TO_5, MISMATCH),
        ("languages", "English, Spanish", "Spanish", MATCH),
        ("website", "www.brownhealth.org", "https://brownhealth.org/", MATCH),
    ],
)
def test_spec_acceptance_pairs(
    field: str, gold: str, evidence: str, expected: ComparisonOutcome
) -> None:
    assert _outcome(field, gold, evidence) is expected


def test_spec_normalizer_examples() -> None:
    assert street_key("1011 Veterans Memorial Parkway Suite 2") == "1011 VETERANS MEMORIAL PKWY"
    assert phone_digits("1-401-432-1000") == "4014321000"
    assert zip5("029155061") == "02915"


# --- every field: MATCH, MISMATCH and NOT_COMPARABLE where the rule has one ---


@pytest.mark.parametrize(
    ("field", "gold", "evidence", "expected"),
    [
        ("npi_type", "ORGANIZATION", "NPI-2", MATCH),
        ("npi_type", "INDIVIDUAL", "NPI-2", MISMATCH),
        ("provider_name", _name("JANE", "RYAN", "ROE"), _name("Jane", "Ryan", "Roe"), MATCH),
        ("provider_name", _name("JANE", "RYAN", "ROE"), _name("Jane", None, "Roe"), MATCH),
        ("provider_name", _name("JANE", "R", "ROE"), _name("Jane", "Thomas", "Roe"), MISMATCH),
        ("provider_name", _name("JANE", "RYAN", "ROE"), _name("Jane", "Rose", "Roe"), MISMATCH),
        ("provider_name", _name("JANE", None, "ROE"), _name("Joan", "Ryan", "Roe"), MISMATCH),
        ("provider_name", _name("JANE", None, "ROE"), _name("Jane", None, "Rowe"), MISMATCH),
        (
            "provider_name",
            _name("MARY-ANN", None, "O'NEIL"),
            _name("Maryann", None, "ONeil"),
            MATCH,
        ),
        ("provider_suffix", "JR", "J.R.", MATCH),
        ("provider_suffix", "JR", "III", MISMATCH),
        ("provider_suffix", "JR", "Other", NOT_COMPARABLE),
        ("gender", "female", "Female", MATCH),
        ("gender", "female", "Male", MISMATCH),
        ("gender", "prefer not to say", "Female", NOT_COMPARABLE),
        ("degree", "PhD", "PHD", MATCH),
        ("board_certifications", "Family Practice", "American Board of Family Medicine", MATCH),
        ("board_certifications", "Ophthalmology", "American Board of Pediatrics", MISMATCH),
        (
            "board_certifications",
            "Family Practice | Ophthalmology",
            "American Board of Family Medicine",
            NOT_COMPARABLE,
        ),
        ("medical_school", "Boston University", "Boston University School of Medicine", MATCH),
        ("medical_school", "Simmons College", "Tufts University School of Medicine", MISMATCH),
        (
            "medical_school",
            "Simmons College | Boston College",
            "Boston College",
            NOT_COMPARABLE,
        ),
        (
            "specialty",
            json.dumps(
                {"primary_specialty": ["Psychiatry", "Pediatrics"], "additional_specialties": []}
            ),
            "Psychiatry & Neurology, Psychiatry",
            NOT_COMPARABLE,
        ),
        ("role", json.dumps(["Specialist", "Specialist", None]), "Specialist", MATCH),
        ("role", json.dumps(["PCP"]), "Specialist", MISMATCH),
        (
            "practice_address",
            _address("10 Main Street", "02903", line2="Suite 4"),
            _address("10 MAIN ST STE 4", "02903"),
            MATCH,
        ),
        (
            "practice_address",
            _address("10 Main St", "02903", line2="Suite 4"),
            _address("10 Main St", "02903", line2="Suite 5"),
            MISMATCH,
        ),
        (
            "practice_address",
            _address("10 Main St", "02903"),
            _address("10 Main St", "02904"),
            MISMATCH,
        ),
        ("location_name", "Hope Clinic, Inc.", "HOPE CLINIC", MATCH),
        ("location_name", "Hope Clinic", "Elm Clinic", MISMATCH),
        ("practice_organization", "River Health LLC", "River Health", MATCH),
        ("practice_organization", "River Health", "Lake Health", MISMATCH),
        ("phone", "4014321000", "4014321001", MISMATCH),
        ("phone", "4014321000", "432-1000", NOT_COMPARABLE),
        ("website", "http://www.Hope.org/about", "hope.org", MATCH),
        ("website", "hope.org", "elm.org", MISMATCH),
        ("accepting_new_patients", "YES", "No", MISMATCH),
        ("accepting_new_patients", "YES", "Maybe", NOT_COMPARABLE),
        ("accommodations", "Y", "Y", MATCH),
        ("accommodations", "Y", "N", MISMATCH),
        ("accommodations", "Y", "unknown", NOT_COMPARABLE),
        ("interpreter_services", "Y", "TRUE", MATCH),
        ("interpreter_services", "Y", "0", MISMATCH),
        ("telehealth", "Y", "Y", MATCH),
        ("telehealth", "N", "Y", MISMATCH),
        ("languages", "English", "English", MATCH),
        ("languages", "English, Spanish", "Portuguese | Spanish", MISMATCH),
        ("office_languages", "English, Portuguese, Spanish", "Spanish | Portuguese", MATCH),
        ("office_languages", "English", "Spanish", MISMATCH),
        (
            "patient_age_restrictions",
            "Adolescents (13-18), Children (6-12)",
            "Children | Adolescents",
            MATCH,
        ),
        (
            "patient_age_restrictions",
            "Older Adults (65+)",
            "Children |  Adolescents",
            MISMATCH,
        ),
        ("office_hours", _gold_hours(), "{" + ", ".join(["null"] * 10) + "}", NOT_COMPARABLE),
        ("weekend_hours", "0900;1500;0000;0000", "Sat: 9:00 AM-3:00 PM, Sun: None-None", MATCH),
        ("weekend_hours", "0900;1500;0000;0000", "Sat: 9:00 AM-1:00 PM", MISMATCH),
        ("weekend_hours", "0000;0000;0000;0000", "Sat: None-None, Sun: None-None", NOT_COMPARABLE),
    ],
)
def test_field_rules(field: str, gold: str, evidence: str, expected: ComparisonOutcome) -> None:
    assert _outcome(field, gold, evidence) is expected


def test_office_hours_dash_layout_matches_gold() -> None:
    caqh = ", ".join(f"{d}: 8:00 AM-5:00 PM" for d in ("Mon", "Tue", "Wed", "Thu", "Fri"))
    assert _outcome("office_hours", _gold_hours(), caqh) is MATCH


def test_office_hours_missing_day_is_mismatch() -> None:
    caqh = "{" + ", ".join(["8:00 AM, 5:00 PM"] * 4 + ["null, null"]) + "}"
    assert _outcome("office_hours", _gold_hours(), caqh) is MISMATCH


# --- Claude's defaults from the plan ---


def test_nppes_gender_letters_mean_female_and_male() -> None:
    assert _outcome("gender", "female", "F") is MATCH
    assert _outcome("gender", "male", "M") is MATCH
    assert _outcome("gender", "female", "M") is MISMATCH


@pytest.mark.parametrize("field", ["practice_locations", "license_number", "no_such_field"])
def test_field_without_rule_raises(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        compare(field, "a", "b")


@pytest.mark.parametrize("bad", ["Jane Roe", "[1, 2]", "{not json"])
def test_malformed_name_json_raises(bad: str) -> None:
    with pytest.raises(ValueError, match="provider_name"):
        compare("provider_name", _name("JANE", None, "ROE"), bad)


def test_malformed_address_json_raises() -> None:
    with pytest.raises(ValueError, match="practice_address"):
        compare("practice_address", "10 Main St", _address("10 Main St", "02903"))


def test_value_with_only_stop_words_needs_equal_text() -> None:
    assert _outcome("specialty", json.dumps(["General Practice"]), "General Practice") is MATCH
    assert _outcome("specialty", json.dumps(["General Practice"]), "Family Practice") is MISMATCH


def test_comparison_keeps_cleaned_forms_and_is_frozen() -> None:
    result = compare("phone", "4014321000", "(401) 432-1000")
    assert result == Comparison(outcome=MATCH, gold_clean="4014321000", evidence_clean="4014321000")
    with pytest.raises(ValidationError):
        result.outcome = MISMATCH


# --- normalizers on their own ---


def test_clean_text() -> None:
    assert clean_text("  Obstetrics & gynecology/  women's ") == "OBSTETRICS AND GYNECOLOGY WOMEN S"
    assert clean_text("--") == ""


def test_words_keep_three_letters_and_drop_stop_words() -> None:
    assert words("Dr. of Internal Medicine", frozenset({"MEDICINE"})) == frozenset({"INTERNAL"})


@pytest.mark.parametrize(
    ("a", "b", "expected"),
    [
        ("WORK", "WORK", True),
        ("WORK", "WORKER", True),
        ("PSYCHIATRY", "PSYCHIATRIC", True),
        ("PSYCHIATRY", "PSYCHOLOGY", False),
        ("ART", "ARTS", False),  # the shorter word has fewer than 4 letters
        ("NURSE", "NURSING", False),  # NURSE is not the start of NURSING
    ],
)
def test_words_overlap(a: str, b: str, expected: bool) -> None:
    assert words_overlap(a, b) is expected
    assert words_overlap(b, a) is expected


def test_split_list() -> None:
    assert split_list("English, Spanish | french;; ") == frozenset({"ENGLISH", "SPANISH", "FRENCH"})


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Y", "Y"),
        ("yes", "Y"),
        ("True", "Y"),
        ("1", "Y"),
        ("N", "N"),
        ("No", "N"),
        ("false", "N"),
        ("0", "N"),
        ("maybe", None),
    ],
)
def test_yes_no(raw: str, expected: str | None) -> None:
    assert yes_no(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("(401) 432-1000", "4014321000"),
        ("+1 401 432 1000", "4014321000"),
        ("432-1000", None),
        ("24014321000", None),
    ],
)
def test_phone_digits(raw: str, expected: str | None) -> None:
    assert phone_digits(raw) == expected


def test_zip5() -> None:
    assert zip5("02903-4141") == "02903"
    assert zip5("0290") is None


@pytest.mark.parametrize(
    ("line1", "expected"),
    [
        ("10 North Main Street, Suite 4", "10 N MAIN ST"),
        ("10 Main St #4", "10 MAIN ST"),
        ("10 Main St Apt 4", "10 MAIN ST"),
        ("10 Main St Floor 2", "10 MAIN ST"),
        ("5 Elm Road Building C", "5 ELM RD"),
    ],
)
def test_street_key(line1: str, expected: str) -> None:
    assert street_key(line1) == expected


def test_address_key() -> None:
    assert address_key("22 Elm Street", "011034141") == "22 ELM ST|01103"


def test_parse_week_hours_gold() -> None:
    hours = parse_week_hours(_gold_hours(mon="0900;1700", rest="0000;0000"))
    assert hours == {"MON": NINE_TO_FIVE}


def test_parse_week_hours_caqh_braces_with_nulls() -> None:
    raw = "{9:00 AM, 5:00 PM, null, null, 12:00 AM, 12:00 AM, None, None, 8:00 AM, 5:00 PM}"
    assert parse_week_hours(raw) == {"MON": NINE_TO_FIVE, "FRI": EIGHT_TO_FIVE}


def test_parse_week_hours_caqh_dashes() -> None:
    raw = "Mon: 9:00 AM-5:00 PM, Tue: None-None, Wed: 12:00 PM-12:30 PM, Thu: 8:00 AM-5:00 PM"
    assert parse_week_hours(raw) == {
        "MON": NINE_TO_FIVE,
        "WED": (720, 750),
        "THU": EIGHT_TO_FIVE,
    }


def test_parse_week_hours_full_week_braces() -> None:
    assert parse_week_hours(CAQH_BRACES_8_TO_5) == dict.fromkeys(WEEKDAYS, EIGHT_TO_FIVE)


@pytest.mark.parametrize("raw", ["", "closed", "{null, null}", "Mon: 9:00 AM-"])
def test_parse_week_hours_nothing(raw: str) -> None:
    assert parse_week_hours(raw) == {}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0800;1700;0000;0000", {"SAT": EIGHT_TO_FIVE}),
        ("0800;1700;0800;1700", {"SAT": EIGHT_TO_FIVE, "SUN": EIGHT_TO_FIVE}),
        ("0000;0000;0000;0000", {}),
        ("Sat: 8:00 AM-5:00 PM, Sun: None-None", {"SAT": EIGHT_TO_FIVE}),
        ("Sat: 12:00 AM-12:00 AM, Sun: 12:00 AM-12:00 AM", {}),
        ("Sat: None-None", {}),
        ("", {}),
    ],
)
def test_parse_weekend_hours(raw: str, expected: dict[str, tuple[int, int]]) -> None:
    assert parse_weekend_hours(raw) == expected

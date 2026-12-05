"""Does a Gold value agree with a source value? One rule per field (spec 04-validation Part B).

Pure functions, no I/O, no LLM. `compare` gets two non-empty raw texts, as
the Gold reader and the adapters wrote them (one column: plain text; several:
JSON of {column: value}; Gold office lists: JSON lists). Empty values are
handled by the validation step (Part D), not here.
"""

import json
import re
from collections.abc import Callable, Iterable, Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict

from agent_plane.graph.validation.normalizers import (
    Hours,
    clean_text,
    parse_week_hours,
    parse_weekend_hours,
    phone_digits,
    shorten_words,
    split_list,
    words,
    words_overlap,
    yes_no,
    zip5,
)

__all__ = ["Comparison", "ComparisonOutcome", "compare"]


class ComparisonOutcome(StrEnum):
    MATCH = "MATCH"
    MISMATCH = "MISMATCH"
    NOT_COMPARABLE = "NOT_COMPARABLE"  # the two use words that can't be compared
    GOLD_MISSING_PART = "GOLD_MISSING_PART"  # provider_name only: Gold lacks the middle name


class Comparison(BaseModel):
    """The outcome, with both cleaned forms (for tests and debugging, never a recommendation)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    outcome: ComparisonOutcome
    gold_clean: str
    evidence_clean: str


_O = ComparisonOutcome
Rule = Callable[[str, str], Comparison]

SPECIALTY_STOP_WORDS = frozenset(
    {
        "AND",
        "OF",
        "THE",
        "MEDICINE",
        "CLINICAL",
        "HEALTH",
        "GENERAL",
        "CARE",
        "SERVICES",
        "PRACTICE",
    }
)
CREDENTIAL_STOP_WORDS = SPECIALTY_STOP_WORDS | frozenset(  # [default D5]
    {
        "AMERICAN",
        "BOARD",
        "CERTIFIED",
        "CERTIFICATION",
        "SCHOOL",
        "UNIVERSITY",
        "COLLEGE",
        "INSTITUTE",
    }
)
_COMPANY_ENDINGS = frozenset({"INC", "LLC", "PC", "PLLC", "LLP", "CORP"})
_NPI_TYPES: Mapping[str, str] = {
    "NPI 1": "I",
    "INDIVIDUAL": "I",
    "NPI 2": "O",
    "ORGANIZATION": "O",
}
_GENDER_LETTERS: Mapping[str, str] = {"F": "FEMALE", "M": "MALE"}  # NPPES sex (plan default 1)
_PREFER_NOT_TO_SAY = "PREFER NOT TO SAY"
_OTHER = "OTHER"
_ENGLISH = "ENGLISH"
_NAME_PARTS = ("first_name", "middle_name", "last_name")
_LINE1, _LINE2, _CITY, _STATE, _ZIP = (
    "provider_address_line_1",
    "provider_address_line_2",
    "provider_city",
    "provider_state",
    "provider_zip",
)
_VALUE_SEPARATORS = re.compile(r"[|;]")  # word-overlap values: never split on commas (default 4)
_AGE_NOISE = re.compile(r"[0-9()\[\]+]")


def compare(field_name: str, gold_text: str, evidence_text: str) -> Comparison:
    """Compare one field's Gold text with one source's text. A field with no rule raises."""
    rule = _RULES.get(field_name)
    if rule is None:
        raise ValueError(f"no comparison rule for field {field_name!r}")
    return rule(gold_text, evidence_text)


# --- reading raw text ---


def _leaves(text: str) -> list[str]:
    """Every text value in JSON text (nulls skipped), or the text itself if it isn't JSON."""
    stripped = text.strip()
    if stripped[:1] in ("[", "{"):
        try:
            return list(_flatten(json.loads(stripped)))
        except json.JSONDecodeError:
            pass
    return [text]


def _flatten(value: Any) -> Iterable[str]:
    if value is None:
        return
    if isinstance(value, Mapping):
        for item in value.values():
            yield from _flatten(item)
    elif isinstance(value, list):
        for item in value:
            yield from _flatten(item)
    elif str(value).strip():
        yield str(value)


def _object(field_name: str, text: str) -> Mapping[str, Any]:
    """The JSON object of a several-column field; anything else is a bug upstream (default 6)."""
    try:
        value = json.loads(text)
    except json.JSONDecodeError as error:
        raise ValueError(f"{field_name}: value is not a JSON object") from error
    if not isinstance(value, dict):
        raise ValueError(f"{field_name}: value is not a JSON object")  # noqa: TRY004 - one error type for bad input
    return value


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _result(outcome: ComparisonOutcome, gold: str, evidence: str) -> Comparison:
    return Comparison(outcome=outcome, gold_clean=gold, evidence_clean=evidence)


def _equal(gold: str, evidence: str) -> Comparison:
    return _result(_O.MATCH if gold == evidence else _O.MISMATCH, gold, evidence)


def _equal_or_unreadable(gold: str | None, evidence: str | None) -> Comparison:
    """MATCH / MISMATCH, or NOT_COMPARABLE when either side can't be read."""
    if gold is None or evidence is None:
        return _result(_O.NOT_COMPARABLE, gold or "", evidence or "")
    return _equal(gold, evidence)


def _joined(items: Iterable[str]) -> str:
    return "|".join(sorted(items))


# --- the rules ---


def _npi_type(gold: str, evidence: str) -> Comparison:
    """Decision 3: individual / organization; anything else (CAQH 'Both') is NOT_COMPARABLE."""
    return _equal_or_unreadable(
        _NPI_TYPES.get(clean_text(gold)), _NPI_TYPES.get(clean_text(evidence))
    )


def _name_part(value: Any) -> str:
    return clean_text(_text(value)).replace(" ", "")


def _provider_name(gold: str, evidence: str) -> Comparison:
    """Decision 10 and default D3: first and last decide; the middle name may be an initial."""
    g_obj, e_obj = _object("provider_name", gold), _object("provider_name", evidence)
    g_first, g_middle, g_last = (_name_part(g_obj.get(p)) for p in _NAME_PARTS)
    e_first, e_middle, e_last = (_name_part(e_obj.get(p)) for p in _NAME_PARTS)
    g_clean, e_clean = f"{g_first}|{g_middle}|{g_last}", f"{e_first}|{e_middle}|{e_last}"
    if (g_first, g_last) != (e_first, e_last):
        return _result(_O.MISMATCH, g_clean, e_clean)
    if not e_middle or _middles_agree(g_middle, e_middle):
        return _result(_O.MATCH, g_clean, e_clean)
    if not g_middle:
        return _result(_O.GOLD_MISSING_PART, g_clean, e_clean)
    return _result(_O.MISMATCH, g_clean, e_clean)


def _middles_agree(gold: str, evidence: str) -> bool:
    if gold == evidence:
        return True
    short, long_ = sorted((gold, evidence), key=len)
    return len(short) == 1 and long_.startswith(short)


def _suffix(gold: str, evidence: str) -> Comparison:
    g, e = clean_text(gold).replace(" ", ""), clean_text(evidence).replace(" ", "")
    if _OTHER in (g, e):
        return _result(_O.NOT_COMPARABLE, g, e)
    return _equal(g, e)


def _gender_word(text: str) -> str:
    cleaned = clean_text(text)
    return _GENDER_LETTERS.get(cleaned, cleaned)


def _gender(gold: str, evidence: str) -> Comparison:
    """Decision 4: wording cleaned first; 'Prefer not to say' on either side can't be compared."""
    g, e = _gender_word(gold), _gender_word(evidence)
    if _PREFER_NOT_TO_SAY in (g, e):
        return _result(_O.NOT_COMPARABLE, g, e)
    return _equal(g, e)


def _degree(gold: str, evidence: str) -> Comparison:
    """Decision 1: equal → MATCH; different → NOT_COMPARABLE (licences vs degrees)."""
    g, e = clean_text(gold).replace(" ", ""), clean_text(evidence).replace(" ", "")
    return _result(_O.MATCH if g == e else _O.NOT_COMPARABLE, g, e)


def _values(text: str) -> list[str]:
    """The values of a word-overlap field: JSON leaves, each split on | and ;."""
    parts = (part.strip() for leaf in _leaves(text) for part in _VALUE_SEPARATORS.split(leaf))
    return [part for part in parts if clean_text(part)]


def _word_overlap(stop: frozenset[str]) -> Rule:
    """Decision 2 / D5: every Gold value overlaps → MATCH; none → MISMATCH; some → NOT_COMPARABLE."""

    def rule(gold: str, evidence: str) -> Comparison:
        g_values, e_values = _values(gold), _values(evidence)
        e_words = frozenset().union(*(words(v, stop) for v in e_values))
        e_texts = {clean_text(v) for v in e_values}
        hits = [_overlaps(v, stop, e_words, e_texts) for v in g_values]
        g_clean = _joined(clean_text(v) for v in g_values)
        e_clean = _joined(e_texts)
        if hits and all(hits):
            return _result(_O.MATCH, g_clean, e_clean)
        if not any(hits):
            return _result(_O.MISMATCH if hits else _O.NOT_COMPARABLE, g_clean, e_clean)
        return _result(_O.NOT_COMPARABLE, g_clean, e_clean)

    return rule


def _overlaps(value: str, stop: frozenset[str], e_words: frozenset[str], e_texts: set[str]) -> bool:
    own = words(value, stop)
    if not own:  # only stop words left: the whole text must be equal (default 4)
        return clean_text(value) in e_texts
    return any(words_overlap(g, e) for g in own for e in e_words)


def _set_of(text: str) -> frozenset[str]:
    return frozenset().union(*(split_list(leaf) for leaf in _leaves(text)))


def _role(gold: str, evidence: str) -> Comparison:
    g, e = _set_of(gold), _set_of(evidence)
    return _result(_O.MATCH if g == e else _O.MISMATCH, _joined(g), _joined(e))


def _address_parts(text: str) -> str:
    obj = _object("practice_address", text)
    street = shorten_words(f"{_text(obj.get(_LINE1))} {_text(obj.get(_LINE2))}")
    city, state = clean_text(_text(obj.get(_CITY))), clean_text(_text(obj.get(_STATE)))
    return f"{street}|{city}|{state}|{zip5(_text(obj.get(_ZIP))) or ''}"


def _practice_address(gold: str, evidence: str) -> Comparison:
    """Street (suite kept, words shortened), city, state and zip5 must all be equal."""
    return _equal(_address_parts(gold), _address_parts(evidence))


def _company(text: str) -> str:
    cleaned = clean_text(text).split()
    if len(cleaned) > 1 and cleaned[-1] in _COMPANY_ENDINGS:
        cleaned = cleaned[:-1]
    return " ".join(cleaned)


def _company_name(gold: str, evidence: str) -> Comparison:
    return _equal(_company(gold), _company(evidence))


def _phone(gold: str, evidence: str) -> Comparison:
    return _equal_or_unreadable(phone_digits(gold), phone_digits(evidence))


def _host(text: str) -> str:
    host = text.strip().lower()
    for prefix in ("http://", "https://"):
        host = host.removeprefix(prefix)
    return host.removeprefix("www.").split("/", 1)[0]


def _website(gold: str, evidence: str) -> Comparison:
    return _equal(_host(gold), _host(evidence))


def _yes_no(gold: str, evidence: str) -> Comparison:
    return _equal_or_unreadable(yes_no(gold), yes_no(evidence))


def _languages(gold: str, evidence: str) -> Comparison:
    """Default D2: English is ignored on both sides (CAQH lists only other languages)."""
    g, e = _set_of(gold) - {_ENGLISH}, _set_of(evidence) - {_ENGLISH}
    return _result(_O.MATCH if g == e else _O.MISMATCH, _joined(g), _joined(e))


def _ages(text: str) -> frozenset[str]:
    return frozenset().union(*(split_list(_AGE_NOISE.sub(" ", leaf)) for leaf in _leaves(text)))


def _age_groups(gold: str, evidence: str) -> Comparison:
    g, e = _ages(gold), _ages(evidence)
    return _result(_O.MATCH if g == e else _O.MISMATCH, _joined(g), _joined(e))


def _hours_text(hours: Hours) -> str:
    return _joined(f"{day} {opens}-{closes}" for day, (opens, closes) in hours.items())


def _hours(parse: Callable[[str], Hours]) -> Rule:
    """Same days with the same times → MATCH; either side with no real hours → NOT_COMPARABLE."""

    def rule(gold: str, evidence: str) -> Comparison:
        g, e = parse(gold), parse(evidence)
        g_clean, e_clean = _hours_text(g), _hours_text(e)
        if not g or not e:
            return _result(_O.NOT_COMPARABLE, g_clean, e_clean)
        return _result(_O.MATCH if g == e else _O.MISMATCH, g_clean, e_clean)

    return rule


_RULES: Mapping[str, Rule] = MappingProxyType(
    {
        "npi_type": _npi_type,
        "provider_name": _provider_name,
        "provider_suffix": _suffix,
        "gender": _gender,
        "degree": _degree,
        "specialty": _word_overlap(SPECIALTY_STOP_WORDS),
        "board_certifications": _word_overlap(CREDENTIAL_STOP_WORDS),
        "medical_school": _word_overlap(CREDENTIAL_STOP_WORDS),
        "role": _role,
        "practice_address": _practice_address,
        "location_name": _company_name,
        "practice_organization": _company_name,
        "phone": _phone,
        "website": _website,
        "accepting_new_patients": _yes_no,
        "accommodations": _yes_no,
        "interpreter_services": _yes_no,
        "telehealth": _yes_no,
        "languages": _languages,
        "office_languages": _languages,
        "patient_age_restrictions": _age_groups,
        "office_hours": _hours(parse_week_hours),
        "weekend_hours": _hours(parse_weekend_hours),
    }
)

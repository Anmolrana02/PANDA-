"""Shared cleanup for comparing values (spec 04-validation Part B).

Pure functions, no I/O. Each one takes raw text as a source or Gold has it
and returns a standard form, or None when the text can't be read that way.
"""

import json
import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

__all__ = [
    "Hours",
    "address_key",
    "clean_text",
    "company_name",
    "json_leaves",
    "parse_week_hours",
    "parse_weekend_hours",
    "phone_digits",
    "shorten_words",
    "split_list",
    "street_key",
    "words",
    "words_overlap",
    "yes_no",
    "zip5",
]

Hours = dict[str, tuple[int, int]]  # day -> (open, close), minutes after midnight

_NOT_LETTER_OR_DIGIT = re.compile(r"[^A-Z0-9]+")
_LIST_SEPARATORS = re.compile(r"[,|;]")
_YES = frozenset({"Y", "YES", "TRUE", "1"})
_NO = frozenset({"N", "NO", "FALSE", "0"})

_SHORT_WORDS: Mapping[str, str] = {
    "STREET": "ST",
    "AVENUE": "AVE",
    "ROAD": "RD",
    "DRIVE": "DR",
    "BOULEVARD": "BLVD",
    "PARKWAY": "PKWY",
    "PLACE": "PL",
    "LANE": "LN",
    "COURT": "CT",
    "HIGHWAY": "HWY",
    "SUITE": "STE",
    "FLOOR": "FL",
    "BUILDING": "BLDG",
    "NORTH": "N",
    "SOUTH": "S",
    "EAST": "E",
    "WEST": "W",
}
_UNIT_WORDS = frozenset({"STE", "FL", "UNIT", "APT", "RM", "BLDG"})
_COMPANY_ENDINGS = frozenset({"INC", "LLC", "PC", "PLLC", "LLP", "CORP"})

_WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI")
_WEEKEND = ("SAT", "SUN")
_DAY_NAMES: Mapping[str, str] = {
    "MON": "MON",
    "TUE": "TUE",
    "WED": "WED",
    "THU": "THU",
    "THUR": "THU",
    "FRI": "FRI",
    "SAT": "SAT",
    "SUN": "SUN",
}
_CLOCK = re.compile(r"^(\d{1,2}):(\d{2})\s*(AM|PM)$")
_HHMM = re.compile(r"^(\d{2})(\d{2})$")
_DAY_PART = re.compile(r"^([A-Z]+)\s*:\s*(.*)$")


def clean_text(s: str) -> str:
    """Upper case, & as AND, anything not a letter or digit as one space, trimmed."""
    upper = s.upper().replace("&", " AND ")
    return _NOT_LETTER_OR_DIGIT.sub(" ", upper).strip()


def words(s: str, stop: frozenset[str] = frozenset()) -> frozenset[str]:
    """The words of clean_text(s) with 3 or more characters, minus the stop words."""
    return frozenset(w for w in clean_text(s).split() if len(w) >= 3 and w not in stop)


def words_overlap(a: str, b: str) -> bool:
    """Equal; or one starts the other and the shorter has 4+ letters; or 6+ letters share 6."""
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    if len(short) >= 4 and long_.startswith(short):
        return True
    return len(short) >= 6 and a[:6] == b[:6]


def json_leaves(text: str) -> list[str]:
    """Every non-empty text value in JSON text (nulls skipped), or [text] if it isn't JSON."""
    stripped = text.strip()
    if stripped[:1] in ("[", "{"):
        try:
            return list(_flatten(json.loads(stripped)))
        except json.JSONDecodeError:
            pass
    return [text] if text.strip() else []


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


def company_name(s: str) -> str:
    """clean_text with one trailing INC, LLC, PC, PLLC, LLP or CORP removed."""
    cleaned = clean_text(s).split()
    if len(cleaned) > 1 and cleaned[-1] in _COMPANY_ENDINGS:
        cleaned = cleaned[:-1]
    return " ".join(cleaned)


def split_list(s: str) -> frozenset[str]:
    """The cleaned, non-empty parts of s split on , | and ;."""
    parts = (clean_text(part) for part in _LIST_SEPARATORS.split(s))
    return frozenset(part for part in parts if part)


def yes_no(s: str) -> str | None:
    """Y for yes words, N for no words, else None."""
    cleaned = clean_text(s)
    if cleaned in _YES:
        return "Y"
    if cleaned in _NO:
        return "N"
    return None


def phone_digits(s: str) -> str | None:
    """Ten digits, after dropping a leading 1 from eleven; else None."""
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) == 10 else None


def zip5(s: str) -> str | None:
    """The first five digits, else None."""
    digits = re.sub(r"\D", "", s)
    return digits[:5] if len(digits) >= 5 else None


def shorten_words(s: str) -> str:
    """clean_text with common address words shortened (STREET -> ST, SUITE -> STE...)."""
    return " ".join(_SHORT_WORDS.get(w, w) for w in clean_text(s).split())


def street_key(line1: str) -> str:
    """The shortened street, with everything from a suite, floor, unit... or # dropped."""
    kept: list[str] = []
    for word in shorten_words(line1.split("#", 1)[0]).split():
        if word in _UNIT_WORDS:
            break
        kept.append(word)
    return " ".join(kept)


def address_key(line1: str, zip_code: str) -> str:
    """'<street_key>|<zip5>', the id of an office for matching (decision 14)."""
    return f"{street_key(line1)}|{zip5(zip_code) or ''}"


def parse_week_hours(s: str) -> Hours:
    """Monday-Friday hours from Gold or either CAQH layout; days without real hours left out."""
    text = s.strip()
    if text.startswith("{") and text.endswith("}"):
        return _braces(text, _WEEKDAYS)
    if text.upper().startswith(_WEEKDAYS) and "-" not in text:
        return _gold_days(text, _WEEKDAYS)
    return _dash_days(text, _WEEKDAYS)


def parse_weekend_hours(s: str) -> Hours:
    """Saturday-Sunday hours from Gold 'open;close;open;close' or CAQH 'Sat: ...-...'."""
    text = s.strip()
    times = text.split(";")
    if len(times) == 4:
        pairs = zip(_WEEKEND, (times[0:2], times[2:4]), strict=True)
        return _keep_real({day: _pair(pair, _hhmm) for day, pair in pairs})
    return _dash_days(text, _WEEKEND)


def _braces(text: str, days: tuple[str, ...]) -> Hours:
    """CAQH '{open, close, open, close, ...}': pairs in day order."""
    items = [item.strip() for item in text[1:-1].split(",")]
    pairs = [items[i : i + 2] for i in range(0, len(items) - 1, 2)]
    return _keep_real({day: _pair(pair, _clock) for day, pair in zip(days, pairs, strict=False)})


def _gold_days(text: str, days: tuple[str, ...]) -> Hours:
    """Gold 'MON: 0800;1700 | ... | WEEKDAY: ...'; WEEKDAY repeats the days and is ignored."""
    found: dict[str, tuple[int, int] | None] = {}
    for part in text.split("|"):
        match = _DAY_PART.match(part.strip().upper())
        day = _DAY_NAMES.get(match.group(1)) if match else None
        if match and day in days:
            found[day] = _pair(match.group(2).split(";"), _hhmm)
    return _keep_real(found)


def _dash_days(text: str, days: tuple[str, ...]) -> Hours:
    """CAQH 'Mon: 8:00 AM-5:00 PM, Tue: None-None, ...'."""
    found: dict[str, tuple[int, int] | None] = {}
    for part in text.split(","):
        match = _DAY_PART.match(part.strip().upper())
        day = _DAY_NAMES.get(match.group(1)) if match else None
        if match and day in days:
            found[day] = _pair(match.group(2).split("-"), _clock)
    return _keep_real(found)


def _pair(pair: list[str], read: Callable[[str], int | None]) -> tuple[int, int] | None:
    """(open, close) when both times read and they are not both midnight (D1)."""
    if len(pair) != 2:
        return None
    opens, closes = read(pair[0].strip()), read(pair[1].strip())
    if opens is None or closes is None or (opens == 0 and closes == 0):
        return None
    return (opens, closes)


def _keep_real(found: Mapping[str, tuple[int, int] | None]) -> Hours:
    return {day: hours for day, hours in found.items() if hours is not None}


def _clock(s: str) -> int | None:
    """'8:30 AM' -> 510 minutes; None for anything else (null, None, empty)."""
    match = _CLOCK.match(s.upper())
    if match is None:
        return None
    hour, minute, half = int(match.group(1)), int(match.group(2)), match.group(3)
    if not 1 <= hour <= 12 or minute > 59:
        return None
    return (hour % 12 + (12 if half == "PM" else 0)) * 60 + minute


def _hhmm(s: str) -> int | None:
    """'0830' -> 510 minutes; None for anything else."""
    match = _HHMM.match(s)
    if match is None:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 24 or minute > 59:
        return None
    return hour * 60 + minute

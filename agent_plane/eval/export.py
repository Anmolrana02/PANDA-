"""Publishes a saved evaluation result (spec 08-eval Part D, D1).

    uv run python -m agent_plane.eval.export [--experiment <name> | --latest]

Reads `<cache>/eval/<experiment>.json` (written by run_eval), writes
`docs/eval-results.md` and replaces the README block between the eval markers.
The result holds counts only; a 10-digit number in the text stops the export.
"""

import argparse
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, ValidationError

from agent_plane.eval.metrics import EvalResult, Numbers, Rate
from agent_plane.evs.adapters.nppes import DEFAULT_CACHE_DIR

__all__ = ["ExportError", "SavedResult", "main", "render_block", "render_page", "replace_block"]

_REPO = Path(__file__).parents[2]
DOCS_PATH = _REPO / "docs" / "eval-results.md"
README_PATH = _REPO / "README.md"
START, END = "<!-- eval:start -->", "<!-- eval:end -->"
_NPI_LIKE = re.compile(r"(?<![0-9A-Za-z])\d{10}(?![0-9A-Za-z])")
_RATES = (
    ("Right when it answers", "accuracy"),
    ("How often it answers", "answered"),
    ("Confirmations that were right", "confirm_precision"),
    ("Wrong values caught", "catch_rate"),
    ("Flags that were right", "flag_precision"),
    ("Suggested fixes that were right", "fix_accuracy"),
)
_FIELD_RATES = (
    "answered",
    "accuracy",
    "confirm_precision",
    "catch_rate",
    "flag_precision",
    "fix_accuracy",
)


class ExportError(Exception):
    """Nothing can be published; the message is one line without provider data."""


class SavedResult(BaseModel):
    """The file run_eval writes (C8)."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    experiment: str
    created_at: AwareDatetime
    metadata: dict[str, Any]
    offline: bool
    not_checked: int
    unavailable: dict[str, int]
    result: EvalResult


def _rate(rate: Rate) -> str:
    return rate.text if rate.value is None else f"{rate.text} ({round(rate.value * 100)}%)"


def _range(numbers: Numbers) -> str:
    if numbers.accuracy_interval is None:
        return "n/a"
    low, high = numbers.accuracy_interval
    return f"{round(low * 100)}% to {round(high * 100)}%"


def _gap(numbers: Numbers) -> str:
    return "n/a" if numbers.score_gap is None else f"{numbers.score_gap:+.2f}"


def _counts(values: Mapping[str, Any]) -> str:
    return ", ".join(f"{name} {value}" for name, value in sorted(values.items())) or "none"


def _row(*cells: object) -> str:
    return "| " + " | ".join(str(cell) for cell in cells) + " |"


def render_block(saved: SavedResult) -> str:
    """The README block, markers included."""
    result, numbers = saved.result, saved.result.everyone.overall
    return "\n".join(
        [
            START,
            (
                f"Measured on {saved.created_at.date()}: {result.providers} providers, "
                f"{numbers.labelled} findings checked by hand ({numbers.unknown} marked unknown and"
            ),
            f"left out). Sources: {', '.join(saved.metadata.get('sources', []))}.",
            "",
            _row("Number", "Result"),
            "|---|---|",
            _row(
                "Right when it answers", f"{_rate(numbers.accuracy)}, 95% range {_range(numbers)}"
            ),
            _row("How often it answers", _rate(numbers.answered)),
            _row("Wrong directory values caught", _rate(numbers.catch_rate)),
            _row("Cases closed automatically despite a wrong value", numbers.unsafe_auto_confirms),
            "",
            "Full table and limits: [docs/eval-results.md](docs/eval-results.md).",
            END,
        ]
    )


def _versions(saved: SavedResult) -> list[str]:
    meta = saved.metadata
    run = saved.experiment + (" (offline, not on LangSmith)" if saved.offline else "")
    rows = [
        _row("Run", "Value"),
        "|---|---|",
        _row("Date", saved.created_at.date()),
        _row("Experiment", run),
        _row("Sources", ", ".join(meta.get("sources", []))),
    ]
    for key in (
        "code_version",
        "policy_version",
        "planner_version",
        "adapter_versions",
        "gold_version",
        "trust_matrix_version",
        "supplement_version",
    ):
        value = meta.get(key, "unknown")
        text = _counts(value) if isinstance(value, dict) else value
        rows.append(_row(key.replace("_", " ").capitalize(), text))
    return rows


def _meaning(saved: SavedResult) -> str:
    numbers = saved.result.everyone.overall
    return (
        f"These numbers come from {saved.result.providers} providers and "
        f"{numbers.labelled} findings checked by hand against what a person could confirm "
        "that day. It is a small sample, so read each rate with its counts: the 95% range "
        f"of the first one is {_range(numbers)}. Each finding was checked once, by one "
        "person, with no second checker. Findings marked unknown and rows not yet checked "
        "are in none of the numbers. A source that was unavailable shows up as no answer. "
        "The numbers describe the sources and versions listed above, nothing else."
    )


def render_page(saved: SavedResult) -> str:
    """`docs/eval-results.md`."""
    result = saved.result
    numbers, first = result.everyone.overall, result.first10.overall
    lines = ["# Evaluation results", "", "Written by `agent_plane.eval.export`; do not edit.", ""]
    if numbers.unsafe_auto_confirms:
        lines += [
            (
                f"**Warning: {numbers.unsafe_auto_confirms} case(s) were closed automatically "
                "although a value was wrong. This number must be 0.**"
            ),
            "",
        ]
    lines += [_meaning(saved), "", *_versions(saved), ""]
    lines += [
        _row("Checked", "Count"),
        "|---|---|",
        _row("Providers", result.providers),
        _row("Findings labelled", numbers.labelled),
        _row("Marked unknown (left out)", numbers.unknown),
        _row("Rows not checked yet", saved.not_checked),
        _row("Unavailable source answers", _counts(saved.unavailable)),
        "",
        "## Overall",
        "",
        (
            f'"First 10" is eval-01 to eval-10 ({result.first10_providers} providers), so '
            "later, larger runs can be compared."
        ),
        "",
        _row("Number", "All", "First 10"),
        "|---|---|---|",
    ]
    for title, name in _RATES:
        lines.append(_row(title, _rate(getattr(numbers, name)), _rate(getattr(first, name))))
        if name == "accuracy":
            lines.append(_row("95% range of that", _range(numbers), _range(first)))
    lines += [
        _row(
            "Unsafe auto-confirms (must be 0)",
            numbers.unsafe_auto_confirms,
            first.unsafe_auto_confirms,
        ),
        _row("Score gap (right minus wrong)", _gap(numbers), _gap(first)),
        "",
        "## By field",
        "",
        _row(
            "Field",
            "Labelled",
            "Unknown",
            "Answers",
            "Right",
            "Confirms right",
            "Wrong caught",
            "Flags right",
            "Fixes right",
        ),
        "|" + "---|" * 9,
    ]
    for field, own in result.everyone.by_field.items():
        rates = [_rate(getattr(own, name)) for name in _FIELD_RATES]
        lines.append(_row(field, own.labelled, own.unknown, *rates))
    return "\n".join(lines) + "\n"


def replace_block(readme: str, block: str) -> str:
    """The README with the block between the markers replaced."""
    newline = "\r\n" if "\r\n" in readme else "\n"
    start, end = readme.find(START), readme.find(END)
    if start < 0 or end < start:
        raise ExportError(f"the README has no {START} ... {END} block")
    return readme[:start] + block.replace("\n", newline) + readme[end + len(END) :]


def _load(folder: Path, name: str | None) -> SavedResult:
    paths = [folder / f"{name}.json"] if name else sorted(folder.glob("*.json"))
    if name and not paths[0].is_file():
        raise ExportError(f"no saved result for {name}")
    try:
        found = [SavedResult.model_validate(json.loads(p.read_text("utf-8"))) for p in paths]
    except (OSError, json.JSONDecodeError, ValidationError) as error:
        raise ExportError(f"a saved result can't be read: {type(error).__name__}") from None
    if not found:
        raise ExportError("no saved result yet: run_eval first")
    return max(found, key=lambda saved: saved.created_at)


def _publish(saved: SavedResult, docs: Path, readme: Path) -> None:
    if not saved.result.everyone.overall.labelled:
        raise ExportError(
            f"{saved.experiment}: nothing is labelled, so there is nothing to publish"
        )
    page, block = render_page(saved), render_block(saved)
    if _NPI_LIKE.search(page + block):
        raise ExportError("the text holds a 10-digit number; nothing was written")
    updated = replace_block(readme.read_bytes().decode("utf-8"), block)
    docs.write_bytes(page.encode("utf-8"))
    readme.write_bytes(updated.encode("utf-8"))


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] = os.environ) -> int:
    parser = argparse.ArgumentParser(description="Publish the evaluation numbers.")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--experiment", help="the experiment to publish")
    which.add_argument("--latest", action="store_true", help="the newest one (the default)")
    parser.add_argument("--docs", type=Path, default=DOCS_PATH)
    parser.add_argument("--readme", type=Path, default=README_PATH)
    args = parser.parse_args(argv)
    folder = Path(environ.get("PANDA_CACHE_DIR", "") or DEFAULT_CACHE_DIR) / "eval"
    try:
        saved = _load(folder, args.experiment)
        _publish(saved, args.docs, args.readme)
    except ExportError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"error: cannot write: {type(error).__name__}", file=sys.stderr)
        return 1
    print(f"published {saved.experiment}: {args.docs.name} and the README block")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

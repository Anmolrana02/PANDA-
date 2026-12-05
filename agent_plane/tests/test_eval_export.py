"""Tests for publishing the evaluation numbers (spec 08-eval Part D, D1 and D5).

The made-up result is small enough to work out by hand; the expected text below
was written from those numbers.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest

from agent_plane.eval import export
from agent_plane.eval.labels import Label, Truth
from agent_plane.eval.metrics import Finding, Provider, evaluate
from agent_plane.graph.routing.router import Route
from common.finding_key import FindingKey
from common.validation_report import ValidationStatus

CONFIRMED = ValidationStatus.CONFIRMED
DISCREPANCY = ValidationStatus.DISCREPANCY
SILENT = ValidationStatus.CANNOT_BE_VERIFIED
README = "# PANDA\n\nIntro.\n\n<!-- eval:start -->\nNot measured yet.\n<!-- eval:end -->\n\nRest.\n"

EXPECTED_BLOCK = """<!-- eval:start -->
Measured on 2026-12-05: 2 providers, 3 findings checked by hand (1 marked unknown and
left out). Sources: caqh.

| Number | Result |
|---|---|
| Right when it answers | 2 of 2 (100%), 95% range 34% to 100% |
| How often it answers | 2 of 3 (67%) |
| Wrong directory values caught | 1 of 1 (100%) |
| Cases closed automatically despite a wrong value | 0 |

Full table and limits: [docs/eval-results.md](docs/eval-results.md).
<!-- eval:end -->"""


def _key(field: str) -> str:
    if field == "phone":
        return FindingKey.for_location(field, "HPHC", "loc-1").to_str()
    return FindingKey.for_provider(field, "HPHC").to_str()


def _provider(eval_id: str, *rows: tuple[str, Truth, Finding | None]) -> Provider:
    return Provider(
        eval_id=eval_id,
        labels={_key(field): Label(truth=truth) for field, truth, _f in rows},
        findings={_key(field): finding for field, _t, finding in rows if finding},
        route=Route.NEEDS_REVIEW,
    )


def _saved(name: str = "panda-test-aaa", **changes: Any) -> dict[str, Any]:
    result = evaluate(
        [
            _provider(
                "eval-01",
                ("gender", Truth.RIGHT, Finding(status=CONFIRMED, score=0.9)),
                (
                    "phone",
                    Truth.WRONG,
                    Finding(status=DISCREPANCY, score=0.6, recommended_match=True),
                ),
            ),
            _provider(
                "eval-02",
                ("gender", Truth.RIGHT, Finding(status=SILENT)),
                ("degree", Truth.UNKNOWN, None),
            ),
        ]
    )
    return {
        "experiment": name,
        "created_at": "2026-12-05T10:00:00+00:00",
        "metadata": {
            "sources": ["caqh"],
            "code_version": "0.1.0",
            "policy_version": "policy-v1",
            "planner_version": "planner-v2",
            "adapter_versions": {"caqh": "caqh-v1"},
            "gold_version": "gold-abc",
            "trust_matrix_version": "client-v1",
            "supplement_version": "panda-v1",
        },
        "offline": True,
        "not_checked": 126,
        "unavailable": {"caqh": 1},
        "result": result.model_dump(mode="json"),
        **changes,
    }


@pytest.fixture
def world(tmp_path: Path) -> Path:
    (tmp_path / "eval").mkdir()
    (tmp_path / "README.md").write_text(README, encoding="utf-8")
    _write(tmp_path, _saved())
    return tmp_path


def _write(root: Path, saved: dict[str, Any]) -> None:
    path = root / "eval" / f"{saved['experiment']}.json"
    path.write_text(json.dumps(saved), encoding="utf-8")


def _export(root: Path, *args: str) -> int:
    return export.main(
        [*args, "--docs", str(root / "results.md"), "--readme", str(root / "README.md")],
        environ={"PANDA_CACHE_DIR": str(root)},
    )


def test_d5_the_readme_block_is_the_expected_text(world: Path) -> None:
    assert _export(world, "--latest") == 0

    readme = (world / "README.md").read_text(encoding="utf-8")
    assert readme == README.replace(
        "<!-- eval:start -->\nNot measured yet.\n<!-- eval:end -->", EXPECTED_BLOCK
    )


def test_d1_the_results_page_has_everything_d1_lists(world: Path) -> None:
    assert _export(world, "--latest") == 0

    page = (world / "results.md").read_text(encoding="utf-8")
    for line in (
        "# Evaluation results",
        "2026-12-05",
        "panda-test-aaa (offline, not on LangSmith)",
        "| Sources | caqh |",
        "| Policy version | policy-v1 |",
        "| Adapter versions | caqh caqh-v1 |",
        "| Gold version | gold-abc |",
        "| Providers | 2 |",
        "| Findings labelled | 3 |",
        "| Marked unknown (left out) | 1 |",
        "| Rows not checked yet | 126 |",
        "| Unavailable source answers | caqh 1 |",
        "| Number | All | First 10 |",
        "| Right when it answers | 2 of 2 (100%) | 2 of 2 (100%) |",
        "| 95% range of that | 34% to 100% | 34% to 100% |",
        "| How often it answers | 2 of 3 (67%) | 2 of 3 (67%) |",
        "| Confirmations that were right | 1 of 1 (100%) | 1 of 1 (100%) |",
        "| Wrong values caught | 1 of 1 (100%) | 1 of 1 (100%) |",
        "| Flags that were right | 1 of 1 (100%) | 1 of 1 (100%) |",
        "| Suggested fixes that were right | 1 of 1 (100%) | 1 of 1 (100%) |",
        "| Unsafe auto-confirms (must be 0) | 0 | 0 |",
        "| Score gap (right minus wrong) | n/a | n/a |",
        "| gender | 2 | 0 | 1 of 2 (50%) | 1 of 1 (100%) | 1 of 1 (100%) | n/a | n/a | n/a |",
        "| degree | 0 | 1 | n/a | n/a | n/a | n/a | n/a | n/a |",
        (
            "| phone | 1 | 0 | 1 of 1 (100%) | 1 of 1 (100%) | n/a | 1 of 1 (100%) |"
            " 1 of 1 (100%) | 1 of 1 (100%) |"
        ),
        "small sample",
        "one person",
    ):
        assert line in page, line
    assert page.index("| gender |") < page.index("| degree |") < page.index("| phone |")


def test_d5_running_twice_replaces_the_block(world: Path) -> None:
    assert _export(world, "--latest") == 0
    first = (world / "README.md").read_text(encoding="utf-8")

    assert _export(world, "--latest") == 0

    assert (world / "README.md").read_text(encoding="utf-8") == first
    assert first.count("<!-- eval:start -->") == 1


def test_d5_no_ten_digit_numbers_are_written(world: Path) -> None:
    assert _export(world, "--latest") == 0

    text = (world / "results.md").read_text() + (world / "README.md").read_text()
    assert not re.search(r"(?<![0-9A-Za-z])\d{10}(?![0-9A-Za-z])", text)


def test_d1_a_ten_digit_number_stops_the_export(
    world: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    saved = _saved("panda-test-bbb")
    saved["metadata"]["gold_version"] = "1000000101"
    _write(world, saved)

    assert _export(world, "--experiment", "panda-test-bbb") == 1

    err = capsys.readouterr().err
    assert "10-digit" in err and "1000000101" not in err
    assert not (world / "results.md").exists()
    assert (world / "README.md").read_text(encoding="utf-8") == README


def test_d1_latest_is_the_newest_and_a_name_picks_one(world: Path) -> None:
    _write(world, _saved("panda-test-old", created_at="2026-12-01T10:00:00+00:00"))
    _write(world, _saved("panda-test-new", created_at="2026-12-06T10:00:00+00:00", offline=False))

    assert _export(world, "--latest") == 0
    page = (world / "results.md").read_text(encoding="utf-8")
    assert "panda-test-new" in page and "offline" not in page

    assert _export(world, "--experiment", "panda-test-old") == 0
    assert "panda-test-old" in (world / "results.md").read_text(encoding="utf-8")


def test_an_unsafe_auto_confirm_is_called_out(world: Path) -> None:
    saved = _saved("panda-test-unsafe", created_at="2026-12-06T10:00:00+00:00")
    saved["result"]["everyone"]["overall"]["unsafe_auto_confirms"] = 1
    _write(world, saved)

    assert _export(world, "--latest") == 0

    assert "**Warning:" in (world / "results.md").read_text(encoding="utf-8")


def test_nothing_labelled_is_not_published(world: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty = evaluate([_provider("eval-01")]).model_dump(mode="json")
    _write(world, _saved("panda-test-empty", created_at="2027-01-01T00:00:00+00:00", result=empty))

    assert _export(world, "--latest") == 1

    assert "nothing is labelled" in capsys.readouterr().err
    assert (world / "README.md").read_text(encoding="utf-8") == README
    assert not (world / "results.md").exists()


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("--experiment", "missing"), "no saved result"),
        (("--latest",), "run_eval first"),
    ],
)
def test_no_result_file_is_one_error_line(
    world: Path, capsys: pytest.CaptureFixture[str], args: tuple[str, ...], message: str
) -> None:
    for path in (world / "eval").glob("*.json"):
        path.unlink()

    assert _export(world, *args) == 1

    err = capsys.readouterr().err
    assert message in err and err.count("\n") == 1


def test_a_readme_without_the_markers_is_left_alone(
    world: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (world / "README.md").write_text("# PANDA\n", encoding="utf-8")

    assert _export(world, "--latest") == 1

    assert "eval:start" in capsys.readouterr().err
    assert not (world / "results.md").exists()


def test_a_readme_keeps_its_line_endings(world: Path) -> None:
    (world / "README.md").write_bytes(README.replace("\n", "\r\n").encode())

    assert _export(world, "--latest") == 0

    written = (world / "README.md").read_bytes()
    assert written.count(b"\r\n") == written.count(b"\n")

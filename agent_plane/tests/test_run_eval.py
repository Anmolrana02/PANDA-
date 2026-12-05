"""Tests for the LangSmith experiment (spec 08-eval Part C).

Made-up data (gold_mini, caqh_mini). Nothing leaves the machine: LangSmith is
either a fake client or a fake server on 127.0.0.1 that records every byte.
"""

import csv
import json
import shutil
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from langsmith import Client, schemas

from agent_plane.eval import label_sheet, run_eval
from agent_plane.eval.labels import load_labels
from common.finding_key import FindingKey
from data_plane.seed.load_seed import GOLD_FILE, TRUST_FILE, load_gold

TESTS = Path(__file__).parent
GOLD_MINI = TESTS.parents[1] / "data_plane" / "tests" / "fixtures" / "gold_mini"
CAQH_MINI = TESTS / "fixtures" / "caqh_mini"
PLANNER_TRUST = TESTS / "fixtures" / "rules_planner" / TRUST_FILE
NPIS = ("1000000101", "1000000202")
COLUMNS = label_sheet.COLUMNS


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _write_sheet(path: Path, rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def world(tmp_path: Path) -> SimpleNamespace:
    """A seed folder, an eval set of two and a sheet with some answers filled in."""
    seed, out, cache = tmp_path / "seed", tmp_path / "eval", tmp_path / "cache"
    seed.mkdir()
    out.mkdir()
    shutil.copy(GOLD_MINI / GOLD_FILE, seed / GOLD_FILE)
    shutil.copy(CAQH_MINI / "caqh_.csv", seed / "caqh_.csv")
    shutil.copy(PLANNER_TRUST, seed / TRUST_FILE)
    (out / "eval_set.csv").write_text(
        "eval_id,npi,group\n"
        + "".join(f"eval-0{i},{npi},caqh_only\n" for i, npi in enumerate(NPIS, start=1))
    )
    environ = {
        "PANDA_SEED_DIR": str(seed),
        "PANDA_REPRESENTATION": "HPHC",
        "PANDA_CACHE_DIR": str(cache),
        "LANGSMITH_TRACING": "false",
    }
    assert label_sheet.main(["--out", str(out)], environ=environ) == 0
    rows = _read(out / "labels.csv")
    for row in rows:
        if row["field"] == "gender":
            row["truth"] = "RIGHT"
        if row["field"] == "phone":
            row["truth"], row["right_value"] = "WRONG", "401-432-1000"
        if row["field"] == "degree" and row["eval_id"] == "eval-01":
            row["truth"] = "UNKNOWN"
    _write_sheet(out / "labels.csv", rows)
    return SimpleNamespace(seed=seed, out=out, cache=cache, environ=environ, rows=rows)


def _secrets(world: SimpleNamespace) -> list[str]:
    """Everything that must never be uploaded."""
    values = set(NPIS)
    for row in load_gold(world.seed):
        if row["npi"] in NPIS:
            for column in ("first_name", "last_name", "phone_number", "provider_address_line_1"):
                cell = row[column]
                values.update(str(v) for v in (cell if isinstance(cell, list) else [cell]) if v)
    values.add("401-432-1000")
    return sorted(v for v in values if len(v) > 3)


def _main(world: SimpleNamespace, *args: str, **environ: str) -> int:
    return run_eval.main(
        ["--out", str(world.out), "--sources", "caqh", *args],
        environ={**world.environ, **environ},
    )


# --- C2: the dataset ---


class _Datasets:
    """Just enough of the LangSmith client for the sync."""

    def __init__(self) -> None:
        self.exists = False
        self.examples: list[schemas.Example] = []
        self.sent: list[Any] = []
        self.updated: list[uuid.UUID] = []

    def has_dataset(self, *, dataset_name: str) -> bool:
        return self.exists

    def create_dataset(self, dataset_name: str, **kwargs: Any) -> None:
        self.exists = True
        self.sent.append([dataset_name, kwargs])

    def list_examples(self, *, dataset_name: str) -> list[schemas.Example]:
        return list(self.examples)

    def create_examples(self, *, dataset_name: str, examples: list[dict[str, Any]]) -> None:
        self.sent.append(examples)
        self.examples += [
            schemas.Example(
                id=uuid.uuid4(),
                dataset_id=uuid.UUID(int=1),
                created_at=datetime.now(UTC),
                **example,
            )
            for example in examples
        ]

    def update_example(self, example_id: uuid.UUID, *, outputs: dict[str, Any]) -> None:
        self.sent.append(outputs)
        self.updated.append(example_id)
        self.examples = [
            e.model_copy(update={"outputs": outputs}) if e.id == example_id else e
            for e in self.examples
        ]


def _sync(world: SimpleNamespace, client: _Datasets) -> list[schemas.Example]:
    picks = run_eval.read_eval_set(world.out / "eval_set.csv")
    labels = load_labels(world.out / "labels.csv").labels
    return run_eval.sync_dataset(client, "panda-eval", picks, labels)


def test_c2_the_dataset_holds_ids_keys_and_truth_words_only(world: SimpleNamespace) -> None:
    client = _Datasets()

    examples = _sync(world, client)

    assert [e.inputs for e in examples] == [{"eval_id": "eval-01"}, {"eval_id": "eval-02"}]
    truth = examples[0].outputs["truth"]  # type: ignore[index]
    assert sorted((FindingKey.from_str(k).field_name, v) for k, v in truth.items()) == [
        ("gender", "RIGHT"),
        ("phone", "WRONG"),
    ]  # UNKNOWN and unchecked left out
    assert examples[0].metadata == {"group": "caqh_only"}
    uploaded = json.dumps(client.sent)
    assert [s for s in _secrets(world) if s in uploaded] == []


def test_c2_syncing_again_changes_nothing_and_new_truths_are_updated(
    world: SimpleNamespace,
) -> None:
    client = _Datasets()
    _sync(world, client)
    _sync(world, client)
    assert (len(client.examples), client.updated) == (2, [])

    for row in world.rows:
        if row["field"] == "website" and row["eval_id"] == "eval-02":
            row["truth"] = "RIGHT"
    _write_sheet(world.out / "labels.csv", world.rows)
    _sync(world, client)

    assert len(client.examples) == 2
    assert client.updated == [client.examples[1].id]


def test_c9_adding_providers_adds_examples_and_changes_none(world: SimpleNamespace) -> None:
    client = _Datasets()
    picks = run_eval.read_eval_set(world.out / "eval_set.csv")
    labels = load_labels(world.out / "labels.csv").labels
    run_eval.sync_dataset(client, "panda-eval", picks[:1], labels)

    examples = run_eval.sync_dataset(client, "panda-eval", picks, labels)

    assert len(examples) == 2 and client.updated == []


# --- C3, C4: target outputs and evaluators ---


def _keys(world: SimpleNamespace, eval_id: str) -> dict[str, str]:
    return {r["field"]: r["finding_key"] for r in world.rows if r["eval_id"] == eval_id}


def test_c4_feedback_per_field(world: SimpleNamespace) -> None:
    keys = _keys(world, "eval-01")
    reference = {"truth": {keys["gender"]: "RIGHT", keys["phone"]: "WRONG", keys["role"]: "RIGHT"}}
    outputs = {
        "statuses": {
            keys["gender"]: "CONFIRMED",
            keys["phone"]: "CONFIRMED",
            keys["role"]: "CANNOT_BE_VERIFIED",
            keys["degree"]: "CONFIRMED",  # no label: no feedback
        }
    }

    results = run_eval.feedback({}, outputs, reference)["results"]

    assert {r["key"]: r["score"] for r in results} == {
        "answered.gender": 1,
        "agree.gender": 1,
        "answered.phone": 1,
        "agree.phone": 0,
        "answered.role": 0,
    }
    assert run_eval.feedback({}, {}, reference)["results"] == []  # a failed case


def test_c4_summary_gives_the_numbers_overall_and_for_the_first_10(
    world: SimpleNamespace,
) -> None:
    keys = _keys(world, "eval-01")
    outputs = [
        {
            "eval_id": "eval-01",
            "statuses": {keys["gender"]: "CONFIRMED", keys["phone"]: "DISCREPANCY"},
            "scores": {keys["gender"]: 0.9, keys["phone"]: 0.6},
            "recommended_match": {keys["phone"]: True},
            "route": "needs_review",
        }
    ]
    reference = [{"truth": {keys["gender"]: "RIGHT", keys["phone"]: "WRONG"}}]

    results = run_eval.summary(outputs, reference)["results"]

    scores = {r["key"]: r["score"] for r in results}
    assert scores["accuracy"] == scores["accuracy.first10"] == 1.0
    assert scores["catch_rate"] == scores["fix_accuracy"] == 1.0
    assert scores["unsafe_auto_confirms"] == 0
    assert "score_gap" not in scores  # no wrong answer: n/a is left out, not 0
    # A failed case must not turn into a partial score.
    assert run_eval.summary([*outputs, {}], [*reference, reference[0]])["results"] == []


# --- the command, offline ---


def test_c7_an_offline_run_writes_the_result(
    world: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _main(world, "--offline", "--count", "2") == 0

    (path,) = (world.cache / "eval").glob("*.json")
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["experiment"] == path.stem and path.stem.startswith("panda-")
    assert saved["result"]["providers"] == 2
    overall = saved["result"]["everyone"]["overall"]
    assert (overall["labelled"], overall["unknown"]) == (4, 1)
    assert saved["metadata"]["sources"] == ["caqh"]
    assert saved["metadata"]["cache_days"] == 3650
    for key in (
        "code_version",
        "policy_version",
        "planner_version",
        "adapter_versions",
        "gold_version",
        "trust_matrix_version",
        "supplement_version",
    ):
        assert saved["metadata"][key]
    shown = capsys.readouterr().out
    assert "accuracy" in shown and "unsafe auto-confirms" in shown
    text = path.read_text(encoding="utf-8") + shown
    assert [s for s in _secrets(world) if s in text] == []


def test_c3_the_count_limits_the_providers(world: SimpleNamespace) -> None:
    assert _main(world, "--offline", "--count", "1") == 0

    (path,) = (world.cache / "eval").glob("*.json")
    assert json.loads(path.read_text(encoding="utf-8"))["result"]["providers"] == 1


def test_a_case_that_fails_gives_no_numbers(
    world: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.out / "eval_set.csv").write_text(
        "eval_id,npi,group\neval-01,1000000101,x\neval-02,1999999999,x\n"
    )

    assert _main(world, "--offline", "--count", "2") == 1

    err = capsys.readouterr().err
    assert "eval-02: ProviderNotInDirectory" in err and "1999999999" not in err
    assert not (world.cache / "eval").exists()


@pytest.mark.parametrize(
    ("args", "environ", "message"),
    [
        (("--offline", "--count", "3"), {}, "the eval set has 2"),
        (("--count", "2"), {}, "LANGSMITH_API_KEY"),
        (("--offline", "--sources", "nonsense"), {}, "nonsense"),
        (("--offline",), {"PANDA_REPRESENTATION": "OTHER"}, "labels are for HPHC"),
    ],
)
def test_a_wrong_setup_stops_before_any_case(
    world: SimpleNamespace,
    capsys: pytest.CaptureFixture[str],
    args: tuple[str, ...],
    environ: dict[str, str],
    message: str,
) -> None:
    count = () if "--count" in args else ("--count", "2")

    assert _main(world, *args, *count, **environ) == 1

    assert message in capsys.readouterr().err
    assert not (world.cache / "eval").exists()


# --- privacy, against a fake LangSmith server on this machine ---


class _Server:
    def __init__(self) -> None:
        self.requests: list[tuple[str, str, bytes]] = []
        self.compressed = False


def _handler(seen: _Server) -> type[BaseHTTPRequestHandler]:
    session = {
        "id": str(uuid.UUID(int=5)),
        "name": "panda-test",
        "tenant_id": str(uuid.UUID(int=2)),
        "reference_dataset_id": str(uuid.UUID(int=1)),
        "start_time": "2026-01-01T00:00:00Z",
    }

    class Handler(BaseHTTPRequestHandler):
        def _answer(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            seen.requests.append((self.command, self.path, body))
            seen.compressed |= bool(self.headers.get("Content-Encoding"))
            reply: Any = {}
            if self.path.startswith("/sessions"):
                reply = [session] if self.command == "GET" else session
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        do_GET = do_POST = do_PATCH = do_PUT = _answer

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


@pytest.fixture
def fake_server() -> Iterator[tuple[str, _Server]]:
    seen = _Server()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(seen))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", seen
    finally:
        server.shutdown()


def test_d7_nothing_about_a_provider_or_the_author_is_uploaded(
    world: SimpleNamespace, fake_server: tuple[str, _Server], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, seen = fake_server
    for row in world.rows:
        if row["field"] == "provider_name":
            row["truth"] = "WRONG"  # the agent flags it
    _write_sheet(world.out / "labels.csv", world.rows)
    client = _Datasets()
    monkeypatch.setattr(run_eval, "sync_dataset_for_run", lambda *args: _sync(world, client))

    code = _main(
        world,
        "--count",
        "2",
        LANGSMITH_TRACING="true",
        LANGSMITH_API_KEY="made-up-key",
        LANGSMITH_ENDPOINT=url,
    )

    assert code == 0
    paths = {path.split("?")[0] for _method, path, _body in seen.requests}
    assert "/sessions" in paths and "/feedback" in paths  # the experiment really ran
    assert any(p.startswith("/runs") for p in paths)
    assert not seen.compressed, "an upload was compressed; the test cannot read it"
    sent = b"\n".join(body for _method, _path, body in seen.requests)
    assert [s for s in _secrets(world) if s.encode() in sent] == []
    for word in (b'"git"', b"author_email", b"author_name", b"remote_url"):
        assert word not in sent, word
    assert b"accuracy" in sent and b"agree.provider_name" in sent


def test_c7_offline_sends_nothing_even_with_tracing_on(
    world: SimpleNamespace,
    fake_server: tuple[str, _Server],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, seen = fake_server
    tried: list[str] = []
    for method in ("create_run", "update_run"):
        monkeypatch.setattr(Client, method, lambda *a, _m=method, **k: tried.append(_m))
    live = {
        "LANGSMITH_TRACING": "true",
        "LANGSMITH_API_KEY": "made-up-key",
        "LANGSMITH_ENDPOINT": url,
    }
    for name, value in live.items():
        monkeypatch.setenv(name, value)

    assert _main(world, "--offline", "--count", "2", **live) == 0

    assert seen.requests == []
    assert tried == []  # not even a run queued for upload


def test_every_row_of_the_sheet_has_a_finding(world: SimpleNamespace) -> None:
    # A key the agent never reports would stop the numbers after all the checking.
    for row in world.rows:
        row["truth"], row["right_value"] = "RIGHT", ""
    _write_sheet(world.out / "labels.csv", world.rows)

    assert _main(world, "--offline", "--count", "2") == 0

    (path,) = (world.cache / "eval").glob("*.json")
    overall = json.loads(path.read_text(encoding="utf-8"))["result"]["everyone"]["overall"]
    assert overall["labelled"] == len(world.rows)

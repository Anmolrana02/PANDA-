"""The hand-checked providers as a LangSmith experiment (spec 08-eval Part C).

    uv run --env-file .env python -m agent_plane.eval.run_eval \
        [--sources caqh,nppes] [--count 10] [--cache-days 3650] [--offline]

LangSmith gets eval ids, finding keys, statuses, scores and counts: never an
NPI, name or value, and no git details of the author. Case runs use the memory
checkpointer and a store that keeps nothing. `--offline` makes no LangSmith
call at all. The numbers are also written to <cache>/eval/<experiment>.json.
"""

import argparse
import json
import os
import secrets
import sys
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import langsmith.env
from langgraph.checkpoint.memory import InMemorySaver
from langsmith import Client, aevaluate, schemas
from langsmith.run_helpers import tracing_context

from agent_plane.eval.label_sheet import LABELS_FILE
from agent_plane.eval.labels import Label, LabelError, Truth, load_labels
from agent_plane.eval.metrics import (
    EvalResult,
    Finding,
    Numbers,
    Provider,
    evaluate,
    recommended_match,
)
from agent_plane.eval.pick_providers import EVAL_DIR, EVAL_SET_FILE, Pick, read_eval_set
from agent_plane.evs.adapters.caqh import CaqhAdapter
from agent_plane.evs.adapters.firecrawl_web import FirecrawlWebAdapter
from agent_plane.evs.adapters.google_search import WebSearchAdapter
from agent_plane.evs.adapters.nppes import DEFAULT_CACHE_DIR, NppesAdapter
from agent_plane.graph.checkpointer import make_serializer
from agent_plane.graph.eva.eva_planner import PLANNER_VERSION, PlannerSettings
from agent_plane.graph.routing.router import Route
from agent_plane.graph.run_case_graph import CaseRequest
from agent_plane.graph.runtime import Runtime, open_runtime
from agent_plane.graph.scoring.acl_engine import load_policy
from agent_plane.graph.state import CaseState
from agent_plane.graph.tracing import TraceSettings, code_version, hide_error_message
from common.aio import run_async
from common.evidence import AssertionStatus
from common.field_catalog import first_build_fields
from common.finding_key import PROVIDER_SCOPE, FindingKey
from common.validation_report import ValidationStatus
from data_plane.seed.load_seed import GOLD_FILE, TRUST_FILE, rule_versions, seed_dir_from_env
from data_plane.stores.directory_store import gold_fingerprint
from data_plane.stores.report_store import SaveResult

__all__ = ["DiscardStore", "feedback", "main", "read_eval_set", "summary", "sync_dataset"]

DEFAULT_DATASET = "panda-eval"
DEFAULT_SOURCES = "caqh,nppes"  # no credits unless web sources are asked for
DEFAULT_CACHE_DAYS = 3650
MAX_CONCURRENCY = 2  # Gemini and Firecrawl rate limits
_FIELDS = frozenset(spec.name for spec in first_build_fields())
_ADAPTERS = (CaqhAdapter, NppesAdapter, FirecrawlWebAdapter, WebSearchAdapter)
_NO_ANSWER = ValidationStatus.CANNOT_BE_VERIFIED.value
_FLAGGED = (ValidationStatus.DISCREPANCY.value, ValidationStatus.FATAL_FLAW.value)
_RATES = (
    "answered",
    "accuracy",
    "confirm_precision",
    "catch_rate",
    "flag_precision",
    "fix_accuracy",
)


class EvalRunError(Exception):
    """The evaluation can't give numbers. Never holds provider data."""


class _CaseFailed(Exception):
    """A case's error type only: its message may hold provider data."""


class DiscardStore:
    """Eval runs never write to the report database."""

    async def save(self, report: Any, outcome: Any = None) -> SaveResult:
        return SaveResult.SAVED

    async def save_staged_actions(self, case_id: str, actions: Any) -> None:
        return None


# --- C2: the dataset ---


def _truth(labels: Mapping[str, Label]) -> dict[str, Any]:
    return {
        "truth": {
            key: label.truth.value
            for key, label in sorted(labels.items())
            if label.truth is not Truth.UNKNOWN
        }
    }


def sync_dataset(
    client: Any, name: str, picks: Sequence[Pick], labels: Mapping[str, Mapping[str, Label]]
) -> list[schemas.Example]:
    """One example per eval id: add what is missing, update changed truths, delete nothing."""
    if not client.has_dataset(dataset_name=name):
        client.create_dataset(name, description="PANDA hand-checked providers: ids only")
    existing = {e.inputs["eval_id"]: e for e in client.list_examples(dataset_name=name)}
    missing = []
    for pick in picks:
        outputs = _truth(labels.get(pick.eval_id, {}))
        example = existing.get(pick.eval_id)
        if example is None:
            missing.append(
                {
                    "inputs": {"eval_id": pick.eval_id},
                    "outputs": outputs,
                    "metadata": {"group": pick.group},
                }
            )
        elif example.outputs != outputs:
            client.update_example(example.id, outputs=outputs)
    if missing:
        client.create_examples(dataset_name=name, examples=missing)
    wanted = {pick.eval_id for pick in picks}
    found = [e for e in client.list_examples(dataset_name=name) if e.inputs["eval_id"] in wanted]
    return sorted(found, key=lambda e: str(e.inputs["eval_id"]))


def sync_dataset_for_run(
    client: Client,
    name: str,
    picks: Sequence[Pick],
    labels: Mapping[str, Mapping[str, Label]],
    count: int,
) -> list[schemas.Example]:
    """Sync every provider of the eval set; return the first `count` to run."""
    return sync_dataset(client, name, picks, labels)[:count]


def _local_examples(
    picks: Sequence[Pick], labels: Mapping[str, Mapping[str, Label]]
) -> list[schemas.Example]:
    """The same examples, made here for an offline run."""
    return [
        schemas.Example(
            id=UUID(int=number),
            dataset_id=UUID(int=0),
            created_at=datetime.now(UTC),
            inputs={"eval_id": pick.eval_id},
            outputs=_truth(labels.get(pick.eval_id, {})),
            metadata={"group": pick.group},
        )
        for number, pick in enumerate(picks, start=1)
    ]


# --- C3: what a case run returns ---


def _outputs(eval_id: str, state: CaseState, labels: Mapping[str, Label]) -> dict[str, Any]:
    """Statuses, scores and match flags by finding key. No value leaves this function."""
    if state.report is None or state.route is None:
        raise EvalRunError("the case has no report")
    statuses: dict[str, str] = {}
    scores: dict[str, float | None] = {}
    matches: dict[str, bool | None] = {}
    for entry in state.report.validations:
        if entry.field not in _FIELDS:
            continue
        for row in entry.validation_rows:
            office = row.location_group_id or PROVIDER_SCOPE
            key = FindingKey(entry.field, entry.representation, office)
            if key.is_reported_only():  # its location key is a street address
                continue
            text = key.to_str()
            statuses[text] = row.validation_status.value
            scores[text] = row.confidence.score
            label = labels.get(text)
            right = label.right_value if label else None
            matches[text] = recommended_match(entry.field, row.recommended_value, right)
    unavailable = Counter(
        bundle.source_id.value
        for bundle in state.evidence_bundles
        for item in bundle.assertions
        if item.status is AssertionStatus.UNAVAILABLE
    )
    return {
        "eval_id": eval_id,
        "statuses": statuses,
        "scores": scores,
        "recommended_match": matches,
        "route": state.route,
        "case_score": state.case_score.score if state.case_score else None,
        "unavailable": dict(unavailable),
    }


# --- C4: the evaluators ---


def feedback(
    inputs: dict[str, Any], outputs: dict[str, Any], reference_outputs: dict[str, Any]
) -> dict[str, Any]:
    """`answered.<field>` and, when answered, `agree.<field>` for each labelled finding."""
    statuses = (outputs or {}).get("statuses", {})
    results = []
    for key, truth in reference_outputs["truth"].items():
        status = statuses.get(key)
        if status is None:
            continue
        field = FindingKey.from_str(key).field_name
        answered = status != _NO_ANSWER
        results.append({"key": f"answered.{field}", "score": int(answered)})
        if answered:
            right = status in _FLAGGED if truth == "WRONG" else status == "CONFIRMED"
            results.append({"key": f"agree.{field}", "score": int(right)})
    return {"results": results}


def _provider(outputs: Mapping[str, Any], labels: Mapping[str, Label]) -> Provider:
    return Provider(
        eval_id=outputs["eval_id"],
        labels=dict(labels),
        findings={
            key: Finding(
                status=ValidationStatus(status),
                score=outputs["scores"].get(key),
                recommended_match=outputs["recommended_match"].get(key),
            )
            for key, status in outputs["statuses"].items()
        },
        route=Route(outputs["route"]),
    )


def _scores(numbers: Numbers, suffix: str) -> Iterator[dict[str, Any]]:
    """The numbers that exist; "n/a" is left out, never sent as 0."""
    for name in _RATES:
        value = getattr(numbers, name).value
        if value is not None:
            yield {"key": name + suffix, "score": value}
    yield {"key": "unsafe_auto_confirms" + suffix, "score": numbers.unsafe_auto_confirms}
    if numbers.score_gap is not None:
        yield {"key": "score_gap" + suffix, "score": numbers.score_gap}


def summary(
    outputs: list[dict[str, Any]], reference_outputs: list[dict[str, Any]]
) -> dict[str, Any]:
    """Every B2 number, overall and for the first 10. Nothing if any case failed."""
    if not all(output and "eval_id" in output for output in outputs):
        return {"results": []}
    result = evaluate(
        [
            _provider(output, {k: Label(truth=Truth(v)) for k, v in reference["truth"].items()})
            for output, reference in zip(outputs, reference_outputs, strict=True)
        ]
    )
    scores = [
        *_scores(result.everyone.overall, ""),
        *_scores(result.first10.overall, ".first10"),
    ]
    return {"results": scores}


# --- the run ---


@contextmanager
def _no_git_details() -> Iterator[None]:
    """LangSmith puts the last commit's author name and email on every experiment."""
    original = langsmith.env.get_git_info
    langsmith.env.get_git_info = lambda *args, **kwargs: {}  # type: ignore[assignment]
    try:
        yield
    finally:
        langsmith.env.get_git_info = original


def _hidden_client(environ: Mapping[str, str], offline: bool) -> Client:
    """Always hides run inputs, outputs and error messages, whatever .env says."""
    if offline:
        # Preset server info and a closed port: no request can go out.
        return Client(
            api_url="http://127.0.0.1:9",
            api_key="offline",
            info={},
            hide_inputs=True,
            hide_outputs=True,
        )
    settings = TraceSettings.from_env(environ)
    if settings.api_key is None:
        raise EvalRunError("set LANGSMITH_API_KEY, or use --offline")
    return Client(
        api_url=settings.endpoint,
        api_key=settings.api_key.get_secret_value(),
        hide_inputs=True,
        hide_outputs=True,
        anonymizer=hide_error_message,
    )


def _metadata(
    sources: Sequence[str], environ: Mapping[str, str], count: int, cache_days: int
) -> dict[str, Any]:
    seed = seed_dir_from_env(environ)
    return {
        "code_version": code_version(),
        "policy_version": load_policy().policy_version,
        "planner_version": PLANNER_VERSION,
        "adapter_versions": {
            a.source_id.value: a.adapter_version for a in _ADAPTERS if a.source_id.value in sources
        },
        "gold_version": gold_fingerprint(seed / GOLD_FILE),
        **rule_versions(seed / TRUST_FILE),
        "sources": list(sources),
        "count": count,
        "cache_days": cache_days,
    }


async def _experiment(
    *,
    client: Client,
    examples: Sequence[schemas.Example],
    picks: Sequence[Pick],
    labels: Mapping[str, Mapping[str, Label]],
    environ: Mapping[str, str],
    metadata: dict[str, Any],
    offline: bool,
) -> tuple[str, list[dict[str, Any]], dict[str, str]]:
    """Run every example. Returns the experiment name, the outputs and the failures."""
    npis = {pick.eval_id: pick.npi for pick in picks}
    run_id = secrets.token_hex(3)
    done: list[dict[str, Any]] = []
    failed: dict[str, str] = {}

    async with open_runtime(
        environ,
        open_saver=lambda: nullcontext(InMemorySaver(serde=make_serializer())),
        open_store=lambda: nullcontext(DiscardStore()),
    ) as runtime:

        async def target(inputs: dict[str, Any]) -> dict[str, Any]:
            eval_id = inputs["eval_id"]
            # Offline, LangSmith would still queue the graph's own runs for upload.
            quiet = tracing_context(enabled=False) if offline else nullcontext()
            try:
                with quiet:
                    outputs = await _run_one(runtime, run_id, eval_id, npis, labels)
            except Exception as error:  # noqa: BLE001 - keep the type, drop the message
                failed[eval_id] = type(error).__name__
                raise _CaseFailed(type(error).__name__) from None
            done.append(outputs)
            return outputs

        with _no_git_details():
            results = await aevaluate(
                target,
                data=examples,
                evaluators=[feedback],
                summary_evaluators=[cast(Any, summary)],  # takes dicts, not Run objects
                experiment_prefix=f"panda-{code_version()}-{'-'.join(metadata['sources'])}",
                metadata=metadata,
                max_concurrency=MAX_CONCURRENCY,
                client=client,
                upload_runs=not offline,
            )
            async for _row in results:
                pass
        if not offline:
            client.flush()
    return results.experiment_name, done, failed


async def _run_one(
    runtime: Runtime,
    run_id: str,
    eval_id: str,
    npis: Mapping[str, str],
    labels: Mapping[str, Mapping[str, Label]],
) -> dict[str, Any]:
    request = CaseRequest(npi=npis[eval_id], case_id=f"eval-{run_id}-{eval_id}")
    state = await runtime.run(request)
    return _outputs(eval_id, state, labels.get(eval_id, {}))


def _check_representation(labels: Mapping[str, Mapping[str, Label]], wanted: str) -> None:
    """Before any case runs: labels of another view would match nothing."""
    used = {FindingKey.from_str(key).representation for found in labels.values() for key in found}
    if used - {wanted}:
        raise EvalRunError(
            f"labels are for {', '.join(sorted(used))}, but PANDA_REPRESENTATION is {wanted}"
        )


def _run(args: argparse.Namespace, environ: Mapping[str, str]) -> tuple[EvalResult, Path]:
    environ = {
        **environ,
        "PANDA_ENABLED_SOURCES": args.sources,
        "PANDA_WEB_CACHE_DAYS": str(args.cache_days),
    }
    if args.offline:
        environ["LANGSMITH_TRACING"] = "false"
    sources = sorted(s.value for s in PlannerSettings.from_env(environ).enabled_sources)
    picks = read_eval_set(args.out / EVAL_SET_FILE)
    if not 1 <= args.count <= len(picks):
        raise EvalRunError(f"--count {args.count}: the eval set has {len(picks)} providers")
    loaded = load_labels(args.out / LABELS_FILE)
    _check_representation(loaded.labels, environ.get("PANDA_REPRESENTATION", ""))
    client = _hidden_client(environ, args.offline)
    if args.offline:
        examples = _local_examples(picks[: args.count], loaded.labels)
    else:
        dataset = environ.get("PANDA_EVAL_DATASET", "") or DEFAULT_DATASET
        examples = sync_dataset_for_run(client, dataset, picks, loaded.labels, args.count)
    metadata = _metadata(sources, environ, args.count, args.cache_days)

    name, done, failed = run_async(
        _experiment(
            client=client,
            examples=examples,
            picks=picks,
            labels=loaded.labels,
            environ=environ,
            metadata=metadata,
            offline=args.offline,
        )
    )
    if failed or len(done) != args.count:
        shown = ", ".join(f"{i}: {kind}" for i, kind in sorted(failed.items()))
        raise EvalRunError(f"cases failed, so there are no numbers ({shown})")

    result = evaluate([_provider(o, loaded.labels.get(o["eval_id"], {})) for o in done])
    unavailable: Counter[str] = Counter()
    for outputs in done:
        unavailable.update(outputs["unavailable"])
    folder = Path(environ.get("PANDA_CACHE_DIR", "") or DEFAULT_CACHE_DIR) / "eval"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.json"
    path.write_text(
        json.dumps(
            {
                "experiment": name,
                "created_at": datetime.now(UTC).isoformat(),
                "metadata": metadata,
                "offline": args.offline,
                "not_checked": loaded.not_checked,
                "unavailable": dict(unavailable),
                "result": result.model_dump(mode="json"),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return result, path


def _report(result: EvalResult, path: Path) -> str:
    lines = [f"providers: {result.providers}"]
    for title, numbers in (
        ("all", result.everyone.overall),
        ("first 10", result.first10.overall),
    ):
        lines.append(f"{title}: {numbers.labelled} labelled, {numbers.unknown} unknown")
        for name in _RATES:
            rate = getattr(numbers, name)
            lines.append(f"  {name.replace('_', ' ')}: {rate.text}")
        lines.append(f"  unsafe auto-confirms: {numbers.unsafe_auto_confirms}")
        gap = "n/a" if numbers.score_gap is None else f"{numbers.score_gap:+.3f}"
        lines.append(f"  score gap: {gap}")
    if not result.everyone.overall.labelled:
        lines.append("no labels yet: fill in truth in the sheet to get numbers")
    lines.append(f"written: {path}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, *, environ: Mapping[str, str] = os.environ) -> int:
    parser = argparse.ArgumentParser(description="Run the evaluation experiment.")
    parser.add_argument("--sources", default=DEFAULT_SOURCES)
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--cache-days", type=int, default=DEFAULT_CACHE_DAYS)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--out", type=Path, default=EVAL_DIR, help="the eval folder")
    args = parser.parse_args(argv)
    try:
        result, path = _run(args, environ)
    except (EvalRunError, LabelError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except ValueError as error:  # settings errors name the setting, never a value of a record
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
        return 1
    except Exception as error:  # noqa: BLE001 - one line; messages may hold provider data
        print(f"error: {type(error).__name__}", file=sys.stderr)
        return 1
    print(_report(result, path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

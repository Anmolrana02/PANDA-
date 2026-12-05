"""Run one case through the graph, and the command that does it (spec 02d-2 Part B).

    uv run python -m agent_plane.graph.run_case_graph --npi <NPI> [--case-id <id>]

The thread id is the case id. A new case starts from CREATED; a case that
started but did not finish is resumed from its last saved step (only if its
pinned versions are unchanged); a finished case is returned as saved. A crash
reaches the caller and leaves the case resumable. Printed text shows only the
last four digits of an NPI.
"""

import argparse
import os
import secrets
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any, Self

from langchain_core.tracers.langchain import LangChainTracer
from langgraph.checkpoint.base import BaseCheckpointSaver
from pydantic import BaseModel, ConfigDict

from agent_plane.evs.adapters.base import SourceAdapter
from agent_plane.evs.adapters.caqh import CaqhAdapter
from agent_plane.evs.adapters.firecrawl_web import FirecrawlWebAdapter
from agent_plane.evs.adapters.google_search import WebSearchAdapter
from agent_plane.evs.adapters.nppes import NppesAdapter, NppesSettings
from agent_plane.evs.adapters.web_common import WebAdapter, WebSettings
from agent_plane.evs.llm_extract import GeminiExtractor
from agent_plane.graph.action.outreach import make_outreach_step
from agent_plane.graph.checkpointer import open_checkpointer
from agent_plane.graph.eva.eva_planner import PlannerSettings, make_plan_step
from agent_plane.graph.eva.evidence_agent import (
    DEFAULT_CONCURRENCY,
    CollectSettings,
    make_collect_step,
)
from agent_plane.graph.langgraph_flow import Step, build_case_graph
from agent_plane.graph.routing.router import make_route_step
from agent_plane.graph.scoring.acl_engine import ConfidencePolicy, load_policy
from agent_plane.graph.scoring.score_step import make_score_step
from agent_plane.graph.state import CaseState, NodeName
from agent_plane.graph.tracing import (
    TraceSettings,
    case_run_config,
    flush_tracer,
    make_tracer,
)
from agent_plane.graph.validation.validation_agent import make_validate_step
from agent_plane.ledger.ledger_writer import CaseStore, make_ledger_step
from common.aio import run_async
from common.evidence import NonEmptyStr, Npi, SourceId
from common.search_plan import CaseType
from common.states import AgentCaseState, is_final
from data_plane.seed.load_seed import (
    SEED_DIR,
    SUPPLEMENT_PATH,
    TRUST_FILE,
    TRUST_PATH,
    rule_versions,
    seed_dir_from_env,
)
from data_plane.stores.directory_store import get_gold_record
from data_plane.stores.report_store import open_report_store

__all__ = [
    "CaseRequest",
    "PinnedVersionChanged",
    "RunConfigError",
    "RunSettings",
    "build_adapters",
    "main",
    "run_case",
]

_REPRESENTATION_VAR = "PANDA_REPRESENTATION"
_VERSION_KEYS = ("gold_version", "trust_matrix_version", "supplement_version")
_CASE_ID_HEX_BYTES = 6  # 12 hex characters
_WEB_SOURCES = frozenset({SourceId.PROVIDER_WEBSITE, SourceId.GOOGLE_SEARCH})


def new_case_id() -> str:
    """'case-' plus 12 random hex characters (the command and the case opener)."""
    return f"case-{secrets.token_hex(_CASE_ID_HEX_BYTES)}"


class RunConfigError(ValueError):
    """A required run setting is missing."""


class PinnedVersionChanged(Exception):
    """A started case pinned versions that are no longer current, so it can't be resumed."""


class CaseRequest(BaseModel):
    """Which case to run."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    npi: Npi
    case_id: NonEmptyStr
    case_type: CaseType = CaseType.TARGETED


class RunSettings(BaseModel):
    """Settings for running a case."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    representation: NonEmptyStr

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read PANDA_REPRESENTATION. Refuses it when missing or empty."""
        representation = environ.get(_REPRESENTATION_VAR, "")
        if not representation:
            raise RunConfigError(f"set {_REPRESENTATION_VAR} (the directory view name, e.g. HPHC)")
        return cls(representation=representation)


def _check_resumable(saved: CaseState, request: CaseRequest, current: dict[str, str]) -> None:
    """A started case may resume only for the same NPI and the same pinned versions."""
    if saved.npi != request.npi:
        raise ValueError("this case id belongs to a different npi")
    changed = [key for key in _VERSION_KEYS if getattr(saved, key) != current[key]]
    if changed:
        raise PinnedVersionChanged(
            f"case {saved.case_id}: pinned versions changed since it started: {changed}"
        )


async def run_case(
    request: CaseRequest,
    *,
    saver: BaseCheckpointSaver[Any],
    store: CaseStore,
    representation: str,
    enabled_sources: frozenset[SourceId],
    adapters: Mapping[SourceId, SourceAdapter],
    concurrency: int = DEFAULT_CONCURRENCY,
    seed_dir: Path = SEED_DIR,
    trust_path: Path = TRUST_PATH,
    supplement_path: Path = SUPPLEMENT_PATH,
    tracer: LangChainTracer | None = None,
    policy: ConfidencePolicy | None = None,
) -> CaseState:
    """Run, resume or return one case. The caller opens and closes saver, store and tracer.

    Every graph call (new case or resume) is traced with `case_run_config`; a
    finished case returned as saved runs nothing, so it makes no trace.
    All seven steps are real (spec 05 D-5): plan, collect, validate, score,
    route, write ledger, outreach. `policy` None loads the committed policy file.
    """
    gold = get_gold_record(request.npi, seed_dir)
    policy = policy or load_policy()
    steps: dict[NodeName, Step] = {
        NodeName.PLAN_EVIDENCE: make_plan_step(enabled_sources, trust_path, supplement_path, gold),
        NodeName.COLLECT_EVIDENCE: make_collect_step(adapters, concurrency),
        NodeName.VALIDATE: make_validate_step(gold, representation),
        NodeName.SCORE: make_score_step(trust_path, supplement_path, policy),
        NodeName.ROUTE: make_route_step(policy),
        NodeName.WRITE_LEDGER: make_ledger_step(store),
        NodeName.OUTREACH: make_outreach_step(store),
    }
    version = policy.policy_version
    graph = build_case_graph(steps).compile(checkpointer=saver)
    config: Any = {"configurable": {"thread_id": request.case_id}}
    current = {"gold_version": gold.gold_version, **rule_versions(trust_path, supplement_path)}

    snapshot = await graph.aget_state(config)
    if snapshot.values:
        saved = CaseState.model_validate(snapshot.values)
        if is_final(saved.status):
            return saved
        _check_resumable(saved, request, current)
        result = await graph.ainvoke(None, _traced(config, saved, representation, tracer, version))
    else:
        start = CaseState(
            case_id=request.case_id,
            npi=request.npi,
            case_type=request.case_type,
            gold_version=current["gold_version"],
            trust_matrix_version=current["trust_matrix_version"],
            supplement_version=current["supplement_version"],
        )
        result = await graph.ainvoke(start, _traced(config, start, representation, tracer, version))
    return CaseState.model_validate(result)


async def read_case_status(saver: BaseCheckpointSaver[Any], case_id: str) -> AgentCaseState | None:
    """The status in the case's last checkpoint, or None when there is none (spec 07 A4)."""
    saved = await saver.aget_tuple({"configurable": {"thread_id": case_id}})
    if saved is None:
        return None
    value = saved.checkpoint["channel_values"].get("status")
    # Postgres gives the status back as plain text; a new thread may not hold one yet.
    return AgentCaseState.CREATED if value is None else AgentCaseState(value)


def build_adapters(
    enabled_sources: frozenset[SourceId],
    seed_dir: Path,
    nppes: NppesSettings,
    web: WebSettings | None = None,
) -> dict[SourceId, SourceAdapter]:
    """One adapter per enabled source. Web sources need their settings."""
    web_sources = sorted(s.value for s in enabled_sources & _WEB_SOURCES)
    if web_sources and web is None:
        raise ValueError(f"enabled web sources need web settings: {web_sources}")
    adapters: dict[SourceId, SourceAdapter] = {}
    if SourceId.CAQH in enabled_sources:
        adapters[SourceId.CAQH] = CaqhAdapter(seed_dir)
    if SourceId.NPPES in enabled_sources:
        adapters[SourceId.NPPES] = NppesAdapter(nppes.base_url, nppes.cache_dir)
    if web is not None and web_sources:
        adapters.update(_web_adapters(enabled_sources, web))
    return adapters


def _web_adapters(
    enabled_sources: frozenset[SourceId], web: WebSettings
) -> dict[SourceId, SourceAdapter]:
    """The enabled web adapters, sharing one Gemini extractor."""
    extractor = GeminiExtractor(web.extract.api_key, web.extract.model, web.extract.max_chars)
    classes: tuple[type[FirecrawlWebAdapter | WebSearchAdapter], ...] = (
        FirecrawlWebAdapter,
        WebSearchAdapter,
    )
    return {
        adapter.source_id: adapter(
            web.firecrawl_api_key,
            web.cache_dir,
            extractor,
            cache_days=web.cache_days,
            max_chars=web.extract.max_chars,
        )
        for adapter in classes
        if adapter.source_id in enabled_sources
    }


async def _close_adapters(adapters: Mapping[SourceId, SourceAdapter]) -> None:
    for adapter in adapters.values():
        if isinstance(adapter, NppesAdapter | WebAdapter):
            await adapter.aclose()


def _traced(
    config: Any,
    state: CaseState,
    representation: str,
    tracer: LangChainTracer | None,
    policy_version: str,
) -> Any:
    """The thread config plus the case's run name, tags, metadata and tracer."""
    return {**case_run_config(state, representation, tracer, policy_version), **config}


def _summary(state: CaseState) -> str:
    """One short summary. The NPI shows only its last four digits."""
    report = state.report
    score = state.case_score
    return "\n".join(
        [
            f"case:    {state.case_id}",
            f"npi:     ...{state.npi[-4:]}",
            f"status:  {state.status}",
            f"route:   {state.route}",
            f"score:   {score.score if score else None}",
            f"coverage: {score.coverage if score else None}",
            f"report:  {report.report_id if report else None}",
            f"entries: {len(report.validations) if report else 0}",
        ]
    )


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run one provider's case through the graph.")
    parser.add_argument("--npi", required=True, help="the provider's 10-digit NPI")
    parser.add_argument("--case-id", help="continue this case; a new id is made if left out")
    parser.add_argument(
        "--case-type", choices=[t.value for t in CaseType], default=CaseType.TARGETED.value
    )
    seed_dir = seed_dir_from_env()
    parser.add_argument("--seed-dir", type=Path, default=seed_dir, help="tests and trials only")
    parser.add_argument(
        "--trust-path", type=Path, default=seed_dir / TRUST_FILE, help="tests/trials only"
    )
    parser.add_argument(
        "--supplement-path", type=Path, default=SUPPLEMENT_PATH, help="tests/trials only"
    )
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    open_saver: Callable[[], AbstractAsyncContextManager[BaseCheckpointSaver[Any]]] = (
        open_checkpointer
    ),
    open_store: Callable[[], AbstractAsyncContextManager[CaseStore]] = open_report_store,
) -> int:
    """The command. Prints a summary and returns 0, or prints one error line and returns 1."""
    args = _parse(argv)
    tracer: LangChainTracer | None = None
    try:
        tracer = make_tracer(TraceSettings.from_env())  # before anything is opened
        policy = load_policy()
        settings = RunSettings.from_env()
        planner = PlannerSettings.from_env()
        collect = CollectSettings.from_env()
        nppes = NppesSettings.from_env()
        web = WebSettings.from_env() if planner.enabled_sources & _WEB_SOURCES else None
        request = CaseRequest(
            npi=args.npi,
            case_id=args.case_id or new_case_id(),
            case_type=CaseType(args.case_type),
        )

        async def run() -> CaseState:
            adapters = build_adapters(planner.enabled_sources, args.seed_dir, nppes, web)
            try:
                async with open_saver() as saver, open_store() as store:
                    return await run_case(
                        request,
                        saver=saver,
                        store=store,
                        representation=settings.representation,
                        enabled_sources=planner.enabled_sources,
                        adapters=adapters,
                        concurrency=collect.concurrency,
                        seed_dir=args.seed_dir,
                        trust_path=args.trust_path,
                        supplement_path=args.supplement_path,
                        tracer=tracer,
                        policy=policy,
                    )
            finally:
                await _close_adapters(adapters)

        state = run_async(run())
    except Exception as exc:  # noqa: BLE001 - spec C4: any error becomes one "error:" line
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        flush_tracer(tracer)
    print(_summary(state))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

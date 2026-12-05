"""Everything needed to run cases, opened once (spec 07-infra Part C, C1).

`open_runtime` reads every setting first, so a missing one is reported before
anything is opened, then opens the checkpointer and the report store and gives
a `Runtime`. The run_case command and the dispatcher both use it.

Adapters are built new for every case: the web adapters remember each case's
page read, which would grow for ever in a long-running process and give a
retried case its old failed read back.
"""

import asyncio
import os
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from langchain_core.tracers.langchain import LangChainTracer
from langgraph.checkpoint.base import BaseCheckpointSaver

from agent_plane.evs.adapters.base import SourceAdapter
from agent_plane.evs.adapters.nppes import NppesSettings
from agent_plane.evs.adapters.web_common import WebSettings
from agent_plane.graph.checkpointer import CheckpointSettings, open_checkpointer
from agent_plane.graph.eva.eva_planner import PlannerSettings
from agent_plane.graph.eva.evidence_agent import CollectSettings
from agent_plane.graph.run_case_graph import (
    CaseRequest,
    RunSettings,
    build_adapters,
    close_adapters,
    read_case_status,
    run_case,
    uses_web,
)
from agent_plane.graph.scoring.acl_engine import ConfidencePolicy, load_policy
from agent_plane.graph.state import CaseState
from agent_plane.graph.tracing import TraceSettings, flush_tracer, make_tracer
from agent_plane.ledger.ledger_writer import CaseStore
from data_plane.seed.load_seed import (
    SUPPLEMENT_PATH,
    TRUST_FILE,
    rule_versions,
    seed_dir_from_env,
)
from data_plane.stores.directory_store import get_gold_record
from data_plane.stores.report_store import ReportStoreSettings, open_report_store

__all__ = ["AdapterFactory", "Runtime", "open_runtime"]

AdapterFactory = Callable[..., dict[Any, SourceAdapter]]
OpenSaver = Callable[[], AbstractAsyncContextManager[BaseCheckpointSaver[Any]]]
OpenStore = Callable[[], AbstractAsyncContextManager[CaseStore]]


@dataclass(frozen=True)
class _Setup:
    """The settings and files a runtime runs cases with."""

    run: RunSettings
    planner: PlannerSettings
    collect: CollectSettings
    nppes: NppesSettings
    web: WebSettings | None
    policy: ConfidencePolicy
    seed_dir: Path
    trust_path: Path
    supplement_path: Path
    adapter_factory: AdapterFactory


class Runtime:
    """Runs cases on an open checkpointer and report store."""

    def __init__(
        self,
        setup: _Setup,
        saver: BaseCheckpointSaver[Any],
        store: CaseStore,
        tracer: LangChainTracer | None,
    ) -> None:
        self._setup = setup
        self._saver = saver
        self._store = store
        self._tracer = tracer

    async def run(self, request: CaseRequest) -> CaseState:
        """Run, resume or return one case, with adapters of its own."""
        setup = self._setup
        adapters = setup.adapter_factory(
            setup.planner.enabled_sources, setup.seed_dir, setup.nppes, setup.web
        )
        try:
            return await run_case(
                request,
                saver=self._saver,
                store=self._store,
                representation=setup.run.representation,
                enabled_sources=setup.planner.enabled_sources,
                adapters=adapters,
                concurrency=setup.collect.concurrency,
                seed_dir=setup.seed_dir,
                trust_path=setup.trust_path,
                supplement_path=setup.supplement_path,
                tracer=self._tracer,
                policy=setup.policy,
            )
        finally:
            await close_adapters(adapters)

    async def has_run(self, case_id: str) -> bool:
        """True once the case has a checkpoint."""
        return await read_case_status(self._saver, case_id) is not None

    async def current_versions(self, npi: str) -> dict[str, str]:
        """The Gold and rule versions a case opened now would pin."""

        def read() -> dict[str, str]:
            gold = get_gold_record(npi, self._setup.seed_dir)
            rules = rule_versions(self._setup.trust_path, self._setup.supplement_path)
            return {"gold_version": gold.gold_version, **rules}

        return await asyncio.to_thread(read)


@asynccontextmanager
async def open_runtime(
    environ: Mapping[str, str] = os.environ,
    *,
    open_saver: OpenSaver | None = None,
    open_store: OpenStore | None = None,
    seed_dir: Path | None = None,
    trust_path: Path | None = None,
    supplement_path: Path = SUPPLEMENT_PATH,
    adapter_factory: AdapterFactory = build_adapters,
) -> AsyncGenerator[Runtime]:
    """A runtime from the settings in `environ`; everything is closed on exit."""
    tracer = make_tracer(TraceSettings.from_env(environ))  # before anything is opened
    try:
        policy = load_policy()
        run = RunSettings.from_env(environ)
        planner = PlannerSettings.from_env(environ)
        seed = seed_dir or seed_dir_from_env(environ)
        setup = _Setup(
            run=run,
            planner=planner,
            collect=CollectSettings.from_env(environ),
            nppes=NppesSettings.from_env(environ),
            web=WebSettings.from_env(environ) if uses_web(planner.enabled_sources) else None,
            policy=policy,
            seed_dir=seed,
            trust_path=trust_path or seed / TRUST_FILE,
            supplement_path=supplement_path,
            adapter_factory=adapter_factory,
        )

        def saver_from_env() -> AbstractAsyncContextManager[BaseCheckpointSaver[Any]]:
            return open_checkpointer(CheckpointSettings.from_env(environ))

        def store_from_env() -> AbstractAsyncContextManager[CaseStore]:
            return open_report_store(ReportStoreSettings.from_env(environ))

        async with (
            (open_saver or saver_from_env)() as saver,
            (open_store or store_from_env)() as store,
        ):
            yield Runtime(setup, saver, store, tracer)
    finally:
        flush_tracer(tracer)

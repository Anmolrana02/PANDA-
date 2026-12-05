"""LangSmith tracing: one trace per case, with provider data and error text hidden (spec 02e).

`make_tracer` builds its own LangSmith client with inputs and outputs always
hidden, whatever `.env` says, and an anonymizer that keeps only an error's
type. Our metadata (case id, the three pinned versions, code version, case
type, the NPI's last four digits, representation) is what a trace shows.
Never put a full NPI, a name, an address, a Gold value or a CSV row here.
"""

import logging
import os
import re
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Self

from langchain_core.runnables import RunnableLambda
from langchain_core.tracers.langchain import LangChainTracer
from langsmith import Client
from pydantic import BaseModel, ConfigDict, SecretStr

from agent_plane.graph.state import CaseState
from common.evidence import NonEmptyStr

__all__ = [
    "TraceConfigError",
    "TraceSettings",
    "case_run_config",
    "code_version",
    "flush_tracer",
    "hide_error_message",
    "make_tracer",
    "record_numbers",
]

logger = logging.getLogger(__name__)

DEFAULT_PROJECT = "panda"
TRACE_TAGS = ("panda",)
_REPO_PYPROJECT = Path(__file__).parents[2] / "pyproject.toml"
_ERROR_NAME = re.compile(r"[A-Za-z0-9_.]+")
_TRACING_VAR = "LANGSMITH_TRACING"
_KEY_VAR = "LANGSMITH_API_KEY"


class TraceConfigError(ValueError):
    """The tracing settings are wrong. Never contains the API key."""


class TraceSettings(BaseModel):
    """LangSmith settings. The API key is a SecretStr."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    enabled: bool
    api_key: SecretStr | None = None
    project: NonEmptyStr = DEFAULT_PROJECT
    endpoint: str | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] = os.environ) -> Self:
        """Read the LANGSMITH_* settings. Tracing on without an API key is refused."""
        raw = environ.get(_TRACING_VAR)
        if raw not in (None, "true", "false"):
            raise TraceConfigError(f"{_TRACING_VAR} must be true or false")
        enabled = raw == "true"
        key = environ.get(_KEY_VAR) or None
        if enabled and key is None:
            raise TraceConfigError(f"set {_KEY_VAR} or {_TRACING_VAR}=false")
        return cls(
            enabled=enabled,
            api_key=SecretStr(key) if key is not None else None,
            project=environ.get("LANGSMITH_PROJECT") or DEFAULT_PROJECT,
            endpoint=environ.get("LANGSMITH_ENDPOINT") or None,
        )


def hide_error_message(data: dict[str, Any]) -> dict[str, Any]:
    """The client anonymizer: an error keeps only its type; anything else is unchanged."""
    if set(data) != {"error"}:
        return data
    match = _ERROR_NAME.match(str(data["error"]))
    name = match.group(0) if match else "Error"
    return {"error": f"{name}: message hidden"}


def make_tracer(settings: TraceSettings) -> LangChainTracer | None:
    """A tracer on our own client, with hiding forced on. None when tracing is off."""
    if not settings.enabled:
        return None
    client = Client(
        api_url=settings.endpoint,
        api_key=settings.api_key.get_secret_value() if settings.api_key else None,
        hide_inputs=True,
        hide_outputs=True,
        anonymizer=hide_error_message,
    )
    return LangChainTracer(client=client, project_name=settings.project)


def code_version(pyproject_path: Path = _REPO_PYPROJECT) -> str:
    """[project].version from pyproject.toml (the project is not an installed package)."""
    try:
        with pyproject_path.open("rb") as handle:
            version = tomllib.load(handle)["project"]["version"]
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        raise TraceConfigError(f"no [project].version in {pyproject_path}") from None
    return str(version)


def case_run_config(
    state: CaseState,
    representation: str,
    tracer: LangChainTracer | None,
    policy_version: str | None = None,
) -> dict[str, Any]:
    """Run name, tags, metadata and callbacks for one case. run_case adds the thread id.

    `policy_version` (spec 05 D-6) is added to the metadata only when given.
    """
    config: dict[str, Any] = {
        "run_name": f"case-{state.case_id}",
        "tags": list(TRACE_TAGS),
        "metadata": {
            "case_id": state.case_id,
            "gold_version": state.gold_version,
            "trust_matrix_version": state.trust_matrix_version,
            "supplement_version": state.supplement_version,
            "code_version": code_version(),
            "case_type": str(state.case_type),
            "npi_last4": state.npi[-4:],
            "representation": representation,
        },
    }
    if policy_version is not None:
        config["metadata"]["policy_version"] = policy_version
    if tracer is not None:
        config["callbacks"] = [tracer]
    return config


async def record_numbers(name: str, numbers: Mapping[str, int]) -> None:
    """Add a child run to the current trace that holds only these counts, as metadata."""

    async def nothing(_: None) -> None:
        return None

    await RunnableLambda(nothing, name=name).ainvoke(None, {"metadata": dict(numbers)})


def flush_tracer(tracer: LangChainTracer | None) -> None:
    """Wait until the tracer's uploads are done. A failure is only logged."""
    if tracer is None:
        return
    try:
        tracer.wait_for_futures()
        tracer.client.flush()
    except Exception as exc:  # noqa: BLE001 - spec 02e rule T6: flushing never fails the run
        logger.warning("LangSmith flush failed: %s", type(exc).__name__)

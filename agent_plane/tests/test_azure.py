"""Text checks of the Azure deploy files (spec 07-infra Part E). Nothing talks to Azure.

CI also builds main.bicep; these hold the rules that a build would not catch.
"""

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
AZURE = ROOT / "infra" / "azure"
SECRETS = (
    "AZ_PG_ADMIN_PASSWORD",
    "CASE_OPENER_API_KEY",
    "GEMINI_API_KEY",
    "FIRECRAWL_API_KEY",
    "LANGSMITH_API_KEY",
)
SETTINGS = (
    "AZ_LOCATION",
    "AZ_RESOURCE_GROUP",
    "AZ_PREFIX",
    "AZ_BUDGET_EMAIL",
    "AZ_BUDGET_AMOUNT",
    "AZ_BUDGET_START",
    "AZ_AGENT_MIN_REPLICAS",
    "PANDA_REPRESENTATION",
    "PANDA_ENABLED_SOURCES",
    "GEMINI_MODEL",
    "LANGSMITH_TRACING",
    "LANGSMITH_PROJECT",
    *SECRETS,
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _example() -> dict[str, str]:
    lines = _read(AZURE / "azure.env.example").splitlines()
    pairs = [line.split("=", 1) for line in lines if line and not line.startswith("#")]
    return {name: value for name, value in pairs}


def test_the_real_settings_file_is_kept_out_of_git_docker_and_claude() -> None:
    assert "infra/azure/azure.env" in _read(ROOT / ".gitignore").splitlines()
    assert "**/*.env" in _read(ROOT / ".dockerignore").splitlines()
    permissions = json.loads(_read(ROOT / ".claude" / "settings.json"))["permissions"]
    assert "Read(./infra/azure/azure.env)" in permissions["deny"]


def test_the_example_lists_every_setting_and_no_secret_value() -> None:
    example = _example()

    assert set(example) == set(SETTINGS)
    assert [name for name in SECRETS if example[name]] == []
    assert example["AZ_BUDGET_EMAIL"] == ""


@pytest.mark.parametrize("name", SETTINGS)
def test_both_scripts_read_the_setting(name: str) -> None:
    assert name in _read(AZURE / "deploy.ps1")
    assert name in _read(AZURE / "deploy.sh")


def test_secrets_are_secure_parameters_read_from_the_environment() -> None:
    bicep = _read(AZURE / "main.bicep")
    params = _read(AZURE / "main.bicepparam")
    for name in (
        "pgAdminPassword",
        "caseOpenerApiKey",
        "geminiApiKey",
        "firecrawlApiKey",
        "langsmithApiKey",
    ):
        assert re.search(rf"@secure\(\)\s*\n\s*param {name} ", bicep), name
    for name in SECRETS:
        assert f"readEnvironmentVariable('{name}'" in params, name
    outputs = [line for line in bicep.splitlines() if line.startswith("output ")]
    assert not [line for line in outputs if re.search("key|password", line, re.IGNORECASE)]


def test_e1_the_agent_has_no_public_address() -> None:
    bicep = _read(AZURE / "main.bicep")

    assert bicep.count("external: false") == 1
    assert "external: true" not in bicep
    assert "targetPort: 8100" in bicep


def test_e1_sizes_database_and_budget() -> None:
    bicep = _read(AZURE / "main.bicep")

    for text in (
        "dailyQuotaGb: json('0.1')",
        "Standard_B1ms",
        "storageSizeGB: 32",
        "'panda_checkpoints'",
        "accessMode: 'ReadOnly'",
        "cpu: json('0.5')",
        "memory: '1Gi'",
        "maxReplicas: 1",
        "threshold: 50",
        "threshold: 80",
        "threshold: 100",
    ):
        assert text in bicep, text


def test_trace_inputs_and_outputs_are_always_hidden() -> None:
    bicep = _read(AZURE / "main.bicep")

    for name in ("LANGSMITH_HIDE_INPUTS", "LANGSMITH_HIDE_OUTPUTS"):
        assert re.search(rf"name: '{name}', value: 'true'", bicep), name


def test_the_reports_table_is_made_from_the_shared_sql_file() -> None:
    bicep = _read(AZURE / "main.bicep")

    assert "loadTextContent('../../data_plane/stores/sql/validation_reports.sql')" in bicep
    sql = _read(ROOT / "data_plane" / "stores" / "sql" / "validation_reports.sql")
    assert "$(" not in sql  # Container Apps would replace it in an env value


@pytest.mark.parametrize("script", ["deploy.ps1", "deploy.sh"])
def test_e2_only_the_three_files_the_agent_needs_are_uploaded(script: str) -> None:
    named = set(re.findall(r"[A-Za-z_]+\.csv", _read(AZURE / script)))

    assert named == {"gold_.csv", "caqh_.csv", "trust.csv"}
    assert "upload-batch" not in _read(AZURE / script)


@pytest.mark.parametrize("script", ["down.ps1", "down.sh"])
def test_e3_taking_down_asks_for_the_group_name(script: str) -> None:
    text = _read(AZURE / script)

    assert "Type the resource group name" in text
    assert text.index("Type the resource group name") < text.index("group delete")

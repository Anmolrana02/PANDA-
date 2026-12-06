"""Text checks of the Docker files (spec 07-infra Part D). No Docker needed.

CI builds the image and looks inside it; these catch the mistake earlier.
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]


def _lines(path: str) -> list[str]:
    text = (ROOT / path).read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if not line.strip().startswith("#")]


@pytest.mark.parametrize(
    "pattern",
    [
        "data_plane/seed/*.csv",
        ".env*",
        "**/.env*",
        ".git",
        ".venv",
        ".cache",
        "**/node_modules",
        "**/tests",
    ],
)
def test_d7_dockerignore_keeps_it_out_of_the_image(pattern: str) -> None:
    assert pattern in _lines(".dockerignore")


def test_d7_nothing_is_put_back_into_the_build() -> None:
    assert [line for line in _lines(".dockerignore") if line.startswith("!")] == []


def test_d1_the_agent_image() -> None:
    lines = _lines("infra/docker/agent.Dockerfile")
    text = "\n".join(lines)

    assert "FROM python:3.12-slim" in text
    assert "uv sync --frozen --no-dev" in text
    assert "PANDA_SEED_DIR=/data/seed" in text
    assert "EXPOSE 8100" in lines
    assert "HEALTHCHECK" in text and "/health" in text
    assert '"agent_plane.case_opener", "--host", "0.0.0.0"' in text
    users = [line.split()[1] for line in lines if line.startswith("USER ")]
    assert users and users[-1] not in ("root", "0")


def test_d1_the_agent_image_copies_only_named_folders() -> None:
    copies = [
        line
        for line in _lines("infra/docker/agent.Dockerfile")
        if line.startswith("COPY ") and "--from=" not in line
    ]
    sources = {word for line in copies for word in line.split()[1:-1] if not word.startswith("--")}

    assert sources == {"pyproject.toml", "uv.lock", "agent_plane", "common", "data_plane"}


def _service(name: str) -> str:
    """The lines of one service in docker-compose.yml."""
    lines = (ROOT / "docker-compose.yml").read_text(encoding="utf-8").splitlines()
    start = lines.index(f"  {name}:")
    block: list[str] = []
    for line in lines[start + 1 :]:
        if line and not line.startswith("    ") and not line.lstrip().startswith("#"):
            break
        block.append(line.strip())
    return "\n".join(block)


def test_d5_the_agent_service() -> None:
    agent = _service("agent")

    assert 'profiles: ["app"]' in agent
    assert '"127.0.0.1:8100:8100"' in agent
    assert "./data_plane/seed:/data/seed:ro" in agent
    assert "@postgres:5432/panda\n" in agent + "\n"
    assert "@postgres:5432/panda_checkpoints" in agent
    assert "required: false" in agent  # `docker compose up -d` works without a .env
    assert "condition: service_healthy" in agent
    assert "stop_grace_period: 45s" in agent


@pytest.mark.parametrize("name", ["postgres", "neo4j"])
def test_d5_the_databases_start_without_the_profile(name: str) -> None:
    assert "profiles:" not in _service(name)


# --- spec 09 step 10: the portal API and the review screen images ---


def test_d2_the_api_image() -> None:
    lines = _lines("infra/docker/api.Dockerfile")
    text = "\n".join(lines)

    assert "FROM python:3.12-slim" in text
    assert "uv sync --frozen --no-dev" in text
    assert "PANDA_SEED_DIR=/data/seed" in text
    assert "EXPOSE 8000" in lines
    assert "HEALTHCHECK" in text and "/api/v1/health" in text
    start = text.index("alembic -c portal_plane/api/alembic.ini upgrade head")
    assert start < text.index("portal_plane.api --host 0.0.0.0")
    users = [line.split()[1] for line in lines if line.startswith("USER ")]
    assert users and users[-1] not in ("root", "0")


def test_d2_the_api_image_copies_only_named_folders() -> None:
    copies = [
        line
        for line in _lines("infra/docker/api.Dockerfile")
        if line.startswith("COPY ") and "--from=" not in line
    ]
    sources = {word for line in copies for word in line.split()[1:-1] if not word.startswith("--")}

    assert sources == {"pyproject.toml", "uv.lock", "portal_plane", "common", "data_plane"}


def test_d3_the_web_image() -> None:
    lines = _lines("infra/docker/web.Dockerfile")
    text = "\n".join(lines)

    froms = [line for line in lines if line.startswith("FROM ")]
    assert len(froms) == 2
    assert all("node:22-alpine" in line for line in froms)
    assert "npm ci" in text
    assert "npm run build" in text
    assert ".next/standalone" in text
    assert "EXPOSE 3000" in lines
    assert "server.js" in text
    assert "PANDA_API_URL=" not in text  # read at run time, never baked in
    users = [line.split()[1] for line in lines if line.startswith("USER ")]
    assert users and users[-1] not in ("root", "0")


def test_d5_the_api_service() -> None:
    api = _service("api")

    assert 'profiles: ["app"]' in api
    assert '"127.0.0.1:8000:8000"' in api
    assert "@postgres:5432/panda\n" in api + "\n"
    assert "CASE_OPENER_URL: http://agent:8100" in api
    assert "./data_plane/seed:/data/seed:ro" in api
    assert "required: false" in api
    assert "condition: service_healthy" in api


def test_d5_the_web_service() -> None:
    web = _service("web")

    assert 'profiles: ["app"]' in web
    assert '"127.0.0.1:3000:3000"' in web
    assert "PANDA_API_URL: http://api:8000" in web
    assert "- api" in web


def test_d6_images_workflow_builds_all_three() -> None:
    text = (ROOT / ".github" / "workflows" / "images.yml").read_text(encoding="utf-8")

    assert "name: [agent, api, web]" in text
    assert "ghcr.io/anmolrana02/panda-${{ matrix.name }}" in text
    assert "infra/docker/${{ matrix.name }}.Dockerfile" in text

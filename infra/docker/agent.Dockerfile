# Image for the agent: case opener, dispatcher and graph (spec 07-infra D1).
# Build from the repo root:
#   docker build -f infra/docker/agent.Dockerfile -t panda-agent .
# The client CSVs are never in the image: mount them read-only on /data/seed.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PANDA_SEED_DIR=/data/seed

WORKDIR /app

# Dependencies first, so a code change does not install them again.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --compile-bytecode --no-cache

COPY agent_plane agent_plane
COPY common common
COPY data_plane data_plane

# The code stays read-only; only the cache folder can be written.
RUN useradd --uid 10001 --create-home panda \
    && mkdir -p /app/.cache \
    && chown panda /app/.cache
USER panda

EXPOSE 8100

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/health', timeout=4)"]

CMD ["/app/.venv/bin/python", "-m", "agent_plane.case_opener", "--host", "0.0.0.0"]

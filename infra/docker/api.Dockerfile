# Image for the portal API (spec 07-infra D2, spec 09 step 10).
# Build from the repo root:
#   docker build -f infra/docker/api.Dockerfile -t panda-api .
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

# data_plane: the migration reads stores/sql/validation_reports.sql and Gold is
# read with seed/load_seed.py (.dockerignore keeps every CSV out).
COPY portal_plane portal_plane
COPY common common
COPY data_plane data_plane

# The code stays read-only.
RUN useradd --uid 10001 --create-home panda
USER panda

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)"]

# One replica, so running the migrations at start cannot race (spec 07 D2).
CMD ["/bin/sh", "-c", "/app/.venv/bin/alembic -c portal_plane/api/alembic.ini upgrade head && exec /app/.venv/bin/python -m portal_plane.api --host 0.0.0.0"]

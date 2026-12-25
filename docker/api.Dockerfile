# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.13.1@sha256:4a1f3666816dafadd20ceb71eac9a7d56d7ef30279f7d64048519ab901ada336 AS uv

FROM python:3.12-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-default-groups --no-install-project
COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-default-groups --no-editable

# The embedding model, so that a running container never has to download anything.
FROM build AS model
RUN .venv/bin/python -c "from pathlib import Path; from censei.retrieval.embeddings import Embedder; Embedder(Path('data/models')).query('x')"

FROM python:3.12-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
RUN useradd --create-home --uid 10001 censei
WORKDIR /app
COPY --from=build /app/.venv ./.venv
COPY pyproject.toml ./
COPY migrations ./migrations
COPY --from=model /app/data/models ./data/models
COPY data ./data
COPY skills ./skills
RUN install -d -o censei -g censei workspace
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
EXPOSE 8000
USER censei
CMD ["uvicorn", "--factory", "censei.api.app:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-graceful-shutdown", "10"]

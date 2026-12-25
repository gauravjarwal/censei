# syntax=docker/dockerfile:1
FROM ghcr.io/astral-sh/uv:0.13.1@sha256:4a1f3666816dafadd20ceb71eac9a7d56d7ef30279f7d64048519ab901ada336 AS uv

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
COPY --from=uv /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --only-group ui --no-install-project

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN useradd --create-home --uid 10001 censei
WORKDIR /app
COPY --from=build /app/.venv ./.venv
# Only the types it shares with the API. No database, model or agent code.
COPY src/censei/__init__.py src/censei/contracts.py ./censei/
COPY src/censei/api/__init__.py src/censei/api/schemas.py ./censei/api/
COPY .streamlit ./.streamlit
COPY ui ./ui
ENV PATH=/app/.venv/bin:$PATH PYTHONPATH=/app PYTHONUNBUFFERED=1
EXPOSE 8501
USER censei
CMD ["streamlit", "run", "ui/app.py", "--server.address", "0.0.0.0"]

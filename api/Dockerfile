# The API image for Cloud Run. Build from the repository root, which holds the shared catalog:
#   docker build -f api/Dockerfile -t ritis-api .
#
# Base images by digest: the same bytes on every build until a digest is moved. Each is written
# out in a FROM line, the only place Dependabot reads one, and the two Python ones move together.
FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build
COPY --from=uv /uv /bin/uv
WORKDIR /app
# The interpreter of the image, bytecode compiled at build time, the package copied in whole.
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY api/pyproject.toml api/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY api/src ./src
COPY api/README.md ./
RUN uv sync --locked --no-dev --no-editable

FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin api
COPY --from=build /app/.venv /app/.venv
COPY shared/catalog.json /app/shared/catalog.json
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    RITIS_CATALOG_PATH=/app/shared/catalog.json
USER api
# Cloud Run sets PORT, and logs every request itself: no access log of uvicorn's.
CMD ["sh", "-c", "exec uvicorn ritis_api.main:build_app --factory --no-access-log --host 0.0.0.0 --port ${PORT:-8080}"]

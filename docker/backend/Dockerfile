# check=skip=CopyIgnoredFile
# (That check does not understand the allow-list in Dockerfile.dockerignore.)

# One image for the API, the annotation worker and the migrate step, chosen by command.
# Build from the repo root: docker build -f docker/backend/Dockerfile .

FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

# Both stages use this Python, so the interpreter the venv links to exists at runtime.
FROM python:3.12.16-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS python

FROM python AS dependencies
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/
# HNSWLIB_NO_NATIVE: hnswlib is otherwise compiled for the build machine's exact CPU and can crash on others.
ENV HNSWLIB_NO_NATIVE=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
COPY backend/packages/core/pyproject.toml packages/core/
COPY backend/packages/ml/pyproject.toml packages/ml/
COPY backend/packages/nlp/pyproject.toml packages/nlp/
COPY backend/packages/services/pyproject.toml packages/services/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package lang3s-services --group models --no-install-workspace

FROM python
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --create-home lang3s \
    && install -d -o lang3s -g lang3s /filestore
WORKDIR /app
COPY --from=dependencies /app/.venv .venv
COPY backend/ ./
# Adds only our packages, as links to /app/packages, so a code change leaves the large layer above as it is.
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    uv sync --frozen --no-dev --package lang3s-services --group models

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    ROOT_DIR=/filestore \
    HF_HOME=/filestore/huggingface \
    NUMBA_CACHE_DIR=/tmp/numba \
    XDG_CACHE_HOME=/tmp/cache
# Models come from the volume. Without this, startup retries for minutes when there is no network.
ENV HF_HUB_OFFLINE=1
# Keeps transformers from downloading compute code from Hugging Face.
ENV USE_HUB_KERNELS=NO

VOLUME /filestore
# DuckDB spills large queries to .tmp in the working directory, so that must be writable. PYTHONSAFEPATH keeps
# Python from importing code from there.
WORKDIR /filestore
ENV PYTHONSAFEPATH=1
EXPOSE 23000
USER 10001
# As PID 1, the annotation worker would ignore SIGTERM while it loads its libraries.
ENTRYPOINT ["tini", "--"]
CMD ["python", "-m", "lang3s.services.apps.main"]

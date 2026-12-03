# syntax=docker/dockerfile:1.7
# Multi-arch image (linux/amd64, linux/arm64), CPU-only, minimal footprint.
# uv is used only in the builder stage; the runtime image is uv-free.

# ---------------------------------------------------------------------------
# Builder: resolve and install dependencies from the lockfile.
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1

WORKDIR /app

# uv for fast, reproducible installs (pinned, multi-arch).
COPY --from=ghcr.io/astral-sh/uv:0.11.25 /uv /uvx /bin/

# Install dependencies first so this layer is cached independently of code.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# Application code (installed into the venv).
COPY app ./app
RUN uv sync --frozen --no-dev

# ---------------------------------------------------------------------------
# Runtime: copy the pre-built virtualenv, no build tooling included.
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS runtime

# Pull in the latest base-image (Debian) security/bugfix updates at build time.
RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*

# OCI image metadata (overridable at build time, e.g. by CI).
ARG VERSION=0.1.0
ARG REVISION=unknown
ARG CREATED=unknown

LABEL org.opencontainers.image.title="llama-prompt-guard-api" \
      org.opencontainers.image.description="Self-hosted FastAPI microservice for Meta's Llama Prompt Guard 2 (86M) prompt-injection detection." \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.created="${CREATED}" \
      org.opencontainers.image.revision="${REVISION}" \
      org.opencontainers.image.authors="Michael Goller" \
      org.opencontainers.image.vendor="Michael Goller" \
      org.opencontainers.image.url="https://github.com/MiGoller/llama-prompt-guard-api" \
      org.opencontainers.image.source="https://github.com/MiGoller/llama-prompt-guard-api" \
      org.opencontainers.image.documentation="https://github.com/MiGoller/llama-prompt-guard-api/blob/main/README.md" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.base.name="docker.io/library/python:3.12-slim"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/cache/huggingface \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Pre-built virtualenv and application code from the builder.
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/app /app/app

# Non-root runtime user with a writable model cache. The app/venv are
# world-readable, so only the cache directory needs ownership.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /cache/huggingface \
    && chown -R appuser:appuser /cache

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status==200 else 1)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
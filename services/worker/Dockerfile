# syntax=docker/dockerfile:1

FROM ghcr.io/astral-sh/uv:0.11.14 AS uv_bin

FROM python:3.13-slim-bookworm AS builder
COPY --from=uv_bin /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Install only locked worker dependencies first to maximize Docker layer cache hits.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --extra worker

FROM python:3.13-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && apt-get install -y --no-install-recommends \
       tesseract-ocr \
       tesseract-ocr-eng \
       tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/* \
              /usr/local/lib/python3.13/site-packages/pip* \
              /usr/local/lib/python3.13/site-packages/setuptools* \
              /usr/local/lib/python3.13/site-packages/wheel* \
              /usr/local/lib/python3.13/ensurepip \
              /usr/local/bin/pip* \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin appuser

WORKDIR /app

COPY --from=builder --chown=10001:10001 /app/.venv /app/.venv
COPY --chown=10001:10001 services/__init__.py /app/services/__init__.py
COPY --chown=10001:10001 services/shared /app/services/shared
COPY --chown=10001:10001 services/worker /app/services/worker

USER 10001:10001

# Exec-form JSON CMD ensures Python is PID 1 and receives SIGTERM on Spot interruptions.
CMD ["python", "-m", "services.worker.main"]

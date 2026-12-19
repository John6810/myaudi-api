# syntax=docker/dockerfile:1.7

# --- Builder: install deps into a venv we copy across ---
FROM python:3.12-slim AS builder

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

COPY requirements.lock .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --require-hashes --only-binary=:all: -r requirements.lock && pip check

# --- Runtime ---
FROM python:3.12-slim

ENV PATH=/opt/venv/bin:$PATH \
    HOME=/data \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN useradd --uid 1000 --user-group --create-home --home-dir "$HOME" myaudi \
    && chmod 700 "$HOME"

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY audi_connect/ audi_connect/
COPY server.py .
COPY NOTICE.md .

USER 1000
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; \
        sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health',timeout=4).status==200 else 1)" || exit 1

# Override worker defaults from WEB_CONCURRENCY or UVICORN_WORKERS, including envFrom.
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

# Build from the repo root:  docker build -f deploy/Dockerfile -t meridian-ops .
FROM python:3.12-slim AS builder
WORKDIR /build
COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir .

FROM python:3.12-slim
RUN useradd --create-home --uid 10001 meridian
COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY scripts ./scripts
RUN mkdir -p /app/data && chown -R meridian:meridian /app
ENV PATH="/opt/venv/bin:$PATH" PYTHONUNBUFFERED=1 \
    MERIDIAN_DB_PATH=/app/data/meridian.db MERIDIAN_RUNBOOKS_DIR=/app/data/runbooks \
    MERIDIAN_HTTP_HOST=0.0.0.0
USER meridian
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"
# Pass tokens + MERIDIAN_ALLOWED_HOSTS at runtime (see deploy/docker-compose.yml)
CMD ["sh", "-c", "[ -f \"$MERIDIAN_DB_PATH\" ] || python scripts/seed.py; exec meridian --transport remote --host 0.0.0.0 --port 8000"]

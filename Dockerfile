FROM python:3.12-slim

LABEL org.opencontainers.image.title="GRIDMIND" \
      org.opencontainers.image.version="3.0.0" \
      org.opencontainers.image.description="GRIDMIND Edge AI digital twin and five-module distribution grid intelligence platform"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    GRIDMIND_VERSION=3.0.0

WORKDIR /app

# Install uv for deterministic dependency installation; runtime dependencies only.
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /uvx /bin/
COPY pyproject.toml ./
COPY src ./src
COPY configs ./configs
COPY data ./data

RUN uv pip install --system --no-cache .

# Non-root runtime user with writable edge runtime state directory.
RUN useradd --create-home --uid 10001 gridmind \
    && mkdir -p /app/data/runtime \
    && chown -R gridmind:gridmind /app
USER gridmind

EXPOSE 8000 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"

CMD ["uvicorn", "gridmind.edge_runtime.api:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]

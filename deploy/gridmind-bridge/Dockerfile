FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

RUN useradd -m -u 1000 appuser

COPY deploy/gridmind-bridge/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY data/models/ ./data/models/
COPY data/feeders/ ./data/feeders/
COPY configs/ ./configs/
COPY scripts/playground_gridmind_bridge.py ./scripts/playground_gridmind_bridge.py
COPY website/playground/ ./website/playground/

RUN chown -R appuser:appuser /app
USER appuser

ENV PORT=7860 PYTHONUNBUFFERED=1
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/healthz', timeout=3)"
CMD ["sh", "-c", "python scripts/playground_gridmind_bridge.py --host 0.0.0.0 --port ${PORT:-7860}"]

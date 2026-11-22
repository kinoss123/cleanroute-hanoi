# CleanRoute backend: routing engine + API
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NUMBA_CACHE_DIR=/tmp/numba-cache \
    GRAPH_PATH=/app/data/graph.npz

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY cleanroute ./cleanroute
COPY scripts ./scripts
COPY data/osm_checks.json data/demo_synthetic_graph.npz ./data/

RUN useradd --create-home --uid 10001 app && mkdir -p /tmp/numba-cache && chown -R app /app /tmp/numba-cache
USER app

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=4).status == 200 else 1)"

# One worker per container: the forecast cache lives in process memory and the
# compiled search kernel already uses threads. Scale with more containers.
CMD ["uvicorn", "cleanroute.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--timeout-keep-alive", "15"]

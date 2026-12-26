FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DAB_HOME=/data \
    MPLBACKEND=Agg

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY ui ./ui
COPY evals ./evals
RUN pip install --no-cache-dir ".[claude,ui,mcp]"

# Run as an unprivileged user; /data holds the database, charts and traces.
RUN useradd --create-home --uid 10001 dab && mkdir -p /data && chown -R dab /data
USER dab
VOLUME ["/data"]
EXPOSE 8000 8501

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')" || exit 1

CMD ["uvicorn", "dab.api.app:app", "--host", "0.0.0.0", "--port", "8000"]

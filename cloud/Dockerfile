# The scheduled postings refresh (`python -m src.ingest`), run as a Cloud Run
# job. Build from the repo root: see docs/deploy-gcp.md. It holds no personal
# data and no watchlist: boards come from the database.
FROM python:3.14-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
COPY cloud/requirements.txt ./
RUN pip install -r requirements.txt
COPY src/ ./src/
COPY location_aliases.yaml ./
RUN useradd --create-home --uid 1000 appuser && chown -R appuser:appuser /app
USER appuser
CMD ["python", "-m", "src.ingest"]

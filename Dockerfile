FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LOTWALK_DB=/data/lotwalk.db \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app

COPY pyproject.toml README.md ./
COPY lotwalk ./lotwalk

# libatomic is required by Playwright's bundled node before --with-deps runs.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir ".[ui]" \
    && playwright install --with-deps chromium \
    && useradd --create-home --uid 1000 app \
    && mkdir -p /data \
    && chown -R app:app /app /data /ms-playwright

USER app

VOLUME ["/data"]
EXPOSE 8000

CMD ["lotwalk-web", "--host", "0.0.0.0", "--port", "8000"]

FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LOTWALK_DB=/data/lotwalk.db

COPY pyproject.toml README.md ./
COPY lotwalk ./lotwalk

RUN pip install --no-cache-dir -e ".[ui]" \
    && playwright install --with-deps chromium

COPY tests ./tests

VOLUME ["/data"]
EXPOSE 8000

CMD ["lotwalk-web", "--host", "0.0.0.0", "--port", "8000"]

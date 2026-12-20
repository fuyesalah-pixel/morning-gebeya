FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Africa/Addis_Ababa

WORKDIR /app

# postgresql-client provides pg_dump for the backup service.
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .
RUN useradd --create-home --shell /bin/bash botuser \
    && mkdir -p /app/backups \
    && chown -R botuser:botuser /app
USER botuser

EXPOSE 8080

CMD ["python", "-m", "bot"]

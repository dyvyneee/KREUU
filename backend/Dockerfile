FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# System packages: curl for container healthchecks, libpq5 for psycopg/PostgreSQL
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl libpq5 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv/kreuu/backend

# Install Python dependencies first for better layer caching
COPY backend/requirements.txt \
     backend/requirements-auth.txt \
     backend/requirements-worker.txt \
     backend/requirements-integrations.txt \
     ./

RUN pip install --upgrade pip \
    && pip install \
        -r requirements.txt \
        -r requirements-auth.txt \
        -r requirements-worker.txt \
        -r requirements-integrations.txt

# Copy backend and frontend preserving relative layout (../frontend)
COPY backend /srv/kreuu/backend
COPY frontend /srv/kreuu/frontend

RUN chmod +x /srv/kreuu/backend/docker-entrypoint.sh \
    && useradd --create-home --shell /bin/bash kreuu \
    && chown -R kreuu:kreuu /srv/kreuu

USER kreuu

EXPOSE 8000

ENTRYPOINT ["/srv/kreuu/backend/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]

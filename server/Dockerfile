FROM node:22-slim AS management

WORKDIR /src
COPY management/package*.json ./
RUN npm ci
COPY management/ ./
RUN npm run build

FROM python:3.12-slim AS base

WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY server/pyproject.toml ./
COPY server/app ./app
COPY --from=management /src/build ./app/management_dist
COPY server/alembic.ini ./
COPY server/migrations ./migrations
COPY shared/schema ./shared/schema
COPY server/seeds ./seeds
COPY server/overrides ./overrides
COPY THIRD-PARTY-NOTICES.txt LICENSE-MIT LICENSE-APACHE NOTICE ./
COPY LICENSES ./LICENSES
ENV SCHEMA_DIR=/srv/shared/schema
RUN pip install --no-cache-dir .

FROM base AS api
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=127.0.0.1"]

FROM base AS worker
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN apt-get update \
    && apt-get install -y --no-install-recommends libatomic1 \
    && rm -rf /var/lib/apt/lists/*
RUN playwright install --with-deps chromium
CMD ["python", "-m", "app.worker"]

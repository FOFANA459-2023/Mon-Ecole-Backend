# Production image for the Django API, Celery worker and Celery beat (same image, different command).
# Built for linux/arm64 (AWS Graviton) in CI; also runs on amd64 for local development.

# The free DB-IP file that gives the audit log an approximate city for an IP address (updated monthly).
FROM python:3.13-slim AS geoip
ARG SECURITY_UPDATES=manual
COPY scripts/fetch_geoip.py /fetch_geoip.py
RUN echo "Location file: ${SECURITY_UPDATES}" && mkdir -p /geoip && python /fetch_geoip.py /geoip/city.mmdb

FROM python:3.13-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# The API, worker, beat and one-off migration tasks all run production settings unless told otherwise
# (docker-compose.yml switches to config.settings.local for development).
ENV DJANGO_SETTINGS_MODULE=config.settings.production

# Pango/HarfBuzz/fonts are needed by WeasyPrint for report-card and receipt PDFs.
# `upgrade` applies Debian security fixes published after the base image was built (e.g. OpenSSL).
# CI passes today's date: a new value re-runs this step (and the ones after it) instead of reusing a
# cached layer that predates the latest fixes. At most one rebuild a day.
ARG SECURITY_UPDATES=manual
RUN echo "Debian security updates: ${SECURITY_UPDATES}" \
    && apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 \
        fonts-dejavu-core fonts-liberation \
        postgresql-client \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --uid 1000 app
WORKDIR /app

COPY requirements.txt .
# pip is removed afterwards: the app never needs it at runtime and its vendored libraries carry known CVEs.
RUN pip install -r requirements.txt && python -m pip uninstall -y pip

COPY --from=geoip /geoip /usr/share/geoip
ENV GEOIP_PATH=/usr/share/geoip/city.mmdb

COPY --chown=app:app . .
RUN DJANGO_SETTINGS_MODULE=config.settings.base DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput

USER app
EXPOSE 8000

# Migrations run as a separate one-off task during deployment, never on container start.
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "60", "--access-logfile", "-"]

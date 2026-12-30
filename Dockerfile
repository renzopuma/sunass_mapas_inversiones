# syntax=docker/dockerfile:1.7

ARG PYTHON_VERSION=3.13

FROM python:${PYTHON_VERSION}-slim-bookworm AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install --no-install-recommends --yes \
        build-essential \
        libgdal-dev \
        libgeos-dev \
        libproj-dev \
        libpq-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/build

RUN python -m venv /opt/venv

COPY requirements.txt ./requirements.txt

RUN /opt/venv/bin/pip install --requirement requirements.txt

FROM python:${PYTHON_VERSION}-slim-bookworm AS runtime

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONPATH="/opt/app/backend" \
    WATER_MONITOR_BASE_DIR="/opt/app" \
    DJANGO_SETTINGS_MODULE=water_monitor.settings \
    ORACLE_CLIENT_LIB_DIR="/opt/oracle/instantclient" \
    LD_LIBRARY_PATH="/opt/oracle/instantclient" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install --no-install-recommends --yes \
        ca-certificates \
        curl \
        libaio1 \
        libgdal32 \
        libgeos-c1v5 \
        libpq5 \
        libproj25 \
        unzip \
    && mkdir -p /opt/oracle \
    && curl -fsSL "https://download.oracle.com/otn_software/linux/instantclient/1925000/instantclient-basiclite-linux.x64-19.25.0.0.0dbru.zip" -o /tmp/ic.zip \
    && unzip -q /tmp/ic.zip -d /opt/oracle \
    && mv /opt/oracle/instantclient_19_25 /opt/oracle/instantclient \
    && rm -f /tmp/ic.zip \
    && apt-get purge --yes --auto-remove curl unzip \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 app \
    && useradd --create-home --gid app --shell /usr/sbin/nologin --uid 10001 app \
    && mkdir --parents /opt/app/media /opt/app/data /var/lib/celerybeat \
    && chown --recursive app:app /opt/app /var/lib/celerybeat

COPY --from=builder /opt/venv /opt/venv

WORKDIR /opt/app/backend

COPY --chown=app:app docker/entrypoint.sh /usr/local/bin/entrypoint.sh
COPY --chown=app:app backend /opt/app/backend

RUN chmod 0755 /usr/local/bin/entrypoint.sh \
    && mkdir --parents /opt/app/media /opt/app/data /var/lib/celerybeat \
    && chown app:app /opt/app /opt/app/media /opt/app/data /var/lib/celerybeat

USER app

STOPSIGNAL SIGTERM

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]

CMD ["celery", "--app", "water_monitor", "worker", "--loglevel=INFO"]

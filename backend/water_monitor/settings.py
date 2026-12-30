"""Configuración Django/Celery para el backend ETL y gestión de esquemas PostGIS."""

from __future__ import annotations

import os
from pathlib import Path
from celery.schedules import crontab
from kombu import Queue


BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = Path(os.getenv("WATER_MONITOR_BASE_DIR", str(BACKEND_DIR.parent)))
BASE_DIR = REPO_ROOT


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.lower() in {"1", "true", "yes", "on"}


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "dev-only-change-me")
DEBUG = env_bool("DJANGO_DEBUG", False)

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.gis",
    "apps.core",
    "apps.catalog",
    "apps.ingestion",
    "apps.trass",
]


def database_config() -> dict:
    database_url = os.getenv("DATABASE_URL", "")
    if database_url.startswith(("postgres://", "postgresql://", "postgis://")):
        from urllib.parse import urlparse

        parsed = urlparse(database_url)
        return {
            "ENGINE": "django.contrib.gis.db.backends.postgis",
            "NAME": parsed.path.lstrip("/") or "water_monitor",
            "USER": parsed.username or "water_monitor",
            "PASSWORD": parsed.password or "",
            "HOST": parsed.hostname or "db",
            "PORT": str(parsed.port or 5432),
            "CONN_MAX_AGE": int(os.getenv("DB_CONN_MAX_AGE", "60")),
        }
    return {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": REPO_ROOT / os.getenv("SQLITE_NAME", "data/local/water_monitor.sqlite3"),
    }


DATABASES = {"default": database_config()}

LANGUAGE_CODE = "es-pe"
TIME_ZONE = "America/Lima"
USE_I18N = True
USE_TZ = True

MEDIA_ROOT = REPO_ROOT / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", os.getenv("REDIS_URL", "redis://redis:6379/0"))
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", CELERY_BROKER_URL)
CELERY_TIMEZONE = os.getenv("CELERY_TIMEZONE", "America/Lima")
CELERY_ENABLE_UTC = True
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_QUEUES = (
    Queue("default"),
    Queue("ingestion"),
    Queue("processing"),
)
CELERY_TASK_ROUTES = {
    "apps.ingestion.tasks.*": {"queue": "ingestion"},
    "apps.catalog.tasks.*": {"queue": "processing"},
    "apps.trass.tasks.*": {"queue": "ingestion"},
}
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 7200}
CELERY_TASK_SOFT_TIME_LIMIT = 3300
CELERY_TASK_TIME_LIMIT = 3600
CELERY_RESULT_EXPIRES = 86400

if env_bool("CELERY_SYNC_SCHEDULE_ENABLED", True):
    CELERY_BEAT_SCHEDULE = {
        "sync-rainfall-forecast-twice-daily": {
            "task": "apps.catalog.tasks.sync_rainfall_forecast_task",
            "schedule": crontab(minute=30, hour="0,12"),
        },
        "sync-interrupciones-daily": {
            "task": "apps.catalog.tasks.sync_interrupciones_task",
            "schedule": crontab(minute=30, hour=1),
        },
        "sync-geoinvierte-daily": {
            "task": "apps.ingestion.tasks.sync_geoinvierte_nacional_task",
            "schedule": crontab(minute=0, hour=2),
        },
        "sync-trass-oracle-daily": {
            "task": "apps.trass.tasks.sync_trass_suite_task",
            "schedule": crontab(minute=30, hour=2),
        },
        "sync-mef-daily": {
            "task": "apps.ingestion.tasks.sync_mef_task",
            "schedule": crontab(minute=0, hour=3),
        },
        "sync-cpc-monitor-daily": {
            "task": "apps.catalog.tasks.sync_cpc_monitor_rainfall_task",
            "schedule": crontab(minute=45, hour=3),
        },
        "sync-chirps-observed-daily": {
            "task": "apps.catalog.tasks.sync_chirps_observed_rainfall_task",
            "schedule": crontab(minute=15, hour=4),
        },
        "enrich-t2-names-weekly": {
            "task": "apps.catalog.tasks.enrich_t2_names_task",
            "schedule": crontab(minute=0, hour=5, day_of_week=0),
        },
    }

MEF_RESOURCE_ID = os.getenv(
    "MEF_RESOURCE_ID", "f9cc4ba0-931a-4b70-86c9-eacbd8c68596"
)
MEF_ENDPOINT = os.getenv(
    "MEF_ENDPOINT",
    "https://api.datosabiertos.mef.gob.pe/DatosAbiertos/v1/datastore_search",
)
INEI_GEOPERU_ARCGIS_URL = os.getenv(
    "INEI_GEOPERU_ARCGIS_URL",
    "https://geoservidorperu.minam.gob.pe/arcgis/rest/services/"
    "hiroambienplanificacion/elementos_expuestos/MapServer/0",
)
LANDSAT_STAC_ENDPOINT = os.getenv(
    "LANDSAT_STAC_ENDPOINT", "https://planetarycomputer.microsoft.com/api/stac/v1"
)
PLANETARY_COMPUTER_SAS_ENDPOINT = os.getenv(
    "PLANETARY_COMPUTER_SAS_ENDPOINT", "https://planetarycomputer.microsoft.com/api/sas/v1/sign"
)

ORACLE_ENABLED = env_bool("ORACLE_ENABLED", False)
ORACLE_HOST = os.getenv("ORACLE_HOST", "10.10.3.69")
ORACLE_PORT = int(os.getenv("ORACLE_PORT", "1521"))
ORACLE_SERVICE = os.getenv("ORACLE_SERVICE", "")
ORACLE_USER = os.getenv("ORACLE_USER", "")
ORACLE_PASSWORD = os.getenv("ORACLE_PASSWORD", "")
ORACLE_FETCH_ARRAYSIZE = int(os.getenv("ORACLE_FETCH_ARRAYSIZE", "5000"))
ORACLE_WINDOW_START_YEAR = int(os.getenv("ORACLE_WINDOW_START_YEAR", "2023"))
MEF_GASTO_DATASET_DIR = Path(
    os.getenv("MEF_GASTO_DATASET_DIR", str(REPO_ROOT / "HuarzuDocs" / "dataset"))
)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"standard": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "standard"}},
    "root": {"handlers": ["console"], "level": os.getenv("LOG_LEVEL", "INFO")},
}

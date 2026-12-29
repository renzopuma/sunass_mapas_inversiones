"""Configuración del backend ETL/Celery de Water Monitor."""

from .celery import app as celery_app

__all__ = ("celery_app",)

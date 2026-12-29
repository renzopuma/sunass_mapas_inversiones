from __future__ import annotations

import os
from contextlib import contextmanager

from celery import Celery


os.environ.setdefault("DJANGO_SETTINGS_MODULE", "water_monitor.settings")
app = Celery("water_monitor")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()


@contextmanager
def redis_task_lock(lock_name: str, timeout: int = 3300):
    """Evita ejecuciones solapadas en Celery usando lock distribuido en Redis."""
    import redis
    from django.conf import settings

    client = redis.Redis.from_url(settings.CELERY_BROKER_URL)
    lock = client.lock(f"water_monitor:lock:{lock_name}", timeout=timeout, blocking=False)
    acquired = lock.acquire(blocking=False)
    try:
        yield acquired
    finally:
        try:
            if acquired:
                try:
                    lock.release()
                except Exception:
                    pass
        finally:
            client.close()

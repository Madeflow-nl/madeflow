"""Redis-client helper voor de email-queue.

Hergebruikt de Celery-broker URL (`CELERY_BROKER_URL` in deploy.py). Idempotency-
keys staan in dezelfde DB als broker-queues; key-prefix `emqueue:idemp:` voorkomt
botsing met Celery-interne keys (`_kombu.binding.*` etc.).

Tests vervangen deze helper via monkeypatch met `fakeredis.FakeRedis`.
"""

from __future__ import annotations

import redis
from django.conf import settings


def get_redis() -> redis.Redis:
    """Return een Redis-client tegen de Celery-broker URL."""
    broker_url: str = settings.CELERY_BROKER_URL  # type: ignore[misc]
    return redis.Redis.from_url(broker_url)

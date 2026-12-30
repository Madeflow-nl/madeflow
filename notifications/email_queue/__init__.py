"""Email-queue sub-package: asynchrone mail-verwerking via Celery.

Public API: `enqueue()`. Tasks zijn intern.
"""

from __future__ import annotations

from notifications.email_queue.enqueue import enqueue

__all__ = ("enqueue",)

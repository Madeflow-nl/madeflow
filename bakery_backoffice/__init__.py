from __future__ import annotations

from .celery import app as celery_app

__version__ = "2.230.0"

__all__ = ("celery_app", "__version__")

# Auto-fix for Django + Playwright sync API:
# Playwright keeps an asyncio event loop running in the main thread, which makes
# Django raise SynchronousOnlyOperation during DB teardown/flush.
from __future__ import annotations

import os
from typing import Any


def pytest_sessionstart(session: Any) -> None:
    os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

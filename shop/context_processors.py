"""Context voor de webshop-sjablonen."""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from shop.services.maatwerk import GEEN, maatwerk_voor


def maatwerk(request: HttpRequest) -> dict[str, Any]:
    """``maatwerk`` voor webshop/base.html en het thema; buiten de webshop altijd ``GEEN``."""
    if getattr(request, "urlconf", None) != "shop.urls":
        return {"maatwerk": GEEN}
    return {"maatwerk": maatwerk_voor(getattr(request, "tenant", None))}

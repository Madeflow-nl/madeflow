"""
View decorators for the bakery platform.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from core.logging import get_logger

logger = get_logger(__name__)


def requires_tenant(view_func: Callable[..., HttpResponse]) -> Callable[..., HttpResponse]:
    """
    Decorator that loads Tenant and passes it to the view.

    If no tenant exists, renders a friendly error page (503).
    Prevents unhandled Tenant.DoesNotExist -> 500 errors.

    Usage:
        @requires_tenant
        def homepage(request, tenant):
            ...
    """

    @wraps(view_func)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponse:
        tenant = getattr(request, "tenant", None)
        if tenant is None:
            logger.error("tenant_not_found")
            return render(
                request,
                "500.html",
                {"error_message": "Winkel is niet geconfigureerd."},
                status=503,
            )

        return view_func(request, *args, tenant=tenant, **kwargs)

    return wrapper

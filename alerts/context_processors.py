from __future__ import annotations

from django.http import HttpRequest

from alerts.services import AlertService
from core.context_processors import is_api_request


def alert_count(request: HttpRequest) -> dict[str, int]:
    """Unread alert count for header badge."""
    if is_api_request(request):
        return {"alert_count": 0}

    if not request.user.is_authenticated:
        return {"alert_count": 0}

    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return {"alert_count": 0}
    return {"alert_count": AlertService.unread_count(tenant)}

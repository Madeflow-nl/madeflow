from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from alerts.models import Alert
from alerts.services import AlertService
from core.mixins import role_required
from core.models import TenantStaff


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@ratelimit(key="user", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
@require_GET
def unread_alerts(request: HttpRequest) -> JsonResponse:
    """GET /api/alerts/unread/ — JSON list of unread alerts."""
    from alerts.language import render_alert
    from core.language_policy import resolve_interactive_language

    tenant = request.tenant  # type: ignore[attr-defined]
    werktaal = resolve_interactive_language(tenant, getattr(request, "LANGUAGE_CODE", "nl"))
    alerts = AlertService.unread_list(tenant)
    data = []
    for a in alerts:
        # Geregistreerde gebeurtenis in de werktaal; oude meldingen als NL-historie (COMMIT_86).
        tekst = render_alert(a, werktaal)
        data.append(_alert_rij(a, tekst.title, tekst.message, tekst.language))
    return JsonResponse(data, safe=False)


def _alert_rij(a: Alert, title: str, message: str, language: str) -> dict[str, object]:
    return {
        "id": a.id,
        "alert_type": a.alert_type,
        "title": title,
        "message": message,
        "language": language,
        "link": a.link,
        "created_at": a.created_at.isoformat(),
        "related_object_type": a.related_object_type,
        "related_object_id": a.related_object_id,
        "dismissible": AlertService.is_dismissible(a.alert_type),
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_POST
def mark_alert_read(request: HttpRequest, alert_id: int) -> JsonResponse:
    """POST /api/alerts/<id>/read/ — mark single alert as read."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if not Alert.objects.filter(id=alert_id, tenant=tenant).exists():
        return JsonResponse({"error": "Alert not found"}, status=404)
    AlertService.mark_read(alert_id, tenant)
    return JsonResponse({"ok": True})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_POST
def mark_all_read(request: HttpRequest) -> JsonResponse:
    """POST /api/alerts/read-all/ — mark all unread alerts as read."""
    tenant = request.tenant  # type: ignore[attr-defined]
    count = AlertService.mark_all_read(tenant)
    return JsonResponse({"ok": True, "count": count})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_POST
def mark_related_read(request: HttpRequest) -> JsonResponse:
    """POST /api/alerts/mark-related-read/ — mark alerts for a related object as read."""
    import json

    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    obj_type = data.get("related_object_type", "")
    obj_id = data.get("related_object_id")
    if not obj_type or not obj_id:
        return JsonResponse(
            {"error": "related_object_type and related_object_id required"}, status=400
        )

    count = AlertService.mark_related_read(tenant, obj_type, int(obj_id))
    return JsonResponse({"ok": True, "count": count})

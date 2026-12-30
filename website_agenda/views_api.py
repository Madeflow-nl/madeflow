"""Publieke JSON-feed van de website-agenda (geen auth, ratelimit per IP).

Wordt uitgelezen door de externe site van de tenant (bv. bakkerij.example). De feed
staat een cross-origin fetch toe vanaf https://<tenant.domain> en de www-variant;
andere origins krijgen geen CORS-header (de JSON blijft wel gewoon leesbaar).
"""

from __future__ import annotations

import html
from typing import Any

from django.http import Http404, HttpRequest, JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from core.models import Tenant

from .models import AgendaItem

CACHE_SECONDS = 300


def _paragraphs(text: str) -> str:
    """Platte tekst -> veilige HTML: lege regel = alinea, enkele regel = <br>."""
    blocks = [b.strip() for b in text.replace("\r\n", "\n").split("\n\n") if b.strip()]
    return "".join(f"<p>{html.escape(b).replace(chr(10), '<br>')}</p>" for b in blocks)


def _serialize(item: AgendaItem, request: HttpRequest, today: Any) -> dict[str, Any]:
    actie: dict[str, str] | None = None
    if item.action_url:
        kind = "mail" if item.action_url.startswith("mailto:") else "link"
        actie = {"type": kind, "url": item.action_url, "label": item.action_label}
    return {
        "id": f"item-{item.pk}",
        "titel": item.title,
        "subtitel": item.subtitle,
        "datum": item.date.isoformat(),
        "tijd": item.time_text,
        "prijs_tekst": item.price_text or "Gratis",
        "organisator": item.organizer,
        "afbeelding_url": request.build_absolute_uri(item.image.url) if item.image else "",
        "samenvatting": item.summary,
        "beschrijving": _paragraphs(item.description or item.summary),
        "actie": actie,
        "verleden": item.date < today,
        "bijgewerkt": item.updated_at.isoformat(),
    }


def _allowed_origin(request: HttpRequest, tenant: Tenant) -> str:
    origin = request.headers.get("Origin", "")
    if not tenant.domain:
        return ""
    allowed = {f"https://{tenant.domain}", f"https://www.{tenant.domain}"}
    return origin if origin in allowed else ""


@require_GET
@ratelimit(key="ip", rate="60/m", method="GET", block=True)  # type: ignore[untyped-decorator]
def agenda_feed(request: HttpRequest) -> JsonResponse:
    """Gepubliceerde agenda-items van de tenant, komend en alles (public, no auth)."""
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]
    if not tenant.website_agenda_enabled:
        raise Http404
    today = timezone.localdate()
    items = [
        _serialize(i, request, today)
        for i in AgendaItem.objects.filter(tenant=tenant, is_published=True)
    ]
    payload = {
        "gegenereerd": timezone.now().isoformat(timespec="seconds"),
        "tenant": tenant.slug,
        "komend": [i for i in items if not i["verleden"]],
        "alles": items,
    }
    response = JsonResponse(payload, json_dumps_params={"ensure_ascii": False})
    response["Cache-Control"] = f"public, max-age={CACHE_SECONDS}"
    origin = _allowed_origin(request, tenant)
    if origin:
        response["Access-Control-Allow-Origin"] = origin
        response["Vary"] = "Origin"
    return response

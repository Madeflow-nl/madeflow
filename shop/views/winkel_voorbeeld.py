"""Voorbeeldlink van een dichte winkel: zet de cookie en open het assortiment."""

from __future__ import annotations

from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from shop.services.winkel_voorbeeld import COOKIE, MAX_AGE, voorbeeld_geldig


@require_GET
@ratelimit(key="ip", rate="20/m", block=True)  # type: ignore[untyped-decorator]
def winkel_voorbeeld(request: HttpRequest, token: str) -> HttpResponse:
    """Geldige link: cookie op dit shopdomein (geen sessie, geen login), dan het assortiment."""
    # audit: geen gebruikersactie - alleen bekijken; aanmaken van de link wordt gelogd.
    tenant = getattr(request, "tenant", None)
    if tenant is None or not voorbeeld_geldig(tenant, token):
        raise Http404
    response = HttpResponseRedirect(f"{reverse('shop-products')}?browse=1")
    response.set_cookie(COOKIE, token, max_age=MAX_AGE, secure=True, httponly=True, samesite="Lax")
    return response

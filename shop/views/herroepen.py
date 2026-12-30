"""Publieke pagina /herroepen/: de herroepknop in twee stappen (docs/features/herroeping.md).

Alleen render. De pagina bevat geen orderdata; opzoeken en bevestigen lopen via de API
(``api/views/webshop_herroeping.py``) vanuit ``static/js/webshop/herroepen.js``.
"""

from __future__ import annotations

from typing import Any

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from shop.forms import HerroepenPrefillForm


def _ingelogde_klant(request: HttpRequest, tenant: Any) -> tuple[str, str]:
    """Naam en e-mail van de ingelogde klant van deze bakkerij, om voor te vullen."""
    from accounts.utils import get_customer_account

    account = get_customer_account(request)
    klant = getattr(account, "customer", None)
    if klant is None or klant.tenant_id != tenant.pk:
        return "", ""
    return klant.name or "", klant.email or ""


def herroepen(request: HttpRequest) -> HttpResponse:
    """Stap 1 (gegevens), stap 2 (producten kiezen) en de bevestiging, allemaal in de markup."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404
    naam, email = _ingelogde_klant(request, tenant)
    context = {
        "naam": naam,
        "email": email,
        "bestelnummer": HerroepenPrefillForm(request.GET).bestelnummer(),
    }
    return render(request, "webshop/herroepen.html", context)

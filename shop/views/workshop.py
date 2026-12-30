"""Doorverwijzing van het oude webshopadres /workshop/.

De workshoppagina zelf is weg (besluit 10 nov 2026): een bakkerij met een
workshop heeft die op de eigen site. Staat er voor de tenant een adres in
``WORKSHOP_EXTERNE_URL``, dan stuurt GET /workshop/ daar permanent heen, zodat
bladwijzers, oude mails en zoekmachines blijven werken. Anders 404.
"""

from __future__ import annotations

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponsePermanentRedirect
from django.views.decorators.http import require_GET


@require_GET
def workshop_doorverwijzing(request: HttpRequest) -> HttpResponsePermanentRedirect:
    """301 naar de ingestelde externe workshoppagina van deze tenant, anders 404."""
    tenant = getattr(request, "tenant", None)
    externe_url = settings.WORKSHOP_EXTERNE_URL.get(tenant.slug) if tenant is not None else None
    if not externe_url:
        raise Http404("Geen workshoppagina voor deze tenant.")
    return HttpResponsePermanentRedirect(externe_url)

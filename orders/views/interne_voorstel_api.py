"""Voorstel en ruimte voor een interne bestelling (Nieuwe bestelling, Eigen verkooppunt).

GET /orders/api/interne-voorstel/?punt=<id>&datum=<jjjj-mm-dd>[&product=<id>...]

- ``voorstel``: per product vorige week min wat over was (``voorstel_voor``).
- ``ruimte``: per product uit het voorstel en uit ``product`` hoeveel er nog past
  en of het deeg al vastligt, voor de oranje regel in de rechterkolom.

Zelfde rechten als Nieuwe bestelling. Een punt van een andere bakkerij, een
gewone locatie of een inactief punt geeft 404.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.decorators import login_required
from django.http import Http404, HttpRequest, JsonResponse
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from orders.models import PickupLocation
from orders.serializers_interne_voorstel import InterneVoorstelQuerySerializer
from orders.services.interne_voorstel import ruimte_voor, voorstel_voor

if TYPE_CHECKING:
    from core.models import Tenant


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def interne_voorstel(request: HttpRequest) -> JsonResponse:
    """Voorstel van vorige week plus de ruimte per product, als JSON."""
    tenant: Tenant = request.tenant  # type: ignore[attr-defined]
    query = InterneVoorstelQuerySerializer(data=request.GET)
    if not query.is_valid():
        return JsonResponse({"detail": query.errors}, status=400)
    params = query.validated_data
    punt = (
        PickupLocation.objects.for_tenant(tenant)
        .filter(pk=params["punt"], is_active=True, is_eigen_verkooppunt=True)
        .first()
    )
    if punt is None:
        raise Http404
    voorstel = voorstel_voor(punt, params["datum"])
    ruimte = ruimte_voor(tenant, params["datum"], sorted({*voorstel, *params["product"]}))
    return JsonResponse(
        {
            "voorstel": [
                {"product_id": pid, "naam": ruimte[pid]["naam"], "aantal": aantal}
                for pid, aantal in voorstel.items()
                if pid in ruimte
            ],
            "ruimte": {str(pid): waarden for pid, waarden in ruimte.items()},
        }
    )

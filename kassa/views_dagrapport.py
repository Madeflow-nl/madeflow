"""Dagrapport in de kassa: Orders › Dagrapport (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT).

Alleen voor wie het recht heeft (``kassa.rechten``). Geeft JSON; het scherm bouwt
``static/js/kassa/dagrapport.js``. Een dag in de toekomst wordt vandaag.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from kassa.forms import DagrapportForm
from kassa.rechten import recht_vereist
from kassa.services.dagrapport import Rij, kassadag_van, maak_dagrapport

if TYPE_CHECKING:
    from django.http import HttpRequest


def _rijen(rijen: list[Rij]) -> list[dict[str, str]]:
    return [{"naam": r.naam, "omzet": str(r.omzet)} for r in rijen]


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@recht_vereist("dagrapport")
@require_http_methods(["GET"])
def dagrapport_api(request: HttpRequest) -> JsonResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    form = DagrapportForm(request.GET)
    gevraagd = form.cleaned_data.get("dag") if form.is_valid() else None
    vandaag = kassadag_van(timezone.now())
    dag = min(gevraagd or vandaag, vandaag)
    rapport = maak_dagrapport(tenant, dag)
    hoogste = rapport.hoogste_uur or 1
    data: dict[str, Any] = {
        "dag": dag.isoformat(),
        "is_vandaag": dag == vandaag,
        "omzet": str(rapport.omzet),
        "bonnen": rapport.bonnen,
        "gasten": rapport.gasten,
        "per_gast": str(rapport.per_gast) if rapport.per_gast is not None else None,
        "per_uur": [
            {"uur": r.naam, "omzet": str(r.omzet), "hoogte": int(r.omzet * 100 / hoogste)}
            for r in rapport.per_uur
        ],
        "per_betaalwijze": _rijen(rapport.per_betaalwijze),
        "per_categorie": _rijen(rapport.per_categorie),
        "per_medewerker": _rijen(rapport.per_medewerker),
    }
    return JsonResponse(data)

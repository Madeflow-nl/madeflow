"""Het scherm "Winkelvoorraad nu": wat ligt er, wat is gereserveerd, wat is vrij.

Een optioneel onderdeel: ``Tenant.winkelvoorraad_aan`` uit = 404 (docs/features/winkelpot.md).
Alleen HTTP: de pagina krijgt de stand van dit moment mee en ververst daarna
zelf via ``GET /api/v1/winkelstand/``. De inhoud komt uit
``production/services/winkelscherm.py``.
"""

from __future__ import annotations

import json

from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST

from core.mixins import role_required, schakelaar_vereist
from core.models import TenantStaff
from production.forms import WinkelTellingForm
from production.services.winkelscherm import winkelscherm
from production.services.winkelstand import corrigeer_winkelstand


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@schakelaar_vereist("winkelvoorraad_aan")
@require_GET
def winkelvoorraad(request: HttpRequest) -> HttpResponse:
    """De pagina, met de eerste stand ingebakken zodat ze niet leeg opent."""
    tenant = request.tenant  # type: ignore[attr-defined]
    return render(
        request,
        "production/winkelvoorraad.html",
        {
            "scherm": winkelscherm(tenant),
            "stand_url": reverse("api:winkelstand"),
            "correctie_url": reverse("production:winkelvoorraad_correctie"),
        },
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@schakelaar_vereist("winkelvoorraad_aan")
@require_POST
def winkelvoorraad_correctie(request: HttpRequest) -> JsonResponse:
    """Boek een telling van vandaag via het formulier en geef de nieuwe stand terug."""
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": _("Ongeldige invoer.")}, status=400)
    if not isinstance(data, dict):
        return JsonResponse({"error": _("Ongeldige invoer.")}, status=400)

    tenant = request.tenant  # type: ignore[attr-defined]
    form = WinkelTellingForm(data, tenant=tenant)
    if not form.is_valid():
        return JsonResponse({"error": _("Ongeldige invoer."), "errors": form.errors}, status=400)
    try:
        corrigeer_winkelstand(
            tenant,
            form.cleaned_data["product"],
            timezone.localdate(),
            form.cleaned_data["geteld"],
            actor=request.user,
            request=request,
        )
    except ValidationError as fout:
        return JsonResponse({"error": "; ".join(fout.messages)}, status=400)
    return JsonResponse(winkelscherm(tenant))

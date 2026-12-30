"""Kassa-endpoints voor de bonprinters (PLAN_BONPRINTERS C7, ADR-0024).

Alleen HTTP: de logica zit in ``kassa.services.printstatus`` en ``printopdracht``. Elke druk op
"Bon printen" of "La open" krijgt een eigen sleutel, zodat twee keer drukken twee keer print.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast
from uuid import uuid4

from django import forms
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from kassa.models_bonprinter import PrintJob
from kassa.services import printopdracht, printstatus
from kassa.services.device_trust import toestel_van
from orders.models import Order

if TYPE_CHECKING:
    from django.contrib.auth.models import User


class BonForm(forms.Form):
    order_id = forms.IntegerField(min_value=1)


def _antwoord(uitkomst: printopdracht.PrintUitkomst, *, met_jobs: bool = False) -> JsonResponse:
    data: dict[str, object] = {
        "opdrachten": len(uitkomst.jobs),
        "meldingen": [
            _("Geen printer voor %(soort)s") % {"soort": soort} for soort in uitkomst.zonder_printer
        ],
    }
    if met_jobs:
        data["jobs"] = [job.pk for job in uitkomst.jobs]
    return JsonResponse(data)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def printstatus_view(request: HttpRequest) -> JsonResponse:
    """Storingen, klantbon-instelling en of er een la is, voor dit toestel."""
    tenant = request.tenant  # type: ignore[attr-defined]
    return JsonResponse(printstatus.voor_kassa(tenant, toestel_van(request)).als_dict())


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def bon_printen(request: HttpRequest) -> JsonResponse:
    """Knop "Bon printen": de klantbon van een bestelling (nog) een keer."""
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        form = BonForm(json.loads(request.body or b"{}"))
    except json.JSONDecodeError:
        return JsonResponse({"detail": _("Ongeldige JSON.")}, status=400)
    if not form.is_valid():
        return JsonResponse({"detail": form.errors}, status=400)
    order = Order.objects.for_tenant(tenant).filter(pk=form.cleaned_data["order_id"]).first()
    if order is None:
        return JsonResponse({"detail": _("Bestelling niet gevonden.")}, status=404)
    uitkomst = printopdracht.klantbon(
        tenant=tenant, order=order, sleutel=f"knop:{uuid4().hex}", apparaat=toestel_van(request)
    )
    return _antwoord(uitkomst)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["POST"])
def la_open(request: HttpRequest) -> JsonResponse:
    """Knop "La open": alleen de puls naar de printer met de la, gelogd in de service."""
    tenant = request.tenant  # type: ignore[attr-defined]
    uitkomst = printopdracht.la_openen(
        tenant=tenant,
        actor=cast("User", request.user),
        sleutel=uuid4().hex,
        apparaat=toestel_van(request),
    )
    return _antwoord(uitkomst, met_jobs=True)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def printopdracht_status(request: HttpRequest, pk: int) -> JsonResponse:
    """Hoe staat een opdracht ervoor? De kassa meldt pas "La is open" als hij geprint is."""
    tenant = request.tenant  # type: ignore[attr-defined]
    job = get_object_or_404(PrintJob.objects.for_tenant(tenant).select_related("printer"), pk=pk)
    return JsonResponse({"status": job.status, "printer": job.printer.naam})

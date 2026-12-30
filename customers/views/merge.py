"""Klanten samenvoegen: bevestigscherm en uitvoering (docs/features/klanten-samenvoegen.md)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _

from core.mixins import role_required
from core.models import TenantStaff

from ..forms_merge import CustomerMergeForm
from ..models import Customer
from ..services.customer_merge import (
    SamenvoegenGeweigerd,
    samenvoeg_overzicht,
    voeg_klanten_samen,
)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
def customer_merge(request: HttpRequest, customer_id: int) -> HttpResponse:
    """Laat klant ``customer_id`` (de bron) opgaan in de klant uit ``doel``.

    GET toont wat er verhuist en vraagt om bevestiging; POST voert het uit en
    landt op het profiel van de klant die overblijft.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    bron = get_object_or_404(Customer.objects.for_tenant(tenant), pk=customer_id)
    profiel_url = f"{reverse('customers:detail', args=[bron.pk])}?tab=overzicht&edit=klantgegevens"

    is_post = request.method == "POST"
    form = CustomerMergeForm(
        request.POST if is_post else request.GET, tenant=tenant, bron_id=bron.pk
    )
    if not form.is_valid() or form.doel_klant is None:
        messages.error(request, _("Samenvoegen kan niet: deze klant bestaat niet."))
        return redirect(profiel_url)
    doel = form.doel_klant

    if is_post:
        try:
            voeg_klanten_samen(
                tenant=tenant,
                bron_id=bron.pk,
                doel_id=doel.pk,
                actor=request.user,
                request=request,
            )
        except SamenvoegenGeweigerd:
            # De redenen staan op het bevestigscherm; daar landt de bakker opnieuw.
            messages.error(request, _("Samenvoegen is niet gelukt. Er is niets gewijzigd."))
            return redirect(f"{reverse('customers:merge', args=[bron.pk])}?doel={doel.pk}")
        messages.success(
            request,
            _("Klanten samengevoegd. Alles staat nu bij %(naam)s.") % {"naam": doel.display_name},
        )
        return redirect(f"{reverse('customers:detail', args=[doel.pk])}?tab=overzicht")

    context = {
        "bron": bron,
        "doel": doel,
        "overzicht": samenvoeg_overzicht(tenant=tenant, bron=bron, doel=doel),
        "terug_url": profiel_url,
    }
    return render(request, "customers/customer_merge.html", context)

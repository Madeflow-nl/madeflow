"""Backoffice: leveranciers en hun openbare profiel (docs/features/winkelpaginas.md).

Dunne views: validatie in ``LeveranciersprofielForm`` en ``FeitenFormSet``.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from sourcing.forms_profiel import FeitenFormSet, LeveranciersprofielForm
from sourcing.models import Supplier


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def leveranciers_page(request: HttpRequest) -> HttpResponse:
    """Actieve leveranciers met de stand van hun profiel."""
    tenant = request.tenant  # type: ignore[attr-defined]
    leveranciers = Supplier.objects.for_tenant(tenant).filter(is_active=True).order_by("name")
    return render(request, "sourcing/leveranciers.html", {"leveranciers": leveranciers})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_http_methods(["GET", "POST"])
def leveranciersprofiel_bewerken(request: HttpRequest, supplier_id: int) -> HttpResponse:
    """Profiel en feiten van een leverancier wijzigen (tenant-scoped; vreemd id geeft 404)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    supplier = get_object_or_404(Supplier.objects.for_tenant(tenant), pk=supplier_id)
    post = request.POST if request.method == "POST" else None
    bestanden = request.FILES if request.method == "POST" else None
    form = LeveranciersprofielForm(post, bestanden, instance=supplier)
    feiten = FeitenFormSet(post, instance=supplier, prefix="feit")
    if request.method == "POST" and form.is_valid() and feiten.is_valid():
        with transaction.atomic():
            form.save()
            feiten.save()
        log_activity(
            tenant=tenant,
            actor=request.user,
            action="leveranciersprofiel_gewijzigd",
            target_type="supplier",
            target_id=supplier.pk,
            target_label=supplier.name,
            changes={
                "velden": ", ".join(form.changed_data),
                "feiten_gewijzigd": feiten.has_changed(),
            },
            request=request,
        )
        messages.success(
            request, _("Het profiel van %(naam)s is opgeslagen.") % {"naam": supplier.name}
        )
        return redirect("sourcing:leveranciers_page")
    return render(
        request,
        "sourcing/leveranciersprofiel.html",
        {"form": form, "feiten": feiten, "supplier": supplier},
    )

"""Kassatelling in de backoffice: hetzelfde scherm, achter het bureau.

Dezelfde service-laag als de kassa-schil (`kassa/views_kastelling.py`); alleen de
CSS-jas verschilt. Deze view bindt het form, roept dezelfde opslag aan en doet de
PRG-redirect, meer niet. Zit hier ooit een berekening of een filter die in de
kassa-view niet staat, dan hoort die in `kassa/services/kastelling.py` en niet in
een van de twee schillen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from kassa.forms_kastelling import KastellingForm
from kassa.views_kastelling import (
    detail_context,
    gekozen_la,
    haal_telling,
    lijst_context,
    opslaan,
    pdf_respons,
    scherm_context,
    vorige_telling_id,
)

if TYPE_CHECKING:
    from django.http import HttpRequest


@login_required
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET", "POST"])
def kastelling(request: HttpRequest) -> HttpResponse:
    """Toon en verwerk het telscherm in de backoffice-schil."""
    tenant = getattr(request, "tenant", None)
    user = request.user
    if tenant is None or not isinstance(user, User):
        return redirect("login")

    kaslade = gekozen_la(request, tenant)
    vorige_id = vorige_telling_id(tenant, kaslade)
    is_eerste = vorige_id is None

    if request.method == "POST":
        form = KastellingForm(request.POST, tenant=tenant, is_eerste_telling=is_eerste)
        if form.is_valid():
            telling, fout = opslaan(request, tenant, user, form, kaslade)
            if telling is not None:
                messages.success(request, gettext("Telling vastgelegd."))
                return redirect("kastelling:detail", telling_id=telling.pk)
            messages.error(request, fout)
    else:
        form = KastellingForm(
            tenant=tenant,
            is_eerste_telling=is_eerste,
            initial={"vorige_telling_id": vorige_id},
        )

    return render(request, "kastelling/telscherm.html", scherm_context(tenant, form, kaslade))


@login_required
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def kastelling_lijst(request: HttpRequest) -> HttpResponse:
    """Eerdere tellingen in de backoffice-schil."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return redirect("login")
    return render(request, "kastelling/lijst.html", lijst_context(tenant, request))


@login_required
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def kastelling_detail(request: HttpRequest, telling_id: int) -> HttpResponse:
    """Een opgeslagen telling teruglezen; leest alleen de bevroren velden."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return redirect("login")
    telling = haal_telling(tenant, telling_id)
    return render(request, "kastelling/detail.html", detail_context(telling))


@login_required
@role_required(TenantStaff.ROLE_CASHIER)
@require_http_methods(["GET"])
def kastelling_pdf(request: HttpRequest, telling_id: int) -> HttpResponse:
    """De PDF van een telling, in de backoffice."""
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return redirect("login")
    return pdf_respons(haal_telling(tenant, telling_id), tenant)

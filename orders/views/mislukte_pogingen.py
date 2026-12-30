"""Bestellingen > Mislukte bestelpogingen (docs/features/observability.md).

Alleen HTTP: periode via de form, de lijst uit ``orders.services.mislukte_pogingen``.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext
from django.views.decorators.http import require_GET

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_mislukte_pogingen import MisluktePogingenFilterForm
from orders.services.mislukte_pogingen import MAX_POGINGEN, PERIODES, mislukte_pogingen


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_GET
def mislukte_bestelpogingen(request: HttpRequest) -> HttpResponse:
    """Toon de mislukte bestelpogingen van echte mensen in de gekozen periode."""
    tenant = request.tenant  # type: ignore[attr-defined]
    periode = MisluktePogingenFilterForm(request.GET, tenant=tenant).gekozen_periode()
    context = {
        "overzicht": mislukte_pogingen(tenant, periode=periode),
        "periode": periode,
        "periodes": [(slug, gettext(label)) for slug, label in PERIODES.items()],
        "max_pogingen": MAX_POGINGEN,
    }
    return render(request, "orders/mislukte_pogingen.html", context)

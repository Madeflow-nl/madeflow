"""Lijst "Zonder boeking": wat in geen dagomzet en op geen factuur staat.

Alleen voor de eigenaar, onder Rapportage. Wijzigt niets; oplossen gebeurt op de
bestelling of de factuur zelf. De nachtelijke melding linkt hierheen. Zie
docs/features/afrekenkeuze-bij-afronden.md.
"""

from __future__ import annotations

from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from core.mixins import role_required
from core.models import TenantStaff
from orders.views.accounting_home_rows import home_groups


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def accounting_home_list(request: HttpRequest) -> HttpResponse:
    groups = home_groups(request.tenant)  # type: ignore[attr-defined]
    return render(
        request,
        "orders/zonder_boeking.html",
        {"groups": groups, "total_count": sum(g["count"] for g in groups)},
    )

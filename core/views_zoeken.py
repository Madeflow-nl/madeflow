"""Zoekbalk bovenin de backoffice: JSON-endpoint (PLAN_BACKOFFICE_OPRUIMEN COMMIT_21).

Alleen HTTP: de form leest de zoekterm, ``core.services.globaal_zoeken`` doet het werk en
bewaakt per groep het rolniveau.
"""

from __future__ import annotations

from dataclasses import asdict

from django import forms
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, JsonResponse

from core.context_processors import staff_context
from core.mixins import role_required
from core.models import TenantStaff
from core.services.globaal_zoeken import zoek


class GlobaalZoekenForm(forms.Form):
    q = forms.CharField(max_length=100, required=False, strip=True)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_CASHIER)
def globaal_zoeken(request: HttpRequest) -> JsonResponse:
    form = GlobaalZoekenForm(request.GET)
    tekst = form.cleaned_data["q"] if form.is_valid() else ""
    groepen = zoek(
        request.tenant,  # type: ignore[attr-defined]
        tekst,
        staff_level=int(staff_context(request)["staff_level"]),
        superuser=bool(getattr(request.user, "is_superuser", False)),
    )
    return JsonResponse({"groepen": [asdict(g) for g in groepen]})

"""Bestellingen per post als ingepakt melden (docs/features/verzendkoppeling.md, "Ingepakt").

Alleen HTTP: de regels zitten in ``orders.services.ingepakt``. Vanuit de quickview als
JSON (AJAX), vanaf de orderdetail als gewone POST met redirect terug.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_verzenden import IngepaktForm
from orders.services.ingepakt import markeer_ingepakt_reeks


def _terug(request: HttpRequest, volgende: str) -> HttpResponse:
    if volgende and url_has_allowed_host_and_scheme(
        volgende, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(volgende)
    return redirect("orders:list")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def ingepakt(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    form = IngepaktForm(request.POST, tenant=tenant)
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if not form.is_valid():
        fout = " ".join(str(e) for errs in form.errors.values() for e in errs)
        if is_ajax:
            return JsonResponse({"success": False, "message": fout}, status=400)
        messages.error(request, fout)
        return _terug(request, form.cleaned_data.get("next", ""))
    gelukt, redenen = markeer_ingepakt_reeks(
        tenant=tenant, orders=form.cleaned_data["orders"], actor=request.user, request=request
    )
    tekst = (
        "Gemeld als ingepakt."
        if len(gelukt) == 1
        else f"{len(gelukt)} bestellingen gemeld als ingepakt."
    )
    if is_ajax:
        return JsonResponse(
            {"success": not redenen, "message": " ".join(redenen) or tekst, "ingepakt": len(gelukt)}
        )
    if gelukt:
        messages.success(request, tekst)
    for reden in redenen:
        messages.error(request, reden)
    return _terug(request, form.cleaned_data["next"])

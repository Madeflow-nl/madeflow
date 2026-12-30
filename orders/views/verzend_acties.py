"""Verzendacties vanuit de orderlijst, filter "Per post" (docs/features/verzendkoppeling.md).

Alleen HTTP: binden via een Form, uitvoeren in ``integrations.services.verzend_acties``,
antwoorden met per order de reden en de verse verzendstap, zodat de rij zichzelf bijwerkt.
"""

from __future__ import annotations

from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.views.decorators.http import require_GET, require_POST

from core.mixins import role_required
from core.models import TenantStaff
from integrations.forms import LabelActieForm
from integrations.services.verzend_acties import voer_verzendactie_uit
from integrations.services.verzendstap import (
    bakkerij_stand,
    heen_zending_prefetch,
    verzendstap_payload,
)
from integrations.services.zending_label import LabelGeweigerd, printbatch_pdf
from orders.forms_verzenden import (
    AdresAanvullenForm,
    VerzendActieForm,
    VerzendStatusForm,
    VerzondenForm,
)
from orders.models import Order
from orders.services.adres_aanvullen import AdresGeweigerd, vul_adres_aan
from orders.services.herroeping import open_herroeping_annotatie
from orders.services.verzonden import VerzondenGeweigerd, markeer_verzonden


def _fouten(form: VerzendActieForm | LabelActieForm | AdresAanvullenForm | VerzondenForm) -> str:
    return " ".join(str(e) for errs in form.errors.values() for e in errs)


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def verzend_actie(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    form = VerzendActieForm(request.POST, tenant=tenant)
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if not form.is_valid():
        if not is_ajax:
            messages.error(request, _fouten(form))
            return _terug(request, "")
        return JsonResponse({"success": False, "message": _fouten(form)}, status=400)
    redenen = voer_verzendactie_uit(
        tenant=tenant,
        actie=form.cleaned_data["actie"],
        orders=form.cleaned_data["orders"],
        actor=request.user,
        request=request,
    )
    vers = (
        Order.objects.for_tenant(tenant)
        .filter(pk__in=redenen)
        .select_related("customer")
        .prefetch_related(heen_zending_prefetch(tenant))
        .annotate(herroeping_open=open_herroeping_annotatie(tenant))
    )
    stand = bakkerij_stand(tenant)
    rijen = {
        str(order.pk): {"reden": redenen[order.pk], "verzend": verzendstap_payload(order, stand)}
        for order in vers
    }
    gelukt = sum(1 for reden in redenen.values() if not reden)
    if not is_ajax:
        for reden in filter(None, redenen.values()):
            messages.error(request, reden)
        if gelukt:
            messages.success(request, gettext("Gelukt."))
        return _terug(request, form.cleaned_data["next"])
    return JsonResponse({"success": gelukt == len(redenen), "gelukt": gelukt, "rijen": rijen})


def _terug(request: HttpRequest, volgende: str) -> HttpResponse:
    if volgende and url_has_allowed_host_and_scheme(
        volgende, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(volgende)
    return redirect("orders:list")


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def verzend_print(request: HttpRequest) -> HttpResponse:
    """Labels en pakbonnen van de gekozen bestellingen als één PDF (nieuw tabblad)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = LabelActieForm(request.POST, tenant=tenant)
    if not form.is_valid() or form.cleaned_data["actie"] != "printen":
        return HttpResponse(
            _fouten(form) or gettext("Kies printen."), status=400, content_type="text/plain"
        )
    orders = list(form.cleaned_data["orders"].prefetch_related("lines__product"))
    try:
        pdf = printbatch_pdf(tenant=tenant, orders=orders)
    except LabelGeweigerd as exc:
        return HttpResponse(str(exc), status=400, content_type="text/plain; charset=utf-8")
    response = HttpResponse(pdf, content_type="application/pdf")
    naam = f"labels-en-pakbonnen-{date.today():%Y%m%d}.pdf"
    response["Content-Disposition"] = f'inline; filename="{naam}"'
    response["Cache-Control"] = "no-store"
    return response


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def verzend_adres(request: HttpRequest) -> HttpResponse:
    """Adres aanvullen vanuit de rij; antwoordt met de verse verzendstap."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = AdresAanvullenForm(request.POST, tenant=tenant)
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if not form.is_valid():
        if not is_ajax:
            messages.error(request, _fouten(form))
            return _terug(request, form.cleaned_data.get("next", ""))
        return JsonResponse({"success": False, "message": _fouten(form)}, status=400)
    order = form.cleaned_data["order"]
    try:
        vul_adres_aan(
            tenant=tenant, order=order, delen=form.cleaned_data, actor=request.user, request=request
        )
    except AdresGeweigerd as exc:
        if not is_ajax:
            messages.error(request, str(exc))
            return _terug(request, form.cleaned_data["next"])
        return JsonResponse({"success": False, "message": str(exc)}, status=400)
    if not is_ajax:
        messages.success(request, gettext("Adres opgeslagen."))
        return _terug(request, form.cleaned_data["next"])
    vers = (
        Order.objects.for_tenant(tenant)
        .select_related("customer")
        .prefetch_related(heen_zending_prefetch(tenant))
        .annotate(herroeping_open=open_herroeping_annotatie(tenant))
        .get(pk=order.pk)
    )
    return JsonResponse(
        {"success": True, "verzend": verzendstap_payload(vers, bakkerij_stand(tenant))}
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_GET
def verzend_status(request: HttpRequest) -> HttpResponse:
    """De verse verzendstap van een paar rijen; de orderlijst vraagt dit zolang er een label
    in de maak is. Alleen eigen post-bestellingen; vreemde ids worden overgeslagen."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = VerzendStatusForm(request.GET)
    if not form.is_valid():
        return JsonResponse(
            {"message": " ".join(str(e) for e in form.errors.get("ids", []))}, status=400
        )
    orders = (
        Order.objects.for_tenant(tenant)
        .filter(pk__in=form.cleaned_data["ids"])
        .exclude(shipping_method="")
        .select_related("customer")
        .prefetch_related(heen_zending_prefetch(tenant))
        .annotate(herroeping_open=open_herroeping_annotatie(tenant))
    )
    stand = bakkerij_stand(tenant)
    return JsonResponse({"rijen": {str(o.pk): verzendstap_payload(o, stand) for o in orders}})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_EMPLOYEE)
@require_POST
def verzend_verzonden(request: HttpRequest) -> HttpResponse:
    """Zonder koppeling zelf "Verzonden" melden (lijst via AJAX, detail als gewone POST)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = VerzondenForm(request.POST, tenant=tenant)
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"
    if not form.is_valid():
        if is_ajax:
            return JsonResponse({"success": False, "message": _fouten(form)}, status=400)
        messages.error(request, _fouten(form))
        return _terug(request, "")
    order = form.cleaned_data["order"]
    try:
        markeer_verzonden(
            tenant=tenant,
            order=order,
            actor=request.user,
            track_trace_code=form.cleaned_data["track_trace_code"],
            request=request,
        )
    except VerzondenGeweigerd as exc:
        if is_ajax:
            return JsonResponse({"success": False, "message": str(exc)}, status=400)
        messages.error(request, str(exc))
        return _terug(request, form.cleaned_data["next"])
    if not is_ajax:
        messages.success(request, gettext("Gemeld als verzonden."))
        return _terug(request, form.cleaned_data["next"])
    vers = (
        Order.objects.for_tenant(tenant)
        .select_related("customer")
        .prefetch_related(heen_zending_prefetch(tenant))
        .annotate(herroeping_open=open_herroeping_annotatie(tenant))
        .get(pk=order.pk)
    )
    return JsonResponse(
        {"success": True, "verzend": verzendstap_payload(vers, bakkerij_stand(tenant))}
    )

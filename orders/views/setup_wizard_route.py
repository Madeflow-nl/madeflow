"""Boekhoudwizard: wisselen wie het invult (keuze eigenaar 3 dec 2026). Alleen de eigenaar."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.mixins import role_required
from core.models import TenantStaff
from orders.forms_setup_wizard import ApproveAdministrationForm, RightsRequestForm, RouteForm
from orders.services.setup_wizard.approval import NothingToApprove, approve
from orders.services.setup_wizard.draft import save_answers
from orders.services.setup_wizard.flow import wizard_state
from orders.services.setup_wizard.login_request import NoLoginToAsk, send_login_request


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_route(request: HttpRequest) -> HttpResponse:
    """Wissel van route. Wat ingevuld is blijft staan, een lopende code blijft werken."""
    tenant = request.tenant  # type: ignore[attr-defined]
    state = wizard_state(tenant)
    form = RouteForm(request.POST)
    if state.package and form.is_valid():
        save_answers(
            tenant, state.package, {}, actor=request.user, route=form.cleaned_data["route"]
        )
        state = wizard_state(tenant)
    number = state.number_of(form.cleaned_data.get("kind") or "") if form.is_valid() else 0
    return redirect(f"{reverse('orders:setup_wizard')}?step={number or state.first_open}")


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_login_request(request: HttpRequest) -> HttpResponse:
    """Vraag de boekhouder om een login voor de koppeling; terug naar de koppelstap."""
    back = redirect(f"{reverse('orders:setup_wizard')}?step=2")
    form = RightsRequestForm(request.POST)
    if not form.is_valid():
        for error in form.errors.get("email", []):
            messages.error(request, str(error))
        return back
    email = form.cleaned_data["email"]
    try:
        sent = send_login_request(
            tenant=request.tenant,  # type: ignore[attr-defined]
            email=email,
            actor=request.user,
            request=request,
        )
    except NoLoginToAsk as exc:
        messages.info(request, str(exc))
        return back
    if sent:
        messages.success(request, f"De vraag is verstuurd naar {email}.")
    else:
        messages.error(request, "De mail is niet verstuurd. Probeer het opnieuw.")
    return back


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_approve(request: HttpRequest) -> HttpResponse:
    """De eigenaar bevestigt de administratie die de boekhouder koppelde (V6e)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    form = ApproveAdministrationForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Vink aan dat dit jouw administratie is.")
    else:
        try:
            label = approve(
                tenant,
                seen=form.cleaned_data["administration"],
                actor=request.user,
                request=request,
            )
            messages.success(request, f"Bevestigd: MadeFlow boekt in {label}.")
        except NothingToApprove as exc:
            messages.info(request, str(exc))
    state = wizard_state(tenant)
    return redirect(f"{reverse('orders:setup_wizard')}?step={state.first_open}")

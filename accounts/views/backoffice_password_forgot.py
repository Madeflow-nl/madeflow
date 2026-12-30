"""Wachtwoord vergeten voor medewerkers: het aanvraagscherm (alleen HTTP).

De zoekregel, het log en de wachtrij zitten in
`core.services.staff_password_forgot.request_staff_password_link`; de invoer gaat door
`StaffPasswordForgotForm`. Deze view maakt geen sessie en stuurt nergens heen.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils.translation import gettext as _
from django_ratelimit.core import is_ratelimited
from django_ratelimit.decorators import ratelimit

from accounts.forms import StaffPasswordForgotForm
from api.turnstile import verify_turnstile
from core.services.staff_password_forgot import request_staff_password_link

TEMPLATE = "auth/password_forgot.html"
# Per internetaansluiting (alle POSTs) en per ingevuld adres binnen één bakkerij.
IP_RATE = "5/h"
ADRES_RATE = "3/h"
ADRES_GROUP = "staff_password_forgot_adres"


def _te_vaak(request: HttpRequest) -> HttpResponse:
    return render(request, TEMPLATE, {"toestand": "te_vaak"}, status=429)


@ratelimit(key="ip", rate=IP_RATE, method="POST", block=False)  # type: ignore[untyped-decorator]
def backoffice_password_forgot(request: HttpRequest) -> HttpResponse:
    """Toon het aanvraagformulier en neem een aanvraag aan.

    Contract:
    - Een geldige aanvraag geeft altijd de toestand "verstuurd" met status 200, of het
      adres nu bij een medewerker hoort of niet; het adres wordt niet teruggetoond.
    - Meer dan vijf POSTs per uur vanaf één IP-adres, of meer dan drie aanvragen per
      uur voor hetzelfde adres bij deze bakkerij: toestand "te_vaak" (429), de service
      wordt niet aangeroepen. De rem op het adres telt de invoer, niet of het adres
      bestaat, en verraadt dus niets.
    - Turnstile wordt getoetst met `verify_turnstile`; geweigerd = 403 en geen aanroep
      van de service. Zonder `TURNSTILE_SECRET_KEY` slaat `verify_turnstile` de toets
      over (zoals op de webshop); de twee remmen hierboven gelden dan nog steeds.
    - Zonder bakkerij bij het adres: zelfde antwoord, geen aanroep van de service.
    """
    tenant = getattr(request, "tenant", None)
    if request.method != "POST":
        form = StaffPasswordForgotForm(tenant=tenant)
        return render(request, TEMPLATE, {"toestand": "formulier", "form": form})

    if getattr(request, "limited", False):
        return _te_vaak(request)

    form = StaffPasswordForgotForm(request.POST, tenant=tenant)
    if not form.is_valid():
        return render(request, TEMPLATE, {"toestand": "formulier", "form": form})

    if not verify_turnstile(form.cleaned_data["turnstile_token"]):
        fout = _("De beveiligingscontrole lukte niet. Probeer het nog een keer.")
        context = {"toestand": "formulier", "form": form, "fout": fout}
        return render(request, TEMPLATE, context, status=403)

    email: str = form.cleaned_data["email"]
    if tenant is not None:
        sleutel = f"{tenant.pk}:{email.strip().lower()}"
        if is_ratelimited(
            request,
            group=ADRES_GROUP,
            key=lambda _group, _request: sleutel,
            rate=ADRES_RATE,
            method=("POST",),
            increment=True,
        ):
            return _te_vaak(request)
        request_staff_password_link(tenant=tenant, email=email, request=request)

    return render(request, TEMPLATE, {"toestand": "verstuurd"})

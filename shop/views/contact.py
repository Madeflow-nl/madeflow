"""Publieke view voor het contactformulier op de tenant-site.

Alleen HTTP-afhandeling: gate, form-binding, service-aanroep, terug naar de
pagina. Opslaan en mailen zit in ``shop.services.contact``.
"""

from __future__ import annotations

from django.contrib import messages
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from shop.forms import ContactBerichtForm
from shop.services.contact import opslaan_en_mailen


@require_http_methods(["POST"])
@ratelimit(key="ip", rate="5/h", method="POST", block=True)  # type: ignore[untyped-decorator]
def contact_versturen(request: HttpRequest) -> HttpResponse:
    """Verwerk een bericht uit het contactblok en ga terug naar de pagina.

    Alleen POST: het formulier hoort bij een contactblok op een pagina, er is
    geen losse contactpagina om naartoe te vallen.
    """
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404

    form = ContactBerichtForm(request.POST, tenant=tenant)
    terug = ""
    if form.is_valid():
        opslaan_en_mailen(
            tenant=tenant,
            naam=form.cleaned_data["naam"],
            email=form.cleaned_data["email"],
            bericht=form.cleaned_data["bericht"],
        )
        terug = form.cleaned_data.get("terug", "")
        messages.success(request, gettext("Bedankt, je bericht is verstuurd."))
    else:
        # Bij een ongeldig formulier landen we op de homepage: de terug-waarde
        # is dan niet gevalideerd, en die zonder controle volgen zou precies de
        # open redirect zijn die we hierboven dichthouden.
        messages.error(request, "Er ontbreekt nog iets. Kijk je even na?")

    # Terug naar de pagina waar het formulier stond, maar alleen als die van
    # onszelf is: een open redirect is een phishing-ingang.
    if terug and url_has_allowed_host_and_scheme(
        terug, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(terug)
    return redirect("shop-home")

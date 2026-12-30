"""Kassa Profiel-view (kassa.<tenant>): medewerker stelt zijn eigen voornaam in.

Aparte module zodat kassa/views.py (POS-afrekenen) en core/views.py (god-file)
niet groeien. Post-auth scherm: elke ingelogde medewerker van deze bakkerij
(cashier-rol of hoger) zet zijn eigen voornaam + logt uit. De business-logica
(uniek-per-tenant, fail-closed) leeft in accounts/services/profiel.py (COMMIT_3);
deze view doet alleen HTTP: form binden -> service -> PRG-redirect.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.shortcuts import redirect, render
from django.utils.translation import gettext

from accounts.forms import VoornaamForm
from accounts.services.profiel import set_voornaam
from core.mixins import role_required
from core.models import TenantStaff
from kassa.rechten import mag_request

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse

# kassa.urls is de host-root-urlconf (geen namespace); literale paden net als
# in views_pin.py. login_url verwijst naar de KASSA-login, niet de backoffice.
_LOGIN_PATH = "/login/"


def _rechten(request: HttpRequest) -> dict[str, bool]:
    """Welke knoppen deze medewerker in het profiel ziet (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT)."""
    return {
        "mag_derving": mag_request(request, "derving"),
        "mag_kastelling": mag_request(request, "kastelling"),
        "mag_dagrapport": mag_request(request, "dagrapport"),
    }


@login_required(login_url=_LOGIN_PATH)
@role_required(TenantStaff.ROLE_CASHIER)
def profiel(request: HttpRequest) -> HttpResponse:
    """Profiel: toon + verwerk de voornaam van de ingelogde medewerker.

    GET rendert de form met de huidige voornaam; POST bindt `VoornaamForm`
    (tenant + user uit de request), roept `set_voornaam` aan en doet een
    PRG-redirect met een succes-melding. Alles via de form (geen
    request.POST.get); de uniek-per-tenant-regel zit in form + service.
    """
    tenant = getattr(request, "tenant", None)
    user = request.user
    if tenant is None or not isinstance(user, User):
        return redirect(_LOGIN_PATH)

    if request.method == "POST":
        form = VoornaamForm(request.POST, tenant=tenant, user=user)
        if form.is_valid():
            set_voornaam(user, tenant, form.cleaned_data["first_name"])
            messages.success(request, gettext("Je voornaam is opgeslagen."))
            return redirect("profiel")
    else:
        form = VoornaamForm(initial={"first_name": user.first_name}, tenant=tenant, user=user)

    return render(request, "kassa/profiel.html", {"form": form, **_rechten(request)})

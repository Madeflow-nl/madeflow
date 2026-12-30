"""Kassa Dagafsluiten-view (kassa.<tenant>): over-aantallen per product invoeren.

Een rustig eind-dag-scherm, bereikt vanuit het account/profiel-menu. Standalone
pagina (kpin-card-familie), server-rendered form zodat het ook zonder JavaScript
werkt (progressive enhancement: +/- stepper). De relevante-set-query en het
wegschrijven zitten in ``kassa/services/dagafsluiten.py``; deze view doet alleen
HTTP: form binden -> service -> PRG-redirect.

Je sluit standaard vandaag af, maar je kunt tot ``DAGAFSLUIT_TERUGBLIK_DAGEN``
dagen terug (vergeten derving alsnog invullen). De gekozen dag komt binnen via
``DagafsluitDatumForm`` (GET-navigatie en als verborgen veld bij het opslaan) en
wordt fail-closed gevalideerd: buiten het venster = niets schrijven.
"""

from __future__ import annotations

from datetime import date as date_cls
from datetime import timedelta
from typing import TYPE_CHECKING

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext
from django.views.decorators.http import require_http_methods

from core.mixins import role_required
from core.models import TenantStaff
from forecasting.services.events import is_day_anomaly, set_day_anomaly
from kassa.forms import DAGAFSLUIT_TERUGBLIK_DAGEN, DagafsluitDatumForm, DagafsluitenForm
from kassa.rechten import recht_vereist
from kassa.services.dagafsluiten import relevant_products_for_day, save_dagafsluiten
from kassa.services.tafelplan import open_tables_overview

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse

# kassa.urls is de host-root-urlconf (geen namespace); literale paden net als in
# views_profiel.py. login_url verwijst naar de KASSA-login, niet de backoffice.
_LOGIN_PATH = "/login/"


def _dag_url(dag: date_cls, vandaag: date_cls) -> str:
    """De pagina-URL voor `dag`: kaal voor vandaag, met ?datum= voor een dag terug."""
    basis = reverse("dagafsluiten")
    return basis if dag == vandaag else f"{basis}?datum={dag.isoformat()}"


@login_required(login_url=_LOGIN_PATH)
@role_required(TenantStaff.ROLE_CASHIER)
@recht_vereist("derving")
@require_http_methods(["GET", "POST"])
def dagafsluiten(request: HttpRequest) -> HttpResponse:
    """Toon + verwerk het dagafsluiten van de gekozen dag (default vandaag).

    De dag komt uit ``DagafsluitDatumForm``; buiten het terugblik-venster of in de
    toekomst = fail-closed weigeren (melding + terug naar vandaag), ook bij POST, zodat
    er nooit derving op een verkeerde dag landt. GET rendert de form met de producten
    van die dag (voorgevuld met de al ingevoerde over-standen). POST bindt
    ``DagafsluitenForm``, schrijft via ``save_dagafsluiten`` en doet een PRG-redirect
    terug naar dezelfde dag. Idempotent per dag: opnieuw opslaan overschrijft.
    """
    tenant = getattr(request, "tenant", None)
    user = request.user
    if tenant is None or not isinstance(user, User):
        return redirect(_LOGIN_PATH)

    vandaag = timezone.localdate()
    datum_form = DagafsluitDatumForm(request.POST if request.method == "POST" else request.GET)
    if not datum_form.is_valid():
        messages.error(request, str(datum_form.errors["datum"][0]))
        return redirect("dagafsluiten")
    dag = datum_form.cleaned_data["datum"]
    regels = relevant_products_for_day(tenant=tenant, on_date=dag)

    if request.method == "POST":
        form = DagafsluitenForm(request.POST, regels=regels)
        if form.is_valid():
            save_dagafsluiten(tenant=tenant, overs=form.cleaned_overs(), actor=user, on_date=dag)
            set_day_anomaly(
                tenant=tenant,
                day=dag,
                is_anomalie=form.cleaned_data["is_uitschieter"],
                actor=user,
            )
            messages.success(request, gettext("Dagafsluiten opgeslagen."))
            return redirect(_dag_url(dag, vandaag))
    else:
        form = DagafsluitenForm(
            regels=regels, initial={"is_uitschieter": is_day_anomaly(tenant, dag)}
        )

    vorige = dag - timedelta(days=1)
    vroegste = vandaag - timedelta(days=DAGAFSLUIT_TERUGBLIK_DAGEN)
    # Een tafel die om sluitingstijd nog openstaat is geld dat nog binnen moet
    # komen. Alleen bij het afsluiten van vandaag: bij een dag terug zegt de
    # zaal van nu niets over die dag.
    open_tafels = open_tables_overview(tenant=tenant) if dag == vandaag else []
    return render(
        request,
        "kassa/dagafsluiten.html",
        {
            "form": form,
            "regels": regels,
            "dag": dag,
            "vandaag": vandaag,
            "is_vandaag": dag == vandaag,
            "vroegste": vroegste,
            "terugblik_dagen": DAGAFSLUIT_TERUGBLIK_DAGEN,
            "vorige_url": _dag_url(vorige, vandaag) if vorige >= vroegste else "",
            "volgende_url": _dag_url(dag + timedelta(days=1), vandaag) if dag < vandaag else "",
            "open_tafels": open_tafels,
        },
    )

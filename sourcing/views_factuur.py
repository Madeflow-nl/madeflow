"""Schermen en acties rond de inkoopfactuur: afstemmen en prijzen overnemen.

De factuur komt weken na de levering binnen. Dit scherm zet naast elkaar wat de factuur
zegt en wat de bakker zelf vastlegde, en pas op akkoord landen de prijzen. Tenant-scoped
op ``request.tenant``, bakker-rol, geen superuser-pad.
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit

from core.mixins import role_required
from core.models import TenantStaff
from core.services.activity_log import log_activity
from sourcing.forms import (
    FactuurLeverancierForm,
    FactuurPrijzenForm,
    FactuurregelLeveringForm,
)
from sourcing.models import Inkoopfactuur, InkoopfactuurRegel
from sourcing.services.factuur_intake import (
    FactuurregelLeveringError,
    PrijsVragen,
    bereken_totalen,
    maak_levering_uit_factuurregel,
    neem_prijzen_over,
    regel_bedrag,
)
from sourcing.services.factuur_match import (
    Afstemming,
    kandidaat_regels,
    koppel_factuurregels,
)
from sourcing.services.vragen import Vraag


def _factuur_voor_tenant(request: HttpRequest, factuur_id: int) -> Inkoopfactuur | None:
    """De factuur binnen de tenant van dit verzoek, of ``None``."""
    tenant = request.tenant  # type: ignore[attr-defined]
    factuur: Inkoopfactuur | None = (
        Inkoopfactuur.objects.for_tenant(tenant).filter(pk=factuur_id).first()
    )
    return factuur


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def factuur_prijzen_overnemen(request: HttpRequest, factuur_id: int) -> HttpResponse:
    """Zet de prijzen van deze factuur op de gekoppelde leveringsregels.

    POST /leveringen/facturen/<id>/prijzen/ - de akkoord-stap. Alleen prijzen; aantallen
    blijven van de bakker. Bij een onlogische prijs komt het scherm terug met een vraag. Post/Redirect/Get, zodat verversen niets herhaalt.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    factuur = _factuur_voor_tenant(request, factuur_id)
    if factuur is None:
        messages.error(request, _("Deze factuur bestaat niet meer."))
        return redirect(reverse("sourcing:facturen_page"))

    form = FactuurPrijzenForm(request.POST)
    form.is_valid()
    antwoorden = form.cleaned_data["antwoorden"]
    try:
        aantal = neem_prijzen_over(factuur, actor=request.user, antwoorden=antwoorden)
    except PrijsVragen as exc:
        # Niets overgenomen: hetzelfde scherm, nu met de vragen bij de knop.
        factuur.refresh_from_db()
        return _toon_afstemmen(request, factuur, vragen=exc.vragen, antwoorden=antwoorden)
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="inkoopfactuur_prijzen_overgenomen",
        target_type="inkoopfactuur",
        target_id=factuur.pk,
        target_label=f"Factuur {factuur.pk}",
        changes=(
            {
                "antwoorden": {
                    "old": "",
                    "new": ", ".join(f"{k} = {w}" for k, w in antwoorden.items()),
                }
            }
            if antwoorden
            else None
        ),
        request=request,
    )
    if aantal:
        messages.success(
            request, _("%(aantal)s prijzen overgenomen uit de factuur.") % {"aantal": aantal}
        )
    else:
        messages.warning(
            request,
            _("Er stonden geen gekoppelde regels met een bruikbare prijs op deze factuur."),
        )
    return redirect(reverse("sourcing:factuur_afstemmen_page", args=[factuur.pk]))


def _rij_status(stap: Afstemming) -> str:
    """Wat het scherm van deze regel mag zeggen: open, onvergelijkbaar, verschil of klopt.

    "Klopt" is groen en betekent dat factuur en eigen invoer op hetzelfde aantal uitkomen.
    Kon er niet vergeleken worden (een van beide aantallen ontbreekt), dan is dat een
    eigen uitkomst: een uitzondering mag nooit als bevestiging tellen.
    """
    if stap.leveringsregel is None:
        return "open"
    if stap.aantal_verschil is None:
        return "onvergelijkbaar"
    if stap.aantal_verschil != 0:
        return "verschil"
    return "klopt"


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def facturen_page(request: HttpRequest) -> HttpResponse:
    """Overzicht van de inkoopfacturen, met de upload ernaast."""
    tenant = request.tenant  # type: ignore[attr-defined]
    facturen = (
        Inkoopfactuur.objects.for_tenant(tenant)
        .select_related("supplier")
        .prefetch_related("regels")[:50]
    )
    return render(request, "sourcing/facturen.html", {"facturen": facturen})


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@require_GET
def factuur_afstemmen_page(request: HttpRequest, factuur_id: int) -> HttpResponse:
    """De factuur naast de eigen invoer: wat klopt, wat verschilt, wat ontbreekt.

    Koppelt bij elk bezoek opnieuw (idempotent), zodat een levering die je ná de upload
    invoerde alsnog gevonden wordt.
    """
    factuur = _factuur_voor_tenant(request, factuur_id)
    if factuur is None:
        messages.error(request, _("Deze factuur bestaat niet meer."))
        return redirect(reverse("sourcing:facturen_page"))
    return _toon_afstemmen(request, factuur)


def _toon_afstemmen(
    request: HttpRequest,
    factuur: Inkoopfactuur,
    *,
    vragen: list[Vraag] | None = None,
    antwoorden: dict[str, str] | None = None,
) -> HttpResponse:
    """Render het afstemscherm, met de open vragen over onlogische prijzen als die er zijn."""
    afstemming = koppel_factuurregels(factuur)
    rijen = [
        {
            "regel": stap.factuurregel,
            "leveringsregel": stap.leveringsregel,
            "levering": stap.leveringsregel.levering if stap.leveringsregel else None,
            "verschil": stap.aantal_verschil,
            "status": _rij_status(stap),
            "bedrag": regel_bedrag(stap.factuurregel),
        }
        for stap in afstemming
    ]
    tenant = request.tenant  # type: ignore[attr-defined]
    return render(
        request,
        "sourcing/factuur_afstemmen.html",
        {
            "factuur": factuur,
            "rijen": rijen,
            "totalen": bereken_totalen(factuur),
            "niet_op_de_factuur": kandidaat_regels(factuur),
            "levering_form": FactuurregelLeveringForm(tenant=tenant),
            "leverancier_form": FactuurLeverancierForm(tenant=tenant),
            "vragen": [
                {"vraag": vraag, "antwoord": (antwoorden or {}).get(vraag.sleutel)}
                for vraag in vragen or []
            ],
        },
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="60/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def factuurregel_levering_maken(
    request: HttpRequest, factuur_id: int, regel_id: int
) -> HttpResponse:
    """Maak alsnog een levering voor een factuurregel die er geen had.

    POST /leveringen/facturen/<id>/regel/<regel_id>/levering/ - zo werk je een oude
    stapel facturen weg: wat nooit is ingevoerd wordt hier alsnog een levering, met de
    factuur als bron. ADR-0002: de view bindt aan het formulier.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    factuur = _factuur_voor_tenant(request, factuur_id)
    if factuur is None:
        messages.error(request, _("Deze factuur bestaat niet meer."))
        return redirect(reverse("sourcing:facturen_page"))

    terug = redirect(reverse("sourcing:factuur_afstemmen_page", args=[factuur.pk]))
    regel = InkoopfactuurRegel.objects.filter(factuur=factuur, pk=regel_id).first()
    if regel is None:
        messages.error(request, _("Deze factuurregel bestaat niet meer."))
        return terug

    form = FactuurregelLeveringForm(request.POST, tenant=tenant)
    if not form.is_valid():
        messages.error(request, _("Kies een ingredient om de levering van te maken."))
        return terug

    try:
        leveringsregel = maak_levering_uit_factuurregel(regel, form.cleaned_data["ingredient"])
    except FactuurregelLeveringError as exc:
        messages.error(request, str(exc))
        return terug

    log_activity(
        tenant=tenant,
        actor=request.user,
        action="levering_uit_factuurregel",
        target_type="levering",
        target_id=leveringsregel.levering_id,
        target_label=regel.ruwe_naam,
        request=request,
    )
    messages.success(
        request,
        _("Levering aangemaakt voor %(naam)s. Dezelfde naam koppelt voortaan vanzelf.")
        % {"naam": regel.ruwe_naam},
    )
    return terug


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_BAKER)
@ratelimit(key="user", rate="30/m", method="POST", block=True)  # type: ignore[untyped-decorator]
@require_POST
def factuur_leverancier_zetten(request: HttpRequest, factuur_id: int) -> HttpResponse:
    """Zet of corrigeer de leverancier op een factuur.

    POST /leveringen/facturen/<id>/leverancier/ - de AI kan de kop misleze of helemaal
    geen leverancier vinden, en dan zoekt het afstemscherm bij de verkeerde (of bij geen)
    leverancier naar leveringen. Zonder deze weg lijkt de hele factuur ongedekt en zou de
    bakker leveringen dubbel gaan invoeren.
    """
    tenant = request.tenant  # type: ignore[attr-defined]
    factuur = _factuur_voor_tenant(request, factuur_id)
    if factuur is None:
        messages.error(request, _("Deze factuur bestaat niet meer."))
        return redirect(reverse("sourcing:facturen_page"))

    terug = redirect(reverse("sourcing:factuur_afstemmen_page", args=[factuur.pk]))
    form = FactuurLeverancierForm(request.POST, tenant=tenant)
    if not form.is_valid():
        messages.error(request, _("Kies een leverancier."))
        return terug

    factuur.supplier = form.cleaned_data["supplier"]
    factuur.save(update_fields=["supplier", "updated_at"])
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="inkoopfactuur_leverancier_gezet",
        target_type="inkoopfactuur",
        target_id=factuur.pk,
        target_label=factuur.supplier.name,
        request=request,
    )
    messages.success(request, _("Leverancier gezet op %(naam)s.") % {"naam": factuur.supplier.name})
    return terug

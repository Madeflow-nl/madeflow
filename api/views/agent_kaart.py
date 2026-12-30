"""Kaart "Agent-toegang (MCP)" op de tab Koppelingen (docs/features/agent-ingang.md).

Alleen HTTP: context opbouwen en POST's naar de services sturen. De tab zelf is alleen voor
owners (``SettingsRouterView.required_role``). Het geheim van een nieuwe sleutel staat één
request lang in de sessie en wordt bij de eerstvolgende weergave eruit gehaald.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.conf import settings
from django.contrib import messages
from django.http import HttpRequest
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_noop

from accounts.services.hercontrole import bevestig, is_vers, vergeet
from api.forms import (
    AgentInstellingForm,
    AgentIntrekForm,
    AgentLogFilterForm,
    AgentSleutelForm,
    AgentTerugzetForm,
    AgentToegangForm,
    AgentVrijgevenForm,
)
from api.models import AgentScope, AgentToken
from api.services import agent_instelling, agent_ontgrendel, agent_oproeplog, agent_terugzetten
from api.services.agent_token import geef_uit, trek_in, zet_ingang
from products.models import Product

NIEUW_GEHEIM = "agent_nieuw_geheim"
BINNENKORT = timedelta(days=7)
BADGES = {
    AgentScope.BESTELLINGEN_LEZEN: gettext_noop("Bestellingen bekijken"),
    AgentScope.BESTELLINGEN_REGELS: gettext_noop("Regels aanpassen"),
    AgentScope.CAPACITEIT_OVERRULEN: gettext_noop("Mag volle dag overschrijden"),
    AgentScope.BEHEER: "Alles behalve de rode lijst",
    AgentScope.INKOOP_LEZEN: "Inkoop bekijken",
    AgentScope.INKOOP_SCHRIJVEN: "Inkoop invoeren",
    AgentScope.BOEKINGSDAG_DICHT: "Boekingsdag dichtzetten",
}
LOG_POSTS = ("agent_terugzetten", "agent_vrijgeven")


def _boekingsproducten(tenant: Any) -> list[tuple[int, str]]:
    """Keuze voor een websitesleutel: de boekingsproducten van deze bakkerij (1 query)."""
    return list(
        Product.objects.for_tenant(tenant)
        .filter(is_boeking=True, is_archived=False)
        .order_by("name")
        .values_list("pk", "name")[:50]
    )


def _ontgrendeld_tot(token: AgentToken) -> Any:
    if not token.heeft_scope(AgentScope.BEHEER):
        return None
    periode = agent_ontgrendel.actieve(token.pk)
    return periode.tot if periode else None


def kaart_context(request: HttpRequest) -> dict[str, Any]:
    tenant = request.tenant  # type: ignore[attr-defined]
    nu = timezone.now()
    sleutels = []
    for token in AgentToken.objects.for_tenant(tenant).order_by("revoked_at", "-created_at")[:30]:
        actief = token.is_bruikbaar(nu)
        sleutels.append(
            {
                "id": token.pk,
                "label": token.label,
                "prefix": token.prefix,
                "rechten": [(s, _(BADGES[s]) if s in BADGES else s) for s in token.scopes],
                "actief": actief,
                "verloopt_op": token.verloopt_op,
                "binnenkort": actief and token.verloopt_op - nu <= BINNENKORT,
                "ingetrokken_op": token.revoked_at,
                "laatst_gebruikt": token.last_used_at,
                "beheer": token.heeft_scope(AgentScope.BEHEER),
                "gepauzeerd": token.gepauzeerd_op is not None,
                "ontgrendeld_tot": _ontgrendeld_tot(token),
            }
        )
    week = agent_oproeplog.samenvatting_per_sleutel(tenant, [s["id"] for s in sleutels])
    for sleutel in sleutels:
        sleutel["week"] = week.get(sleutel["id"], {"aanroepen": 0, "geweigerd": 0})
    return {
        "agent_platform_aan": bool(getattr(settings, "AGENT_API_ENABLED", False)),
        "agent_aan": tenant.agent_api_actief,
        "agent_instelling": agent_instelling.lees(tenant),
        "agent_actief": [s for s in sleutels if s["actief"]],
        "agent_inactief": [s for s in sleutels if not s["actief"]],
        "agent_nieuw": request.session.pop(NIEUW_GEHEIM, None),
        "agent_boekingsproducten": _boekingsproducten(tenant),
        "agent_rechten": [
            (
                AgentScope.BESTELLINGEN_LEZEN,
                _("Bestellingen bekijken"),
                _(
                    "Bestellingen en producten opzoeken en lezen. Telefoonnummers en e-mailadressen ziet de AI-assistent niet."
                ),
            ),
            (
                AgentScope.BESTELLINGEN_REGELS,
                _("Bestelregels aanpassen"),
                _(
                    "Een product toevoegen of een aantal wijzigen. De AI-assistent stelt het eerst voor, jij bevestigt elke wijziging zelf. De klant krijgt geen mail."
                ),
            ),
            (
                AgentScope.CAPACITEIT_OVERRULEN,
                _("Een volle dag toch vullen"),
                _(
                    "Een regel toevoegen ook als je bakcapaciteit voor die dag al op is. De AI-assistent moet altijd een reden opgeven."
                ),
            ),
            (
                AgentScope.BEHEER,
                "Alles behalve de rode lijst",
                "Recepten, producten, voorraad, inkoop en planning direct aanpassen; mail aan klanten, prijzen en annuleren alleen na jouw akkoord. Werkt pas na een dagelijkse code uit je authenticator. Medewerkers, betalingen en koppelingen nooit.",
            ),
            (
                AgentScope.INKOOP_LEZEN,
                "Inkoop bekijken",
                "Leveringen, bonnen en ingrediënten opzoeken. Alleen voor een aparte inkoopsleutel: niet samen met bestellingen of 'alles behalve de rode lijst', en hooguit 30 dagen geldig.",
            ),
            (
                AgentScope.INKOOP_SCHRIJVEN,
                "Inkoop invoeren",
                "Bonnen aanbieden, regels koppelen en leveringen bevestigen, zonder dagelijkse code. De server weigert een levering die niet rondrekent, te zwaar is of een onbekend gewicht heeft. Hooguit 200 acties per uur.",
            ),
            (
                AgentScope.BOEKINGSDAG_DICHT,
                "Boekingsdagen dichtzetten (website)",
                "Voor je eigen website: zien welke dagen van één boeking (zoals een workshop) al bezet zijn, en een vrije dag dichtzetten als hij daar geboekt wordt. Hooguit 3 dagen per dag, met een mail bij elke dag. Geen bestellingen, namen of prijzen, nooit openzetten. Alleen als aparte sleutel.",
            ),
        ],
    }


def log_context(request: HttpRequest) -> dict[str, Any]:
    """Context voor "Wat deden de AI-assistenten": gefilterd oproeplog, 50 per pagina."""
    tenant = request.tenant  # type: ignore[attr-defined]
    data = AgentLogFilterForm(request.GET).bruikbaar()
    filters = agent_oproeplog.lees_filters(data, tenant)
    pag, regels = agent_oproeplog.pagina(tenant, filters, data.get("pagina", 1))
    querystring = request.GET.copy()
    querystring.pop("pagina", None)
    logboek_pag, logboek_rijen = agent_terugzetten.pagina(tenant, data.get("pagina", 1))
    return {
        "agent_log": True,
        "logboek_rijen": logboek_rijen,
        "logboek_pagina": logboek_pag,
        "logboek_keten": agent_terugzetten.keten_status(tenant),
        "log_regels": regels,
        "log_pagina": pag,
        "log_filters": filters,
        "log_querystring": querystring.urlencode(),
        "log_sleutels": list(
            AgentToken.objects.for_tenant(tenant).order_by("-created_at").values("id", "label")[:50]
        ),
        "log_acties": [(code, _(naam)) for code, naam in agent_oproeplog.ACTIES.items()],
        "log_uitkomsten": [(code, _(naam)) for code, naam in agent_oproeplog.UITKOMSTEN.items()],
    }


def is_agent_post(request: HttpRequest) -> bool:
    return any(
        k in request.POST
        for k in ("agent_toggle", "agent_nieuw", "agent_intrekken", "agent_instelling", *LOG_POSTS)
    )


def is_log_post(request: HttpRequest) -> bool:
    """Na deze POST's hoort de eigenaar terug op het logboek te landen."""
    return any(k in request.POST for k in LOG_POSTS)


def verwerk_post(request: HttpRequest) -> str:
    tenant = request.tenant  # type: ignore[attr-defined]
    user = request.user
    if not getattr(settings, "AGENT_API_ENABLED", False):
        messages.error(request, _("Agent-toegang is tijdelijk uitgeschakeld door MadeFlow."))
        return "handled"
    try:
        if "agent_toggle" in request.POST:
            toegang = AgentToegangForm(request.POST)
            aan = bool(toegang.is_valid() and toegang.cleaned_data["agent_aan"])
            zet_ingang(tenant=tenant, aan=aan, door=user, request=request)  # type: ignore[arg-type]
            messages.success(
                request,
                _("Agent-toegang staat aan.") if aan else _("Agent-toegang staat uit."),
            )
        elif "agent_instelling" in request.POST:
            instelling_form = AgentInstellingForm(request.POST)
            if instelling_form.is_valid():
                agent_instelling.zet(
                    tenant=tenant,
                    door=user,  # type: ignore[arg-type]
                    anker_ontvanger=instelling_form.cleaned_data["anker_ontvanger"],
                    mail_groet=instelling_form.cleaned_data["mail_groet"],
                    request=request,
                )
                messages.success(request, "Controlegetal en groet opgeslagen.")
            else:
                messages.error(request, "Dat mailadres klopt niet.")
        elif "agent_terugzetten" in request.POST:
            _zet_terug(request)
        elif "agent_vrijgeven" in request.POST:
            if AgentVrijgevenForm(request.POST).is_valid():
                aantal = agent_terugzetten.geef_vrij(tenant, user)  # type: ignore[arg-type]
                messages.success(request, f"{aantal} sleutel(s) weer vrijgegeven.")
        elif "agent_intrekken" in request.POST:
            form = AgentIntrekForm(request.POST)
            if form.is_valid() and trek_in(
                tenant=tenant,
                token_id=form.cleaned_data["agent_intrekken"],
                door=user,  # type: ignore[arg-type]
                request=request,
            ):
                messages.success(request, _("De sleutel is ingetrokken. Hij werkt niet meer."))
            else:
                messages.error(request, _("Deze sleutel kon niet worden ingetrokken."))
        else:
            _maak_sleutel(request)
    except PermissionError as exc:
        messages.error(request, str(exc))
    return "handled"


def _maak_sleutel(request: HttpRequest) -> None:
    form = AgentSleutelForm(request.POST)
    if not form.is_valid():
        for fouten in form.errors.values():
            for fout in fouten:
                messages.error(request, str(fout))
        return
    data = form.cleaned_data
    if not (bevestig(request, data["code"]) and is_vers(request)):
        messages.error(request, _("De 2FA-code klopt niet. Er is geen sleutel gemaakt."))
        return
    vergeet(request)
    try:
        uit = geef_uit(
            tenant=request.tenant,  # type: ignore[attr-defined]
            door=request.user,  # type: ignore[arg-type]
            label=data["label"],
            scopes=list(data["scopes"]),
            dagen=data["dagen"],
            request=request,
            boekingsproduct_id=data.get("boekingsproduct"),
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return
    request.session[NIEUW_GEHEIM] = {"label": uit.token.label, "geheim": uit.geheim}


def _zet_terug(request: HttpRequest) -> None:
    form = AgentTerugzetForm(request.POST)
    if not form.is_valid():
        messages.error(request, "Deze wijziging kon niet worden teruggezet.")
        return
    try:
        uitkomst = agent_terugzetten.zet_terug(
            request.tenant,  # type: ignore[attr-defined]
            form.cleaned_data["agent_terugzetten"],
            request.user,  # type: ignore[arg-type]
        )
    except agent_terugzetten.TerugzetFout as exc:
        messages.error(request, str(exc))
        return
    if uitkomst.gelukt:
        messages.success(request, uitkomst.melding)
        return
    verschil = "; ".join(f"{veld}: {oud} werd {nieuw}" for veld, oud, nieuw in uitkomst.verschil)
    messages.warning(request, f"{uitkomst.melding} {verschil}".strip())

"""Mag de Exact-gebruiker van de koppeling wat MadeFlow doet? (PLAN_BOEKHOUDWIZARD, W2b)

Een boekhouder geeft vaak een beperkte gebruiker (bijvoorbeeld een "mijnkantoorgebruiker") zonder
recht om boekingen in te voeren of dagboeken te beheren. Zonder deze controle blijkt dat pas bij
de eerste mislukte boeking. MadeFlow kan rechten niet zetten (dat vraagt Organization/
administration Beheren, bewust niet aangevraagd); het controleert en zegt wat ontbreekt.

Per aanroep uit ``exact_scopes.CALLS`` (resource en methode) vraagt MadeFlow
``users/UserHasRights?endpoint='<resource>'&action='<METHODE>'``. Bron: kennisbank van Exact
("Tips and Tricks": per endpoint en actie of de gebruiker het mag, true of false) en het
datamodel van Invantive (parameters ``endpoint`` en ``action``). De detailpagina van Exact was
op 1 dec 2026 niet te lezen (storing); de vorm van het antwoord wordt daarom streng gelezen:
alleen een echte true/false telt, al het andere is "niet te lezen" en nooit "in orde".
Echte aanroep met de productie-app (1 dec 2026): HTTP 200 met ``{"d": {"UserHasRights": true}}``.
"""

from __future__ import annotations

import logging
from typing import Any

from django.db import transaction
from django.utils import timezone

from core.exceptions import AccountingSyncError
from orders.services.providers import exact_client as client
from orders.services.providers.exact_scopes import CALLS
from orders.services.setup_wizard.contract import (
    LoginHelp,
    LoginLink,
    RightsHelp,
    RightsReport,
)

logger = logging.getLogger(__name__)

USER_HAS_RIGHTS = "users/UserHasRights"
RIGHTS_KEY = "setup_rights"
# Aanroepen die geen recht van de gebruiker vragen of de controle zelf zijn.
NOT_CHECKED = {"current/Me", USER_HAS_RIGHTS}
UNREADABLE = "MadeFlow kon de rechten in Exact niet lezen. Probeer het later opnieuw."

# Per aanroep wat de bakker en zijn boekhouder lezen. Een nieuwe aanroep in CALLS zonder regel
# hier laat de test falen (orders/tests_exact_rights.py).
LABELS: dict[tuple[str, str], str] = {
    ("system/Divisions", "GET"): "Administraties bekijken",
    ("sync/Deleted", "GET"): "Verwijderde gegevens bekijken",
    ("financial/GLAccounts", "GET"): "Grootboekrekeningen bekijken",
    ("financial/Journals", "GET"): "Dagboeken bekijken",
    ("financial/FinancialPeriods", "GET"): "Boekjaren bekijken",
    ("vat/VATCodes", "GET"): "Btw-codes bekijken",
    ("financialtransaction/CashEntries", "GET"): "Kasboekingen bekijken",
    ("financialtransaction/CashEntries", "POST"): "Kasboekingen invoeren",
    ("financialtransaction/CashEntryLines", "GET"): "Kasboekingen bekijken",
    ("salesentry/SalesEntries", "GET"): "Verkoopboekingen bekijken",
    ("salesentry/SalesEntries", "POST"): "Verkoopboekingen invoeren",
    ("financialtransaction/TransactionLines", "GET"): "Financiële boekingen bekijken",
    ("sync/Financial/TransactionLines", "GET"): "Financiële boekingen bekijken",
    ("cashflow/Receivables", "GET"): "Openstaande posten van klanten bekijken",
    ("crm/Accounts", "GET"): "Relaties bekijken",
    ("crm/Accounts", "POST"): "Relaties aanmaken",
    ("documents/Documents", "GET"): "Documenten bekijken",
    ("documents/Documents", "POST"): "Documenten toevoegen",
    ("documents/Documents", "DELETE"): "Documenten verwijderen",
    ("documents/DocumentAttachments", "POST"): "Documenten toevoegen",
}


# Eisen van Exact zelf (Support Portal, API & Connectivity, 403; gelezen 3 dec 2026) plus de
# weigering bij een One Exact Identity met meer licenties.
LOGIN_HELP = LoginHelp(
    requirements=(
        # Ventoso 4 dec 2026: de boekhouder vergeleek de app-rechten uit de pdf met het
        # rechtenscherm van de gebruiker en vond ze niet. Daarom per vinkje, met tabblad en waarvoor.
        # Gemeten op test (Dev2 Test, 4 dec 2026): met precies deze zeven rollen geeft Exact op alle
        # 21 aanroepen "mag"; zonder de twee leesrollen weigert Exact boekjaren en boekingsregels.
        # Sinds 7 dec 2026 (PLAN_EXACT_KASBOEK) kasboek in plaats van memoriaal, en MadeFlow maakt
        # geen dagboek meer aan: "Financiële stamgegevens beheren" is niet meer nodig. Zes rollen.
        "Een volledige gebruiker. Een MijnKantoor-gebruiker werkt niet.",
        # Proef op test 7 dec 2026: zonder dit vinkje geeft Exact 403 op een kasboeking.
        'Tabblad Financieel: "Kasboekingen invoeren, bewerken en verwijderen", voor de kassadag, '
        "de kastelling en de ontvangsten op facturen in het kasboek.",
        'Tabblad Financieel: "Verkoopboekingen invoeren, bewerken en verwijderen", voor de '
        "facturen.",
        'Tabblad Financieel: "Financiële stamgegevens bekijken", voor de dagboeken, de '
        "rekeningen en de boekjaren.",
        'Tabblad Financieel: "Grootboekrapportage bekijken", om eigen boekingen terug te vinden.',
        'Tabblad Financieel: "Relaties beheren", voor de klant bij een factuur.',
        'Tabblad Algemeen: "Documenten aanmaken, bijwerken en verwijderen", voor de pdf bij de '
        "factuur.",
        "Meer rechten zijn niet nodig. Geeft Exact rechten per administratie, zet ze dan ook daar "
        "aan. Na het koppelen kijkt MadeFlow bij Exact of alles mag en zegt welk vinkje ontbreekt.",
        # Proef op test 4 dec 2026: Exact weigert een One Exact Identity met meer gebruikers. Zeg
        # duidelijk dat het een regel van Exact is (keuze eigenaar), en wat dan wel werkt.
        "Een login met één gebruiker. Hangen er aan je login meer gebruikers, bijvoorbeeld van "
        "meer klanten, dan weigert Exact de koppeling. Dat is een regel van Exact, niet van "
        "MadeFlow. Maak dan in de administratie een aparte gebruiker aan voor de koppeling.",
    ),
    links=(
        LoginLink(
            "Open Exact Online",
            "https://start.exactonline.nl/",
            "Heb je zelf Exact? Maak de gebruiker aan bij Stamgegevens > Gebruikers > Overzicht > "
            "Nieuw, en geef daarna de rechten.",
        ),
        LoginLink(
            "Bekijk Exact Online Boekhouden",
            "https://www.exact.com/nl/bedrijven/boekhouden",
            "Nog geen Exact? Overleg eerst met je boekhouder; vaak loopt het abonnement via het "
            "kantoor.",
        ),
    ),
)

# Wat er misgaat zonder dit recht. Alleen de boekingen zelf; de rest valt onder de algemene zin.
_CONSEQUENCES = {
    "Verkoopboekingen invoeren": "Zonder dit recht komen je facturen niet in Exact.",
    "Kasboekingen invoeren": "Zonder dit recht komt je kassadag niet in het kasboek in Exact.",
}
# Per recht het tabblad en de rol in Exact. Memoriaal was bewezen (3 dec 2026: vinkje uit geeft 403,
# aan niet meer). De andere noemt Exact-support (05753331, 3 dec 2026); soms geeft een andere rol het
# recht ook: zonder "Verkoopboekingen invoeren" lukte een verkoopboeking op de testadministratie.
_FINANCIAL, _GENERAL = "Financieel", "Algemeen"
_ROLES = {
    # Bewezen op test 7 dec 2026: vinkje uit geeft 403 en UserHasRights False, aan werkt het.
    "Kasboekingen invoeren": (_FINANCIAL, "Kasboekingen invoeren, bewerken en verwijderen"),
    "Verkoopboekingen invoeren": (
        _FINANCIAL,
        "Verkoopboekingen invoeren, bewerken en verwijderen",
    ),
    # Gemeten op test 4 dec 2026 (UserHasRights per rol aan en uit).
    "Boekjaren bekijken": (_FINANCIAL, "Financiële stamgegevens bekijken"),
    "Financiële boekingen bekijken": (_FINANCIAL, "Grootboekrapportage bekijken"),
    "Relaties bekijken": (_FINANCIAL, "Relaties beheren"),
    "Relaties aanmaken": (_FINANCIAL, "Relaties beheren"),
    "Documenten toevoegen": (_GENERAL, "Documenten aanmaken, bijwerken en verwijderen"),
    "Documenten verwijderen": (_GENERAL, "Documenten aanmaken, bijwerken en verwijderen"),
}


def rights_help(report: RightsReport) -> RightsHelp:
    """Gevolg en oplossing bij ontbrekende rechten, voor de eigenaar en zijn boekhouder."""
    consequences = tuple(_CONSEQUENCES[m] for m in report.missing if m in _CONSEQUENCES)
    steps = [
        "Gebruik een volledige gebruiker. Een MijnKantoor-gebruiker werkt niet.",
        "In Exact: Stamgegevens > Gebruikers > Overzicht > kies de gebruiker > Rechten.",
    ]
    # dict.fromkeys: twee rechten kunnen dezelfde rol vragen.
    roles = dict.fromkeys(_ROLES[m] for m in report.missing if m in _ROLES)
    steps += [f'Zet op het tabblad {tab} in elk geval "{role}" aan.' for tab, role in roles]
    if roles:
        # Proef 4 dec 2026: een rol die alleen algemeen aanstond en per administratie uit, telde niet.
        steps.append("Geeft Exact rechten per administratie, zet de vinkjes dan ook daar aan.")
    return RightsHelp(
        consequences=consequences or ("Zonder deze rechten kan MadeFlow niet alles boeken.",),
        steps=tuple(steps),
    )


def checks() -> list[tuple[str, str]]:
    """Elke (resource, methode) die MadeFlow gebruikt en die een recht van de gebruiker vraagt."""
    return sorted(
        (resource, method)
        for resource, (_scope, methods) in CALLS.items()
        if resource not in NOT_CHECKED
        for method in methods
    )


def _answer(body: Any) -> bool:
    """True of false uit het antwoord; elke andere vorm is onleesbaar (fail-closed)."""
    d = body.get("d") if isinstance(body, dict) else None
    if isinstance(d, dict) and isinstance(d.get("results"), list) and len(d["results"]) == 1:
        d = d["results"][0]
    if isinstance(d, bool):
        return d
    if isinstance(d, dict):
        values = [v for k, v in d.items() if k != "__metadata"]
        if len(values) == 1 and isinstance(values[0], bool):
            return values[0]
    raise client.ExactUnreadable("Exact gaf een onleesbaar antwoord op de rechtencontrole")


def has_right(config: Any, resource: str, method: str) -> bool:
    path = f"{USER_HAS_RIGHTS}?endpoint='{resource}'&action='{method}'"
    return _answer(client.get_body(config, path))


def _now() -> str:
    return timezone.localtime().strftime("%d-%m-%Y %H:%M")


def check_rights(config: Any) -> RightsReport:
    """Vraag Exact per aanroep of de gebruiker het mag, en bewaar de uitkomst bij de koppeling."""
    missing: list[str] = []
    try:
        for resource, method in checks():
            label = LABELS[(resource, method)]
            if label not in missing and not has_right(config, resource, method):
                missing.append(label)
        report = RightsReport(checked_on=_now(), missing=tuple(missing))
    except AccountingSyncError:
        report = RightsReport(checked_on=_now(), error=UNREADABLE)
    _store(config, report)
    return report


def check_rights_after_connect(config: Any) -> None:
    """Rechtencontrole direct na het koppelen (W2b): de eigenaar hoeft niet eerst op de knop.

    Zo staat bij een boekhouderlink de uitkomst er al (proef testserver 2 dec). Het koppelen zelf
    is dan al af; mislukt de controle onverwacht, dan blijft de koppeling staan en zegt stap 2
    "Nog niet gecontroleerd" met de knop.
    """
    try:
        check_rights(config)
    except Exception:  # koppelen is gelukt; de controle is een extra, geen voorwaarde
        logger.exception("exact_rights_after_connect_failed")


def _store(config: Any, report: RightsReport) -> None:
    """Alleen de eigen sleutel, op de nieuwste credentials onder een rij-slot."""
    model = type(config)
    with transaction.atomic():
        locked = model.objects.select_for_update().get(pk=config.pk)
        creds = dict(locked.credentials or {})
        creds[RIGHTS_KEY] = {
            "checks": checked_list(),
            "checked_on": report.checked_on,
            "missing": list(report.missing),
            "error": report.error,
        }
        locked.credentials = creds
        locked.save(update_fields=["credentials", "updated_at"])
    config.credentials = creds


def checked_list() -> list[str]:
    """De aanroepen waar de controle naar vroeg, om een verouderde uitkomst te herkennen."""
    return [f"{method} {resource}" for resource, method in checks()]


def stored_rights(config: Any) -> RightsReport | None:
    """De laatste uitkomst, zonder aanroep naar Exact.

    Een uitkomst tegen een andere lijst aanroepen telt als niet gecontroleerd: de kasboekrechten
    kwamen er 7 dec 2026 bij, en een oude "alles in orde" mag Opslaan en starten niet doorlaten
    zonder "Kasboekingen invoeren" (koude blik 7 dec 2026).
    """
    row = (config.credentials or {}).get(RIGHTS_KEY)
    if not isinstance(row, dict) or not row.get("checked_on"):
        return None
    if row.get("checks") != checked_list():
        return None
    return RightsReport(
        checked_on=str(row["checked_on"]),
        missing=tuple(str(m) for m in row.get("missing") or ()),
        error=str(row.get("error") or ""),
    )

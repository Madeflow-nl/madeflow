"""Provider-brede grootboek-opties voor de mapping-editor (COMMIT_3).

Eén plek die per ``config.provider`` de gecachte grootboek-lijst uit
``AccountingConfig.credentials`` omzet naar dropdown-opties ``{id, label}``, en
die de editor-rijen opbouwt (één rij per distinct ``ProductCategory.ledger_category``
van de tenant). Geen HTTP hier: alles leest uit de cache die bij het koppelen is
opgehaald (Moneybird/Exact via OAuth, SnelStart via maatwerksleutel-connect).

Cache-formaten (bevestigd op file:line in de OAuth/connect-views):
- Moneybird ``credentials["ledger_accounts"]``  -> ``{id, account_id, name}``
- Exact     ``credentials["ledger_accounts"]``  -> ``{id, code, name}``
- SnelStart ``credentials["ledger_accounts_cache"]`` -> rauwe ``/grootboeken``-lijst.
  De SnelStart-veldnamen (``nummer``/``omschrijving``/``id``) zijn een aanname
  (rauwe API-passthrough, niet code-verifieerbaar) en worden defensief gelezen
  met fallbacks; bevestiging gebeurt via E2E-verify op de feature-server.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_noop

# Vaste systeem-grootboekrekeningen die de dagomzet-boeking nodig heeft.
# Dit zijn rollen/"vakjes" (1300/1600/kas/bitcoin), geen echte grootboeknummers: de
# bakker kiest per rol zelf de echte rekening uit zijn eigen dropdown. ENIGE bron voor
# deze sleutels - de save-view (validatie-allowlist), system_ledger_rows en het
# template putten hier allemaal uit, zodat allowlist en UI nooit uit elkaar lopen.
# Alleen Moneybird/Exact lezen deze sleutels (moneybird.py / exact.py); SnelStart
# niet, dus daar wordt geen UI voor getoond.
#
# ``bitcoin`` is de enige rol die niet voor iedereen zinvol is: alleen een bakker die
# bitcoin aanbiedt heeft hem nodig. De sleutel staat wel altijd in de allowlist (een
# opgeslagen waarde is inert zonder bitcoin-omzet); de UI-rij wordt per tenant gefilterd
# via ``system_ledger_rows(include_bitcoin=...)``, net zoals de tegenrekening-kaart in
# core/views_settings_boekhouding.py achter ``tenant.bitcoin_enabled`` hangt.
BITCOIN_LEDGER_KEY = "bitcoin"

# Omzetrekening per btw-tarief (ADR-0014): ingevuld = MadeFlow boekt omzet op de rekening
# van het tarief i.p.v. die van de productcategorie. Sleutels uit accounting_lines.
REVENUE_RATE_ROWS: list[dict[str, str]] = [
    {
        "key": "omzet_9",
        "label": gettext_noop("Omzet 9%"),
        "hint": gettext_noop("omzet met 9% btw; ingevuld = boeken per btw-tarief"),
    },
    {
        "key": "omzet_21",
        "label": gettext_noop("Omzet 21%"),
        "hint": gettext_noop("omzet met 21% btw"),
    },
    {"key": "omzet_0", "label": gettext_noop("Omzet 0%"), "hint": gettext_noop("omzet zonder btw")},
]

SYSTEM_LEDGER_KEYS: list[dict[str, str]] = [
    {
        "key": "1300",
        "label": gettext_noop("Tussenrekening / debiteuren"),
        "hint": gettext_noop("online betalingen (Mollie)"),
    },
    {"key": "1600", "label": gettext_noop("Te betalen btw"), "hint": gettext_noop("btw-afdracht")},
    {
        "key": "kas",
        "label": gettext_noop("Kasboek"),
        "hint": gettext_noop("contante en afhaal-omzet"),
    },
    {
        "key": "0000",
        "label": gettext_noop("Overig"),
        "hint": gettext_noop("regels zonder grootboek-rubriek"),
    },
    {
        "key": BITCOIN_LEDGER_KEY,
        "label": gettext_noop("Bitcoin-rekening"),
        "hint": gettext_noop("bitcoin-omzet uit webshop en kassa"),
    },
]

# Afgeleide set voor de O(1) allowlist-check in de save-view. Geen tweede literal:
# de strings staan alleen in SYSTEM_LEDGER_KEYS hierboven.
SYSTEM_LEDGER_KEY_SET: frozenset[str] = frozenset(
    entry["key"] for entry in [*REVENUE_RATE_ROWS, *SYSTEM_LEDGER_KEYS]
)

# Per provider: waar de cache staat en welke velden id/nummer/naam leveren.
_PROVIDER_LEDGER_FIELDS: dict[str, dict[str, str]] = {
    "moneybird": {
        "cache_key": "ledger_accounts",
        "id": "id",
        "number": "account_id",
        "name": "name",
    },
    "exact": {
        "cache_key": "ledger_accounts",
        "id": "id",
        "number": "code",
        "name": "name",
    },
    "snelstart": {
        "cache_key": "ledger_accounts_cache",
        "id": "id",
        "number": "nummer",
        "name": "omschrijving",
    },
}


def ledger_options(config: Any) -> list[dict[str, str]]:
    """Lijst dropdown-opties ``{id, label}`` voor de provider van ``config``.

    Label = ``"<nummer> - <naam>"`` (lege delen weggelaten), of de id als beide
    leeg zijn. Items zonder bruikbare id of die geen dict zijn worden overgeslagen.
    Onbekende provider of lege cache -> lege lijst (de editor toont dan de
    'geen grootboeken'-melding).
    """
    spec = _PROVIDER_LEDGER_FIELDS.get(config.provider)
    if spec is None:
        return []

    cache = (config.credentials or {}).get(spec["cache_key"], [])
    if not isinstance(cache, list):
        return []

    options: list[dict[str, str]] = []
    for item in cache:
        if not isinstance(item, dict):
            continue
        opt_id = str(item.get(spec["id"], "") or "")
        if not opt_id:
            continue
        number = str(item.get(spec["number"], "") or "")
        name = str(item.get(spec["name"], "") or "")
        label = " - ".join(part for part in (number, name) if part) or opt_id
        options.append({"id": opt_id, "label": label})
    return options


def ledger_mapping_rows(config: Any, tenant: Any) -> list[dict[str, Any]]:
    """Editor-rijen: één per distinct ``ledger_category`` van de tenant.

    Returnt ``[{"code": <ledger_category>, "names": [categorie-namen],
    "current_id": <huidige mapping-waarde of "">}]``, gesorteerd op de
    categorie-volgorde. Categorieën zonder ingestelde ``ledger_category`` doen
    niet mee (die zijn niet mapbaar).
    """
    from products.models import ProductCategory

    mapping = (config.credentials or {}).get("ledger_accounts_mapping", {})

    rows: dict[str, dict[str, Any]] = {}
    categories = (
        ProductCategory.objects.for_tenant(tenant)
        .exclude(ledger_category="")
        .order_by("display_order", "name")
    )
    for cat in categories:
        code = cat.ledger_category
        if code not in rows:
            rows[code] = {
                "code": code,
                "names": [],
                "current_id": str(mapping.get(code, "") or ""),
            }
        rows[code]["names"].append(cat.name)
    return list(rows.values())


def system_ledger_rows(
    config: Any, include_bitcoin: bool = False, provider: str = ""
) -> list[dict[str, str]]:
    """Editor-rijen voor de vaste systeem-grootboekrekeningen.

    Eén rij per entry met ``key``/``label``/``hint`` uit de gedeelde constanten en
    ``current_id`` uit de opgeslagen mapping (lege string als de bakker die rol nog niet
    heeft gekozen). Geen extra query: leest uit de al geladen ``config.credentials``-JSON.

    ``include_bitcoin`` laat de bitcoin-rij weg voor een bakker die geen bitcoin
    aanbiedt (default). Moneybird: de omzetrijen per btw-tarief staan bovenaan en de
    oude rij "Kasboek" vervalt (vanaf 1 okt 2026 gaat contant/pin via de kasboek-kaart;
    de opgeslagen waarde blijft voor oude memorialen). Exact leest de omzetrijen niet.
    """
    mapping = (config.credentials or {}).get("ledger_accounts_mapping", {})
    entries = (
        [*REVENUE_RATE_ROWS, *SYSTEM_LEDGER_KEYS] if provider == "moneybird" else SYSTEM_LEDGER_KEYS
    )
    return [
        {
            "key": entry["key"],
            "label": entry["label"],
            "hint": entry["hint"],
            "current_id": str(mapping.get(entry["key"], "") or ""),
        }
        for entry in entries
        if (include_bitcoin or entry["key"] != BITCOIN_LEDGER_KEY)
        and not (provider == "moneybird" and entry["key"] == "kas")
    ]

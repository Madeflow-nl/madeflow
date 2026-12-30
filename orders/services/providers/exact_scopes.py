"""Welk recht (scope) Exact Online per aanroep eist, en wat de productie-app heeft aangevraagd.

Bron: de detailpagina per resource in de REST-referentie van Exact
(``https://start.exactonline.nl/docs/HlpRestAPIResourcesDetails.aspx?name=<resource>``, regel
"Scope"), nagelezen op 1 december 2026. Lezen vraagt het niveau "Lezen", schrijven (POST, PUT,
DELETE) het niveau "Beheren". De testapp heeft alle rechten, dus een proef met de testapp bewijst
niets over rechten: alleen deze tabel doet dat.

``REQUESTED`` is wat in het App Center bij de beoordeling "gegevens en beveiliging" is ingediend
(1 december 2026). ``orders/tests_exact_scopes.py`` leest de code, vindt elke resource en faalt bij
een resource zonder regel hier, of als de aanvraag afwijkt van wat de aanroepen nodig hebben. Komt
er een aanroep bij: eerst de scope nalezen, dan pas bouwen. Een ruimer recht betekent een nieuwe
beoordeling en opnieuw toestemming van elke gekoppelde klant (`docs/runbooks/exact-productie-app.md`).
"""

from __future__ import annotations

READ = "lezen"
MANAGE = "beheren"

# resource -> (scope, methodes die MadeFlow gebruikt)
CALLS: dict[str, tuple[str, frozenset[str]]] = {
    "current/Me": ("", frozenset({"GET"})),  # geen scope (Exact: "-")
    "system/Divisions": ("organization/administration", frozenset({"GET"})),
    "sync/Deleted": ("organization/administration", frozenset({"GET"})),
    "financial/GLAccounts": ("financial/generalledgers", frozenset({"GET"})),
    # Dagboek aanmaken is vervallen: de kassadag gaat in het kasboek van de klant
    # (PLAN_EXACT_KASBOEK). Daarmee is "financial/generalledgers" alleen nog lezen.
    "financial/Journals": ("financial/generalledgers", frozenset({"GET"})),
    # Boekjaarcheck van de boekhoudwizard. Scope uit de detailpagina (archiefkopie 19 nov 2026,
    # de pagina zelf was 1 dec niet te lezen): "Financial accounting".
    "financial/FinancialPeriods": ("financial/accounting", frozenset({"GET"})),
    "vat/VATCodes": ("financial/accounting", frozenset({"GET"})),
    # De kassadag in het kasboek (PLAN_EXACT_KASBOEK). Detailpagina's FinancialTransactionCashEntries
    # en ...CashEntryLines, nagelezen 7 dec 2026: scope "Financial accounting". Valt onder wat al
    # is aangevraagd, dus geen nieuwe beoordeling (proef op test 7 dec 2026, Proefadministratie kasboek 10).
    "financialtransaction/CashEntries": ("financial/accounting", frozenset({"GET", "POST"})),
    "financialtransaction/CashEntryLines": ("financial/accounting", frozenset({"GET"})),
    "salesentry/SalesEntries": ("financial/accounting", frozenset({"GET", "POST"})),
    "financialtransaction/TransactionLines": ("financial/accounting", frozenset({"GET"})),
    "sync/Financial/TransactionLines": ("financial/accounting", frozenset({"GET"})),
    "cashflow/Receivables": ("financial/receivables", frozenset({"GET"})),
    "crm/Accounts": ("crm/accounts", frozenset({"GET", "POST"})),
    "documents/Documents": ("organization/documents", frozenset({"GET", "POST", "DELETE"})),
    "documents/DocumentAttachments": ("organization/documents", frozenset({"POST"})),
    # Rechtencontrole van de boekhoudwizard (exact_rights.py). Detailpagina op 1 dec 2026 niet te
    # lezen (storing Exact). Echte aanroep met de productie-app (alleen de zes ingediende rechten)
    # op customers, testbakkerij exactproef, 1 dec 2026: HTTP 200, {"d": {"UserHasRights": true}}
    # voor GET en POST op financial/Journals. Scope zelf nog nalezen zodra de pagina werkt.
    "users/UserHasRights": ("organization/administration", frozenset({"GET"})),
}

# Ingediend in het App Center op 1 december 2026; al het andere staat op "Ongebruikt".
# "financial/generalledgers" is daar Beheren; sinds PLAN_EXACT_KASBOEK (7 dec 2026) vragen de
# aanroepen alleen Lezen. Minder gebruiken dan aangevraagd is veilig; bij de volgende beoordeling
# in het App Center op Lezen zetten.
REQUESTED: dict[str, str] = {
    "crm/accounts": MANAGE,
    "financial/generalledgers": READ,
    "financial/accounting": MANAGE,
    "financial/receivables": READ,
    "organization/administration": READ,
    "organization/documents": MANAGE,
}


def required_levels() -> dict[str, str]:
    """Per scope het hoogste niveau dat de aanroepen nodig hebben."""
    levels: dict[str, str] = {}
    for scope, methods in CALLS.values():
        if not scope:
            continue
        need = MANAGE if methods - {"GET"} else READ
        if levels.get(scope) != MANAGE:
            levels[scope] = need
    return levels

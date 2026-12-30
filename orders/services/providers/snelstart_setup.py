"""Inrichting van de SnelStart-koppeling: wat mag gekozen worden en wanneer boekt MadeFlow.

Regel: onvolledig is niets boeken. De keuzes staan in ``credentials["snelstart_setup"]``, de
keuzelijsten in een cache ernaast; elke keuze moet in die cache staan. Zie
docs/plans/PLAN_SNELSTART_LIJST.md voor de boekvorm (kasboeking).

Verschil met Exact: contant hoort bij het Kas-dagboek zelf (``bedragOntvangen``), dus daar is geen
rekening voor te kiezen. De btw-rekening volgt uit het tarief (grootboekfunctie in SnelStart);
per tarief kies je alleen de omzetrekening, en die moet de btw-soort van dat tarief kennen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers.exact_setup import rate_key

SETUP_KEY = "snelstart_setup"
JOURNALS_KEY = "snelstart_journals"
ACCOUNTS_KEY = "snelstart_accounts"

JOURNAL_KIND_CASH = "Kas"
JOURNAL_KIND_MEMO = "Memoriaal"
REQUIRED_RATES = ("0.0900", "0.2100")
OPTIONAL_RATES = ("0.0000",)
ZERO_RATE = "0.0000"
# De btw-soort die SnelStart bij een tarief verwacht (BOE-0082: moet passen bij het grootboek).
VAT_KIND_FOR_RATE = {"0.0900": "Laag", "0.2100": "Hoog", ZERO_RATE: "Geen"}
NO_VAT = "Geen"
CCV_ROLE = "ccv"
# De rekening "Nog te leveren tegoedbonnen": verkochte bon credit, inwisselen debet (COMMIT_22).
VOUCHER_ROLE = "cadeaubon"
TIP_KEY = "tip"
PAYMENT_ROLES = ("pin", "mollie")
OPTIONAL_PAYMENT_ROLES = ("bitcoin",)
# Contant gaat via het Kas-dagboek; "cod" is een besteloptie en volgt online (zoals Exact).
ROLE_FOR_METHOD = {"cod": "mollie"}
CASH_GROUP = "contant"
# Op deze rekeningen mag een kasboekingsregel niet (BOE-0075) of hoort de dagomzet niet.
FUNCTIONS_NOT_ALLOWED = frozenset(
    {
        "DagboekKas",
        "DagboekBank",
        "DagboekMemoriaal",
        "DagboekBalans",
        "DagboekInkoop",
        "DagboekVerkoop",
    }
)
_LABELS = {
    "pin": "Pin, eigen pinautomaat",
    CCV_ROLE: "Pin via de eigen pinterminal (CCV of Pin Vandaag)",
    VOUCHER_ROLE: "Cadeaubonnen (nog te leveren tegoed)",
    "mollie": "Online en betaallink",
    "bitcoin": "Bitcoin",
}
_HINTS = {
    "pin": "tot je pinaanbieder uitbetaalt",
    CCV_ROLE: "tot CCV of Pin Vandaag uitbetaalt",
    VOUCHER_ROLE: "verkocht tegoed; inwisselen boekt het af",
    "mollie": "tot de betaalaanbieder uitbetaalt",
    "bitcoin": "",
}


def _journal_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": str(row.get("id") or ""),
        "name": str(row.get("omschrijving") or ""),
        "kind": str(row.get("soort") or ""),
        "number": row.get("nummer"),
        "active": not row.get("nonactief"),
    }


def _account_row(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row.get("id") or ""),
        "code": str(row.get("nummer") or ""),
        "name": str(row.get("omschrijving") or ""),
        "function": str(row.get("grootboekfunctie") or ""),
        "vat_kinds": [str(k) for k in row.get("btwSoort") or []],
        "active": not row.get("nonactief"),
    }


def _lists(config: Any) -> dict[str, list[dict[str, Any]]]:
    creds = config.credentials or {}
    return {
        "journals": list(creds.get(JOURNALS_KEY) or []),
        "accounts": list(creds.get(ACCOUNTS_KEY) or []),
    }


def fetch_lists(config: Any) -> dict[str, list[dict[str, Any]]]:
    """Haal dagboeken en grootboeken op en ververs de cache. De caller slaat ``config`` op.

    Een lege lijst laat de bestaande cache staan: een hapering mag de keuzes niet wissen.
    """
    from orders.services.accounting_snelstart_setup import _fetch_list
    from orders.services.providers.snelstart import _get_headers

    headers = _get_headers(config)
    journals = [_journal_row(r) for r in _fetch_list(config, headers, "dagboeken") if r.get("id")]
    accounts = [_account_row(r) for r in _fetch_list(config, headers, "grootboeken") if r.get("id")]
    if not (journals and accounts):
        raise AccountingSyncError(
            "SnelStart gaf een lege lijst terug; de bestaande lijsten blijven staan"
        )
    creds: dict[str, Any] = config.credentials or {}
    creds[JOURNALS_KEY], creds[ACCOUNTS_KEY] = journals, accounts
    config.credentials = creds
    return _lists(config)


def revenue_journals(config: Any) -> list[dict[str, Any]]:
    """Dagboeken waarin de dagomzet mag: actieve kasdagboeken."""
    return [j for j in _lists(config)["journals"] if j["kind"] == JOURNAL_KIND_CASH and j["active"]]


def receipts_journals(config: Any) -> list[dict[str, Any]]:
    """Dagboeken waarin de ontvangsten op facturen mogen: actieve memoriaaldagboeken."""
    return [j for j in _lists(config)["journals"] if j["kind"] == JOURNAL_KIND_MEMO and j["active"]]


def _usable(account: dict[str, Any]) -> bool:
    return bool(account.get("active")) and account.get("function") not in FUNCTIONS_NOT_ALLOWED


def _knows(account: dict[str, Any], kind: str) -> bool:
    return kind in (account.get("vat_kinds") or [])


def _payment_roles(bitcoin: bool, facts: SetupFacts) -> tuple[str, ...]:
    return (
        *((CCV_ROLE,) if facts.ccv else ()),
        *PAYMENT_ROLES,
        *(OPTIONAL_PAYMENT_ROLES if bitcoin else ()),
        *((VOUCHER_ROLE,) if facts.voucher else ()),
    )


def _label(rate: str) -> str:
    return f"{Decimal(rate) * 100:.0f}%"


def _journal_errors(setup: dict[str, Any], config: Any) -> list[str]:
    journals = {j["code"]: j for j in _lists(config)["journals"]}
    journal = journals.get(str(setup.get("revenue_journal") or ""))
    if journal is None:
        return ["Kies het kasdagboek voor de dagomzet."]
    if journal["kind"] != JOURNAL_KIND_CASH or not journal["active"]:
        return ["Het dagboek voor de dagomzet moet een actief kasdagboek zijn."]
    memo = journals.get(str(setup.get("receipts_journal") or ""))
    if memo is None:
        return ["Kies het memoriaaldagboek voor ontvangsten op facturen."]
    if memo["kind"] != JOURNAL_KIND_MEMO or not memo["active"]:
        return ["Het dagboek voor ontvangsten moet een actief memoriaaldagboek zijn."]
    return []


def _vat_errors(
    setup: dict[str, Any], accounts: dict[str, dict[str, Any]], facts: SetupFacts
) -> list[str]:
    errors: list[str] = []
    vat = setup.get("vat") or {}
    for rate in (*REQUIRED_RATES, *OPTIONAL_RATES):
        row = vat.get(rate) or {}
        label = _label(rate)
        if not row and rate in OPTIONAL_RATES:
            if facts.zero_rate:
                errors.append("Je verkoopt producten op 0%. Kies een omzetrekening voor 0%.")
            continue
        account = accounts.get(str(row.get("revenue_account") or ""))
        kind = VAT_KIND_FOR_RATE[rate]
        if account is None or not _usable(account):
            errors.append(f"Kies een omzetrekening voor {label}.")
        elif not _knows(account, kind):
            errors.append(
                f"Rekening {account['code']} kent geen btw-soort {kind}; "
                f"kies voor {label} een omzetrekening met btw {kind}."
            )
    return errors


def _tip_errors(
    setup: dict[str, Any], accounts: dict[str, dict[str, Any]], facts: SetupFacts
) -> list[str]:
    if not facts.tip_category:
        return []
    if facts.tip_shared:
        return [
            "De fooi-knop gebruikt dezelfde rubriek als je producten. "
            "Geef de fooi-knop een eigen rubriek."
        ]
    tip = setup.get(TIP_KEY) or {}
    account = accounts.get(str(tip.get("account") or ""))
    if account is None or not _usable(account):
        return ["Je kassa heeft een fooi-knop. Kies de rekening voor fooi."]
    errors: list[str] = []
    if not _knows(account, NO_VAT):
        errors.append("De rekening voor fooi moet zonder btw (btw-soort Geen) kunnen boeken.")
    if str(tip.get("category") or "") != facts.tip_category:
        errors.append(
            "De fooi-knop heeft een andere rubriek gekregen. Sla de inrichting opnieuw op."
        )
    return errors


def _payment_errors(
    setup: dict[str, Any], accounts: dict[str, dict[str, Any]], bitcoin: bool, facts: SetupFacts
) -> list[str]:
    errors: list[str] = []
    payment = setup.get("payment_accounts") or {}
    for role in _payment_roles(bitcoin, facts):
        account = accounts.get(str(payment.get(role) or ""))
        label = _LABELS[role].lower()
        if account is None:
            errors.append(f"Kies een rekening voor {label}.")
        elif not _usable(account):
            errors.append(
                f"De rekening voor {label} is een dagboekrekening of staat op non-actief; "
                "kies een tussenrekening."
            )
        elif not _knows(account, NO_VAT):
            errors.append(
                f"De rekening voor {label} moet zonder btw (btw-soort Geen) kunnen boeken."
            )
    return errors


def _kasla_errors(
    config: Any, setup: dict[str, Any], accounts: dict[str, dict[str, Any]], facts: SetupFacts
) -> list[str]:
    """Per la een eigen kasdagboek mag; dan is ook de tussenrekening nodig (PLAN_KASLADES)."""
    from orders.services import accounting_setup_kasla as ksl

    namen = dict(facts.lades)
    kassen = {str(j["code"]) for j in revenue_journals(config)}
    eigen = {
        la: journal
        for la, journal in ksl.gekozen(setup.get(ksl.FORM_KEY), facts).items()
        if journal != str(setup.get("revenue_journal") or "")
    }
    errors = [
        f"Het dagboek voor kassalade {namen[la]} is geen actief kasdagboek."
        for la, journal in eigen.items()
        if journal not in kassen
    ]
    # Kastellingen (6d): niet verplicht voor de dagomzet, maar wat gekozen is moet kunnen.
    for key, label in (
        ("kruisposten_account", "kruisposten"),
        ("kasverschil_account", "kasverschillen"),
    ):
        chosen = str(setup.get(key) or "")
        account = accounts.get(chosen)
        if chosen and (account is None or not _usable(account) or not _knows(account, NO_VAT)):
            errors.append(f"De rekening voor {label} moet een actieve rekening zonder btw zijn.")
    if eigen:
        tussen = accounts.get(str(setup.get(ksl.TRANSIT_FORM_KEY) or ""))
        if tussen is None or not _usable(tussen) or not _knows(tussen, NO_VAT):
            errors.append(
                "Een kassalade heeft een eigen kasdagboek. Kies de tussenrekening (zonder btw) waarlangs "
                "het contant van die kassalade naar zijn kas gaat."
            )
    return errors


def validate_setup(
    config: Any, setup: dict[str, Any], *, bitcoin: bool = False, facts: SetupFacts | None = None
) -> list[str]:
    """Wat klopt er niet aan deze inrichting. Lege lijst = volledig en geldig."""
    facts = facts or SetupFacts()
    accounts = {a["id"]: a for a in _lists(config)["accounts"]}
    return [
        *_journal_errors(setup, config),
        *_vat_errors(setup, accounts, facts),
        *_tip_errors(setup, accounts, facts),
        *_payment_errors(setup, accounts, bitcoin, facts),
        *_kasla_errors(config, setup, accounts, facts),
    ]


def current_setup(config: Any) -> dict[str, Any]:
    return dict((config.credentials or {}).get(SETUP_KEY) or {})


def setup_missing(
    config: Any, *, bitcoin: bool = False, facts: SetupFacts | None = None
) -> list[str]:
    return validate_setup(config, current_setup(config), bitcoin=bitcoin, facts=facts)


def _administration(config: Any) -> tuple[str, str]:
    creds = config.credentials or {}
    admin_id = str(creds.get("selected_admin_id") or "")
    name = next(
        (
            str(a.get("naam") or "")
            for a in creds.get("administrations_cache") or []
            if str(a.get("id") or "") == admin_id
        ),
        "",
    )
    return admin_id, name


def setup_state(
    config: Any, *, bitcoin: bool = False, facts: SetupFacts | None = None
) -> dict[str, Any]:
    """Alles wat de inrichtkaart nodig heeft, in dezelfde vorm als bij Exact."""
    from orders.services import accounting_setup_kasla as ksl

    facts = facts or SetupFacts()
    lists = _lists(config)
    accounts = sorted(
        (a for a in lists["accounts"] if _usable(a)), key=lambda a: int(a["code"] or 0)
    )
    setup = current_setup(config)
    vat = setup.get("vat") or {}
    payment = setup.get("payment_accounts") or {}
    tip = setup.get(TIP_KEY) or {}
    admin_id, admin_name = _administration(config)
    no_vat_accounts = [a for a in accounts if _knows(a, NO_VAT)]
    return {
        "division_name": admin_name,
        "division_code": admin_id,
        "revenue_journal": setup.get("revenue_journal", ""),
        "receipts_journal": setup.get("receipts_journal", ""),
        "receipts_journals": receipts_journals(config),
        "needs_receipts_journal": True,
        "sales_journal": "",
        "needs_sales_journal": False,
        "revenue_journals": revenue_journals(config),
        "sales_journals": [],
        "revenue_accounts": accounts,
        "payment_accounts": no_vat_accounts,
        "vat_rows": [
            {
                "rate": rate,
                "field": rate.replace(".", ""),
                "label": _label(rate),
                "required": rate in REQUIRED_RATES or facts.zero_rate,
                "vat_code": VAT_KIND_FOR_RATE[rate],
                "revenue_account": (vat.get(rate) or {}).get("revenue_account", ""),
                "codes": [
                    {"code": VAT_KIND_FOR_RATE[rate], "name": f"btw {VAT_KIND_FOR_RATE[rate]}"}
                ],
                # Omzetrekeningen (grootboekfunctie Verkopen...) bovenaan, daarna de rest.
                "accounts": sorted(
                    (a for a in accounts if _knows(a, VAT_KIND_FOR_RATE[rate])),
                    key=lambda a: not str(a.get("function") or "").startswith("Verkopen"),
                ),
            }
            for rate in (*REQUIRED_RATES, *OPTIONAL_RATES)
        ],
        "payment_rows": [
            {
                "role": role,
                "label": _LABELS[role],
                "hint": _HINTS[role],
                "value": payment.get(role, ""),
            }
            for role in _payment_roles(bitcoin, facts)
        ],
        "cash_in_journal": True,
        "tip_row": (
            {
                "category": facts.tip_category,
                "shared": facts.tip_shared,
                "account": tip.get("account", ""),
                "vat_code": "",
                "accounts": no_vat_accounts,
                "codes": [],
            }
            if facts.tip_category
            else None
        ),
        "payment_step": 6 if facts.tip_category else 5,
        "kasla_rows": ksl.rows(setup.get("kasla_journals"), facts),
        "kasla_journals": revenue_journals(config),
        "kasla_tussen": setup.get("kasla_tussen", ""),
        "cash_count": True,
        "kruisposten_account": setup.get("kruisposten_account", ""),
        "kasverschil_account": setup.get("kasverschil_account", ""),
        "has_lists": bool(lists["journals"] and lists["accounts"]),
    }


def _journal_locked(config: Any, journal: str) -> str:
    from orders.services.accounting_delivery_state import journal_locked

    admin_id, _name = _administration(config)
    return journal_locked(config.tenant_id, "snelstart", admin_id, journal)


def _stored(setup: dict[str, Any], kept_tip: dict[str, Any], facts: SetupFacts) -> dict[str, Any]:
    """Alleen de bekende sleutels van de inrichting, in de vorm waarin ze bewaard worden."""
    from orders.services import accounting_setup_kasla as ksl

    journals = ksl.gekozen(setup.get(ksl.FORM_KEY), facts)
    kastelling = {
        key: str(setup.get(key) or "")
        for key in ("kruisposten_account", "kasverschil_account")
        if setup.get(key)
    }
    return {
        **kastelling,
        **(
            {
                "kasla_journals": journals,
                "kasla_tussen": str(setup.get(ksl.TRANSIT_FORM_KEY) or ""),
            }
            if journals
            else {}
        ),
        "revenue_journal": str(setup["revenue_journal"]),
        "receipts_journal": str(setup.get("receipts_journal") or ""),
        "vat": {
            rate_key(rate): {"revenue_account": str(row.get("revenue_account") or "")}
            for rate, row in (setup.get("vat") or {}).items()
            if row and row.get("revenue_account")
        },
        "payment_accounts": {
            role: str(value)
            for role, value in (setup.get("payment_accounts") or {}).items()
            if value
        },
        **(
            {
                TIP_KEY: {
                    "category": str(kept_tip.get("category") or ""),
                    "account": str(kept_tip.get("account") or ""),
                }
            }
            if kept_tip.get("account")
            else {}
        ),
    }


def save_setup(
    config: Any, setup: dict[str, Any], *, bitcoin: bool = False, facts: SetupFacts | None = None
) -> None:
    """Sla de inrichting op, of niets: één ongeldige keuze blokkeert de hele opslag."""
    # audit: geen gebruikersactie - de view logt het opslaan van de inrichting
    facts = facts or SetupFacts()
    tip = dict(setup.get(TIP_KEY) or {})
    if facts.tip_category:
        tip["category"] = facts.tip_category
        setup = {**setup, TIP_KEY: tip}
    errors = validate_setup(config, setup, bitcoin=bitcoin, facts=facts)
    if errors:
        raise AccountingSyncError(" ".join(errors))
    locked = _journal_locked(config, str(setup["revenue_journal"]))
    if locked:
        raise AccountingSyncError(locked)
    kept_tip = tip if facts.tip_category else (current_setup(config).get(TIP_KEY) or {})
    creds: dict[str, Any] = config.credentials or {}
    creds[SETUP_KEY] = _stored(setup, kept_tip, facts)
    config.credentials = creds
    config.save(update_fields=["credentials", "updated_at"])

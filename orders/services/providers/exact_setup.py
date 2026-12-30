"""Inrichting van de Exact-koppeling: wat mag gekozen worden en wanneer boekt MadeFlow.

Regel: onvolledig is niets boeken. De keuzes staan in ``credentials["exact_setup"]``, de
keuzelijsten in een cache ernaast. Elke keuze moet in de cache van deze koppeling staan
(geen id van buiten, geen id van een andere tenant). Zie docs/features/boekhouding-inrichtkaart.md.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers import exact_client as client

SETUP_KEY = "exact_setup"
JOURNALS_KEY = "exact_journals"
VAT_CODES_KEY = "exact_vat_codes"
ACCOUNTS_KEY = "ledger_accounts"

JOURNAL_TYPE_CASH = 10
JOURNAL_TYPE_SALES = 20
# Kas- en bankrekeningen zijn geen tegenrekening: de kas is de rekening van het kasboek zelf, en
# een memoriaal mag er ook niet op boeken (proef 21 nov 2026). Pin, online, afdracht en
# kasverschillen staan op een tussenrekening.
GL_TYPES_NOT_IN_GENERAL_JOURNAL = (10, 12)
# Lijst van vóór PLAN_EXACT_KASBOEK: de dagboeken zonder hun rekening.
REFRESH_LISTS = "Ververs de lijsten uit Exact Online en kies het kasboek opnieuw."

REQUIRED_RATES = ("0.0900", "0.2100")
OPTIONAL_RATES = ("0.0000",)
ZERO_RATE = "0.0000"
# MadeFlow stuurt het bedrag inclusief btw en het pakket rekent de btw (ADR-0021): per tarief
# een verkoopcode die inclusief rekent. 0% heeft alleen een grondslag.
VAT_TYPE_INCLUSIVE = "I"
VAT_TYPE_BASE_ONLY = "B"
VAT_TYPE_NONE = "N"
VAT_PURCHASE_ONLY = "P"
# Contant heeft geen rekening: het staat op de rekening van het kasboek (PLAN_EXACT_KASBOEK).
PAYMENT_ROLES = ("pin", "mollie")
# Pin via de CCV-terminal: eigen boekgroep, alleen gevraagd als de bakkerij zo'n terminal heeft.
CCV_ROLE = "ccv"
# De rekening "Nog te leveren tegoedbonnen": verkochte bon credit, inwisselen debet (COMMIT_22).
VOUCHER_ROLE = "cadeaubon"
TIP_KEY = "tip"
# "cod" (afrekenen bij afhalen) is een besteloptie, geen betaalmiddel: zulke orders worden in de
# praktijk via een betaallink voldaan. Zelfde keuze als bij Moneybird: de rekening van online.
ROLE_FOR_METHOD = {"cod": "mollie"}
OPTIONAL_PAYMENT_ROLES = ("bitcoin",)


def rate_key(rate: Any) -> str:
    """Eén schrijfwijze voor een tarief: '0.0900'."""
    try:
        return f"{Decimal(str(rate)):.4f}"
    except InvalidOperation as e:
        raise AccountingSyncError(f"Onbekend btw-tarief: {rate}") from e


def _lists(config: Any) -> dict[str, list[dict[str, Any]]]:
    creds = config.credentials or {}
    return {
        "journals": list(creds.get(JOURNALS_KEY) or []),
        "vat_codes": list(creds.get(VAT_CODES_KEY) or []),
        # Een oudere cache kan rekeningen zonder type bevatten; type 0 is "onbekend".
        "accounts": [{"type": 0} | dict(a) for a in creds.get(ACCOUNTS_KEY) or []],
    }


def _vat_code_row(row: dict[str, Any]) -> dict[str, Any]:
    """Eén btw-code zoals de kaart hem bewaart; "sales" is uit als het geen verkoopcode is."""
    purchase_only = str(row.get("VATTransactionType") or "") == VAT_PURCHASE_ONLY
    return {
        "code": str(row.get("Code") or "").strip(),
        "name": str(row.get("Description") or ""),
        "type": str(row.get("Type") or ""),
        "rate": rate_key(row.get("Percentage") or 0),
        "sales": not purchase_only and not row.get("Charged"),
    }


def fetch_lists(config: Any) -> dict[str, list[dict[str, Any]]]:
    """Haal dagboeken, btw-codes en rekeningen op (alle pagina's) en ververs de cache.

    Komt er een lege lijst terug, dan blijft de bestaande cache staan: een hapering mag de
    keuzelijsten niet wissen. De caller slaat ``config`` op.
    """
    journals = [
        {
            "code": str(row.get("Code") or "").strip(),
            "name": str(row.get("Description") or ""),
            "type": int(row.get("Type") or 0),
            "allow_vat": bool(row.get("AllowVAT")),
            # De rekening van een kasboek is de kas: daar staat het contante geld.
            "gl_account": str(row.get("GLAccount") or ""),
        }
        for row in client.get_rows(
            config, "financial/Journals?$select=Code,Description,Type,AllowVAT,GLAccount"
        )
    ]
    vat_codes = [
        _vat_code_row(row)
        for row in client.get_rows(
            config,
            "vat/VATCodes?$select=Code,Description,Type,Percentage,VATTransactionType,"
            "Charged,IsBlocked",
        )
        if not row.get("IsBlocked")
    ]
    accounts = [
        {
            "id": str(row.get("ID") or ""),
            "code": str(row.get("Code") or "").strip(),
            "name": str(row.get("Description") or ""),
            "type": int(row.get("Type") or 0),
        }
        for row in client.get_rows(config, "financial/GLAccounts?$select=ID,Code,Description,Type")
        if row.get("ID")
    ]
    if not (journals and vat_codes and accounts):
        raise AccountingSyncError(
            "Exact Online gaf een lege lijst terug; de bestaande lijsten blijven staan"
        )
    creds: dict[str, Any] = config.credentials or {}
    creds[JOURNALS_KEY], creds[VAT_CODES_KEY], creds[ACCOUNTS_KEY] = journals, vat_codes, accounts
    config.credentials = creds
    return _lists(config)


def revenue_journals(config: Any) -> list[dict[str, Any]]:
    """Dagboeken voor de kassadag: de kasboeken van de klant (PLAN_EXACT_KASBOEK).

    Geen eis op "btw toegestaan": kasboek 10 van de testadministratie staat daar uit, en een
    kasboeking met een inclusief-code werkt toch (proef 7 dec 2026).
    """
    return [j for j in _lists(config)["journals"] if j["type"] == JOURNAL_TYPE_CASH]


def _by(items: list[dict[str, Any]], key: str) -> dict[str, dict[str, Any]]:
    return {str(item[key]): item for item in items}


_PAYMENT_LABELS = {
    "pin": "pin",
    "mollie": "online betalingen",
    "bitcoin": "bitcoin",
    CCV_ROLE: "pin via de eigen pinterminal (CCV of Pin Vandaag)",
    VOUCHER_ROLE: "cadeaubonnen (nog te leveren tegoed)",
}


def _journal_errors(setup: dict[str, Any], journals: dict[str, dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    journal = journals.get(str(setup.get("revenue_journal") or ""))
    if journal is None:
        errors.append("Kies het kasboek voor de kassadag.")
    elif journal["type"] != JOURNAL_TYPE_CASH:
        errors.append("Het dagboek voor de kassadag moet een kasboek zijn.")
    elif not journal.get("gl_account"):
        # Zonder de kasrekening kan MadeFlow een regel op de kas zelf niet weigeren.
        errors.append(REFRESH_LISTS)
    sales = journals.get(str(setup.get("sales_journal") or ""))
    if sales is None or sales["type"] != JOURNAL_TYPE_SALES:
        errors.append("Kies het verkoopboek voor facturen.")
    return errors


def _allowed_for_rate(code: dict[str, Any], rate: str) -> bool:
    """Mag deze btw-code op de rij van dit tarief: verkoop, juiste soort en juist percentage."""
    wanted = VAT_TYPE_BASE_ONLY if Decimal(rate) == 0 else VAT_TYPE_INCLUSIVE
    return bool(code.get("sales")) and code["type"] == wanted and code.get("rate") == rate


def _vat_code_error(rate: str, label: str, code: dict[str, Any] | None) -> str:
    wanted = "een 0%-code" if Decimal(rate) == 0 else "een btw-code die inclusief rekent"
    if code is None:
        return f"Kies voor {label} {wanted}."
    name = f"Btw-code {code['code']}"
    if "rate" not in code:
        # Een lijst van vóór deze toets kent percentage en soort niet: niet gokken.
        return f"Ververs de lijsten uit Exact Online en kies de btw-code voor {label} opnieuw."
    if code["type"] == VAT_TYPE_NONE:
        return f'Voor {label} is een btw-code gekozen die niet in de aangifte komt ("Geen btw").'
    if not code.get("sales"):
        return f"{name} is geen verkoopcode. Kies voor {label} een verkoopcode."
    if code["rate"] != rate:
        own = f"{Decimal(code['rate']) * 100:.0f}%"
        return f"{name} rekent {own}. Kies voor {label} een code van {label}."
    if not _allowed_for_rate(code, rate):
        return f"Kies voor {label} {wanted}."
    return ""


def _vat_errors(
    setup: dict[str, Any],
    vat_codes: dict[str, dict[str, Any]],
    accounts: dict[str, dict[str, Any]],
    facts: SetupFacts,
) -> list[str]:
    errors: list[str] = []
    vat = setup.get("vat") or {}
    for rate in (*REQUIRED_RATES, *OPTIONAL_RATES):
        row = vat.get(rate) or {}
        label = f"{Decimal(rate) * 100:.0f}%"
        if not row and rate in OPTIONAL_RATES:
            if facts.zero_rate:
                errors.append(
                    "Je verkoopt producten op 0%. Kies een btw-code en een omzetrekening voor 0%."
                )
            continue
        error = _vat_code_error(rate, label, vat_codes.get(str(row.get("vat_code") or "")))
        if error:
            errors.append(error)
        if str(row.get("revenue_account") or "") not in accounts:
            errors.append(f"Kies een omzetrekening voor {label}.")
    return errors


def _tip_errors(
    setup: dict[str, Any],
    vat_codes: dict[str, dict[str, Any]],
    accounts: dict[str, dict[str, Any]],
    facts: SetupFacts,
) -> list[str]:
    """Het paar "fooi-rubriek X gaat naar rekening Y": verplicht zodra de kassa een fooi-knop heeft."""
    if not facts.tip_category:
        return []
    if facts.tip_shared:
        return [
            "De fooi-knop gebruikt dezelfde rubriek als je producten. "
            "Geef de fooi-knop een eigen rubriek."
        ]
    tip = setup.get(TIP_KEY) or {}
    account = accounts.get(str(tip.get("account") or ""))
    if account is None:
        return ["Je kassa heeft een fooi-knop. Kies de rekening voor fooi."]
    errors: list[str] = []
    if account["type"] in GL_TYPES_NOT_IN_GENERAL_JOURNAL:
        errors.append(
            "De rekening voor fooi is een kas- of bankrekening; kies een andere rekening."
        )
    if str(tip.get("category") or "") != facts.tip_category:
        errors.append(
            "De fooi-knop heeft een andere rubriek gekregen. Sla de inrichting opnieuw op."
        )
    chosen = str(tip.get("vat_code") or "")
    if chosen and not _tip_code_allowed(vat_codes.get(chosen)):
        errors.append("Kies bij fooi een btw-code van 0%, of geen btw-code.")
    return errors


def _tip_code_allowed(code: dict[str, Any] | None) -> bool:
    """Bij fooi mag een code zonder btw: "geen btw" of 0%. Welke, bepaalt de boekhouder."""
    return (
        code is not None
        and code["type"] in (VAT_TYPE_NONE, VAT_TYPE_BASE_ONLY)
        and code.get("rate") == ZERO_RATE
    )


def _payment_roles(bitcoin: bool, facts: SetupFacts) -> tuple[str, ...]:
    return (
        *PAYMENT_ROLES[:1],
        *((CCV_ROLE,) if facts.ccv else ()),
        *PAYMENT_ROLES[1:],
        *(OPTIONAL_PAYMENT_ROLES if bitcoin else ()),
        *((VOUCHER_ROLE,) if facts.voucher else ()),
    )


def _payment_errors(
    setup: dict[str, Any], accounts: dict[str, dict[str, Any]], bitcoin: bool, facts: SetupFacts
) -> list[str]:
    errors: list[str] = []
    payment = setup.get("payment_accounts") or {}
    for role in _payment_roles(bitcoin, facts):
        account = accounts.get(str(payment.get(role) or ""))
        if account is None:
            errors.append(f"Kies een rekening voor {_PAYMENT_LABELS[role]}.")
        elif account["type"] in GL_TYPES_NOT_IN_GENERAL_JOURNAL:
            errors.append(
                f"De rekening voor {_PAYMENT_LABELS[role]} is een kas- of bankrekening; "
                "kies een tussenrekening."
            )
    return errors


def _kasla_errors(
    setup: dict[str, Any], accounts: dict[str, dict[str, Any]], facts: SetupFacts
) -> list[str]:
    """Eén kasboek voor alle kassalades (keuze 7 dec 2026): geen eigen rekening per la."""
    from orders.services import accounting_setup_kasla as ksl

    errors = []
    # Kastellingen: niet verplicht voor de dagomzet, maar wat gekozen is moet kunnen.
    for key, label in (
        ("kruisposten_account", "afdracht naar de bank"),
        ("kasverschil_account", "kasverschillen"),
    ):
        chosen = str(setup.get(key) or "")
        found = accounts.get(chosen)
        if chosen and found is None:
            errors.append(f"De rekening voor {label} bestaat niet in Exact Online.")
        elif chosen and found and found["type"] in GL_TYPES_NOT_IN_GENERAL_JOURNAL:
            errors.append(
                f"De rekening voor {label} is een kas- of bankrekening; kies een tussenrekening."
            )
    if ksl.gekozen(setup.get(ksl.FORM_KEY), facts):
        errors.append(
            "Exact boekt alle kassalades in één kasboek; een eigen rekening per kassalade kan "
            "niet. Laat die leeg."
        )
    return errors


def validate_setup(
    config: Any, setup: dict[str, Any], *, bitcoin: bool = False, facts: SetupFacts | None = None
) -> list[str]:
    """Wat klopt er niet aan deze inrichting. Lege lijst = volledig en geldig.

    ``facts`` zegt wat deze bakkerij nodig heeft (fooi, 0%, CCV); zonder is er niets extra's.
    """
    facts = facts or SetupFacts()
    lists = _lists(config)
    accounts = _by(lists["accounts"], "id")
    vat_codes = _by(lists["vat_codes"], "code")
    return [
        *_journal_errors(setup, _by(lists["journals"], "code")),
        *_vat_errors(setup, vat_codes, accounts, facts),
        *_tip_errors(setup, vat_codes, accounts, facts),
        *_payment_errors(setup, accounts, bitcoin, facts),
        *_kasla_errors(setup, accounts, facts),
    ]


def setup_state(
    config: Any, *, bitcoin: bool = False, facts: SetupFacts | None = None
) -> dict[str, Any]:
    """Alles wat de inrichtkaart nodig heeft: de keuzes en per keuze wat er gekozen mag worden."""
    facts = facts or SetupFacts()
    lists = _lists(config)
    accounts = sorted(lists["accounts"], key=lambda a: a["code"])
    setup = current_setup(config)
    vat = setup.get("vat") or {}
    payment = setup.get("payment_accounts") or {}
    # Proef op test 4 dec 2026 (eigenaar): "tot je pinaanbieder uitbetaalt" was onduidelijk.
    # Zeg wat er op de rekening staat en wanneer het er weer af gaat.
    hints = {
        "pin": "Pinbetalingen. Ze staan hier tot het geld van je pinaanbieder op je bank staat.",
        CCV_ROLE: "Pinbetalingen via de eigen pinterminal. Ze staan hier tot CCV of Pin Vandaag "
        "het geld op je bank stort.",
        VOUCHER_ROLE: "Verkochte cadeaubonnen die nog niet zijn ingewisseld. Bij inwisselen gaat "
        "het bedrag er weer af.",
        "mollie": "Online betalingen en betaallinks. Ze staan hier tot Mollie het geld op je bank "
        "stort.",
        "bitcoin": "",
    }
    labels = {
        "pin": "Pin, eigen pinautomaat",
        CCV_ROLE: "Pin via de eigen pinterminal (CCV of Pin Vandaag)",
        VOUCHER_ROLE: "Cadeaubonnen (nog te leveren tegoed)",
        "mollie": "Online en betaallink",
        "bitcoin": "Bitcoin",
    }
    return {
        "revenue_journal": setup.get("revenue_journal", ""),
        "sales_journal": setup.get("sales_journal", ""),
        "revenue_journals": revenue_journals(config),
        "sales_journals": [j for j in lists["journals"] if j["type"] == JOURNAL_TYPE_SALES],
        "revenue_accounts": accounts,
        "payment_accounts": [
            a for a in accounts if a["type"] not in GL_TYPES_NOT_IN_GENERAL_JOURNAL
        ],
        "vat_rows": [
            {
                "rate": rate,
                "field": rate.replace(".", ""),
                "label": f"{Decimal(rate) * 100:.0f}%",
                "required": rate in REQUIRED_RATES or facts.zero_rate,
                "vat_code": (vat.get(rate) or {}).get("vat_code", ""),
                "revenue_account": (vat.get(rate) or {}).get("revenue_account", ""),
                "codes": [c for c in lists["vat_codes"] if _allowed_for_rate(c, rate)],
            }
            for rate in (*REQUIRED_RATES, *OPTIONAL_RATES)
        ],
        "cash_count": True,
        "kruisposten_account": setup.get("kruisposten_account", ""),
        "kasverschil_account": setup.get("kasverschil_account", ""),
        "payment_rows": [
            {
                "role": role,
                "label": labels[role],
                "hint": hints[role],
                "value": payment.get(role, ""),
            }
            for role in _payment_roles(bitcoin, facts)
        ],
        "tip_row": _tip_row(setup, lists, accounts, facts),
        # De fooi-stap schuift de betaalrekeningen een nummer op.
        "payment_step": 6 if facts.tip_category else 5,
        "has_lists": bool(lists["journals"] and lists["accounts"] and lists["vat_codes"]),
    }


def _tip_row(
    setup: dict[str, Any],
    lists: dict[str, list[dict[str, Any]]],
    accounts: list[dict[str, Any]],
    facts: SetupFacts,
) -> dict[str, Any] | None:
    """De fooi-stap van de kaart, of None als de kassa geen fooi-knop heeft."""
    if not facts.tip_category:
        return None
    tip = setup.get(TIP_KEY) or {}
    return {
        "category": facts.tip_category,
        "shared": facts.tip_shared,
        "account": tip.get("account", ""),
        "vat_code": tip.get("vat_code", ""),
        "accounts": [a for a in accounts if a["type"] not in GL_TYPES_NOT_IN_GENERAL_JOURNAL],
        "codes": [c for c in lists["vat_codes"] if _tip_code_allowed(c)],
    }


def current_setup(config: Any) -> dict[str, Any]:
    return dict((config.credentials or {}).get(SETUP_KEY) or {})


def setup_missing(
    config: Any, *, bitcoin: bool = False, facts: SetupFacts | None = None
) -> list[str]:
    """Wat ontbreekt er nog voordat MadeFlow mag boeken (ook als een keuze uit Exact verdween)."""
    return validate_setup(config, current_setup(config), bitcoin=bitcoin, facts=facts)


def _journal_locked(config: Any, journal: str) -> str:
    """Een ander dagboek voor de dagomzet wordt geweigerd zodra er een verzendpoging is."""
    from orders.services.accounting_delivery_state import journal_locked

    division = str((config.credentials or {}).get("division") or "")
    return journal_locked(config.tenant_id, "exact", division, journal)


def _stored(setup: dict[str, Any], kept_tip: dict[str, Any], facts: SetupFacts) -> dict[str, Any]:
    """Alleen de bekende sleutels van de inrichting, in de vorm waarin ze bewaard worden."""
    return {
        "revenue_journal": str(setup["revenue_journal"]),
        "sales_journal": str(setup["sales_journal"]),
        "vat": {
            rate: {
                "vat_code": str(row["vat_code"]),
                "revenue_account": str(row["revenue_account"]),
            }
            for rate, row in (setup.get("vat") or {}).items()
            if row
        },
        "payment_accounts": {
            role: str(value)
            for role, value in (setup.get("payment_accounts") or {}).items()
            if value
        },
        **{
            key: str(setup.get(key) or "")
            for key in ("kruisposten_account", "kasverschil_account")
            if setup.get(key)
        },
        **(
            {
                TIP_KEY: {
                    "category": str(kept_tip.get("category") or ""),
                    "account": str(kept_tip.get("account") or ""),
                    "vat_code": str(kept_tip.get("vat_code") or ""),
                }
            }
            if kept_tip.get("account")
            else {}
        ),
    }


def save_setup(
    config: Any, setup: dict[str, Any], *, bitcoin: bool = False, facts: SetupFacts | None = None
) -> None:
    """Sla de inrichting op, of niets: één ongeldige keuze blokkeert de hele opslag.

    De rubriek van het fooi-paar komt van de fooi-knop van dit moment, niet uit het formulier:
    wie opslaat legt vast "deze rubriek gaat naar deze rekening".
    """
    # audit: geen gebruikersactie - de view logt het opslaan van de inrichting
    facts = facts or SetupFacts()
    tip = dict(setup.get(TIP_KEY) or {})
    if facts.tip_category:
        tip["category"] = facts.tip_category
        setup = {**setup, TIP_KEY: tip}
    errors = validate_setup(config, setup, bitcoin=bitcoin, facts=facts)
    if errors:
        raise AccountingSyncError(" ".join(errors))
    creds: dict[str, Any] = config.credentials or {}
    locked = _journal_locked(config, str(setup["revenue_journal"]))
    if locked:
        raise AccountingSyncError(locked)
    kept_tip = tip if facts.tip_category else (current_setup(config).get(TIP_KEY) or {})
    creds[SETUP_KEY] = _stored(setup, kept_tip, facts)
    config.credentials = creds
    config.save(update_fields=["credentials", "updated_at"])

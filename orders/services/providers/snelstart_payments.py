"""Ontvangsten op facturen in SnelStart: een memoriaalboeking per geldgebeurtenis.

Boekvorm (proef 30 nov 2026 op de testadministratie, zie PLAN_SNELSTART_ONTVANGSTEN):
- ``POST memoriaalboekingen`` in het memoriaaldagboek uit de inrichting;
- ``memoriaalBoekingsRegels``: de tussenrekening van de betaalwijze, debet bij een ontvangst;
- ``verkoopboekingBoekingsRegels``: de verkoopboeking van de factuur met ``bedrag``. Positief
  boekt de openstaande post af (SnelStart zet zelf credit op Debiteuren met het factuurnummer),
  negatief verhoogt hem. ``grootboekBoekingsRegels`` negeert SnelStart bij een memoriaal;
- het bedrag van de ontvangst heeft al het goede teken: een storno en een terugbetaling op een
  creditnota zijn negatief, dus dezelfde boeking omgekeerd;
- boekstuk ``MFO`` + het eigen nummer van de ontvangst. SnelStart weigert een dubbel boekstuk
  niet en kent geen lijst van memoriaalboekingen: opzoeken gaat via ``grootboekmutaties``.

Dit bestand rondt niets af.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers._escape import odata_literal
from orders.services.providers.snelstart_invoices import _request
from orders.services.providers.snelstart_setup import ROLE_FOR_METHOD, current_setup

ENTRIES = "memoriaalboekingen"
MUTATIONS = "grootboekmutaties"
_GUID = re.compile(r"^[0-9a-fA-F-]{36}$")
_LABELS = {"payment": "Ontvangst", "chargeback": "Storno", "refund": "Terugbetaling"}
_ZERO = Decimal("0")


def boekstuk(entry_number: Any) -> str:
    return f"MFO{int(entry_number)}"


def _guid(value: Any, what: str) -> str:
    text = str(value or "")
    if not _GUID.match(text):
        raise AccountingSyncError(f"SnelStart ontvangst: {what} is onbekend.")
    return text


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value if value is not None else "0"))
    except InvalidOperation as exc:
        raise AccountingSyncError(f"SnelStart ontvangst: geen geldig bedrag ({value!r}).") from exc


def description_for(payment: dict[str, Any]) -> str:
    label = _LABELS.get(str(payment.get("kind") or ""), "Ontvangst")
    return f"{label} {payment.get('invoice_number') or ''}".strip()


def _money_date(payment: dict[str, Any]) -> str:
    value = payment.get("money_date")
    if isinstance(value, date):
        return f"{value.isoformat()}T00:00:00"
    return f"{str(value or '')[:10]}T00:00:00"


def build_receipt(config: Any, payment: dict[str, Any]) -> dict[str, Any]:
    """De memoriaalboeking voor deze ontvangst. Puur: geen aanroep, geen afronding."""
    setup = current_setup(config)
    journal = _guid(setup.get("receipts_journal"), "het memoriaaldagboek voor ontvangsten")
    group = str(payment.get("group") or "")
    account = (setup.get("payment_accounts") or {}).get(ROLE_FOR_METHOD.get(group, group))
    if not account:
        raise AccountingSyncError(
            f"SnelStart ontvangst: geen rekening ingesteld voor betaalwijze '{group}'."
        )
    sales_entry = _guid(payment.get("sales_entry_id"), "de verkoopboeking van de factuur")
    amount = _dec(payment.get("amount"))
    if amount == 0:
        raise AccountingSyncError("SnelStart ontvangst: bedrag is nul.")
    description = description_for(payment)
    side = {"debet": float(amount)} if amount > 0 else {"credit": float(-amount)}
    return {
        "boekstuk": boekstuk(payment["entry_number"]),
        "datum": _money_date(payment),
        "omschrijving": f"{description} (MadeFlow)",
        "dagboek": {"id": journal},
        "memoriaalBoekingsRegels": [
            {
                "omschrijving": description,
                "grootboek": {"id": _guid(account, "de rekening")},
                **side,
            }
        ],
        "verkoopboekingBoekingsRegels": [
            {"omschrijving": description, "boekingId": {"id": sales_entry}, "bedrag": float(amount)}
        ],
    }


def find_receipt(config: Any, payment: dict[str, Any]) -> str:
    """Het boekstuk als deze ontvangst al in SnelStart staat, anders ''.

    Alleen dezelfde factuur met hetzelfde bedrag telt. Staat er onder dit boekstuk iets anders,
    dan is dat niet deze ontvangst: een fout voor de bakker in plaats van een stille koppeling.
    """
    number = boekstuk(payment["entry_number"])
    resp = _request(
        config, "GET", MUTATIONS, params={"$filter": f"Boekstuk eq {odata_literal(number)}"}
    )
    if resp.status_code != 200:
        raise AccountingSyncError(f"SnelStart opzoeken van {number} mislukt: {resp.status_code}")
    try:
        rows = [r for r in resp.json() if str(r.get("boekstuk") or "") == number]
    except (ValueError, TypeError, AttributeError) as exc:
        raise AccountingSyncError("SnelStart gaf bij opzoeken geen leesbare lijst") from exc
    if not rows:
        return ""
    invoice_number = str(payment.get("invoice_number") or "")
    on_invoice = [r for r in rows if str(r.get("factuurNummer") or "") == invoice_number]
    booked = sum((_dec(r.get("credit")) - _dec(r.get("debet")) for r in on_invoice), _ZERO)
    if not on_invoice or booked != _dec(payment.get("amount")):
        raise AccountingSyncError(
            f"Boekstuk {number} staat al in SnelStart, maar niet als deze ontvangst op factuur "
            f"{invoice_number}; kijk dat daar na."
        )
    return number


def push_receipt(config: Any, payment: dict[str, Any]) -> str:
    """Boek de ontvangst en geef de referentie terug. Een herkansing boekt nooit dubbel."""
    entry = build_receipt(config, payment)
    existing = find_receipt(config, payment)
    if existing:
        return existing
    resp = _request(config, "POST", ENTRIES, json=entry)
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"SnelStart ontvangst mislukt ({resp.status_code}): {(resp.text or '')[:300]}"
        )
    reference = str((resp.json() or {}).get("id") or "")
    if not reference:
        raise AccountingSyncError("SnelStart gaf een memoriaalboeking zonder id terug")
    return reference

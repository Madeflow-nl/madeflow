"""Facturen en creditnota's in SnelStart: een verkoopboeking op de klant.

Boekvorm (proef 30 nov 2026 op de testadministratie, zie docs/features/snelstart-koppeling.md):
- ``POST verkoopboekingen`` met ``klant.id``, ``factuurnummer``, ``factuurdatum``,
  ``betalingstermijn`` (dagen; een losse ``vervaldatum`` negeert SnelStart) en ``factuurbedrag``
  inclusief btw;
- per tarief een boekingsregel met de omzetrekening uit de inrichting, het bedrag exclusief
  btw en de btw-soort (``Laag``, ``Hoog``, ``Geen``);
- per tarief met btw een regel in ``btw`` met ons eigen btw-bedrag (``VerkopenLaag`` /
  ``VerkopenHoog``). SnelStart neemt het ongewijzigd over;
- een creditnota is dezelfde boeking met negatieve bedragen (die levert de export al zo);
- SnelStart weigert een tweede boeking met hetzelfde factuurnummer (BOE-0021). Opzoeken gaat via
  ``verkoopfacturen`` met een filter op ``Factuurnummer``.

Dit bestand rondt niets af: de bedragen komen uit de factuur.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

import requests

from core.exceptions import AccountingSyncError
from orders.services.providers._escape import odata_literal
from orders.services.providers.contract import (
    DeliveryNoAnswer,
    DeliveryNotSent,
    DeliveryRefused,
)
from orders.services.providers.exact_setup import rate_key
from orders.services.providers.snelstart_setup import NO_VAT, VAT_KIND_FOR_RATE, current_setup

ENTRIES = "verkoopboekingen"
INVOICES = "verkoopfacturen"
DUPLICATE_NUMBER = "BOE-0021"
VAT_TYPE_FOR_KIND = {"Laag": "VerkopenLaag", "Hoog": "VerkopenHoog"}
_ZERO = Decimal("0")


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value if value is not None else "0"))
    except InvalidOperation as exc:
        raise AccountingSyncError(f"SnelStart factuur: geen geldig bedrag ({value!r}).") from exc


def _money(value: Decimal) -> float:
    # Alleen serialisatie naar het JSON-getalveld; het bedrag is al exact (2 decimalen).
    return float(value)


def _lines(
    export: dict[str, Any], setup: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], Decimal]:
    """Boekingsregels, btw-regels en het totaal inclusief btw, per tarief uit de inrichting."""
    vat_setup = setup.get("vat") or {}
    lines: list[dict[str, Any]] = []
    vats: list[dict[str, Any]] = []
    total = _ZERO
    for row in export.get("vat_breakdown") or []:
        key = rate_key(row.get("rate"))
        kind = VAT_KIND_FOR_RATE.get(key)
        if kind is None:
            raise AccountingSyncError(
                f"SnelStart factuur: tarief {Decimal(key) * 100:.0f}% wordt niet ondersteund."
            )
        account = str((vat_setup.get(key) or {}).get("revenue_account") or "")
        if not account:
            raise AccountingSyncError(
                f"SnelStart factuur: geen omzetrekening ingesteld voor {Decimal(key) * 100:.0f}%."
            )
        base, vat = _dec(row.get("base")), _dec(row.get("amount"))
        if kind == NO_VAT and vat != 0:
            raise AccountingSyncError("SnelStart factuur: btw-bedrag op een regel van 0%.")
        lines.append(
            {
                "omschrijving": f"Omzet {Decimal(key) * 100:.0f}%",
                "grootboek": {"id": account},
                "bedrag": _money(base),
                "btwSoort": kind,
            }
        )
        if kind != NO_VAT and vat != 0:
            vats.append({"btwSoort": VAT_TYPE_FOR_KIND[kind], "btwBedrag": _money(vat)})
        total += base + vat
    if not lines:
        raise AccountingSyncError("SnelStart factuur: geen regels om te boeken.")
    return lines, vats, total


def build_sales_booking(config: Any, export: dict[str, Any], relation_id: str) -> dict[str, Any]:
    """De verkoopboeking voor deze factuur of creditnota. Puur: geen aanroep, geen afronding."""
    lines, vats, total = _lines(export, current_setup(config))
    expected = _dec(export.get("total_incl_vat"))
    if total != expected:
        raise AccountingSyncError(
            f"SnelStart factuur sluit niet: regels {total:.2f}, factuur {expected:.2f}."
        )
    number = str(export.get("invoice_number") or "")
    if not number:
        raise AccountingSyncError("SnelStart factuur: geen factuurnummer.")
    is_credit = bool(export.get("is_credit_note"))
    description = f"Creditfactuur {number}" if is_credit else f"Factuur {number}"
    if is_credit and export.get("credit_for_number"):
        description += f" bij factuur {export['credit_for_number']}"
    booking: dict[str, Any] = {
        "klant": {"id": relation_id},
        "factuurnummer": number,
        "factuurdatum": f"{export.get('invoice_date', '')}T00:00:00",
        "factuurbedrag": _money(total),
        "omschrijving": description,
        "boekingsregels": lines,
        "btw": vats,
    }
    term = export.get("payment_term_days")
    if term is not None:
        booking["betalingstermijn"] = int(term)
    return booking


def _request(config: Any, method: str, path: str, **kwargs: Any) -> requests.Response:
    """Eén aanroep; elke fout wordt een ``AccountingSyncError`` zodat de factuur 'failed' wordt."""
    from orders.services.providers.snelstart_daily_revenue import _call, _limited

    try:
        resp = _call(config, method, path, timeout=30, **kwargs)
    except (DeliveryNotSent, DeliveryRefused, DeliveryNoAnswer) as exc:
        raise AccountingSyncError(str(exc)) from exc
    if _limited(resp):
        raise AccountingSyncError("SnelStart: te veel aanroepen; de factuur gaat later mee.")
    return resp


def find_booking(config: Any, number: str, total: Decimal) -> str:
    """Het id van de verkoopboeking met dit factuurnummer, of '' als die er niet staat.

    Staat er onder dit nummer een ander bedrag, dan is dat niet deze factuur: dan een fout
    voor de bakker in plaats van een stille koppeling.
    """
    resp = _request(
        config, "GET", INVOICES, params={"$filter": f"Factuurnummer eq {odata_literal(number)}"}
    )
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"SnelStart opzoeken van factuur {number} mislukt: {resp.status_code}"
        )
    try:
        rows = [r for r in resp.json() if str(r.get("factuurnummer") or "") == number]
    except (ValueError, TypeError, AttributeError) as exc:
        raise AccountingSyncError("SnelStart gaf bij opzoeken geen leesbare lijst") from exc
    if not rows:
        return ""
    row = rows[0]
    if _dec(row.get("factuurBedrag")) != total:
        raise AccountingSyncError(
            f"Factuur {number} staat al in SnelStart met een ander bedrag "
            f"({_dec(row.get('factuurBedrag')):.2f} in plaats van {total:.2f}); kijk dat daar na."
        )
    reference = str((row.get("verkoopBoeking") or {}).get("id") or "")
    if not reference:
        raise AccountingSyncError("SnelStart gaf een factuur zonder verkoopboeking terug")
    return reference


def push_invoice(config: Any, export: dict[str, Any]) -> str:
    """Boek de factuur en geef het id van de verkoopboeking terug. Nooit dubbel."""
    from orders.services.providers.snelstart import push_relation

    # Eerst opbouwen met een lege klant: ontbreekt er iets in de inrichting, dan falen we
    # voordat er een relatie in SnelStart is aangemaakt.
    probe = build_sales_booking(config, export, "")
    total = _dec(export.get("total_incl_vat"))
    existing = find_booking(config, probe["factuurnummer"], total)
    if existing:
        return existing
    booking = build_sales_booking(
        config, export, push_relation(config, export.get("recipient") or {})
    )
    resp = _request(config, "POST", ENTRIES, json=booking)
    if resp.status_code in (200, 201):
        reference = str((resp.json() or {}).get("id") or "")
        if not reference:
            raise AccountingSyncError("SnelStart gaf een verkoopboeking zonder id terug")
        return reference
    if resp.status_code == 400 and DUPLICATE_NUMBER in (resp.text or ""):
        existing = find_booking(config, booking["factuurnummer"], total)
        if existing:
            return existing
    raise AccountingSyncError(
        f"SnelStart verkoopboeking mislukt ({resp.status_code}): {(resp.text or '')[:300]}"
    )


def push_credit_note(config: Any, export: dict[str, Any], original_external_id: str) -> str:
    """Boek de creditnota. Het origineel moet al in SnelStart staan."""
    if not original_external_id:
        raise AccountingSyncError(
            "Originele factuur niet gesyncet - creditfactuur kan niet geboekt worden"
        )
    return push_invoice(config, export | {"is_credit_note": True})

"""Facturen en creditnota's in Exact Online: verkoopboeking op de klant.

Boekvorm (proef 21 nov 2026, zie docs/features/exact-koppeling.md):
- ``salesentry/SalesEntries`` in het gekozen verkoopboek, per btw-tarief één regel met de
  omzetrekening, de inclusief-code, het bedrag inclusief btw en ons eigen btw-bedrag (proef
  30 nov 2026: zo boekt Exact precies de factuur, ook bij afronding per regel);
- het boekstuknummer leiden wij af van het factuurnummer, zodat Exact een tweede boeking van
  dezelfde factuur weigert. Het volledige factuurnummer staat in ``YourRef`` en de omschrijving;
- een creditnota is ``Type`` 21 met negatieve regels. Exact kent geen veld dat hem aan het
  origineel koppelt; het nummer van het origineel staat in de omschrijving.

Dit bestand rondt niets af.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers import exact_client as client
from orders.services.providers._escape import odata_literal, query_param
from orders.services.providers._recipient import parse_recipient_snapshot
from orders.services.providers.exact_documents import attach_after_booking
from orders.services.providers.exact_setup import current_setup, rate_key

ENTRIES = "salesentry/SalesEntries"
ACCOUNTS = "crm/Accounts"
TYPE_INVOICE = 20
TYPE_CREDIT_NOTE = 21
_YEAR_AND_SEQUENCE = re.compile(r"(\d{4})-(\d+)$")


CREDIT_OFFSET = 500_000


def entry_number_for(invoice_number: str, *, credit: bool = False) -> int:
    """Boekstuknummer bij een factuurnummer: jaar (2 cijfers) plus volgnummer (6 cijfers).

    'MF-2027-0412' wordt 27000412. Creditnota's hebben in MadeFlow een eigen teller
    ('CN-2027-0001'); die krijgen de bovenste helft van de reeks (27500001), anders zou een
    creditnota het nummer van een factuur krijgen. Exact staat hooguit 8 cijfers toe.
    """
    match = _YEAR_AND_SEQUENCE.search(invoice_number.strip())
    if not match or int(match.group(2)) >= CREDIT_OFFSET:
        raise AccountingSyncError(
            f"Exact Online: van factuurnummer '{invoice_number}' is geen boekstuknummer te maken."
        )
    sequence = int(match.group(2)) + (CREDIT_OFFSET if credit else 0)
    return (int(match.group(1)) % 100) * 1_000_000 + sequence


def _find_accounts(config: Any, field: str, value: str) -> list[dict[str, Any]]:
    filter_expr = f"{field} eq {odata_literal(value)}"
    # Exact geeft bij ontbrekend leesrecht een lege lijst. "Niet gevonden" telt daarom pas
    # als een aanroep waarvan de uitkomst vaststaat (er is altijd een dagboek) wel rijen geeft;
    # anders zou elke factuur een nieuwe klant aanmaken.
    return client.get_rows_or_no_access(
        config,
        f"{ACCOUNTS}?$select=ID,Name,Email&$filter={query_param(filter_expr)}",
        "financial/Journals?$select=Code&$top=1",
    )


def find_or_create_account(config: Any, recipient: dict[str, Any]) -> str:
    """De klant in Exact. Een mislukte zoekvraag is een fout, geen reden voor een nieuwe klant."""
    parsed = parse_recipient_snapshot(recipient)
    email, name = parsed["email"], parsed["name"]
    if email:
        hits = _find_accounts(config, "Email", email)
        if hits:
            return str(hits[0]["ID"])
    elif name:
        # Zonder e-mail alleen bij precies één klant met die naam; twee naamgenoten zijn niet
        # uit elkaar te houden en dan is een nieuwe klant veiliger dan de verkeerde.
        hits = _find_accounts(config, "Name", name)
        if len(hits) == 1:
            return str(hits[0]["ID"])
    else:
        raise AccountingSyncError("Geen naam of e-mail in de klantgegevens van deze factuur")
    return client.post(
        config,
        ACCOUNTS,
        {
            "Name": name or email,
            "Email": email,
            "AddressLine1": parsed["address1"],
            "Postcode": parsed["zipcode"],
            "City": parsed["city"],
            "Country": parsed["country"],
            "Status": "C",
        },
    )


def _lines(export: dict[str, Any], setup: dict[str, Any]) -> list[dict[str, Any]]:
    vat = setup.get("vat") or {}
    lines: list[dict[str, Any]] = []
    for row in export.get("vat_breakdown") or []:
        base = Decimal(str(row.get("base") or "0"))
        amount = Decimal(str(row.get("amount") or "0"))
        key = rate_key(row.get("rate"))
        choice = vat.get(key)
        if not choice:
            raise AccountingSyncError(
                f"Exact Online factuur: geen btw-code en omzetrekening ingesteld voor "
                f"{Decimal(key) * 100:.0f}%."
            )
        # De inrichting eist een code die inclusief rekent: het bedrag is inclusief btw en ons
        # eigen btw-bedrag gaat mee, zodat Exact precies de factuur boekt (proef 30 nov 2026,
        # vorm C; zonder ons bedrag rekent Exact zelf en wijkt het een cent af).
        lines.append(
            {
                "GLAccount": choice["revenue_account"],
                "AmountFC": f"{base + amount:.2f}",
                "VATAmountFC": f"{amount:.2f}",
                "VATCode": choice["vat_code"],
                "Description": f"Omzet {Decimal(key) * 100:.0f}%",
            }
        )
    if not lines:
        raise AccountingSyncError("Exact Online factuur: geen regels om te boeken.")
    return lines


def build_sales_entry(config: Any, export: dict[str, Any], account_id: str) -> dict[str, Any]:
    """De verkoopboeking voor deze factuur of creditnota. Puur: geen aanroep, geen afronding."""
    setup = current_setup(config)
    journal = setup.get("sales_journal")
    if not journal:
        raise AccountingSyncError("Exact Online factuur: geen verkoopboek ingesteld.")
    number = str(export.get("invoice_number") or "")
    is_credit = bool(export.get("is_credit_note"))
    description = f"Creditfactuur {number}" if is_credit else f"Factuur {number}"
    if is_credit and export.get("credit_for_number"):
        description += f" bij factuur {export['credit_for_number']}"
    entry: dict[str, Any] = {
        "Customer": account_id,
        "Journal": journal,
        "Type": TYPE_CREDIT_NOTE if is_credit else TYPE_INVOICE,
        "EntryNumber": entry_number_for(number, credit=is_credit),
        "YourRef": number,
        "Description": description,
        "EntryDate": f"{export.get('invoice_date', '')}T00:00:00",
        "SalesEntryLines": _lines(export, setup),
    }
    if export.get("due_date"):
        entry["DueDate"] = f"{export['due_date']}T00:00:00"
    return entry


def _existing_entry(config: Any, entry: dict[str, Any]) -> str:
    """Het id van DEZE boeking als hij er al staat, of ''.

    Alleen dezelfde referentie telt. Staat er onder dit nummer iets anders, dan is dat geen
    geslaagde boeking van deze factuur en gaat de weigering door naar de bakker.
    """
    rows = client.get_rows(
        config,
        f"{ENTRIES}?$select=EntryID,EntryNumber,Journal,YourRef"
        f"&$filter=EntryNumber eq {entry['EntryNumber']} and Journal eq '{entry['Journal']}'",
    )
    for row in rows:
        if str(row.get("YourRef") or "").strip() == entry["YourRef"]:
            return str(row.get("EntryID") or "")
    return ""


def push_invoice(config: Any, export: dict[str, Any]) -> str:
    """Boek de factuur en geef het id in Exact terug. Een herkansing boekt nooit dubbel."""
    # Eerst de boeking opbouwen met een lege klant: ontbreekt er iets in de inrichting, dan
    # falen we voordat er een klant in Exact is aangemaakt.
    build_sales_entry(config, export, "")
    account_id = find_or_create_account(config, export.get("recipient") or {})
    entry = build_sales_entry(config, export, account_id)
    try:
        entry_id = client.post(config, ENTRIES, entry, id_field="EntryID")
    except client.ExactRejected:
        entry_id = _existing_entry(config, entry)
        if not entry_id:
            raise
    # Eerst de boeking, dan de pdf: een mislukt document laat de boeking staan (COMMIT_11).
    attach_after_booking(config, str(export.get("invoice_number") or ""), entry_id, account_id)
    return entry_id


def push_credit_note(config: Any, export: dict[str, Any], original_external_id: str) -> str:
    """Boek de creditnota. Het origineel moet al in Exact staan."""
    if not original_external_id:
        raise AccountingSyncError(
            "Originele factuur niet gesyncet - creditfactuur kan niet geboekt worden"
        )
    return push_invoice(config, export | {"is_credit_note": True})

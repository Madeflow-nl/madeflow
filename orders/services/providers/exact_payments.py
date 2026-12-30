"""Ontvangsten op facturen in Exact Online: een kasboeking per geldgebeurtenis (PLAN_EXACT_KASBOEK).

Boekvorm (keuze 7 dec 2026, 1a; proef 7 dec in kasboek 10 van de testadministratie): in het
kasboek van de dagomzet een regel Debiteuren met de klant van de verkoopboeking en ``OurRef`` =
het boekstuknummer van die verkoopboeking, het bedrag de kas in. Exact geeft de ontvangst dan het
factuurnummer mee; afletteren doet de boekhouder (kan niet via de API). Is er niet contant
betaald, dan gaat hetzelfde bedrag met een tweede regel de kas weer uit naar de rekening van de
betaalwijze: de kas blijft dan gelijk. Contant op een factuur komt zo echt in de kas. Een storno
en een terugbetaling op een creditnota hebben een negatief bedrag, dus omgekeerd teken.

Exact kiest het boekstuknummer en weigert geen dubbele kasboeking. MadeFlow zoekt daarom vóór
boeken op het kenmerk ``[MFO <nummer van de ontvangst>]`` in de omschrijving en neemt een
gevonden boeking over. Er is geen eigen MadeFlow-dagboek meer nodig.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from core.exceptions import AccountingSyncError
from orders.models.invoice_receipt import RECEIPT_NUMBER_BASE, RECEIPT_NUMBER_MAX
from orders.services.providers import exact_client as client
from orders.services.providers import exact_daily_revenue as revenue
from orders.services.providers.contract import DeliveryRefused
from orders.services.providers.exact_invoices import entry_number_for
from orders.services.providers.exact_setup import ACCOUNTS_KEY, ROLE_FOR_METHOD, current_setup

SALES_ENTRIES = "salesentry/SalesEntries"
DEBTORS_TYPE = 20
_GUID = re.compile(r"^[0-9a-fA-F-]{36}$")
_LABELS = {"payment": "Ontvangst", "chargeback": "Storno", "refund": "Terugbetaling"}


def _guid(value: Any, what: str) -> str:
    text = str(value or "")
    if not _GUID.match(text):
        raise AccountingSyncError(f"Exact Online ontvangst: {what} is onbekend.")
    return text


def _debtors_account(config: Any) -> str:
    """De rekening Debiteuren uit de rekeningenlijst van de koppeling; precies één, anders fout."""
    accounts = (config.credentials or {}).get(ACCOUNTS_KEY) or []
    ids = [str(a.get("id") or "") for a in accounts if int(a.get("type") or 0) == DEBTORS_TYPE]
    if len(ids) != 1:
        raise AccountingSyncError(
            "Exact Online ontvangst: geen eenduidige rekening Debiteuren in de administratie "
            f"({len(ids)} gevonden). Ververs de lijsten op de inrichtkaart."
        )
    return _guid(ids[0], "de rekening Debiteuren")


def _customer(config: Any, sales_entry_id: str) -> str:
    """De klant van de verkoopboeking, zodat de ontvangst op dezelfde debiteur staat."""
    entry_id = _guid(sales_entry_id, "de verkoopboeking van de factuur")
    rows = client.get_rows(
        config,
        f"{SALES_ENTRIES}?$select=EntryID,Customer&$filter=EntryID eq guid'{entry_id}'",
    )
    if not rows:
        raise AccountingSyncError(
            "Exact Online ontvangst: de verkoopboeking van de factuur staat niet (meer) in Exact."
        )
    return _guid(rows[0].get("Customer"), "de klant van de verkoopboeking")


def _number(payment: dict[str, Any]) -> int:
    number = int(payment["entry_number"])
    if not RECEIPT_NUMBER_BASE <= number <= RECEIPT_NUMBER_MAX:
        raise AccountingSyncError("Exact Online ontvangst: geen geldig boekstuknummer.")
    return number


def description_for(payment: dict[str, Any]) -> str:
    """Omschrijving met het kenmerk achteraan; het kenmerk wordt nooit afgekapt."""
    label = _LABELS.get(str(payment["kind"]), "Ontvangst")
    mark = revenue.marker(revenue.MARK_RECEIPT, _number(payment))
    text = f"{label} {payment['invoice_number']} {payment['source_ref']}"
    return f"{text[: 59 - len(mark)]} {mark}"


def build_receipt(
    config: Any, payment: dict[str, Any], *, customer: str, debtors: str
) -> dict[str, Any]:
    """De kasboeking voor deze ontvangst. Puur: geen aanroep naar Exact."""
    setup = current_setup(config)
    journal = revenue._journal(setup.get("revenue_journal"))
    group = str(payment["group"])
    method = group.partition("@")[0]
    amount = Decimal(str(payment["amount"]))
    if amount == 0:
        raise AccountingSyncError("Exact Online ontvangst: bedrag nul, niets te boeken.")
    day = f"{payment['money_date'].isoformat()}T00:00:00"
    description = description_for(payment)
    our_ref = entry_number_for(
        str(payment["invoice_number"]), credit=bool(payment.get("is_credit_note"))
    )
    kas = revenue.kas_account(config, journal)
    lines: list[dict[str, Any]] = [
        {
            "GLAccount": debtors,
            "Account": customer,
            "Date": day,
            "AmountFC": f"{amount:.2f}",
            "Description": description,
            "OurRef": our_ref,
        }
    ]
    if ROLE_FOR_METHOD.get(method, method) != revenue.CASH_ROLE:
        # Niet contant: het geld komt niet in de la, dus de kas uit naar de betaalwijze.
        account = (setup.get("payment_accounts") or {}).get(ROLE_FOR_METHOD.get(method, method))
        if not account:
            raise AccountingSyncError(
                f"Exact Online ontvangst: geen rekening ingesteld voor betaalwijze '{group}'."
            )
        lines.append(
            {
                "GLAccount": _guid(account, "de rekening van de betaalwijze"),
                "Date": day,
                "AmountFC": f"{-amount:.2f}",
                "Description": description,
            }
        )
    if kas and any(line["GLAccount"] == kas for line in lines):
        raise AccountingSyncError(
            "Exact Online ontvangst: een regel op de rekening van het kasboek zelf kan niet."
        )
    return {"JournalCode": journal, "CashEntryLines": lines}


def push_receipt(config: Any, payment: dict[str, Any]) -> str:
    """Boek de ontvangst (of vind hem terug op zijn kenmerk) en geef het id in Exact."""
    debtors = _debtors_account(config)  # eerst wat lokaal faalt, dan pas Exact aanroepen
    entry = build_receipt(
        config,
        payment,
        customer=_customer(config, str(payment["sales_entry_id"])),
        debtors=debtors,
    )
    mark = revenue.marker(revenue.MARK_RECEIPT, _number(payment))
    try:
        found = revenue.find_by_marker(config, entry["JournalCode"], mark)
    except DeliveryRefused as exc:
        raise AccountingSyncError(str(exc)) from exc
    if found is not None:
        return found.reference
    return client.post(config, revenue.CASH_ENTRIES, entry, id_field="EntryID")

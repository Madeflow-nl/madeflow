"""Getypeerde fixtures voor provider-tests.

RecipientSnapshot komt overeen met de echte format van Invoice.recipient_snapshot
(zie orders/services/invoice_service.py:_build_recipient_snapshot). Het expliciete
TypedDict zorgt dat mypy en de IDE toekomstige key-drift automatisch vangen.
"""

from __future__ import annotations

from typing import TypedDict


class RecipientSnapshot(TypedDict):
    email: str
    phone: str
    person: str
    vat_id: str
    company: str
    kvk_number: str
    address_lines: list[str]


def make_recipient_snapshot(
    *,
    person: str = "Jan Janssen",
    company: str = "",
    address1: str = "Bakstraat 1",
    postcode_city: str = "1234AB Amsterdam",
    email: str = "klant@example.com",
) -> RecipientSnapshot:
    """Productie-format recipient_snapshot voor tests. Sane defaults."""
    return {
        "email": email,
        "phone": "",
        "person": person,
        "vat_id": "",
        "company": company,
        "kvk_number": "",
        "address_lines": [address1, postcode_city],
    }


def make_sync_document(
    *,
    doc_id: str,
    total_incl_tax: str,
    reference: str = "MF-2026-0001",
    administration_id: str = "100000000000000001",
) -> dict[str, object]:
    """Eén document zoals ``POST .../synchronization.json`` het teruggeeft.

    Vorm uit de spike van 1 okt 2026 op de Moneybird-testadministratie (verkoopfactuur en
    externe factuur): ``id`` en bedragen als tekst, ``version`` als getal. Ingekort tot de
    velden die de drift leest plus identificatie; het echte document is veld voor veld gelijk
    aan de losse ``GET .../{id}.json``.
    """
    return {
        "id": doc_id,
        "administration_id": administration_id,
        "contact_id": "100000000000000002",
        "reference": reference,
        "state": "open",
        "total_price_incl_tax": total_incl_tax,
        "currency": "EUR",
        "version": 1790533359,
    }

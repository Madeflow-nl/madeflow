"""Canonieke parser van Invoice.recipient_snapshot naar provider-velden.

Voorkomt key-mismatches tussen de snapshot-format (company/person/address_lines)
en provider-payloads (Moneybird, Exact, ...). Providers lezen NIET meer direct
uit recipient_data, maar via deze pure helper. De helper-output gebruikt
canonieke namen; elke provider mapt zelf naar zijn payload-veldnamen.

Tegenkant van schrijven: orders/services/invoice_service.py:_build_recipient_snapshot.
"""

from __future__ import annotations

import re
from typing import Any, TypedDict

# NL postcode (1234AB of 1234 AB) + plaats. Bij niet-match: vrije tekst in city.
_DUTCH_POSTCODE_CITY = re.compile(r"^(\d{4}\s?[A-Z]{2})\s+(.+)$")


class ParsedRecipient(TypedDict):
    email: str
    company_name: str
    firstname: str
    lastname: str
    name: str
    address1: str
    zipcode: str
    city: str
    country: str


def parse_recipient_snapshot(snapshot: dict[str, Any]) -> ParsedRecipient:
    """Canonieke output voor provider-payloads. Pure functie, geen side effects.

    Lege snapshot levert ParsedRecipient met defaults (geen crash).
    """
    email = str(snapshot.get("email", "")).strip()
    company_name = str(snapshot.get("company", "")).strip()
    person = str(snapshot.get("person", "")).strip()
    email_local = email.split("@", 1)[0] if email else ""

    if person and " " in person:
        firstname, lastname = person.rsplit(" ", 1)
    elif person:
        firstname, lastname = person, "-"
    elif company_name:
        # Moneybird vereist company_name OR firstname+lastname; company_name is gevuld
        firstname, lastname = "", "-"
    else:
        firstname, lastname = email_local, "-"

    name = person or company_name or email_local

    address_lines = snapshot.get("address_lines") or []
    address1 = str(address_lines[0]) if len(address_lines) >= 1 else ""

    zipcode, city = "", ""
    if len(address_lines) >= 2:
        line2 = str(address_lines[1])
        m = _DUTCH_POSTCODE_CITY.match(line2)
        if m:
            zipcode, city = m.group(1), m.group(2)
        else:
            # Buitenlandse adressen / vrije tekst: hele regel naar city, voorkomt crash
            zipcode, city = "", line2

    return ParsedRecipient(
        email=email,
        company_name=company_name,
        firstname=firstname,
        lastname=lastname,
        name=name,
        address1=address1,
        zipcode=zipcode,
        city=city,
        country="NL",
    )

"""Demo-checkout: geen persoonsgegevens van bezoekers in de database.

Een demo-backoffice logt iedereen automatisch in (core/middleware.py), dus wat een
bezoeker in de demo-webshop invult, ziet de volgende bezoeker. Melding van een
externe tester, 31 dec 2026.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.models import Tenant

# Demo: wat een bezoeker invult, ziet de volgende bezoeker in de open demo-backoffice.
# Daarom gaan naam, contact, adres en opmerking nooit de database in; postcode, plaats en
# land blijven staan, want daar rekenen bezorgzone en verzendkosten mee.
DEMO_NAAM = "Demobezoeker"
DEMO_EMAIL = "bezoeker@demo.invalid"
_DEMO_VERVANG: dict[str, str] = {
    "customer_name": DEMO_NAAM,
    "customer_email": DEMO_EMAIL,
    "customer_phone": "",
    "billing_name": DEMO_NAAM,
    "billing_company": "",
    "billing_address_1": "Voorbeeldstraat 1",
    "billing_address_2": "",
    "billing_vat_id": "",
    "billing_kvk_number": "",
    "shipping_name": DEMO_NAAM,
    "shipping_company": "",
    "shipping_address_1": "Voorbeeldstraat 1",
    "shipping_address_2": "",
    "shipping_street": "Voorbeeldstraat",
    "shipping_house_number": "1",
    "shipping_house_number_suffix": "",
    "notes": "",
}


def demo_zonder_persoonsgegevens(tenant: Tenant, data: dict[str, Any]) -> dict[str, Any]:
    """In een demo een kopie met vaste voorbeeldgegevens; elders de data zelf."""
    if not tenant.is_demo:
        return data
    schoon = dict(data)
    for sleutel, waarde in _DEMO_VERVANG.items():
        if sleutel in ("customer_name", "customer_email") or schoon.get(sleutel):
            schoon[sleutel] = waarde
    return schoon

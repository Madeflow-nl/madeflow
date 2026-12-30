from __future__ import annotations

from typing import TYPE_CHECKING

from customers.models import Address, Customer
from customers.services.customer_create import (
    create_customer,
    customer_with_email_exists,
    find_customer_by_email,
)

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import PickupLocation

__all__ = [
    "create_customer",
    "customer_with_email_exists",
    "find_customer_by_email",
    "get_or_create_counter_customer",
    "systeemklant_voor_punt",
    "upsert_customer_address",
]


def get_or_create_counter_customer(tenant: Tenant) -> Customer:
    """Get or create the system customer for counter/walk-in sales."""
    customer, _created = Customer.objects.get_or_create(
        tenant=tenant,
        is_system=True,
        system_kind="counter",
        defaults={"name": "Toonbankverkoop"},
    )
    return customer


def systeemklant_voor_punt(punt: PickupLocation) -> Customer:
    """De systeemklant van een eigen verkooppunt; maakt hem aan als hij er nog niet is.

    Een per punt, met de naam van het punt, verborgen zoals de toonbankklant.
    Weigert een locatie die geen eigen verkooppunt is: een interne bestelling
    op een gewone afhaallocatie zou stil uit de omzet verdwijnen.
    """
    if not punt.is_eigen_verkooppunt:
        raise ValueError("Locatie is geen eigen verkooppunt.")
    customer, _created = Customer.objects.get_or_create(
        tenant=punt.tenant,
        is_system=True,
        system_kind="intern",
        eigen_verkooppunt=punt,
        defaults={"name": punt.name},
    )
    return customer


def _has_meaningful_data(data: dict[str, str]) -> bool:
    """Return True if data contains a non-empty address_1 or company."""
    return bool(data.get("address_1", "").strip() or data.get("company", "").strip())


def upsert_customer_address(
    customer: Customer,
    kind: str,
    data: dict[str, str],
) -> Address | None:
    """Create, update, or delete a customer address.

    If data contains meaningful address info (address_1 or company),
    the address is created or updated. Otherwise any existing address
    of this kind is deleted to prevent empty records.

    Returns the Address instance on upsert, None on delete/no-op.
    """
    if _has_meaningful_data(data):
        address, _created = Address.objects.update_or_create(
            customer=customer,
            kind=kind,
            defaults=data,
        )
        return address

    Address.objects.filter(customer=customer, kind=kind).delete()
    return None

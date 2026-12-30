"""
Address resolution helpers for packing slips (pakbonnen).

This module provides a single source of truth for how we pick the
recipient address for an order, so we don't spread this logic across
templates, models, and views.
"""

from __future__ import annotations

from dataclasses import dataclass

from customers.models import Address
from orders.models import Order


@dataclass
class PackbonAddress:
    """
    Normalized address structure for packing slip rendering.
    """

    company: str = ""
    address_1: str = ""
    address_2: str = ""
    postcode: str = ""
    city: str = ""
    country: str = ""

    source: str = ""  # For debugging / introspection only (not used in templates)

    def as_template_dict(self) -> dict[str, str]:
        """
        Convert to a simple dict for use in templates or context builders.
        """
        return {
            "company": self.company,
            "address_1": self.address_1,
            "address_2": self.address_2,
            "postcode": self.postcode,
            "city": self.city,
            "country": self.country,
        }


def _normalize(value: str | None) -> str:
    return (value or "").strip()


def _has_real_address(address: dict[str, str]) -> bool:
    """
    Determine whether an address is "real" enough to use on a packing slip.

    We require at least street OR postcode OR city. Country alone does not count.
    """
    return bool(
        _normalize(address.get("address_1"))
        or _normalize(address.get("postcode"))
        or _normalize(address.get("city"))
    )


def resolve_packbon_address(order: Order) -> PackbonAddress:
    """
    Resolve the address to use for a packing slip for the given order.

    #PACKBON_ADDRESS_PRIORITY_V3 — shipping only
    Priority:
    1) Order.shipping_* (if meaningful)
    2) Customer Address(kind=shipping) (if meaningful)
    3) Otherwise: no address ("Niet van toepassing")
    """

    def _from_order(prefix: str) -> dict[str, str]:
        return {
            "company": _normalize(getattr(order, f"{prefix}_company", "")),
            "address_1": _normalize(getattr(order, f"{prefix}_address_1", "")),
            "address_2": _normalize(getattr(order, f"{prefix}_address_2", "")),
            "postcode": _normalize(getattr(order, f"{prefix}_postcode", "")),
            "city": _normalize(getattr(order, f"{prefix}_city", "")),
            "country": _normalize(getattr(order, f"{prefix}_country", "")),
        }

    # 1) Order shipping
    shipping_from_order = _from_order("shipping")
    if _has_real_address(shipping_from_order):
        return PackbonAddress(**shipping_from_order, source="order_shipping")

    # 2) Customer shipping address
    if order.customer_id:
        addr = (
            Address.objects.filter(customer_id=order.customer_id, kind=Address.KIND_SHIPPING)
            .order_by("id")
            .first()
        )
        if addr:
            data = {
                "company": _normalize(addr.company),
                "address_1": _normalize(addr.address_1),
                "address_2": _normalize(addr.address_2),
                "postcode": _normalize(addr.postcode),
                "city": _normalize(addr.city),
                "country": _normalize(addr.country),
            }
            if _has_real_address(data):
                return PackbonAddress(**data, source="customer_shipping")

    return PackbonAddress(source="none")


def debug_resolved_packbon_address(order: Order) -> dict[str, str]:
    """
    Helper for debugging: return the resolved address including the source.

    Not used in production templates; intended for management commands or
    shell debugging.
    """
    addr = resolve_packbon_address(order)
    data = addr.as_template_dict()
    data["__source__"] = addr.source
    return data

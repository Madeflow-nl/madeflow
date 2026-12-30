"""
Utility functions for order filtering, date handling, and packing slip helpers.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.db.models import Q, QuerySet
from django.utils.translation import gettext

from core.constants import PRODUCTION_STATUSES

from .models import Order
from .services.address_resolver import resolve_packbon_address


def get_option_price_incl(option: dict[str, Any], tax_rate: Decimal) -> Decimal:
    """Lees incl-prijs van een `selected_options`-item met fallback.

    Snapshot (sinds COMMIT_06): item heeft `price_incl`-key met de incl-waarde
    zoals klant zag op bestelmoment. Voor historische orderlines (pre-COMMIT_6)
    ontbreekt die key; dan fallback naar berekening uit `price` (excl) en
    `tax_rate` van de orderregel.

    Zie ADR-0006 Regel 2 (drie incl-snapshots op OrderLine).
    """
    from pricing.utils import quantize_for_display

    snapshot = option.get("price_incl")
    if snapshot is not None:
        return Decimal(str(snapshot))
    excl = Decimal(str(option.get("price", "0")))
    return quantize_for_display(excl * (Decimal("1") + tax_rate))


def apply_date_range_filter(
    queryset: QuerySet[Order],
    start_date_str: str | None,
    end_date_str: str | None,
    field_name: str = "pickup_date",
) -> QuerySet[Order]:
    """
    Apply date range filter to a queryset.

    Args:
        queryset: Django queryset to filter
        start_date_str: Start date string (YYYY-MM-DD format) or None
        end_date_str: End date string (YYYY-MM-DD format) or None
        field_name: Name of the date field to filter on (default: 'pickup_date')

    Returns:
        Filtered queryset
    """
    start_date = None
    end_date = None

    # Parse start_date
    if start_date_str:
        try:
            start_date = date.fromisoformat(start_date_str)
        except (ValueError, AttributeError):
            pass

    # Parse end_date
    if end_date_str:
        try:
            end_date = date.fromisoformat(end_date_str)
        except (ValueError, AttributeError):
            pass

    # Apply filters
    if start_date and end_date:
        # Both dates provided: filter between them (inclusive)
        queryset = queryset.filter(
            **{f"{field_name}__gte": start_date, f"{field_name}__lte": end_date}
        )
    elif start_date:
        # Only start_date: filter >= start_date
        queryset = queryset.filter(**{f"{field_name}__gte": start_date})
    elif end_date:
        # Only end_date: filter <= end_date
        queryset = queryset.filter(**{f"{field_name}__lte": end_date})

    return queryset


def get_default_order_date_range(today: date) -> tuple[date, date]:
    """
    Compute the default date range for the Orders list.

    - from (start): today
    - to (end): the upcoming Sunday in the same ISO week
      (if today is Sunday, that Sunday is used as both start and end).

    The caller is responsible for providing `today` in the correct local
    timezone, e.g. via `django.utils.timezone.localdate()`.
    """
    # Python weekday(): Monday=0 ... Sunday=6
    weekday = today.weekday()
    days_until_sunday = (6 - weekday) % 7
    end_date = today + timedelta(days=days_until_sunday)
    return today, end_date


def get_packing_slip_recipient_block(order: Order) -> dict[str, object]:
    """
    Build a normalized recipient block for packing slips from an Order.

    This function encapsulates B2B/B2C logic so templates don't have to
    know about WooCommerce structures. Address selection is delegated to
    resolve_packbon_address so we have a single source of truth for which
    address to print on the pakbon.
    """

    def norm(value: str | None) -> str:
        """Normalize a possibly-null string to a stripped value or empty string."""
        return (value or "").strip()

    # Single source of truth for which address to use on the packing slip.
    resolved = resolve_packbon_address(order)

    # We still honour existing B2B/B2C contact fallbacks:
    # - company: if resolver has a company we use that; otherwise fall back to
    #   the Customer name for retail.
    # - person/email/phone: come from Order/Customer models, not from resolver.

    company = norm(resolved.company) or ""

    # Person/contact name:
    # 1) Prefer explicit billing first/last from Woo (if ever added on Order)
    # 2) Then fall back to denormalized Order.billing_name (built from Woo billing first/last)
    # 3) Then shipping contact (shipping first/last or shipping_name)
    # 4) Then billing_company
    # 5) Finally Customer.name as LAST resort
    billing_first = norm(getattr(order, "billing_first_name", ""))
    billing_last = norm(getattr(order, "billing_last_name", ""))
    billing_full_from_parts = (
        f"{billing_first} {billing_last}".strip() if (billing_first or billing_last) else ""
    )

    billing_name = norm(getattr(order, "billing_name", ""))

    shipping_first = norm(getattr(order, "shipping_first_name", ""))
    shipping_last = norm(getattr(order, "shipping_last_name", ""))
    shipping_full_from_parts = (
        f"{shipping_first} {shipping_last}".strip() if (shipping_first or shipping_last) else ""
    )
    shipping_name = norm(getattr(order, "shipping_name", ""))

    # OVERRIDE: shipping wins when filled (packing slip)
    billing_person = billing_full_from_parts or billing_name
    shipping_person = shipping_full_from_parts or shipping_name
    person = shipping_person or billing_person or ""

    billing_email = norm(getattr(order, "billing_email", ""))
    shipping_email = norm(getattr(order, "shipping_email", ""))
    email = shipping_email or billing_email

    billing_phone = norm(getattr(order, "billing_phone", ""))
    shipping_phone = norm(getattr(order, "shipping_phone", ""))
    phone = shipping_phone or billing_phone

    addr_1 = norm(resolved.address_1)
    addr_2 = norm(resolved.address_2)
    postcode = norm(resolved.postcode)
    city = norm(resolved.city)
    _country = norm(resolved.country)
    has_real_address = bool(addr_1 or postcode or city)

    if has_real_address:
        # In de pakbontaal: de context wordt onder de ordertaal opgebouwd (65T007).
        address_label = gettext("Afleveradres")
    else:
        address_label = ""

    # Compose address lines based on chosen source
    address_lines: list[str] = []
    if addr_1:
        address_lines.append(addr_1)
    if addr_2:
        address_lines.append(addr_2)

    # Postcode + city on one line if any is present
    postcode_city = " ".join(part for part in [postcode, city] if part).strip()
    if postcode_city:
        address_lines.append(postcode_city)

    return {
        "company": company,
        "person": person,
        "email": email,
        "phone": phone,
        "address_lines": address_lines,
        "address_label": address_label,
    }


def get_pakbon_number(order: Order) -> str:
    """
    Get the packing slip number for an order without any prefix.

    Returns:
        The packing slip number as a string (order_number or order.id).
        No "PB-" prefix is included.

    Examples:
        >>> order.order_number = "BLU-2026-0042"
        >>> get_pakbon_number(order)
        'BLU-2026-0042'

        >>> order.order_number = None
        >>> order.id = 567
        >>> get_pakbon_number(order)
        '567'
    """
    return str(order.order_number or order.id)


def is_production_relevant(order: Order) -> bool:
    """Check if an order is production-relevant based on its status."""
    return order.status in PRODUCTION_STATUSES


def production_relevant_q() -> Q:
    """Q filter for production-relevant orders."""
    return Q(status__in=PRODUCTION_STATUSES)


def keuze_tekst(option: dict[str, Any]) -> str:
    """Naam van een gekozen keuze, met "2x" erachter als hij vaker gekozen is (ADR-0025)."""
    naam = str(option.get("name", ""))
    aantal = int(option.get("aantal") or 1)
    return f"{naam} {aantal}x" if aantal > 1 else naam

"""Boekhoudspiegel, nabootsen: een echte bron-dag of -factuur overnemen in een testbakkerij.

PLAN_BOEKHOUD_SPIEGEL COMMIT_3. Alleen bedragen en tarieven gaan mee. Klantgegevens niet: elke
bron-klant wordt een vaste nepklant met een eigen nep-e-mailadres (``push_relation`` zoekt op
e-mail, dus zonder eigen adres kwamen alle facturen op één debiteur). Boeken gebeurt daarna
langs de gewone weg: de nachtrun neemt de dagomzet mee, en de factuur gaat zoals bij
"Direct na elke factuur".

Schrijft alleen in een testbakkerij uit ``TARGETS``. Een andere bakkerij wordt geweigerd, zodat
dit nooit in een echte administratie kan boeken.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from datetime import date
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.utils import timezone

TARGETS = frozenset({"snelstart-test"})

# Proefperiode SnelStart-certificering (keuze eigenaar 1 dec 2026): vanaf PROEF_START elke dag één
# echte Korenschoof-novemberdag, de zwaarste eerst. Draait op de server (scripts/crontab, 16:00).
PROEF_START = date(2026, 12, 2)
PROEF_DAGEN: tuple[date, ...] = tuple(
    date(2026, 11, d) for d in (1, 9, 23, 12, 7, 26, 19, 5, 17, 25, 27, 21, 14, 30, 22, 28)
)


def proef_day(today: date) -> date | None:
    """De bron-dag die vandaag aan de beurt is, of None buiten de proefperiode."""
    index = (today - PROEF_START).days
    return PROEF_DAGEN[index] if 0 <= index < len(PROEF_DAGEN) else None


_ZERO = Decimal("0")


class NotATestTenant(Exception):
    """De doelbakkerij is geen testbakkerij: nabootsen geweigerd."""


def _check_target(tenant: Any) -> None:
    if tenant.slug not in TARGETS:
        raise NotATestTenant(f"{tenant.slug} is geen testbakkerij; nabootsen geweigerd.")


def _location(target: Any, source_location_id: int | None) -> Any:
    if source_location_id is None:
        return None
    from orders.models import PickupLocation

    location, _ = PickupLocation.objects.get_or_create(
        tenant=target, name=f"Spiegellocatie {source_location_id}"
    )
    return location


def replay_day(source_row: Any, target: Any, on_date: date) -> Any:
    """Neem de bedragen van een bron-dagomzet over als dagomzet van de testbakkerij op ``on_date``."""
    # audit: geen gebruikersactie - testgegevens in een testbakkerij voor de boekhoudspiegel
    from orders.models import DailyRevenue

    _check_target(target)
    copied = {
        f: getattr(source_row, f)
        for f in (
            "is_correction",
            "order_count",
            "total_excl_vat",
            "total_vat",
            "total_incl_vat",
            "lines_excl_vat",
            "incl_grondslag_betaald",
            "category_breakdown",
            "vat_breakdown",
            "ledger_vat_breakdown",
            "payment_breakdown",
        )
    }
    return DailyRevenue.objects.create(
        tenant=target, date=on_date, location=_location(target, source_row.location_id), **copied
    )


def replay_telling(source: Any, target: Any) -> Any:
    """Neem de bedragen van een echte telling over als telling van nu in de testbakkerij.

    Geteld nu, zodat hij na ``tellingen_vanaf`` valt en de nachtrun hem boekt (PLAN_KASLADES 7).
    Altijd in de standaardla van de testbakkerij.
    """
    # audit: geen gebruikersactie - testgegevens in een testbakkerij voor de boekhoudspiegel
    from kassa.models import Kastelling

    _check_target(target)
    copied = {
        f: getattr(source, f)
        for f in (
            "periode_start",
            "periode_eind",
            "coupures",
            "totaal_geteld",
            "startbedrag",
            "bankafdracht",
            "restbedrag",
            "systeem_kasgeld",
            "verwacht_in_la",
            "verschil",
            "meldgrens",
        )
    }
    return Kastelling.objects.create(tenant=target, geteld_op=timezone.now(), **copied)


def _fake_customer(target: Any, source_invoice: Any) -> Any:
    from customers.models import Customer

    email = str((source_invoice.recipient_snapshot or {}).get("email") or source_invoice.pk)
    tag = hashlib.sha256(email.lower().encode()).hexdigest()[:8]
    customer, _ = Customer.objects.get_or_create(
        tenant=target,
        email=f"spiegel-{tag}@example.com",
        defaults={"name": f"Spiegelklant {tag}"},
    )
    return customer


def _product(target: Any, rate: Decimal, shipping: bool) -> Any:
    from products.models import Product, VatCategory

    name = {Decimal("0.09"): "Laag", Decimal("0.21"): "Hoog"}.get(rate.normalize(), "Vrijgesteld")
    vat = VatCategory.objects.get(tenant=target, name=name)
    label = "Spiegelverzending" if shipping else "Spiegelartikel"
    product, _ = Product.objects.get_or_create(
        tenant=target,
        name=f"{label} {rate * 100:.0f}%",
        defaults={"is_active": True, "vat_category": vat, "is_shipping_fee": shipping},
    )
    return product


def _orders(target: Any, source_invoice: Any, customer: Any) -> list[Any]:
    """Per bron-bestelling een bestelling met dezelfde regels (prijs, aantal, tarief, btw)."""
    from orders.models import Order, OrderLine

    groups: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    for line in source_invoice.line_items or []:
        if line.get("type") == "order_header":
            continue
        groups.setdefault(str(line.get("order_reference") or "1"), []).append(line)
    orders = []
    now = timezone.now()
    for lines in groups.values():
        with transaction.atomic():
            order = Order.objects.create(
                tenant=target,
                customer=customer,
                fulfilment_type="pickup",
                status="completed",
                payment_method="on_account",
                order_date=now,
                completed_at=now,
                production_date=timezone.localdate(),
                total=_ZERO,
                total_tax=_ZERO,
                billing_email=customer.email,
            )
            total = tax = _ZERO
            for line in lines:
                rate = Decimal(str(line["tax_rate"]))
                OrderLine.objects.create(
                    order=order,
                    product=_product(target, rate, bool(line.get("is_shipping"))),
                    quantity=line["quantity"],
                    unit_price=Decimal(str(line["unit_price"])),
                    total_price=Decimal(str(line["line_total"])),
                    tax_rate=rate,
                    total_tax=Decimal(str(line["line_tax"])),
                )
                total += Decimal(str(line["line_total"])) + Decimal(str(line["line_tax"]))
                tax += Decimal(str(line["line_tax"]))
            order.total, order.total_tax = total, tax
            order.save(update_fields=["total", "total_tax"])
        orders.append(order)
    return orders


def replay_invoice(source_invoice: Any, target: Any) -> tuple[Any, list[str]]:
    """Maak in de testbakkerij dezelfde factuur, met nepklant. Geeft de factuur en de verschillen."""
    # audit: geen gebruikersactie - testgegevens in een testbakkerij voor de boekhoudspiegel
    from orders.services.invoice_service import create_invoice_for_orders

    _check_target(target)
    customer = _fake_customer(target, source_invoice)
    invoice = create_invoice_for_orders(_orders(target, source_invoice, customer), target)
    differences = []
    for label, ours, theirs in (
        ("totaal", invoice.total_incl_vat, source_invoice.total_incl_vat),
        ("btw", invoice.total_vat, source_invoice.total_vat),
    ):
        if ours != theirs:
            differences.append(f"{label}: bron {theirs}, nagebootst {ours}")
    return invoice, differences

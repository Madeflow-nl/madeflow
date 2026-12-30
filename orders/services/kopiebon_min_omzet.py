"""Min-omzet: een creditdocument op een kopiebon wordt een min-regel in de dagomzet.

Omzet één keer (PLAN_KASSA_GEMENGD_BETALEN COMMIT_8): een betaalde verkoop staat in de
dagomzet en haar factuur is een kopiebon. Gaat er later iets terug (webshopretour,
creditfactuur uit de backoffice), dan daalt de omzet op de dag van het crediteren, op de
betaalwijze waarop de klant betaalde. Het creditdocument zelf gaat niet naar het pakket.

Niet voor de kassaretour: die zet de hele verkoop op terugbetaald en de dagomzetcorrectie
van de bestelling neemt het al mee.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from orders.services.daily_revenue import (
    _betaalregel,
    _betalingen_per_order,
    _verdeel_over_betalingen,
    format_ledger_vat_breakdown,
)
from orders.services.daily_revenue_correction import _correction_status

if TYPE_CHECKING:
    from orders.models import DailyRevenue, Invoice, Order

_ZERO = Decimal("0.00")


def boek_min_omzet(credit_note: Invoice) -> DailyRevenue | None:
    """Maak de min-regel voor een creditdocument op een kopiebon; idempotent per credit."""
    # audit: geen gebruikersactie - stap van book_credit_note; de aanroeper logt de creditfactuur
    from orders.models import Invoice, Order

    if not credit_note.via_dagomzet or not credit_note.is_credit_note:
        return None
    original = credit_note.credit_for
    if original is None:
        return None
    order: Order | None = (
        Order.objects.filter(tenant_id=credit_note.tenant_id, invoice=original)
        .select_related("daily_revenue", "pickup_location")
        .first()
    )
    if order is None:
        return None
    with transaction.atomic():
        locked = (
            Invoice.objects.select_for_update()
            .filter(tenant_id=credit_note.tenant_id, pk=credit_note.pk)
            .first()
        )
        if locked is None or locked.min_omzet_id is not None:
            return locked.min_omzet if locked is not None else None
        regel = _maak(locked, order)
        locked.min_omzet = regel
        locked.save(update_fields=["min_omzet"])
        return regel


def _maak(credit_note: Invoice, order: Order) -> DailyRevenue:
    from orders.models import DailyRevenue

    category_agg, base_by_rate, amount_by_rate = _per_grootboek(credit_note, order)
    totaal = Decimal(str(credit_note.total_incl_vat))
    dag = order.daily_revenue
    return DailyRevenue.objects.create(
        tenant=credit_note.tenant,
        date=timezone.localdate(),
        location=dag.location if dag is not None else order.pickup_location,
        is_correction=True,
        booking_date=timezone.localdate(),
        correction_order=order,
        order_count=0,
        total_excl_vat=Decimal(str(credit_note.total_excl_vat)),
        lines_excl_vat=sum((c["excl_vat"] for c in category_agg.values()), _ZERO),
        total_vat=Decimal(str(credit_note.total_vat)),
        total_incl_vat=totaal,
        category_breakdown=[
            {
                "ledger_category": cat,
                "category_name": str(c["category_name"]),
                "excl_vat": str(c["excl_vat"]),
                "tax": str(c["tax"]),
            }
            for cat, c in category_agg.items()
        ],
        vat_breakdown=[
            {"rate": r, "base": str(base_by_rate[r]), "amount": str(amount_by_rate[r])}
            for r in base_by_rate
        ],
        payment_breakdown=_betaalwijzen(order, totaal),
        ledger_vat_breakdown=format_ledger_vat_breakdown(
            category_agg, base_by_rate, amount_by_rate
        ),
        accounting_sync_status=_correction_status(dag) if dag is not None else "pending",
    )


def _per_grootboek(
    credit_note: Invoice, order: Order
) -> tuple[dict[str, dict[str, Any]], dict[str, Decimal], dict[str, Decimal]]:
    """Creditregels per grootboek en tarief (negatief), met de categorienaam van de dagomzet."""
    namen = _categorienamen(order)
    category_agg: dict[str, dict[str, Any]] = {}
    base_by_rate: dict[str, Decimal] = defaultdict(Decimal)
    for item in credit_note.line_items or []:
        if item.get("type") == "order_header":
            continue
        cat = str(item.get("ledger_category") or "0000")
        rate = str(Decimal(str(item.get("tax_rate") or "0")))
        excl = Decimal(str(item.get("line_total") or "0"))
        tax = Decimal(str(item.get("line_tax") or "0"))
        c = category_agg.setdefault(
            cat,
            {
                "ledger_category": cat,
                "category_name": namen.get(cat, cat),
                "excl_vat": _ZERO,
                "tax": _ZERO,
                "base_by_rate": defaultdict(Decimal),
            },
        )
        c["excl_vat"] += excl
        c["tax"] += tax
        c["base_by_rate"][rate] += excl
        base_by_rate[rate] += excl
    amount_by_rate = {
        str(Decimal(str(v.get("rate")))): Decimal(str(v.get("vat", v.get("amount", "0"))))
        for v in credit_note.vat_breakdown or []
    }
    for rate in base_by_rate:
        amount_by_rate.setdefault(rate, _ZERO)
    return category_agg, base_by_rate, amount_by_rate


def _categorienamen(order: Order) -> dict[str, str]:
    dag = order.daily_revenue
    if dag is None:
        return {}
    return {
        str(c.get("ledger_category")): str(c.get("category_name"))
        for c in dag.category_breakdown or []
    }


def _betaalwijzen(order: Order, totaal: Decimal) -> list[dict[str, str]]:
    """Terug op de betaalwijze waarop de klant betaalde (laatste betaling eerst)."""
    betalingen = _betalingen_per_order([order]).get(order.pk)
    if not betalingen:
        return [_betaalregel(order.payment_method, totaal)]
    verdeling = _verdeel_over_betalingen(-totaal, betalingen)
    return [_betaalregel(groep, -bedrag) for groep, bedrag in verdeling.items()]

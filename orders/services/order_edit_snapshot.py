"""Getoonde namen voor regels die bij een orderwijziging ontstaan (COMMIT_51).

Kleine helper zodat `order_edit.py` niet groeit. Alleen een nieuwe of vervangen
productkeuze krijgt een snapshot in de taal van de order; een aantalswijziging raakt de
bestaande snapshot nooit. De taal van de medewerker telt niet mee.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from orders.models import Order
from orders.models.language_snapshot import SNAPSHOT_RECORDED
from products.models import Product


def snapshot_voor_nieuwe_regel(
    order: Order, product: Product, selected_options: list[dict[str, Any]] | None
) -> dict[str, Any]:
    """Velden `text_snapshot` en `text_snapshot_status` voor een nieuwe orderregel."""
    # audit: geen gebruikersactie - bouwt alleen velden; de aanroeper logt de regel.
    from orders.services.line_text_snapshot import build_line_text_snapshot
    from products.services.keuzes import keuzes_op_ids

    ids = [int(option["id"]) for option in selected_options or []]
    by_id = {o.pk: o for o in keuzes_op_ids(order.tenant, product, ids, alleen_actief=False)}
    snapshot = build_line_text_snapshot(
        tenant=order.tenant,
        order_language=order.language,
        product=product,
        options=[by_id[pk] for pk in ids],
    )
    return {"text_snapshot": snapshot, "text_snapshot_status": SNAPSHOT_RECORDED}


def opties_voor_regel(
    product: Product,
    optie_ids: list[int] | None,
    keuzes: list[tuple[int, int]] | None,
    categorie: Any,
    account: Any,
) -> tuple[list[dict[str, Any]], Decimal]:
    """Optie-snapshot en meerprijs voor een nieuwe regel bij een orderwijziging (ADR-0025).

    Zelfde bron als ``create_order``; met ``keuzes`` gelden de keuzeregels (min/max/herhaling).
    Zonder keuzes en zonder opties: niets. Opties vereisen een prijscategorie (fail-closed).
    """
    # audit: geen gebruikersactie - berekent alleen; de aanroeper logt de regel
    if not optie_ids and keuzes is None:
        return [], Decimal("0.00")
    if categorie is None:
        raise ValueError("Opties vereisen een prijscategorie.")
    from orders.services.order_create import _resolve_selected_options

    return _resolve_selected_options(
        product, list(optie_ids or []), categorie, account, keuzes=keuzes, regels=keuzes is not None
    )

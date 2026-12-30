"""De bonnen nadat een tafel of balierekening aan de kassa voldaan is."""

from __future__ import annotations

from typing import TYPE_CHECKING

from kassa.services import kassaprint

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from kassa.models import KassaTrustedDevice, Table
    from orders.models import Order


def bonnen_na_voldaan(
    *,
    table: Table,
    order: Order,
    actor: User,
    toestel: KassaTrustedDevice | None,
    contant: bool,
) -> None:
    """Print de bonnen; bij een balierekening gaat ook de gevraagde bonmail uit.

    Een tafel mailt zijn bon op verzoek (``table_receipt``), dus daar niet nog eens.
    """
    # audit: geen gebruikersactie - het afrekenen zelf logt de aanroeper
    if table.is_balie and order.receipt_email:
        from orders.services.receipt import enqueue_receipt

        enqueue_receipt(order, order.receipt_email)
    kassaprint.na_afrekenen(
        tenant=table.tenant,
        order=order,
        contant=contant,
        kop=table.naam,
        actor=actor,
        apparaat=toestel,
    )

"""Regels waar al cadeaubonnen op zijn uitgegeven, blijven staan zoals ze zijn.

Een uitgegeven bon is geld in handen van de klant. Wordt het aantal van zijn regel verlaagd
of de regel weggehaald, dan krijgt de klant geld terug (of betaalt minder) terwijl de bon
geldig blijft. Daarom weigert elk bewerkpad dat: de backoffice, de kassa bij Afhalen, de
klant zelf in zijn account, een betaalwijziging en een vaste bestelling. Ze lopen allemaal
door de grendels van ``gifts.services.order_policy``, die deze toets aanroepen.

Wie de bon echt terug wil draaien, doet een retour of annuleert (de bon vervalt dan, of de
retour weigert als er al iets van uitgegeven is), of blokkeert de bon in de backoffice.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, gettext_noop

from vouchers.models import GiftVoucher

if TYPE_CHECKING:
    from orders.models import Order

VOUCHER_LINE_LOCKED = gettext_noop(
    "Op deze regel zijn al cadeaubonnen uitgegeven. Die regel blijft zoals hij is: doe een "
    "retour, annuleer de bestelling of blokkeer de bon bij Instellingen, Cadeaubonnen."
)


def issued_voucher_line_ids(order: Order) -> set[int]:
    """Regels van deze bestelling waarop al een bon is uitgegeven; leeg zonder query als
    de bakkerij nooit cadeaubonnen had."""
    if not order.tenant.gift_vouchers_in_use:
        return set()
    return set(
        GiftVoucher.objects.filter(tenant=order.tenant, order_line__order=order).values_list(
            "order_line_id", flat=True
        )
    )


def _cents(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError, ValueError):
        return None


def ensure_voucher_lines_kept(order: Order, updates: Iterable[dict[str, Any]]) -> None:
    """Backoffice en kassa: elke regel met een uitgegeven bon staat erin, met hetzelfde aantal
    en dezelfde prijs per stuk.

    Raises:
        OrderEditNotAllowed: met ``VOUCHER_LINE_LOCKED``.
    """
    from orders.services.order_edit import OrderEditNotAllowed

    protected = issued_voucher_line_ids(order)
    if not protected:
        return
    by_id = {update.get("line_id"): update for update in updates}
    for line in order.lines.filter(pk__in=protected):
        update = by_id.get(line.pk)
        if update is None or _cents(update.get("quantity")) != _cents(line.quantity):
            raise OrderEditNotAllowed(gettext(VOUCHER_LINE_LOCKED))
        if _cents(update.get("price")) != _cents(line.unit_price_incl_vat):
            raise OrderEditNotAllowed(gettext(VOUCHER_LINE_LOCKED))


def ensure_customer_voucher_lines_kept(
    order: Order, new_lines: Iterable[tuple[int, int]] | None
) -> None:
    """Klant, betaalwijziging en vaste bestelling: per product met een uitgegeven bon blijft
    het gevraagde aantal gelijk. Zonder ``new_lines`` (alleen de vraag of er iets mag) mag het.

    Raises:
        OrderEditNotAllowed: met ``VOUCHER_LINE_LOCKED``.
    """
    from orders.services.order_edit import OrderEditNotAllowed

    protected = issued_voucher_line_ids(order)
    if not protected or new_lines is None:
        return
    requested: dict[int, int] = {}
    for product_id, quantity in new_lines:
        requested[product_id] = requested.get(product_id, 0) + quantity
    for product_id, quantity in order.lines.filter(pk__in=protected).values_list(
        "product_id", "quantity"
    ):
        if requested.get(product_id) != quantity:
            raise OrderEditNotAllowed(gettext(VOUCHER_LINE_LOCKED))

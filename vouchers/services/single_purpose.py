"""Enkelvoudige cadeaubon: een bon die maar voor één btw-tarief geldt (een ijsbon op 9%).

Zo'n bon is voor de btw al bij de verkoop omzet: de bonregel heeft gewoon btw en boekt op
zijn eigen omzetrekening. Bij het inwisselen mag diezelfde omzet niet nog eens tellen. De
bon onthoudt daarom zijn tarief (``GiftVoucher.vat_rate``) en betaalt alleen regels van dat
tarief; de dagomzet trekt het bondeel daar weer van af (``orders/services/daily_revenue.py``).

Herkenning: een product (of het hoofdproduct van een variant) in een categorie met
``ProductCategory.single_purpose_voucher``. De eigenaar zet dat aan in de tab Cadeaubonnen.

Waarheids-contract:

- Zolang de boeking bij het inwisselen er niet is (``BOOKING_READY``), weigeren verkoop én
  inwisselen een enkelvoudige bon. Zo kan een gewone cadeaubon live zonder dat een ijsbon
  dubbel omzet telt.
- Inwisselen kan alleen tegen wat er op de bestelling nog openstaat aan regels van het tarief
  van de bon (``room_at_rate``), op een bestelling met prijzen incl. btw en zonder factuur.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from django.db.models import Sum
from django.utils.translation import gettext, gettext_noop

if TYPE_CHECKING:
    from orders.models import Order, OrderLine

# Aan sinds de boeking bij het inwisselen er is (orders/services/enkelvoudige_bon_boeking.py).
BOOKING_READY = True

_ZERO = Decimal("0.00")

SINGLE_LOWERED = gettext_noop(
    "Deze bestelling is deels met een bon voor één btw-tarief (%(tarief)s) betaald. Daarvan "
    "moet minstens € %(bedrag)s aan producten blijven staan."
)


def booking_ready() -> bool:
    """Kan de dagomzet een ingewisselde enkelvoudige bon boeken (zie ``BOOKING_READY``)."""
    return BOOKING_READY


def single_purpose_rate(line: OrderLine) -> Decimal | None:
    """Het btw-tarief als dit een enkelvoudige bonregel is, anders ``None``.

    Kijkt naar de categorieën van het product en, voor een variant, van het hoofdproduct
    (de backoffice geeft een variant geen eigen categorie).
    """
    from orders.services.order_vat import resolve_order_line_rate
    from products.models import ProductCategory

    product = line.product
    if product is None:
        return None
    ids = [product.pk] + ([product.parent_id] if product.parent_id else [])
    if not ProductCategory.objects.filter(
        products__pk__in=ids, single_purpose_voucher=True
    ).exists():  # tenant-unscoped: het product van een eigen orderregel
        return None
    return resolve_order_line_rate(line)


def rate_label(rate: Decimal) -> str:
    """``Decimal("0.09")`` wordt ``"9%"``, ``Decimal("0.055")`` wordt ``"5,5%"``."""
    pct = (rate * 100).normalize()
    return f"{pct:f}".replace(".", ",") + "%"


def redeemed_at_rate(order: Order, rate: Decimal) -> Decimal:
    """Wat er op deze bestelling al met enkelvoudige bonnen van dit tarief betaald is (netto)."""
    from vouchers.models import GiftVoucherMutation

    totals = (
        GiftVoucherMutation.objects.filter(
            tenant_id=order.tenant_id,
            order=order,
            voucher__vat_rate=rate,
            kind__in=(GiftVoucherMutation.Kind.REDEEM, GiftVoucherMutation.Kind.RESTORE),
        )
        .order_by()
        .values("kind")
        .annotate(total=Sum("amount"))
    )
    netto = _ZERO
    for row in totals:
        if row["kind"] == GiftVoucherMutation.Kind.REDEEM:
            netto += row["total"] or _ZERO
        elif row["kind"] == GiftVoucherMutation.Kind.RESTORE:
            netto -= row["total"] or _ZERO
    return netto


def room_at_rate(order: Order, rate: Decimal) -> Decimal:
    """Hoeveel een enkelvoudige bon van ``rate`` nog op deze bestelling mag betalen (incl. btw)."""
    from orders.services.order_vat import resolve_order_line_rate

    incl = _ZERO
    for line in order.lines.all():
        if resolve_order_line_rate(line) == rate:
            incl += (line.total_price or _ZERO) + (line.total_tax or _ZERO)
    return max(_ZERO, min(incl - redeemed_at_rate(order, rate), order.outstanding_balance))


def lowered_below_single_bon(order: Order) -> str | None:
    """De weigertekst als de regels van een tarief onder een al ingewisseld bondeel zakken.

    Aanroepen nadat de regels zijn aangepast (binnen de transactie van de wijziging, zodat de
    aanroeper kan terugdraaien). ``None`` als alles past, en voor een bakkerij zonder
    cadeaubonnen zonder query. Anders kan de dagomzet het bondeel niet meer boeken.
    """
    if not order.tenant.gift_vouchers_in_use:
        return None
    from orders.services.order_vat import resolve_order_line_rate
    from vouchers.models import GiftVoucherMutation

    tarieven = set(
        GiftVoucherMutation.objects.filter(
            tenant_id=order.tenant_id,
            order=order,
            kind=GiftVoucherMutation.Kind.REDEEM,
            voucher__vat_rate__isnull=False,
        ).values_list("voucher__vat_rate", flat=True)
    )
    if not tarieven:
        return None
    regels = list(order.lines.order_by("pk"))  # vers uit de database, nooit uit een prefetch
    for rate in sorted(tarieven):
        ingewisseld = redeemed_at_rate(order, rate)
        incl = sum(
            (
                (ln.total_price or _ZERO) + (ln.total_tax or _ZERO)
                for ln in regels
                if resolve_order_line_rate(ln) == rate
            ),
            _ZERO,
        )
        if incl < ingewisseld:
            bedrag = f"{ingewisseld:.2f}".replace(".", ",")
            return gettext(SINGLE_LOWERED) % {"tarief": rate_label(rate), "bedrag": bedrag}
    return None


def ensure_single_bon_kept(order: Order) -> None:
    """Weiger (``OrderEditNotAllowed``) als de regels onder een ingewisseld bondeel zakken."""
    from orders.services.order_edit import OrderEditNotAllowed

    reden = lowered_below_single_bon(order)
    if reden is not None:
        raise OrderEditNotAllowed(reden)

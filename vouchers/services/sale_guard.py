"""Vangnet bij de bonverkoop: weiger vóór het afrekenen wat geen cadeaubon mag worden.

Aangeroepen op het moment dat een orderregel ontstaat (``orders/services/order_line_writer.py``,
``orders/services/free_line.py``) en op het moment dat er korting gegeven wordt. Alleen voor een
bakkerij met cadeaubonnen aan; de aanroeper checkt die schakelaar eerst, zodat dit voor alle
andere bakkerijen geen query kost.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from django.utils.translation import gettext, gettext_noop

from core.constants import PAY_AT_PICKUP_METHOD, UNSETTLED_PAYMENT_METHODS
from vouchers.services.issuance import has_voucher_line, is_voucher_line, package_books_vouchers
from vouchers.services.restore import has_open_voucher_payment
from vouchers.services.single_purpose import booking_ready, single_purpose_rate

if TYPE_CHECKING:
    from orders.models import Order, OrderLine

SALE_HAS_VAT = gettext_noop(
    "Een cadeaubon heeft geen btw. Zet het product of de knop op 0% en probeer het opnieuw."
)
SALE_NO_PACKAGE = gettext_noop(
    "Cadeaubonnen kunnen nog niet met dit boekhoudpakket. Zet cadeaubonnen uit of vraag MadeFlow."
)
SALE_ON_ACCOUNT = gettext_noop(
    "Een cadeaubon kan niet op rekening. Kies een andere betaalwijze of bestel de bon apart."
)
SALE_INVOICE_LATER = gettext_noop(
    "Een cadeaubon kan niet op een bestelling die later via de factuur betaald wordt. Laat de "
    "bon vooraf betalen of reken hem apart af."
)
SALE_NO_DISCOUNT = gettext_noop(
    "Korting kan niet in dezelfde bon als een cadeaubon. Reken de cadeaubon apart af."
)

SALE_PAID_WITH_VOUCHER = gettext_noop(
    "Deze bestelling is al met een cadeaubon betaald. Reken de nieuwe cadeaubon apart af."
)

SALE_OFFLINE = gettext_noop(
    "Een cadeaubon kan niet offline verkocht worden: zonder verbinding is er geen code. Verkoop "
    "de bon opnieuw als de kassa weer verbinding heeft."
)

SALE_NOT_FOR_LATER = gettext_noop(
    "Een cadeaubon verkoop je bij Verkoop, dan krijgt de klant meteen de code. Haal de bon uit "
    "deze bestelling en reken hem apart af."
)

SALE_SINGLE_NOT_YET = gettext_noop(
    "Een bon voor één btw-tarief kan nog niet verkocht worden. Zet de categorie bij "
    "Instellingen, Cadeaubonnen terug op een gewone cadeaubon of vraag MadeFlow."
)
SALE_SINGLE_NEEDS_VAT = gettext_noop(
    "Een bon voor één btw-tarief heeft het tarief van wat hij betaalt, bijvoorbeeld 9%. Geef "
    "het product dat tarief en probeer het opnieuw."
)


#: Betaalwijzen waarbij een bestelling met factuur pas na het afronden betaald wordt.
_PAID_LATER = (*UNSETTLED_PAYMENT_METHODS, PAY_AT_PICKUP_METHOD)


class VoucherSaleError(ValueError):
    """Deze bonverkoop mag niet; de tekst is voor de kassamedewerker (vertaald bij het weigeren)."""

    def __init__(self, message: str) -> None:
        self.source_message = message
        super().__init__(gettext(message))


def check_voucher_line(line: OrderLine) -> None:
    """Vangnet bij het ontstaan van een orderregel: weiger een bon die niet verkocht mag worden."""
    order = line.order
    if not order.tenant.gift_vouchers_enabled or not is_voucher_line(line):
        return
    rate = single_purpose_rate(line)
    if rate is not None:
        # Enkelvoudig: btw bij verkoop, dus juist wél een tarief (docs/features/kassa-cadeaubon.md).
        if not booking_ready():
            raise VoucherSaleError(SALE_SINGLE_NOT_YET)
        if rate <= 0:
            raise VoucherSaleError(SALE_SINGLE_NEEDS_VAT)
    elif (line.tax_rate or Decimal("0")) != 0 or (line.total_tax or Decimal("0")) != 0:
        raise VoucherSaleError(SALE_HAS_VAT)
    if not package_books_vouchers(order.tenant):
        raise VoucherSaleError(SALE_NO_PACKAGE)
    if order.payment_method == "on_account":
        # Op rekening komt de betaling later via een factuur; de bon zou nooit uitgegeven worden.
        raise VoucherSaleError(SALE_ON_ACCOUNT)
    if order.wants_invoice and order.payment_method in _PAID_LATER:
        # Met "factuur gewenst" maakt verwerken de factuur en rondt de bestelling daarna af
        # zonder afrekenkeuze (``needs_settlement``); de betaling komt via de factuur en de
        # uitgifte (bij de statuswissel) ziet haar nooit. Zelfde gat als op rekening.
        raise VoucherSaleError(SALE_INVOICE_LATER)
    if order.lines.filter(promo_discount__gt=0).exists():
        raise VoucherSaleError(SALE_NO_DISCOUNT)
    if has_open_voucher_payment(order):
        # Aan tafel eerst met bon A betalen en dan een bon bijbestellen: tegoed zou van bon naar
        # bon verhuizen zonder dat er geld binnenkomt (zelfde regel als bij het inwisselen).
        raise VoucherSaleError(SALE_PAID_WITH_VOUCHER)


def check_new_line(line: OrderLine) -> None:
    """Voor aanroepers buiten de kassa: ``check_voucher_line`` als cadeaubonnen aan staan.

    Kost niets (geen query) voor een bakkerij zonder cadeaubonnen.
    """
    if line.order.tenant.gift_vouchers_enabled:
        check_voucher_line(line)


def refuse_offline_voucher_sale(order: Order) -> None:
    """Vangnet voor een offline verkoop uit de wachtrij: daar zit nooit een bon in.

    Het scherm laat een bon offline al niet toe (``bonregels_voor_kassa``); dit is de
    server-kant (fail-closed). De aanroeper checkt eerst ``gift_vouchers_enabled``.
    """
    if has_voucher_line(order):
        raise VoucherSaleError(SALE_OFFLINE)


def refuse_voucher_for_later(order: Order) -> None:
    """Vangnet voor kassa "Nieuwe bestelling": daar hoort geen cadeaubon in.

    Een bestelling voor later heeft geen betaald-scherm en geen bonprint; zonder e-mailadres
    kreeg de klant de code nooit. Bij Verkoop wel. De aanroeper checkt ``gift_vouchers_enabled``.
    """
    if has_voucher_line(order):
        raise VoucherSaleError(SALE_NOT_FOR_LATER)


def refuse_discount_on_voucher_order(order: Order) -> None:
    """Vangnet bij het geven van korting: niet op een bestelling waar een bon in zit."""
    if has_voucher_line(order):
        raise VoucherSaleError(SALE_NO_DISCOUNT)

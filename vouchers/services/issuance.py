"""Uitgifte van cadeaubonnen: een betaalde bonregel wordt een bon met code en saldo.

Een bonregel is een orderregel waarvan de grootboekcode ``tegoedbon`` is (product in zo'n
categorie, of een vrije-verkoopknop met die code): dezelfde herkenning als de boeking.

Waarheids-contract:

- Alleen een bakkerij met ``gift_vouchers_enabled`` krijgt bonnen. Staat het uit, dan
  verkoopt een bonproduct zoals altijd (tegoed in de boeking, geen code) en doet deze
  module niets, zonder één query.
- Een bon ontstaat pas als de bestelling helemaal betaald is, één per verkocht stuk, ter
  waarde van wat voor dat stuk betaald is. Opnieuw aanroepen maakt niets bij.
- Wat niet verkocht mag worden, weigert ``vouchers/services/sale_guard.py`` op het moment dat
  de regel ontstaat, dus vóór het afrekenen. Hier is dat alleen nog het laatste slot: zo'n
  regel levert geen bon op en wordt als fout gelogd.
"""

from __future__ import annotations

import logging
from calendar import monthrange
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from core.services.activity_log import log_activity
from vouchers.models import GiftVoucher, GiftVoucherMutation
from vouchers.services.codes import new_voucher_code, voucher_digest
from vouchers.services.single_purpose import booking_ready, single_purpose_rate

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import Order, OrderLine

logger = logging.getLogger(__name__)

_CENT = Decimal("0.01")
_ISSUE_ATTEMPTS = 5


def package_books_vouchers(tenant: Tenant) -> bool:
    """Kan de boekhouding van deze bakkerij het tegoed boeken (geen pakket telt als ja)."""
    from orders.services.accounting_sync import get_accounting_config
    from orders.services.providers.registry import uses_contract

    config = get_accounting_config(tenant)
    return config is None or uses_contract(str(config.provider))


def is_voucher_line(line: OrderLine) -> bool:
    """Gewone bon (grootboekcode ``tegoedbon``) of enkelvoudige bon (``single_purpose.py``)."""
    from orders.services.accounting_lines import ledger_category_for_line

    if ledger_category_for_line(line) == GIFT_VOUCHER_LEDGER_CATEGORY:
        return True
    return single_purpose_rate(line) is not None


def voucher_lines(order: Order) -> list[OrderLine]:
    """De bonregels van een bestelling; leeg als de bakkerij geen cadeaubonnen heeft."""
    if not order.tenant.gift_vouchers_enabled:
        return []
    lines = order.lines.select_related("product").order_by("pk")
    return [line for line in lines if is_voucher_line(line)]


def has_voucher_line(order: Order) -> bool:
    return bool(voucher_lines(order))


def vouchers_for_order(order: Order) -> list[GiftVoucher]:
    """De bonnen die in deze bestelling verkocht zijn, in vaste volgorde."""
    return list(
        GiftVoucher.objects.filter(tenant=order.tenant, order_line__order=order).order_by(
            "order_line_id", "sequence"
        )
    )


def _valid_until(tenant: Tenant) -> date | None:
    months = tenant.gift_voucher_valid_months
    if not months:
        return None
    today = timezone.localdate()
    years, month0 = divmod(today.month - 1 + months, 12)
    year, month = today.year + years, month0 + 1
    return date(year, month, min(today.day, monthrange(year, month)[1]))


def _unit_value(line: OrderLine) -> Decimal:
    """Wat voor één stuk betaald is, incl. btw (een gewone bon staat op 0%)."""
    return ((line.total_price + (line.total_tax or Decimal("0"))) / line.quantity).quantize(_CENT)


def _create(
    order: Order,
    line: OrderLine,
    sequence: int,
    valid_until: date | None,
    vat_rate: Decimal | None = None,
) -> GiftVoucher:
    amount = _unit_value(line)
    for _attempt in range(_ISSUE_ATTEMPTS):
        code = new_voucher_code(order.tenant)
        try:
            with transaction.atomic():
                voucher = GiftVoucher.objects.create(
                    tenant=order.tenant,
                    code=code,
                    code_digest=voucher_digest(order.tenant, code),
                    code_tail=code[-4:],
                    initial_amount=amount,
                    balance=amount,
                    valid_until=valid_until,
                    origin=GiftVoucher.Origin.SALE,
                    order_line=line,
                    sequence=sequence,
                    vat_rate=vat_rate,
                )
        except IntegrityError:
            # Race: dezelfde code net vergeven, of deze bon bestaat al (dubbele aanroep).
            existing: GiftVoucher | None = GiftVoucher.objects.filter(
                tenant=order.tenant, order_line=line, sequence=sequence
            ).first()
            if existing is not None:
                return existing
            continue
        GiftVoucherMutation.objects.create(
            tenant=order.tenant,
            voucher=voucher,
            kind=GiftVoucherMutation.Kind.SALE,
            amount=amount,
            order=order,
        )
        log_activity(
            tenant=order.tenant,
            actor=None,
            action="gift_voucher_issued",
            target_type="gift_voucher",
            target_id=voucher.pk,
            target_label=str(voucher),
            changes={"amount": str(amount), "order": order.order_number or str(order.pk)},
        )
        return voucher
    raise RuntimeError("cadeaubon uitgeven mislukt: geen vrije code")


@transaction.atomic
def issue_vouchers_for_order(order: Order) -> list[GiftVoucher]:
    """Maak de bonnen van een betaalde bestelling; geeft alleen de nieuw gemaakte terug.

    Idempotent per regel en volgnummer. Doet niets zolang er nog iets openstaat, en geeft
    geen bon uit op een regel die het vangnet had moeten weigeren (btw, pakket): dat wordt
    gelogd als fout, want dan is er geld ontvangen zonder dat er een bon kan komen.
    """
    lines = voucher_lines(order)
    if not lines or order.outstanding_balance > 0 or order.amount_paid <= 0:
        return []
    if not package_books_vouchers(order.tenant):
        logger.error("gift_voucher_not_issued order=%s reason=package", order.pk)
        return []
    valid_until = _valid_until(order.tenant)
    created: list[GiftVoucher] = []
    for line in lines:
        rate = single_purpose_rate(line)
        if rate is not None:
            if not booking_ready() or rate <= 0 or line.total_price <= 0:
                logger.error(
                    "gift_voucher_not_issued order=%s line=%s reason=single", order.pk, line.pk
                )
                continue
        elif (line.tax_rate or Decimal("0")) != 0 or line.total_price <= 0:
            logger.error("gift_voucher_not_issued order=%s line=%s reason=vat", order.pk, line.pk)
            continue
        existing = set(
            GiftVoucher.objects.filter(tenant=order.tenant, order_line=line).values_list(
                "sequence", flat=True
            )
        )
        for sequence in range(1, line.quantity + 1):
            if sequence not in existing:
                created.append(_create(order, line, sequence, valid_until, rate))
    return created

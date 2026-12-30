"""Terugzetten: wat met een cadeaubon betaald was, gaat terug op de bon.

Een bon wordt nooit contant uitbetaald. Bij annuleren, weglopen van een lopende rekening en
retour krijgt de bon het ingewisselde bedrag terug, met een mutatie en een ``Refund`` op de
bonbetaling (``metadata.method = "cadeaubon"``). Die ``Refund`` is het slot tegen dubbel
terugzetten én de reden dat de contante teruggave (``orders/services/contant_teruggave.py``)
en de kastelling het bondeel overslaan: wat al terug is, telt daar niet mee. Daarom altijd
aanroepen vóór de contante teruggave geboekt wordt.

Een verkochte bon die teruggedraaid wordt (retour of annuleren van de verkoop) vervalt, maar
alleen als hij nog ongebruikt is; anders weigert de retour.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext_noop

from core.constants import GIFT_VOUCHER_METHOD
from core.services.activity_log import log_activity
from vouchers.models import GiftVoucher, GiftVoucherMutation

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser

    from orders.models import Order

_ZERO = Decimal("0.00")
#: ``Refund.metadata["method"]`` van een teruggezet bondeel (naast "contant" van de kassa).
RESTORE_METHOD = GIFT_VOUCHER_METHOD

SOLD_VOUCHER_USED = gettext_noop(
    "Een cadeaubon uit deze verkoop is al gebruikt. Deze verkoop kan niet meer terug."
)


def _user(actor: AbstractBaseUser | AnonymousUser | None) -> User | None:
    return actor if isinstance(actor, User) else None


@transaction.atomic
def restore_vouchers_for_order(
    order: Order, actor: AbstractBaseUser | AnonymousUser | None = None
) -> Decimal:
    """Zet elk nog niet teruggezet bondeel van ``order`` terug op zijn bon; geeft het totaal.

    Idempotent: een tweede aanroep vindt de ``Refund`` en doet niets. Doet niets (en kost
    geen query) voor een bakkerij die nooit cadeaubonnen had. De toets is ``gift_vouchers_in_use``
    en niet de schakelaar: ook als de eigenaar cadeaubonnen uitzet, moet een retour het geld
    nog terug op de bon kunnen zetten.
    """
    from payments.models import Payment, Refund

    if not order.tenant.gift_vouchers_in_use:
        return _ZERO
    total = _ZERO
    payments = (
        Payment.objects.select_for_update()
        .filter(order=order, method=GIFT_VOUCHER_METHOD, status="paid")
        .order_by("created_at", "pk")
    )
    for payment in payments:
        done = sum(
            (
                r.amount
                for r in payment.refunds.all()
                if r.status not in (Refund.STATUS_FAILED, Refund.STATUS_CANCELED)
            ),
            _ZERO,
        )
        amount = payment.amount - done
        mutation = (
            GiftVoucherMutation.objects.filter(
                tenant=order.tenant, payment=payment, kind=GiftVoucherMutation.Kind.REDEEM
            )
            .select_related("voucher")
            .first()
        )
        if amount <= 0 or mutation is None:
            continue
        voucher = GiftVoucher.objects.select_for_update().get(
            tenant=order.tenant, pk=mutation.voucher_id
        )
        voucher.balance += amount
        voucher.save(update_fields=["balance"])
        GiftVoucherMutation.objects.create(
            tenant=order.tenant,
            voucher=voucher,
            kind=GiftVoucherMutation.Kind.RESTORE,
            amount=amount,
            order=order,
            payment=payment,
            actor=_user(actor),
        )
        Refund.objects.create(
            payment=payment,
            mollie_refund_id=None,
            amount=amount,
            status=Refund.STATUS_REFUNDED,
            reason="cadeaubon: bedrag terug op de bon",
            metadata={"method": RESTORE_METHOD},
        )
        log_activity(
            tenant=order.tenant,
            actor=actor,
            action="gift_voucher_restored",
            target_type="gift_voucher",
            target_id=voucher.pk,
            target_label=str(voucher),
            changes={
                "amount": str(amount),
                "balance": str(voucher.balance),
                "order": order.order_number or str(order.pk),
            },
        )
        total += amount
    return total


def has_open_voucher_payment(order: Order) -> bool:
    """Staat er op ``order`` een bondeel dat nog niet terug op de bon is gezet?

    Eén query (met de teruggaven erbij); de aanroeper checkt eerst of de bakkerij
    cadeaubonnen heeft.
    """
    from payments.models import Payment, Refund

    if order.pk is None:
        return False
    payments = Payment.objects.filter(
        order=order, method=GIFT_VOUCHER_METHOD, status="paid"
    ).prefetch_related("refunds")
    for payment in payments:
        back = sum(
            (
                r.amount
                for r in payment.refunds.all()
                if r.status not in (Refund.STATUS_FAILED, Refund.STATUS_CANCELED)
            ),
            _ZERO,
        )
        if payment.amount > back:
            return True
    return False


def _sold(order: Order) -> list[GiftVoucher]:
    return list(GiftVoucher.objects.filter(tenant=order.tenant, order_line__order=order))


def sold_voucher_used(order: Order) -> bool:
    """Is er van een in deze bestelling verkochte bon al iets uitgegeven (of is hij vervallen)?"""
    if not order.tenant.gift_vouchers_in_use:
        return False
    return any(
        v.mutations.filter(kind=GiftVoucherMutation.Kind.VOID).count() == 0
        and v.balance != v.initial_amount
        for v in _sold(order)
    )


@transaction.atomic
def void_sold_vouchers(order: Order, actor: AbstractBaseUser | AnonymousUser | None = None) -> int:
    """Laat de in ``order`` verkochte bonnen vervallen (saldo nul, geblokkeerd); geeft het aantal.

    Voor een teruggedraaide verkoop. De aanroeper weigert eerst met ``sold_voucher_used``;
    een bon waar toch al iets af is, verliest hier alleen wat er nog op staat.
    """
    if not order.tenant.gift_vouchers_in_use:
        return 0
    count = 0
    vouchers = GiftVoucher.objects.select_for_update().filter(
        tenant=order.tenant, order_line__order=order, balance__gt=0
    )
    for voucher in vouchers:
        amount = voucher.balance
        voucher.balance = _ZERO
        voucher.blocked_at = timezone.now()
        voucher.save(update_fields=["balance", "blocked_at"])
        GiftVoucherMutation.objects.create(
            tenant=order.tenant,
            voucher=voucher,
            kind=GiftVoucherMutation.Kind.VOID,
            amount=amount,
            order=order,
            actor=_user(actor),
        )
        log_activity(
            tenant=order.tenant,
            actor=actor,
            action="gift_voucher_voided",
            target_type="gift_voucher",
            target_id=voucher.pk,
            target_label=str(voucher),
            changes={"amount": str(amount), "order": order.order_number or str(order.pk)},
        )
        count += 1
    return count

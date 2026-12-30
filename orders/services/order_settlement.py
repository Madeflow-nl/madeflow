"""Afrekenkeuze bij afronden.

Een bestelling die als "niet betaald" is ingevoerd, kan alleen afgerond worden als
vaststaat hoe hij is afgerekend: betaald aan de balie, op rekening, of geen omzet
met een reden. Zonder die keuze belandde zo'n bestelling in geen dagomzet en op
geen factuur, zonder dat iemand het zag.

Deze module beslist of een keuze nodig is en legt hem vast. De statusovergang
zelf blijft bij ``OrderStatusService``; die weigert af te ronden zolang
``needs_settlement`` waar is.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.db import transaction

from core.constants import (
    ORDER_STATUS_COMPLETED,
    PAY_AT_PICKUP_METHOD,
    UNSETTLED_PAYMENT_METHODS,
)
from core.exceptions import ServiceError
from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from core.models import Tenant
    from orders.models import NoRevenueReason, Order

CHOICE_CASH = "contant"
CHOICE_PIN = "pin"
CHOICE_ON_ACCOUNT = "on_account"
CHOICE_NO_REVENUE = "no_revenue"
CHOICES = (CHOICE_CASH, CHOICE_PIN, CHOICE_ON_ACCOUNT, CHOICE_NO_REVENUE)


class SettlementError(ServiceError):
    """De afrekenkeuze kan niet worden vastgelegd."""


def needs_settlement(order: Order) -> bool:
    """Is er nog niets vastgelegd over hoe deze bestelling is afgerekend?"""
    from payments.models import Payment

    if order.total <= 0:
        return False
    if order.payment_method == PAY_AT_PICKUP_METHOD:
        # Alleen vóór het afronden. Een al afgeronde bestelling heeft haar thuis in de
        # dagomzet; die achteraf nog een keuze laten maken zou dubbel boeken.
        if order.status == ORDER_STATUS_COMPLETED:
            return False
    elif order.payment_method not in UNSETTLED_PAYMENT_METHODS:
        return False
    if order.invoice_id or order.is_split_parent or order.paid_via_split_parent:
        return False
    if order.import_reference:
        # Geïmporteerde historie uit een ander systeem: daar is niets meer te kiezen.
        return False
    if hasattr(order, "no_revenue"):
        return False
    return not order.payments.filter(status="paid", purpose=Payment.PURPOSE_ORDER).exists()


def can_waive_on_account(order: Order) -> bool:
    """Staat deze bestelling op rekening en is hij nog niet gefactureerd?

    Zo'n bestelling heeft geen afrekenkeuze nodig (de factuurronde pakt hem), maar de
    bakkerij kan er alsnog "geen omzet" van maken, bijvoorbeeld bij een gift aan een
    vaste klant. De factuurronde slaat hem daarna over (``OrderQuerySet.billable``).
    """
    if order.payment_method != "on_account" or order.total <= 0:
        return False
    if order.invoice_id or order.is_split_parent or order.paid_via_split_parent:
        return False
    return not hasattr(order, "no_revenue")


def reasons_for(tenant: Tenant) -> Any:
    """De actieve redenen van deze bakkerij; de eerste keer met de standaardlijst."""
    from orders.models import NoRevenueReason
    from orders.models.no_revenue import DEFAULT_REASONS

    if not NoRevenueReason.objects.filter(tenant=tenant).exists():
        NoRevenueReason.objects.bulk_create(
            [
                NoRevenueReason(tenant=tenant, name=name, sort_order=index)
                for index, name in enumerate(DEFAULT_REASONS)
            ],
            ignore_conflicts=True,
        )
    return NoRevenueReason.objects.filter(tenant=tenant, is_active=True)


def settle(
    order: Order,
    choice: str,
    *,
    actor: Any,
    reason: NoRevenueReason | None = None,
    note: str = "",
) -> None:
    """Leg vast hoe een niet-betaalde bestelling is afgerekend.

    Raises:
        SettlementError: onbekende keuze, geen keuze nodig, of een keuze die niet past.
    """
    if choice not in CHOICES:
        raise SettlementError("Kies hoe deze bestelling is afgerekend.")
    with transaction.atomic():
        locked = type(order).objects.select_for_update().get(pk=order.pk)
        waive = choice == CHOICE_NO_REVENUE and can_waive_on_account(locked)
        if not needs_settlement(locked) and not waive:
            raise SettlementError("Deze bestelling is al afgerekend.")
        if choice in (CHOICE_CASH, CHOICE_PIN):
            _settle_at_counter(locked, choice)
        elif choice == CHOICE_ON_ACCOUNT:
            _settle_on_account(locked)
        else:
            _settle_no_revenue(locked, actor, reason, note.strip())
        log_activity(
            tenant=locked.tenant,
            actor=actor,
            action="order_settlement_chosen",
            target_type="order",
            target_id=locked.pk,
            target_label=locked.order_number or "",
            changes={"keuze": choice, "reden": reason.name if reason else "", "toelichting": note},
        )
    order.refresh_from_db()


def _settle_at_counter(order: Order, method: str) -> None:
    from payments.counter_payment_service import CounterPaymentError, record_counter_payment

    try:
        record_counter_payment(order=order, method=method, amount=order.total)
    except CounterPaymentError as e:
        raise SettlementError(str(e)) from e


def _settle_on_account(order: Order) -> None:
    if order.tenant.gift_vouchers_enabled:
        # Een cadeaubon op rekening zou betaald worden zonder dat er ooit een bon ontstaat.
        from django.utils.translation import gettext

        from vouchers.services.issuance import has_voucher_line
        from vouchers.services.sale_guard import SALE_ON_ACCOUNT

        if has_voucher_line(order):
            raise SettlementError(gettext(SALE_ON_ACCOUNT))
    order.payment_method = "on_account"
    order.save(update_fields=["payment_method", "updated_at"])


def _settle_no_revenue(order: Order, actor: Any, reason: NoRevenueReason | None, note: str) -> None:
    from orders.models import OrderNoRevenue

    if reason is not None and (reason.tenant_id != order.tenant_id or not reason.is_active):
        raise SettlementError("Deze reden bestaat niet (meer).")
    if reason is None and not note:
        raise SettlementError("Kies een reden of vul in wat er aan de hand is.")
    if order.payment_method == PAY_AT_PICKUP_METHOD:
        # Anders telt de dagomzet hem na het afronden alsnog als balie-omzet.
        order.payment_method = "not_paid"
        order.save(update_fields=["payment_method", "updated_at"])
    OrderNoRevenue.objects.create(
        tenant=order.tenant,
        order=order,
        reason=reason,
        reason_label=reason.name if reason else "",
        note=note,
        decided_by=actor if getattr(actor, "pk", None) else None,
    )

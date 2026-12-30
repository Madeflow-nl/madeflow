"""Kassa-retour: een directe kassa-verkoop terugdraaien (COMMIT_4).

Alleen ``fulfilment_type="counter"`` + status ``completed``. Zet de order via de
status-machine naar ``refunded`` (incl. dagomzet-correctie), stort optioneel een
Mollie-betaling terug, en legt elke retour vast in een ``AuditLog``-regel.

Fail-closed vangnet (ADR-0002 regel 2): dezelfde regels die de RetourSerializer
aan de buitendeur checkt, staan hier nog een keer, zodat een caller die de
serializer overslaat (shell, management command) niets stils kan terugdraaien.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.translation import gettext, gettext_noop

from core.constants import ORDER_STATUS_COMPLETED, ORDER_STATUS_REFUNDED
from core.models.audit_log import ActorType
from kassa.services.kaslade_betaling import la_van_betaling
from orders.models import Order
from orders.services.audit import log_kassa_retour
from orders.services.contant_teruggave import boek_contante_teruggave
from orders.services.order_status import OrderStatusService

GEFACTUREERD_GEEN_RETOUR = gettext_noop(
    "Deze verkoop heeft een factuur; retour gaat via een creditfactuur in de backoffice."
)

IN_DELEN_BETAALD = gettext_noop("Deze verkoop is in delen betaald; geef het bedrag contant terug.")

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant


def process_retour(
    *,
    tenant: Tenant,
    order_id: int,
    reden: str,
    refund_methode: str,
    actor: User | None = None,
) -> Order:
    """Draai een afgeronde kassa-verkoop terug. Returnt de bijgewerkte order.

    Raised ``ValueError`` bij: lege reden, onbekende/niet-counter order, al
    terugbetaald, niet-afgerond, of Mollie gekozen zonder paid Mollie-payment.
    """
    reden = (reden or "").strip()
    if not reden:
        raise ValueError(gettext("Reden is verplicht."))
    if refund_methode not in ("contant", "mollie"):
        raise ValueError(gettext("Ongeldige refund-methode."))

    with transaction.atomic():
        order: Order | None = (
            Order.objects.for_tenant(tenant)
            .select_for_update()
            .filter(pk=order_id, fulfilment_type="counter")
            .first()
        )
        if order is None:
            raise ValueError(gettext("Kassa-verkoop niet gevonden."))
        if order.status == ORDER_STATUS_REFUNDED or order.refunded_at is not None:
            raise ValueError(gettext("Deze verkoop is al terugbetaald."))
        if order.status != ORDER_STATUS_COMPLETED:
            raise ValueError(gettext("Alleen een afgeronde kassa-verkoop kan retour."))
        if order.invoice is not None and not order.invoice.via_dagomzet:
            # Een gefactureerde verkoop terugdraaien liet de betaalde factuur staan
            # (omzet en btw te hoog, klant houdt een geldige factuur): dat loopt
            # via een creditfactuur in de backoffice. Een kopiebon (via de dagomzet) wel:
            # die krijgt hieronder een creditdocument.
            raise ValueError(gettext(GEFACTUREERD_GEEN_RETOUR))

        if tenant.gift_vouchers_in_use:
            from vouchers.services.restore import (
                SOLD_VOUCHER_USED,
                restore_vouchers_for_order,
                sold_voucher_used,
            )

            if sold_voucher_used(order):
                raise ValueError(gettext(SOLD_VOUCHER_USED))
            # Vóór de contante teruggave: het bondeel gaat terug op de bon, niet de la uit.
            restore_vouchers_for_order(order, actor)

        if refund_methode == "mollie":
            if order.payments.filter(status="paid").count() > 1:
                raise ValueError(gettext(IN_DELEN_BETAALD))
            from payments.services import PaymentService

            paid = (
                order.payments.filter(status="paid", method="mollie")
                .exclude(mollie_payment_id="")
                .first()
            )
            if paid is None:
                raise ValueError(gettext("Geen Mollie-betaling om terug te storten."))
            PaymentService(tenant=tenant).create_refund(paid, reason=reden)

        else:
            # De lade waar de kastelling deze retour uit haalt: die van het contante deel.
            contant = order.payments.filter(status="paid", method="contant").first()
            boek_contante_teruggave(order, kaslade=la_van_betaling(contant) if contant else None)

        OrderStatusService().transition(
            order, ORDER_STATUS_REFUNDED, actor=actor, reason=reden, via="kassa"
        )
        if order.invoice_id is not None:
            _crediteer_kopiebon(order, reden)
        log_kassa_retour(
            order,
            bedrag=order.total,
            reden=reden,
            refund_methode=refund_methode,
            actor_user=actor,
            actor_type=ActorType.STAFF,
        )
    return order


def _crediteer_kopiebon(order: Order, reden: str) -> None:
    """Volledig creditdocument op de kopiebon; erft ``via_dagomzet``, dus niet naar het pakket."""
    from orders.services.credit_note_service import create_credit_note

    invoice = order.invoice
    if invoice is None:
        return
    regels = [
        {"line_index": i, "new_quantity": 0}
        for i, item in enumerate(invoice.line_items or [])
        if item.get("type") != "order_header" and int(item.get("quantity", 0) or 0) > 0
    ]
    if regels:
        create_credit_note(invoice, regels, reason=reden)

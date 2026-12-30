"""Wat er met de bestelling gebeurt als een betaling betaald of dood is (ADR-0020, regel 7).

Eén plek, voor elke betaalaanbieder gelijk. De twee functies zijn letterlijk verplaatst uit
``PaymentService.process_webhook``: zelfde stappen, zelfde volgorde, zelfde logregels. Ze
worden gedeeld door online betalingen en pinbetalingen.

Bitcoin heeft nog een eigen, licht afwijkende afronding
(``payments.services_btcpay._settle_order_after_payment``, zonder reserveringsstap); die is
bewust niet samengevoegd omdat dat gedrag verandert.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone

from core.logging import get_logger
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from payments.pin_alerts import (
    alert_double_payment,
    alert_paid_after_dead_pin,
    alert_unconfirmed_pin,
    close_unconfirmed_pin_alert,
)
from payments.pin_attempt import DEAD, DEAD_STATUS_BY_VERDICT, Verdict

if TYPE_CHECKING:
    from orders.models import Order
    from payments.models import Payment

logger = get_logger(__name__)

_POS_METHOD = "pointofsale"
DEAD_PIN_STATUSES = frozenset(DEAD_STATUS_BY_VERDICT.values())


def land_pos_verdict(
    payment: Payment,
    verdict: Verdict,
    *,
    source: str,
    detail: Mapping[str, Any] | None = None,
) -> bool:
    """Laat de uitspraak van een aanbieder landen op de pinbetaling en haar bestelling.

    Het landingspad voor elke aanbieder die het neutrale kenmerk gebruikt; Mollie landt
    via ``PaymentService.process_webhook``. ``True`` = er is nu iets geland.

    Waarheids-contract (ADR-0020):
    - Regel 1 en 2: alleen een levende poging (``pending``) verandert. Betaald blijft
      betaald; een dode poging wordt niet alsnog betaald, dat wordt alleen gelogd
      (``pos_verdict_ignored``), zoals het Mollie-pad doet.
    - ``OPEN`` en ``AUTHORIZED`` zijn geen einde en veranderen niets.
    - ``NEEDS_HUMAN`` is ook geen einde: de poging gaat opzij als "niet bevestigd" en de
      bestelling blijft staan. Niets wordt als betaald geboekt.
    - Regel 6: opzij gezet is geen einde; een opzijgezette poging landt gewoon.
    - Regel 7: wat er met de bestelling gebeurt is ``land_paid_on_order`` of
      ``land_dead_on_order``, gelijk voor elke aanbieder.
    - De status wordt geschreven via de deur van het logboek, met de rij op slot.
    - De eigenaar krijgt een melding bij "niet bevestigd" en bij geld op een dode betaling
      (``payments/pin_alerts.py``); een melding houdt het landen nooit tegen.

    ``detail`` gaat mee in de logboekregel (alleen statuswoorden en redenen).

    Raises:
        ValueError: geen pinbetaling of geen bestelling; er verandert niets.
    """
    from payments.models import Payment as PaymentModel
    from payments.pin_attempt_log import (
        mark_pin_attempt_needs_human,
        mark_pin_attempt_paid,
        set_pin_attempt_status,
    )

    if payment.method != _POS_METHOD or payment.order_id is None:
        raise ValueError("Alleen een pinbetaling van een bestelling kan hier landen.")
    if verdict is Verdict.NEEDS_HUMAN:
        # Geen einde: de betaling blijft leven en gaat opzij; de bestelling blijft staan.
        if not mark_pin_attempt_needs_human(payment, source=source, detail=detail):
            return False
        logger.warning("pos_verdict_needs_human", payment_id=payment.pk, source=source)
        alert_unconfirmed_pin(payment)
        return True
    if verdict is not Verdict.PAID and verdict not in DEAD:
        return False

    with transaction.atomic():
        locked = (
            # Het slot alleen op de betaling: Postgres weigert een slot op de bestelling
            # in dezelfde query, omdat die relatie leeg mag zijn (factuurbetaling).
            PaymentModel.objects.select_for_update(no_key=True, of=("self",))
            .select_related("order")
            .get(pk=payment.pk)
        )
        order = locked.order
        if locked.method != _POS_METHOD or order is None:
            raise ValueError("Alleen een pinbetaling van een bestelling kan hier landen.")
        if locked.status != "pending":
            logger.info(
                "pos_verdict_ignored",
                payment_id=locked.pk,
                current_status=locked.status,
                verdict=str(verdict),
                source=source,
            )
            if verdict is Verdict.PAID and locked.status in DEAD_PIN_STATUSES:
                # Geld binnen op een betaling die hier al dood was: nooit stil laten.
                alert_paid_after_dead_pin(locked)
            return False
        was_unconfirmed = locked.pos_needs_human_at is not None
        status_service = OrderStatusService()
        if verdict is Verdict.PAID:
            if not mark_pin_attempt_paid(locked, source=source, verdict=verdict, detail=detail):
                return False
            # Was de bestelling al langs een andere weg voldaan (de pin stond opzij), dan is
            # dit geld er dubbel: nooit stil laten.
            if _paid_by_other_payments(order, locked):
                alert_double_payment(locked)
            land_paid_on_order(status_service, order, locked)
        else:
            set_pin_attempt_status(
                locked,
                DEAD_STATUS_BY_VERDICT[verdict],
                source=source,
                verdict=verdict,
                detail=detail,
            )
            land_dead_on_order(status_service, order, locked)
    payment.status = locked.status
    payment.paid_at = locked.paid_at
    if was_unconfirmed:
        close_unconfirmed_pin_alert(locked)
    logger.info("pos_verdict_landed", payment_id=locked.pk, new_status=locked.status, source=source)
    return True


def _paid_by_other_payments(order: Order, payment: Payment) -> bool:
    """Dekken de andere betaalde betalingen van deze bestelling het totaal al?"""
    from django.db.models import Sum

    other = (
        order.payments.filter(status="paid")
        .exclude(pk=payment.pk)
        .aggregate(total=Sum("amount"))["total"]
    )
    return other is not None and order.total is not None and other >= order.total > 0


def land_paid_on_order(status_service: OrderStatusService, order: Order, payment: Payment) -> None:
    """Rond de bestelling af nu de betaling betaald is.

    Waarheids-contract:
    - Eerst de reservering: ligt het brood er niet meer, dan is het al teruggestort en
      wordt de bestelling niet actief (geen bevestiging).
    - Een kassa-afhaal die nu voldaan is gaat direct naar ``completed``; nooit terugval
      naar ``processing`` (order 2026-0748).
    - Anders de gewone activatie, en voor een toonbankverkoop direct afronden met bon.
    - Lukt activeren niet (bv. al geannuleerd), dan volgt een melding voor de bakker:
      betaald geld blijft nooit stil zonder bestelling staan (``_activate_paid_order``).
    """
    # Kassa-afhaal: de order staat al voorbij 'pending'
    # (ready_pickup/processing). Een kassa-afhaal die nu betaald is
    # (marker gezet OF volledig via de pinterminal voldaan) gaat
    # direct naar 'completed' (afgehaald), nooit terugval naar
    # 'processing' (order 2026-0748). Webhook-gedreven zodat het ook
    # werkt als de kassa-tablet intussen is weggeklikt.
    from orders.services.bijbetaling_boeking import boek_bijbetaling
    from orders.services.order_creation_flow import (
        finalize_kassa_pickup_after_payment,
    )
    from payments.services import _activate_paid_order
    from production.services.reservering_betaald import (
        verwerk_betaalde_reservering,
    )

    boek_bijbetaling(order, payment)
    # Reserveer direct: ligt het brood er niet meer, dan is het al
    # teruggestort en wordt de order niet actief (geen bevestiging).
    if verwerk_betaalde_reservering(order) and not finalize_kassa_pickup_after_payment(order):
        # Geen (af te ronden) kassa-afhaal: generieke
        # processing-transitie + eventuele counter-afronding.
        _activate_paid_order(status_service, order, amount=payment.amount)
        # Counter-order (kassa QR-verkoop): direct afronden + bon.
        # No-op voor niet-counter orders.
        from orders.services.order_creation_flow import (
            finalize_counter_order_after_payment,
        )

        finalize_counter_order_after_payment(order)


def land_dead_on_order(status_service: OrderStatusService, order: Order, payment: Payment) -> None:
    """Verwerk in de bestelling dat de betaling mislukt, verlopen of ingetrokken is.

    Waarheids-contract:
    - Een eerste betaling uit de checkout zet de machtiging op mislukt (no-op anders).
    - ``payment_failed_at`` wordt één keer gezet (start van de herinneringstermijn).
    - De bestelling gaat naar ``failed`` waar die overgang bestaat; bestaat hij niet (een
      lopende tafel, een afhaalbestelling die klaarstaat), dan blijft de bestelling staan
      en volgt alleen een waarschuwing in de log.
    """
    # Eerste betaling uit de checkout: machtiging op failed. No-op voor
    # gewone betalingen en voor de bestaande bevestigroute.
    from payments.services_direct_debit_checkout import (
        fail_checkout_first_payment,
    )

    fail_checkout_first_payment(payment)
    # Set payment_failed_at on the order (starts 24h reminder timer)
    if not order.payment_failed_at:
        order.payment_failed_at = timezone.now()
        order.save(update_fields=["payment_failed_at", "updated_at"])

    # Transition order to failed (triggers payment_failed email)
    try:
        status_service.transition(order, "failed", via="webhook")
    except InvalidTransitionError:
        logger.warning(
            "order_transition_failed",
            order_number=order.order_number,
            current_status=order.status,
            target_status="failed",
        )

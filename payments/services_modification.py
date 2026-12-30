"""Mollie-bijbetaal-service voor order-wijzigingen (COMMIT_13).

Bij een wijziging die het bedrag verhoogt boven de tenant-grens
(`TenantPaymentSettings.min_online_payment_amount`) moet de klant eerst
online bijbetalen voordat de wijziging definitief wordt. De wijziging zit
in `Order.pending_modification_data` met een Mollie-payment-id in
`Order.pending_payment_id`. De Mollie-webhook promoveert pending → werkelijk
bij success, of rolt terug bij failure/expiry.

Geen Order.status-wijziging tijdens de pending-fase (bewuste keuze in plan
beslissing 11). Hard timeout via `pending_modification_expires_at` (default
now + 30min); de scheduled command `cleanup_expired_pending_modifications`
rolt expired states terug.

Bestand bewust top-level (`services_modification.py`) ipv `services/`-directory:
de bestaande `payments/services.py` is een single file en directory-split
levert hier geen meerwaarde (zie tripwire T9-stijl in plan).
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from core.logging import get_logger
from core.services.host_urls import host_url
from payments.helpers.payment_threshold import requires_online_payment

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from orders.models import Order

logger = get_logger(__name__)

PENDING_MODIFICATION_TIMEOUT_MINUTES = 30

# Tijdelijk pending-id tussen reservering en Mollie-antwoord. Matcht nooit een
# echt Mollie-id, dus een webhook kan er niet op dispatchen.
_RESERVATION_PREFIX = "reservering-"
_MOLLIE_PAID = frozenset({"paid", "authorized"})


def _calculate_diff(order: Order, new_lines: list[tuple[int, int]]) -> Decimal:
    """Bereken het verschil tussen huidige order-totaal en nieuwe regels-totaal.

    Bestaande regels: gebruikt `unit_price`. Nieuwe producten: via
    `resolve_price_for_account(product, customer.price_category, account)` zodat
    de drempel-check realistisch is EN dezelfde gekorte prijs schat als die
    `add_order_line` straks daadwerkelijk rekent (anders zou een nieuw product
    als €0 of als vol tarief tellen en de Mollie-flow verkeerd triggeren).
    """
    from orders.services.customer_line_pricing import price_customer_lines

    return Decimal(price_customer_lines(order, new_lines)["total"]) - order.total


def paid_modification_total(order: Order) -> Decimal:
    """Som van de betaalde bijbetalingen (``Payment.purpose="modification"``) op *order*.

    Een bijbetaling op een nog onbetaalde bestelling activeert die niet (golf A),
    dus "opnieuw betalen" moet dit bedrag aftrekken, anders betaalt de klant het
    verschil dubbel (koude blik BakteamROOD golf A, should). Netto: een terugstorting
    (ook een die nog loopt) gaat eraf, bv. na "wijziging niet doorgevoerd".
    """
    from payments.models import Payment, Refund

    dropped = {Refund.STATUS_FAILED, Refund.STATUS_CANCELED}
    return sum(
        (
            p.amount
            - sum((r.amount for r in p.refunds.all() if r.status not in dropped), Decimal(0))
            for p in order.payments.all()
            if p.status == "paid" and p.purpose == Payment.PURPOSE_MODIFICATION
        ),
        Decimal("0"),
    )


def retry_charge_amount(order: Order) -> Decimal | None:
    """Bedrag voor "opnieuw betalen": ``None`` = het volle ordertotaal (geen bijbetaling).

    Contract: zonder betaalde bijbetaling ``None`` (bestaand gedrag); anders het
    ordertotaal min de betaalde bijbetalingen. Kan 0 of minder zijn; de aanroeper
    start dan geen betaling.
    """
    already = paid_modification_total(order)
    if already <= 0:
        return None
    return Decimal(order.total) - already


def create_modification_payment(
    order: Order,
    new_lines: list[tuple[int, int]],
    actor_user: User | None = None,
) -> tuple[Order, str | None]:
    """Bereid een wijziging voor; maak Mollie-payment voor het verschil indien nodig.

    Returns een tuple `(order, redirect_url_or_None)`:
    - Bij diff <= 0 of onder grens: directe edit-call, return (order, None).
    - Boven grens: Mollie-payment aangemaakt, pending velden gevuld op order,
      return (order, mollie_checkout_url).

    Raised `ValueError` als er al een actieve pending modification is (klant
    moet eerst die afmaken of laten verlopen).

    De wijziging wordt onder een rij-lock gereserveerd vóórdat Mollie wordt
    gebeld: een tweede gelijktijdige wijziging ziet dan al een pending
    modification en wordt geweigerd (BakteamROOD okt 2026, BTR-2026-0001). De
    Mollie-call zelf zit buiten de transactie; mislukt hij, dan komt de
    reservering weer vrij.
    """
    from orders.models import Order as OrderModel
    from orders.services.kleine_bestelling import normaliseer_klantregels

    with transaction.atomic():
        locked = OrderModel.objects.select_for_update().get(pk=order.pk)
        # Vangnet naast het endpoint: verzendregels beheert de server (idempotent).
        new_lines = normaliseer_klantregels(locked, new_lines)
        reservering = _reserve_modification(locked, new_lines, actor_user)
    if reservering is None:
        order.refresh_from_db()  # het object van de aanroeper ziet de nieuwe regels
        return order, None
    diff, placeholder = reservering

    from payments.models import Payment
    from payments.services import PaymentService

    service = PaymentService(tenant=locked.tenant)
    try:
        # Vooraf aangemaakt met purpose=modification: zo'n betaling zet een
        # onbetaalde bestelling nooit in productie (activeringsguard).
        bijbetaling = Payment.objects.create(
            order=locked,
            amount=diff,
            status="pending",
            purpose=Payment.PURPOSE_MODIFICATION,
        )
        payment, checkout_url = service.create_payment(
            order=locked,
            redirect_url=_build_redirect_url(locked),
            webhook_url=_build_webhook_url(locked),
            amount=diff,
            description=f"Bijbetaling bestelling {locked.order_number}",
            payment=bijbetaling,
        )
    except Exception:
        _clear_pending(locked, only_if=placeholder)
        raise

    # Conditioneel: alleen onze eigen reservering krijgt het echte Mollie-id.
    OrderModel.objects.filter(pk=locked.pk, pending_payment_id=placeholder).update(
        pending_payment_id=payment.mollie_payment_id
    )
    order.refresh_from_db()  # het object van de aanroeper ziet de pending-velden

    logger.info(
        "modification_payment_created",
        extra={
            "order_id": order.pk,
            "tenant_id": order.tenant_id,
            "mollie_payment_id": payment.mollie_payment_id,
            "diff_amount": str(diff),
        },
    )
    return order, checkout_url


def _reserve_modification(
    locked: Order, new_lines: list[tuple[int, int]], actor_user: User | None
) -> tuple[Decimal, str] | None:
    """Controleer en reserveer de wijziging op de gelockte order (binnen de transactie).

    Returns ``None`` als er geen bijbetaling nodig is (de regels zijn dan al
    doorgevoerd), anders ``(diff, placeholder)``: het bedrag voor Mollie en het
    tijdelijke pending-id dat de wijziging vasthoudt tot Mollie een echt id geeft.

    Raises:
        ValueError: er loopt al een pending modification.
    """
    if locked.has_pending_modification:
        raise ValueError(
            f"Order {locked.pk} heeft al een pending modification "
            f"(Mollie {locked.pending_payment_id})."
        )

    from gifts.services.order_policy import ensure_customer_lines_allowed
    from orders.services.capacity import validate_capacity_delta
    from orders.services.customer_line_pricing import price_customer_lines
    from orders.services.order_edit import OrderEditService

    OrderEditService._ensure_editable(locked, action="create_modification_payment")
    # Vóór er een Mollie-betaling bestaat: een cadeauorder wijzigt de klant niet en
    # een cadeauproduct komt er niet bij (spec 27).
    ensure_customer_lines_allowed(locked, new_lines)
    validate_capacity_delta(locked, new_lines)
    price_plan = price_customer_lines(locked, new_lines)
    diff = Decimal(price_plan["total"]) - locked.total

    if diff <= Decimal("0.00") or not requires_online_payment(diff, locked.tenant):
        # Geen bijbetaling nodig: direct doormuteren via OrderEditService.
        _apply_lines_directly(locked, new_lines, actor_user=actor_user)
        return None

    placeholder = f"{_RESERVATION_PREFIX}{uuid.uuid4().hex}"
    locked.pending_modification_data = {
        "lines": new_lines,
        "diff_amount": str(diff),
        "price_plan": price_plan,
    }
    locked.pending_payment_id = placeholder
    locked.pending_modification_expires_at = timezone.now() + timedelta(
        minutes=PENDING_MODIFICATION_TIMEOUT_MINUTES
    )
    locked.save(
        update_fields=[
            "pending_modification_data",
            "pending_payment_id",
            "pending_modification_expires_at",
            "updated_at",
        ]
    )
    return diff, placeholder


def _clear_pending(order: Order, *, only_if: str) -> None:
    """Wis de pending-velden, alleen als het pending-id nog *only_if* is."""
    from orders.models import Order as OrderModel

    OrderModel.objects.filter(pk=order.pk, pending_payment_id=only_if).update(
        pending_payment_id=None,
        pending_modification_data=None,
        pending_modification_expires_at=None,
    )


def settle_expired_pending_modification(order: Order) -> None:
    """Rond een verlopen pending modification af op basis van wat Mollie zegt.

    Terugdraaien zonder te kijken liet een betaling die net na de timeout binnenkwam
    verdwijnen: geld binnen, wijziging weg (BakteamROOD okt 2026). Daarom eerst bij
    Mollie kijken en de echte status verwerken via hetzelfde pad als de webhook:

    - betaald -> wijziging toegepast (promote);
    - mislukt/geannuleerd/verlopen -> teruggedraaid;
    - nog open en annuleerbaar (bv. overboeking) -> bij Mollie annuleren en
      terugdraaien, zodat de order niet dagen op slot zit;
    - nog open, niet annuleerbaar -> blijft staan tot Mollie hem laat verlopen;
    - Mollie onbereikbaar -> niets terugdraaien, volgende run opnieuw (fail-closed);
    - de wijziging past niet meer (order intussen afgehaald of geannuleerd) ->
      terugdraaien, en is er betaald, dan een melding voor de bakker.

    Bestaat er lokaal geen Payment met dit id (een reservering van een aanmaak die
    halverwege stopte), dan is er geen geld onderweg en wordt direct teruggedraaid.
    """
    from payments.models import Payment

    mollie_id = order.pending_payment_id
    if mollie_id is None:
        return
    payment = Payment.objects.filter(order=order, mollie_payment_id=mollie_id).first()
    if payment is None:
        rollback_pending_modification(order, reason="timeout")
        return

    import requests
    from mollie.api.error import Error as MollieError

    from payments.services import PaymentService

    try:
        # Binnen de try: een bakkerij zonder Mollie-key mag de uurrun voor de
        # andere bakkerijen niet laten crashen (koude blik ronde 2).
        service = PaymentService(tenant=order.tenant)
        mollie_status = _cancel_if_still_open(service, mollie_id)
    except Exception:
        logger.warning(
            "pending_modification_settle_mollie_failed",
            extra={"order_id": order.pk, "mollie_payment_id": mollie_id},
        )
        return
    try:
        service.process_webhook(mollie_id)
    except (MollieError, requests.RequestException):
        # Tijdelijke Mollie- of netwerkfout bij het verwerken: niets terugdraaien,
        # de volgende run probeert opnieuw.
        logger.warning(
            "pending_modification_settle_mollie_failed",
            extra={"order_id": order.pk, "mollie_payment_id": mollie_id},
        )
    except Exception:
        # Mollie antwoordde, maar de wijziging past niet meer op de order (afgehaald,
        # geannuleerd, dag vol). Niet eeuwig laten hangen.
        logger.exception(
            "pending_modification_settle_not_applicable",
            extra={"order_id": order.pk, "mollie_payment_id": mollie_id},
        )
        order.refresh_from_db()
        rollback_pending_modification(order, reason="niet_meer_toepasbaar")
        if mollie_status in _MOLLIE_PAID:
            from alerts.services import AlertService

            AlertService.create_modification_not_applied_alert(order, amount=payment.amount)


def _cancel_if_still_open(service: Any, mollie_id: str) -> str:
    """Mollie-status van de bijbetaling; annuleer hem als hij nog open en annuleerbaar is.

    Geeft de status terug zoals Mollie hem meldde vóór een eventuele annulering.
    Een Mollie- of netwerkfout gaat door naar de aanroeper.
    """
    mollie_payment = service.client.payments.get(mollie_id)
    status = str(mollie_payment.status or "")
    if status in ("open", "pending") and getattr(mollie_payment, "is_cancelable", False):
        service.client.payments.delete(mollie_id)
    return status


def _apply_lines_directly(
    order: Order, new_lines: list[tuple[int, int]], actor_user: User | None = None
) -> None:
    """Muteer regels direct (geen Mollie-pad). Audit per qty-wijziging."""
    from orders.services.order_edit import OrderEditService
    from orders.services.order_edit_revenue import revenue_follows_lines

    with revenue_follows_lines(order):
        OrderEditService().update_order_lines_for_customer(order, new_lines, actor_user=actor_user)


def promote_pending_modification(order: Order) -> None:
    """Pas de pending wijziging definitief toe en wis pending velden.

    Idempotent: tweede aanroep (na al gepromoveerd) is een no-op.
    """
    if not order.has_pending_modification:
        logger.info("promote_pending_modification_already_done", extra={"order_id": order.pk})
        return

    pending_data = order.pending_modification_data or {}
    new_lines = [(int(pk), int(qty)) for pk, qty in pending_data.get("lines", [])]

    with transaction.atomic():
        # Wis pending-velden EERST: anders blokkeert can_edit (COMMIT_13 guardrail)
        # de add_order_line-aanroep binnen _apply_lines_directly omdat
        # has_pending_modification dan nog True is.
        order.pending_payment_id = None
        order.pending_modification_data = None
        order.pending_modification_expires_at = None
        order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
                "updated_at",
            ]
        )
        from orders.services.order_edit import OrderEditService
        from orders.services.order_edit_revenue import revenue_follows_lines

        with revenue_follows_lines(order):
            OrderEditService().update_order_lines_for_customer(
                order,
                new_lines,
                price_plan=pending_data.get("price_plan"),
                cutoff_exempt=True,
            )

    # Wijzigings-mail na succesvolle promote (Mollie-pad). Fail-soft.
    # transaction.on_commit zorgt dat de Celery-worker pas leest NA de
    # DB-commit (anders ziet hij de oude order zonder nieuwe regels - het
    # webhook-pad draait in een outer transaction in payments/services.py).
    transaction.on_commit(lambda: _enqueue_modified_mail_after_promote(order))

    logger.info(
        "modification_payment_promoted",
        extra={"order_id": order.pk, "tenant_id": order.tenant_id},
    )


def rollback_pending_modification(order: Order, *, reason: str) -> None:
    """Wis pending velden zonder regels te muteren.

    Aangeroepen door:
    - Mollie-webhook bij failed/cancelled/expired
    - `cleanup_expired_pending_modifications` bij timeout
    """
    if not order.has_pending_modification:
        return

    with transaction.atomic():
        order.pending_payment_id = None
        order.pending_modification_data = None
        order.pending_modification_expires_at = None
        order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
                "updated_at",
            ]
        )

    logger.info(
        "modification_payment_rolled_back",
        extra={"order_id": order.pk, "tenant_id": order.tenant_id, "reason": reason},
    )


def _enqueue_modified_mail_after_promote(order: Order) -> None:
    """Verstuur 'wijziging verwerkt'-mail na Mollie-bijbetaal-promote. Fail-soft."""
    try:
        from notifications.email_queue import enqueue

        recipient = (order.customer.email if order.customer else "") or order.billing_email or ""
        if not recipient:
            return
        enqueue(
            tenant_id=order.tenant_id,
            mail_type="order_modified",
            recipient=recipient,
            context_ids={"order_id": order.id},
            idempotency_key=f"order-modified-mollie:{order.id}:{int(timezone.now().timestamp())}",
        )
    except Exception:
        logger.warning("modified_mail_enqueue_failed_after_promote", extra={"order_id": order.pk})


def _build_redirect_url(order: Order) -> str:
    """Absolute redirect-URL na Mollie-checkout (klant komt terug op shop-status).

    Mollie eist absolute https-URL. We bouwen uit `tenant.get_shop_domain()`
    zodat het patroon werkt voor zowel custom-domain als staging-fallback.
    """
    shop_domain = order.tenant.get_shop_domain()
    return f"{host_url(shop_domain)}/bestelling/{order.tracking_token}/"


def _build_webhook_url(order: Order) -> str:
    """Absolute webhook-URL voor Mollie. Komt binnen op de api-endpoint van de shop."""
    shop_domain = order.tenant.get_shop_domain()
    path = reverse("api:payments-webhook")
    return f"{host_url(shop_domain)}{path}"


def handle_webhook_for_pending_modification(order: Any, mollie_status: str) -> None:
    """Dispatch helper aangeroepen vanuit `PaymentService.process_webhook`.

    Bij paid → promote. Bij failed/cancelled/expired → rollback.
    """
    if mollie_status == "paid":
        promote_pending_modification(order)
    elif mollie_status in ("failed", "cancelled", "expired"):
        rollback_pending_modification(order, reason=mollie_status)

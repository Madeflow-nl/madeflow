"""
Order cancellation service - one action: cancel + refund + email.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.utils import timezone

from core.logging import get_logger
from orders.services.order_status import OrderStatusService

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from orders.models import Order
    from payments.models import Payment

logger = get_logger(__name__)


CancelResult = dict[str, bool | str | None]


class OrderCancelService:
    """Cancel an order with optional refund and notification, as one action."""

    def cancel(
        self,
        order: Order,
        actor: User | None = None,
        reason: str = "",
        refund: bool = False,
        notify_customer: bool = True,
        via: str = "backoffice",
    ) -> CancelResult:
        """
        Cancel an order: status transition + optional refund + cancellation email.

        Args:
            order: The order to cancel.
            actor: The user who initiated the cancellation.
            reason: Optional reason (stored in audit log and sent to customer).
            refund: Whether to refund the paid Mollie payment.
            notify_customer: False onderdrukt de automatische annuleringsmail
                (systeem-annulering bij pauzeren van een herhaalafspraak).
                Default True = huidig gedrag.
            via: Bron in het statuslog; "webshop" als de klant zelf een open
                order laat vervallen (orders/services/open_order.py).

        Returns:
            Dict with keys: cancelled (bool), refunded (bool), email_sent (bool),
            refund_error (str | None), bakker_mail_sent (bool).

        Raises:
            InvalidTransitionError: If the order cannot be cancelled from its current status.
            ValueError: If refund=True but no paid Mollie-payment exists (fail-closed).
        """
        result: CancelResult = {
            "cancelled": False,
            "refunded": False,
            "email_sent": False,
            "refund_error": None,
            "bakker_mail_sent": False,
        }

        # ADR-0002 Regel 2 fail-closed vangnet: refund vereist een paid Mollie-betaling.
        # De buitendeur (CancelOrderForm.clean) checkt dit ook; deze guard vangt
        # callers af die de form overslaan (shell, management commands, tests).
        if refund and not self._has_refundable_payment(order):
            raise ValueError("Refund niet mogelijk: geen Mollie-betaling op deze bestelling.")

        if order.tenant.gift_vouchers_in_use:
            # Vóór de terugbetaling: een verkochte cadeaubon waar al iets van uitgegeven is,
            # kan niet meer terug. De statuswissel weigert dat ook, maar dan is de refund al weg.
            from django.utils.translation import gettext

            from vouchers.services.restore import SOLD_VOUCHER_USED, sold_voucher_used

            if sold_voucher_used(order):
                raise ValueError(gettext(SOLD_VOUCHER_USED))

        if reason:
            order.cancellation_reason = reason
            order.save(update_fields=["cancellation_reason", "updated_at"])

        # Refund VÓÓR transition: zo bestaat het Refund-record op het moment dat
        # de cancelled-mail wordt gebouwd (transition triggert die via side-effect).
        # Resultaat: klant ziet in zijn annulerings-mail meteen "het bedrag wordt
        # teruggestort" als er een actieve refund is gestart, in plaats van een
        # neutrale annulering zonder context.
        if refund:
            success, error = self.refund_only(order, reason=reason)
            result["refunded"] = success
            result["refund_error"] = error
            # bakker_mail_sent: True als we een fail-mail hebben geprobeerd te versturen.
            # De mail-functie zelf logt of de levering slaagde; voor het result-dict is
            # "attempted" voldoende. Volwaardige delivery-tracking volgt in latere commits.
            result["bakker_mail_sent"] = error is not None

        status_svc = OrderStatusService()
        status_svc.transition(
            order,
            "cancelled",
            actor=actor,
            reason=reason,
            via=via,
            notify_customer=notify_customer,
        )
        result["cancelled"] = True

        # C1-vangnet: een geannuleerde order mag geen verweesde pending POS-Payment
        # achterlaten (stond er nog een pin open, dan triggert die anders de
        # dubbele-pin-grendel). Lokaal opruimen; nooit een paid Payment.
        from payments.services_terminal import cancel_orphan_pos_payments

        cancel_orphan_pos_payments(order)

        # OrderStatusService side-effect heeft de cancelled-mail verstuurd, tenzij
        # notify_customer=False de mail bewust onderdrukte (systeem-annulering).
        result["email_sent"] = notify_customer

        logger.info(
            "order_cancelled",
            order_number=order.order_number,
            reason=reason,
            refunded=result["refunded"],
            refund_error=result["refund_error"],
        )

        return result

    def refund_only(self, order: Order, reason: str = "") -> tuple[bool, str | None]:
        """Idempotente refund-stap, gebruikt door cancel-flow en retry-view.

        Returns:
            (True, None) bij succesvolle Mollie-refund-call.
            (False, None) als refund niet nodig of niet mogelijk (geen paid Mollie-payment,
            of order al ``refunded_at``-gezet). Geen Mollie-call, geen mail.
            (False, error_message) bij Mollie-fout. Error wordt afgekapt op 200 chars en
            opgeslagen in ``payment.metadata["last_refund_error"]``. Bakker-mail wordt in
            try/except verstuurd; faalt de mail zelf, dan alleen loggen.
        """
        if order.refunded_at is not None:
            logger.info("refund_skipped_already_refunded", order_number=order.order_number)
            return (False, None)

        from payments.models import Refund
        from payments.refund_service import RefundAlreadyExistsError
        from payments.refund_totals import refundable_payments, remaining_payment_refund
        from payments.services import PaymentService

        payments = refundable_payments(order)
        attempted = False
        errors = []
        for payment in payments:
            if remaining_payment_refund(payment) <= 0:
                continue
            active = payment.refunds.exclude(status__in=Refund.TERMINAL_STATUSES)
            if active.filter(credit_note__isnull=True).exists():
                attempted = True  # annuleringsrefund loopt al
                continue
            if active.exists():
                # Alleen een credit-refund loopt: de rest wacht daarachter en start
                # zodra die klaar is (anders ging de annuleringsrefund nooit van start).
                try:
                    from payments.refund_service import RefundService

                    RefundService(tenant=order.tenant).queue_order_refund(payment, reason=reason)
                    attempted = True
                except Exception as exc:
                    errors.append(str(exc)[:200])
                    self._record_refund_error(payment, str(exc)[:200])
                    logger.exception("refund_queue_failed", order_number=order.order_number)
                continue
            try:
                PaymentService(tenant=order.tenant).create_refund(payment, reason=reason)
                attempted = True
                if (payment.metadata or {}).get("last_refund_error"):
                    payment.metadata = dict(payment.metadata)
                    payment.metadata.pop("last_refund_error", None)
                    payment.save(update_fields=["metadata", "updated_at"])
            except RefundAlreadyExistsError:
                attempted = True
            except Exception as exc:
                error = str(exc)[:200]
                errors.append(error)
                self._record_refund_error(payment, error)
                logger.exception("refund_failed", order_number=order.order_number)
        if errors:
            message = "; ".join(errors)[:200]
            self._send_failure_mail(order, message)
            return False, message
        return attempted, None

    @staticmethod
    def _has_refundable_payment(order: Order) -> bool:
        """True iff order has a paid payment with a non-empty mollie_payment_id."""
        return (
            order.payments.filter(status="paid")
            .exclude(mollie_payment_id__isnull=True)
            .exclude(mollie_payment_id="")
            .exists()
        )

    @staticmethod
    def _get_refundable_payment(order: Order) -> Payment | None:
        return (
            order.payments.filter(status="paid")
            .exclude(mollie_payment_id__isnull=True)
            .exclude(mollie_payment_id="")
            .first()
        )

    @staticmethod
    def _record_refund_error(payment: Payment, error_text: str) -> None:
        """Persisteer de laatste refund-fout op de payment voor UI-zichtbaarheid."""
        metadata = dict(payment.metadata or {})
        metadata["last_refund_error"] = {
            "message": error_text,
            "at": timezone.now().isoformat(),
        }
        payment.metadata = metadata
        payment.save(update_fields=["metadata", "updated_at"])

    @staticmethod
    def _send_failure_mail(order: Order, error_text: str) -> None:
        """Stuur bakker-mail bij refund-fail. Faalt deze, alleen loggen."""
        try:
            from notifications.refund import send_refund_failed_to_owner

            send_refund_failed_to_owner(order, error_text)
        except Exception:
            logger.exception(
                "refund_failure_mail_failed",
                order_number=order.order_number,
            )

"""Refund-fail mail naar de bakker.

In een eigen module gehouden zodat ``notifications/services.py`` (legacy 503 regels)
niet groeit. Volgt het bestaande baker-mail patroon uit
``notifications.services.send_new_order_notification``: tenant-mail met fallback,
demo-skip plus notification_preference-skip, render-via gedeelde ``send_email`` helper.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.urls import reverse

from core.logging import get_logger
from notifications.context._brand import build_madeflow_email_context
from notifications.services import _should_send_baker_email, send_email

if TYPE_CHECKING:
    from orders.models import Order

logger = get_logger(__name__)


def send_refund_failed_to_owner(
    order: Order, error_reason: str, *, verschil_bedrag: Decimal | None = None
) -> bool:
    """Stuur een bakker-mail bij gefaalde Mollie-refund.

    ``verschil_bedrag`` gezet = het ging om een terugstorting van het te veel betaalde
    verschil na verlagen (de bestelling loopt door); de mail noemt dan dat bedrag en
    niet het hele betaalde bedrag, en spreekt niet van een annulering.

    Skip in deze gevallen, met log:
        - Demo-tenant (geen echte mailings vanuit demo's, consistent met andere
          baker-flows die `tenant.is_demo` respecteren).
        - Tenant `notification_preference` is ``inbox`` (bakker wil geen mail).
        - Geen `notification_email` op tenant en geen `BAKERY_NOTIFICATION_EMAIL`
          in settings — niets om naar toe te sturen.

    Returns:
        True als de mail-poging is gedaan (zegt niets over delivery; daarvoor heeft
        de email-service zijn eigen tracking). False bij elke skip-reden.
    """
    tenant = order.tenant
    if tenant is None:
        logger.warning("refund_fail_mail_skipped_no_tenant", order_number=order.order_number)
        return False

    if tenant.is_demo:
        logger.info("refund_fail_mail_skipped_demo", order_number=order.order_number)
        return False

    if not _should_send_baker_email(tenant):
        logger.info(
            "refund_fail_mail_skipped_preference",
            order_number=order.order_number,
            notification_preference=tenant.notification_preference,
        )
        return False

    recipient = tenant.notification_email or getattr(settings, "BAKERY_NOTIFICATION_EMAIL", "")
    if not recipient:
        logger.warning(
            "refund_fail_mail_skipped_no_recipient",
            order_number=order.order_number,
        )
        return False

    context = _build_context(order, error_reason)
    if verschil_bedrag is not None:
        context["amount"] = f"{verschil_bedrag:.2f}"
        context["verschil"] = True
        context["preheader"] = (
            f"Mollie kon het verschil van € {verschil_bedrag:.2f} niet terugstorten; "
            "graag opnieuw proberen."
        )
    return send_email(
        template_name="emails/refund_failed_owner.html",
        context=context,
        recipient_email=recipient,
        tenant=tenant,
        order=order,
        email_type="refund_failed_owner",
        order_id=order.pk,
    )


def _build_context(order: Order, error_reason: str) -> dict[str, Any]:
    """Bouwt de template-context met MadeFlow-tokens (kleuren, fonts) plus refund-velden."""
    tenant = order.tenant
    context: dict[str, Any] = build_madeflow_email_context(order, tenant) if tenant else {}

    paid_payment = (
        order.payments.filter(status="paid")
        .exclude(mollie_payment_id__isnull=True)
        .exclude(mollie_payment_id="")
        .first()
    )
    amount = f"{paid_payment.amount:.2f}" if paid_payment else ""

    backoffice_url = reverse("orders:detail", kwargs={"order_id": order.id})

    context.update(
        {
            "subject": f"Terugbetaling mislukt voor bestelling {order.order_number}",
            "preheader": (
                f"Mollie kon de terugbetaling van € {amount} niet uitvoeren; "
                "graag handmatig opnieuw proberen."
            ),
            "order_number": order.order_number or "",
            "amount": amount,
            "error_reason": error_reason,
            "backoffice_path": backoffice_url,
        }
    )
    return context

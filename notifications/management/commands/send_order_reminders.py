"""Management command to send checkout and payment reminder emails."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandParser
from django.db.models import QuerySet
from django.utils import timezone

if TYPE_CHECKING:
    from core.models import Tenant

from core.logging import get_logger
from notifications.services import send_checkout_reminder, send_payment_reminder
from orders.models import Order, OrderCreatedVia

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Send checkout reminders (1h) and payment reminders (24h) for abandoned orders."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show which emails would be sent without actually sending.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        now = timezone.now()

        from core.utils import get_non_demo_tenants

        for tenant in get_non_demo_tenants():
            # --- 1h checkout reminder ---
            checkout_orders = self._get_checkout_reminder_orders(now, tenant)
            for order in checkout_orders:
                self._send_checkout_reminder(order, dry_run=dry_run)

            # --- 24h payment reminder ---
            payment_orders = self._get_payment_reminder_orders(now, tenant)
            for order in payment_orders:
                self._send_payment_reminder(order, dry_run=dry_run)

    def _get_checkout_reminder_orders(self, now: Any, tenant: Tenant) -> QuerySet[Order]:
        """Select orders for 1h checkout reminder.

        Criteria:
        - status = "pending"
        - created_at < now - 1 hour
        - No payments ever registered
        - checkout_reminder_sent_at IS NULL
        - klant heeft een e-mailadres (anders is er niets te sturen en zou het
          commando elk kwartier opnieuw "Failed" loggen)
        - geen kassa-toonbankverkoop: een afgebroken pin/QR aan de balie (ook een
          losse bon op naam van een klant) ruimt ``opschonen_verlaten_pin_orders``
          zonder mail op; de klant stond er zelf bij
        """
        one_hour_ago = now - timedelta(hours=1)
        qs: QuerySet[Order] = Order.objects.for_tenant(tenant)
        return (
            qs.filter(
                status="pending",
                created_at__lt=one_hour_ago,
                checkout_reminder_sent_at__isnull=True,
            )
            .exclude(payments__isnull=False)
            .exclude(customer__email="")
            .exclude(fulfilment_type="counter", created_via=OrderCreatedVia.KASSA)
            .exclude(created_via=OrderCreatedVia.VANDAAG_RESERVERING)  # alles op het scherm
        )

    def _get_payment_reminder_orders(self, now: Any, tenant: Tenant) -> QuerySet[Order]:
        """Select orders for 24h payment reminder.

        Criteria:
        - status IN ("pending", "failed")
        - payment_failed_at < now - 24 hours
        - payment_reminder_sent_at IS NULL
        - klant heeft een e-mailadres (zie hierboven)
        - geen kassa-toonbankverkoop (zie hierboven)
        """
        twenty_four_hours_ago = now - timedelta(hours=24)
        qs: QuerySet[Order] = Order.objects.for_tenant(tenant)
        return (
            qs.filter(
                status__in=["pending", "failed"],
                payment_failed_at__lt=twenty_four_hours_ago,
                payment_reminder_sent_at__isnull=True,
            )
            .exclude(customer__email="")
            .exclude(fulfilment_type="counter", created_via=OrderCreatedVia.KASSA)
            .exclude(created_via=OrderCreatedVia.VANDAAG_RESERVERING)  # alles op het scherm
        )

    def _send_checkout_reminder(self, order: Order, *, dry_run: bool) -> None:
        """Send checkout reminder for a single order with race condition guard."""
        # Re-fetch to guard against race condition
        order.refresh_from_db()
        if order.status != "pending":
            logger.info(
                f"Skipping checkout reminder for order {order.order_number}: "
                f"status changed to {order.status}"
            )
            return
        if self._datum_voorbij(order):
            return

        if dry_run:
            self.stdout.write(
                f"[DRY RUN] Would send checkout_reminder to order #{order.order_number}"
            )
            return

        retry_url = self._get_retry_url(order)
        result = send_checkout_reminder(order, retry_url=retry_url)
        if result:
            order.checkout_reminder_sent_at = timezone.now()
            order.save(update_fields=["checkout_reminder_sent_at"])
            self.stdout.write(
                self.style.SUCCESS(f"Sent checkout_reminder to order #{order.order_number}")
            )
        else:
            self.stdout.write(
                self.style.ERROR(
                    f"Failed to send checkout_reminder for order #{order.order_number}"
                )
            )

    def _send_payment_reminder(self, order: Order, *, dry_run: bool) -> None:
        """Send payment reminder for a single order with race condition guard."""
        # Re-fetch to guard against race condition
        order.refresh_from_db()
        if order.status not in ("pending", "failed"):
            logger.info(
                f"Skipping payment reminder for order {order.order_number}: "
                f"status changed to {order.status}"
            )
            return
        if self._datum_voorbij(order):
            return

        if dry_run:
            self.stdout.write(
                f"[DRY RUN] Would send payment_reminder to order #{order.order_number}"
            )
            return

        retry_url = self._get_retry_url(order)
        result = send_payment_reminder(order, retry_url=retry_url)
        if result:
            order.payment_reminder_sent_at = timezone.now()
            order.save(update_fields=["payment_reminder_sent_at"])
            self.stdout.write(
                self.style.SUCCESS(f"Sent payment_reminder to order #{order.order_number}")
            )
        else:
            self.stdout.write(
                self.style.ERROR(f"Failed to send payment_reminder for order #{order.order_number}")
            )

    def _datum_voorbij(self, order: Order) -> bool:
        """Webshoporder na de afhaal- of bezorgdag: geen herinnering, betalen kan niet meer.

        Zelfde regel als de retry-route (docs/features/checkout-post.md, punt 5); de
        link zou landen op een pagina zonder betaalknop.
        """
        from orders.services.open_order import datum_voorbij

        if not datum_voorbij(order):
            return False
        logger.info(f"Skipping reminder for order {order.order_number}: datum voorbij")
        return True

    def _get_retry_url(self, order: Order) -> str:
        """URL van de pagina met de betaalknop, voor in de herinneringsmail."""
        from orders.services.order_pay_page import build_order_pay_url

        return build_order_pay_url(order)

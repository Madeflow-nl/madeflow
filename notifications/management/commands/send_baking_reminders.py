"""Management command to send baking day reminder emails."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandParser
from django.db.models import Exists, OuterRef, Q, QuerySet
from django.utils import timezone

if TYPE_CHECKING:
    from core.models import Tenant

from core.logging import get_logger
from notifications.services.preferences import send_baking_reminder
from orders.models import Order, OrderLine

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Send baking day reminders for orders with pickup date tomorrow."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show which emails would be sent without actually sending.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        tomorrow = (timezone.now() + timedelta(days=1)).date()

        from core.utils import get_non_demo_tenants

        for tenant in get_non_demo_tenants():
            if not tenant.baking_reminder_enabled:
                continue
            orders = self._get_eligible_orders(tomorrow, tenant)
            for order in orders:
                self._send_reminder(order, dry_run=dry_run)

    def _get_eligible_orders(self, pickup_date: Any, tenant: Tenant) -> QuerySet[Order]:
        """Select orders eligible for baking reminder.

        Criteria:
        - status = "processing"
        - pickup_date = tomorrow
        - baking_reminder_sent_at IS NULL
        - klant heeft baking_reminder_enabled (laag 1; de service-guard is laag 2)
        - geen cadeauorder (gekoppeld GiftGrant): die krijgt bevestiging, klaar-mail
          en doorgeefmail, geen bakherinnering (gifts/services/mail_policy.py).
          Laag 2 in send_baking_reminder.
        - geen order met alleen producten waarop de bakherinnering uit staat (een
          workshop); een vrije regel telt als bakken. Laag 2 in
          order_wants_baking_reminder.
        """
        qs: QuerySet[Order] = Order.objects.for_tenant(tenant)
        regels = OrderLine.objects.filter(order=OuterRef("pk"))
        zonder_herinnering = regels.filter(product__baking_reminder_enabled=False)
        te_bakken = regels.filter(
            Q(product__isnull=True) | Q(product__baking_reminder_enabled=True)
        )
        return qs.filter(
            ~Exists(zonder_herinnering) | Exists(te_bakken),
            status="processing",
            pickup_date=pickup_date,
            baking_reminder_sent_at__isnull=True,
            customer__baking_reminder_enabled=True,
            gift_grant__isnull=True,
        ).exclude(
            # Split parents zijn dood voor business logic — alleen audit trail.
            # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
            is_split_parent=True,
        )

    def _send_reminder(self, order: Order, *, dry_run: bool) -> None:
        """Send baking reminder for a single order."""
        if dry_run:
            self.stdout.write(
                f"[DRY RUN] Would send baking_reminder to order #{order.order_number}"
            )
            return

        result = send_baking_reminder(order)
        if result:
            order.baking_reminder_sent_at = timezone.now()
            order.save(update_fields=["baking_reminder_sent_at"])
            self.stdout.write(
                self.style.SUCCESS(f"Sent baking_reminder to order #{order.order_number}")
            )
        else:
            self.stdout.write(
                self.style.ERROR(f"Failed to send baking_reminder for order #{order.order_number}")
            )

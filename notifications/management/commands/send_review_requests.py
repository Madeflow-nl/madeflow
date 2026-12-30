"""Management command to send review request emails."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandParser
from django.db.models import Q, QuerySet
from django.utils import timezone

if TYPE_CHECKING:
    from core.models import Tenant

from core.logging import get_logger
from notifications.services import is_new_customer
from notifications.services.preferences import send_review_google, send_review_rating
from orders.models import Order

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Send review request emails 2+ days after pickup or shipping by post."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show which emails would be sent without actually sending.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        today = timezone.now().date()

        from core.utils import get_non_demo_tenants

        for tenant in get_non_demo_tenants():
            google_place_id = tenant.google_place_id if tenant else ""
            orders = self._get_eligible_orders(today, tenant)

            seen_customer_ids: set[int] = set()
            for order in orders:
                if order.customer_id in seen_customer_ids:
                    # Mark duplicate order as handled so it won't be picked up
                    # in a future run.
                    if not dry_run:
                        order.review_request_sent_at = timezone.now()
                        order.save(update_fields=["review_request_sent_at"])
                    continue
                seen_customer_ids.add(order.customer_id)
                self._process_order(order, google_place_id=google_place_id, dry_run=dry_run)

    def _get_eligible_orders(self, today: Any, tenant: Tenant) -> QuerySet[Order]:
        """Select orders eligible for review request.

        Criteria:
        - status IN ("ready_pickup", "ready_shipping", "completed")
        - pickup_date <= today - 2 days, of per post (shipping_method gezet) delivery_date
          <= today - 2 days; eigen bezorging (b2b) krijgt geen review-mail (3 nov 2026)
        - review_request_sent_at IS NULL
        - klant heeft review_request_enabled (laag 1; de service-guard is laag 2)
        - geen cadeauorder (gekoppeld GiftGrant); die krijgt de doorgeefmail
          (gifts/services/forward_mail.py). Laag 2 in send_review_google/_rating.
        """
        two_days_ago = today - timedelta(days=2)
        qs: QuerySet[Order] = (
            Order.objects.for_tenant(tenant)
            .filter(
                Q(pickup_date__lte=two_days_ago)
                | (~Q(shipping_method="") & Q(delivery_date__lte=two_days_ago)),
                status__in=["ready_pickup", "ready_shipping", "completed"],
                review_request_sent_at__isnull=True,
                customer__review_request_enabled=True,
                gift_grant__isnull=True,
            )
            # Split parents zijn dood voor business logic — alleen audit trail.
            # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
            .exclude(is_split_parent=True)
            # Interne bestelling: de systeemklant van het punt krijgt geen mail.
            .exclude(created_via="intern")
            .order_by("-pickup_date")
        )
        return qs

    def _process_order(self, order: Order, *, google_place_id: str, dry_run: bool) -> None:
        """Determine variant and send review request."""
        new = is_new_customer(order)

        if new and not google_place_id:
            # New customer but no Google Place ID configured - skip
            return

        variant = "google" if new else "rating"

        if dry_run:
            self.stdout.write(
                f"[DRY RUN] Would send review_{variant} to order #{order.order_number}"
            )
            return

        if new:
            result = send_review_google(order)
        else:
            result = send_review_rating(order)

        if result:
            order.review_request_sent_at = timezone.now()
            order.save(update_fields=["review_request_sent_at"])
            self.stdout.write(
                self.style.SUCCESS(f"Sent review_{variant} to order #{order.order_number}")
            )
        else:
            self.stdout.write(
                self.style.ERROR(f"Failed to send review_{variant} for order #{order.order_number}")
            )

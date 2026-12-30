"""Cancel orders that have been pending longer than order_expiry_days.

Ook mislukte webshoporders (status ``failed``, ook van vóór ``created_via``) na
dezelfde termijn: niemand ruimde die op, zodat ze eeuwig op de kaart "Je bestelling
staat nog open" bleven (docs/features/checkout-post.md, punt 5). Die gaan zonder
annuleringsmail: de klant kreeg al "betaling niet gelukt" en een herinnering, en bij
de eerste run zouden anders maanden oude bestellingen een mail krijgen. Kassa- en
backoffice-orders met ``failed`` blijven buiten schot (de kassa leunt daarop). Een
order met een nog lopende betaling slaan we over: de klant betaalt misschien net.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction
from django.db.models import Q, QuerySet
from django.utils import timezone

from core.logging import get_logger
from orders.models import Order, OrderCreatedVia
from orders.services.order_status import OrderStatusService
from orders.services.paid_on_cancel import alert_if_money_on_cancelled

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)


def _verlopen(tenant: Tenant, cutoff: datetime) -> QuerySet[Order]:
    """Pending na de termijn, plus mislukte webshoporders zonder lopende betaling."""
    pending = Order.objects.for_tenant(tenant).filter(status="pending", created_at__lt=cutoff)
    mislukt = (
        Order.objects.for_tenant(tenant)
        .filter(status="failed", created_at__lt=cutoff)
        .filter(
            # Webshop, ook van vóór created_via (zelfde regel als is_webshoporder).
            Q(created_via=OrderCreatedVia.WEBSHOP)
            | Q(created_via="", tracking_token__isnull=False, payment_method="mollie")
        )
        .exclude(payments__status="pending")
    )
    verlopen: QuerySet[Order] = (pending | mislukt).distinct().order_by("pk")
    return verlopen


class Command(BaseCommand):
    help = "Cancel pending (and failed webshop) orders older than tenant.order_expiry_days"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Show which orders would be cancelled without actually cancelling.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dry_run: bool = options["dry_run"]
        now = timezone.now()

        from core.utils import get_non_demo_tenants

        for tenant in get_non_demo_tenants():
            cutoff = now - timedelta(days=tenant.order_expiry_days)

            expired_orders = _verlopen(tenant, cutoff)

            count = expired_orders.count()
            if count == 0:
                continue

            if dry_run:
                self.stdout.write(f"[DRY RUN] [{tenant.name}] Would cancel {count} expired orders:")
                for order in expired_orders:
                    self.stdout.write(f"  - {order.order_number} (created {order.created_at})")
                continue

            svc = OrderStatusService()
            cancelled = sum(self._annuleer(svc, order, tenant) for order in expired_orders)

            self.stdout.write(
                self.style.SUCCESS(f"[{tenant.name}] Cancelled {cancelled}/{count} expired orders.")
            )

    def _annuleer(self, svc: OrderStatusService, order: Order, tenant: Tenant) -> bool:
        from orders.services.retour_label import is_labelorder

        reden = f"Automatisch geannuleerd na {tenant.order_expiry_days} dagen zonder betaling"
        mislukt = order.status == "failed"
        try:
            # Atomair: faalt de annulering, dan blijft een mislukte order failed en
            # niet halverwege op pending (die telt mee in capaciteit en krijgt bij de
            # volgende run wel een annuleringsmail).
            with transaction.atomic():
                if mislukt:
                    # failed -> cancelled bestaat bewust niet; failed -> pending wel,
                    # zonder side-effects (zelfde pad als orders/services/open_order.py).
                    svc.transition(
                        order, "pending", via="system", reason=reden, notify_customer=False
                    )
                svc.transition(
                    order,
                    "cancelled",
                    via="system",
                    reason=reden,
                    # Labelbestelling van een retour (docs/features/retour.md): de klant
                    # zag die bestelling nooit, dus geen annuleringsmail. Mislukt: zie boven.
                    # Reserveer direct: alles gebeurde op het scherm, geen mail achteraf
                    # (keuze van de productowner 15 nov 2026; koude blik bevinding 6).
                    notify_customer=not (
                        mislukt
                        or is_labelorder(order)
                        or order.created_via == OrderCreatedVia.VANDAAG_RESERVERING
                    ),
                )
        except Exception:
            logger.exception(f"Failed to cancel expired order {order.order_number}")
            return False
        logger.info(f"Auto-cancelled expired order {order.order_number}")
        # Geld op de order (bv. alleen een bijbetaling): alert voor de bakker, faalveilig.
        alert_if_money_on_cancelled(order)
        return True

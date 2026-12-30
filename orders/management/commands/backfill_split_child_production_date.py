"""Backfill production_date op split-children waar die NULL is.

Eenmalige data-repair voor het 2026-05-22 incident: OrderSplitService
zette production_date niet expliciet, waardoor children met
production_date=NULL nergens in productie-overzichten verschenen
(filteren op order__production_date).

Berekening per child: pickup_date - tenant.production_lead_days, analoog
aan orders.services.order_create._determine_production_date en
order_edit.update_pickup_date.

Default = dry-run. Geef --apply om daadwerkelijk te schrijven.

Children zonder pickup_date (delivery-flow zonder split-support) worden
geskipt; die kunnen niet zonder delivery_date hersteld worden en zijn
out-of-scope voor deze hotfix.

Idempotent: na een succesvolle run vindt een tweede run niets meer.

Aanroep:
    python manage.py backfill_split_child_production_date            # dry-run
    python manage.py backfill_split_child_production_date --apply    # uitvoeren
    python manage.py backfill_split_child_production_date --tenant-id 1 --apply
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db import transaction

from core.logging import get_logger
from orders.models import Order

logger = get_logger(__name__)


class Command(BaseCommand):
    help = "Backfill production_date op split-children waar die NULL is."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--apply",
            action="store_true",
            help="Schrijf wijzigingen weg. Zonder deze flag draait de command in dry-run.",
        )
        parser.add_argument(
            "--tenant-id",
            type=int,
            default=None,
            help="Beperk tot één tenant (voor staged rollout of debugging).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        apply: bool = options["apply"]
        tenant_id: int | None = options["tenant_id"]
        label = "" if apply else "[DRY RUN] "

        qs = Order.objects.filter(
            split_parent__isnull=False,
            production_date__isnull=True,
        ).select_related("tenant")
        if tenant_id is not None:
            qs = qs.filter(tenant_id=tenant_id)

        updated = 0
        skipped_no_pickup = 0
        per_tenant: dict[str, int] = {}

        for child in qs.iterator():
            if child.pickup_date is None:
                skipped_no_pickup += 1
                self.stdout.write(
                    f"{label}Skip (pickup_date=NULL, delivery?): "
                    f"id={child.pk} num={child.order_number}"
                )
                continue

            new_production_date = child.pickup_date - timedelta(
                days=child.tenant.production_lead_days
            )

            if apply:
                with transaction.atomic():
                    child.production_date = new_production_date
                    child.save(update_fields=["production_date", "updated_at"])
                logger.info(
                    "backfill_split_child_production_date",
                    order_id=child.pk,
                    order_number=child.order_number,
                    tenant=child.tenant.slug,
                    pickup_date=child.pickup_date.isoformat(),
                    production_date=new_production_date.isoformat(),
                )

            updated += 1
            per_tenant[child.tenant.slug] = per_tenant.get(child.tenant.slug, 0) + 1
            self.stdout.write(
                f"{label}id={child.pk} num={child.order_number} tenant={child.tenant.slug} "
                f"pickup={child.pickup_date} -> production={new_production_date}"
            )

        action = "would update" if not apply else "updated"
        summary = (
            f"{label}Summary: {updated} {action}, {skipped_no_pickup} skipped (no pickup_date). "
            f"Per tenant: {per_tenant}"
        )
        style = self.style.SUCCESS if updated or not skipped_no_pickup else self.style.WARNING
        self.stdout.write(style(summary))

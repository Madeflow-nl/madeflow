"""Ruim verlaten counter-orders van de kassa op (cron-vangnet, C2).

De naam zegt pin, maar het filter kijkt naar counter + kassa + onbetaald en
niet naar de betaalmethode. Sinds bitcoin aan de toonbank kan, worden ook
verlaten bitcoin-orders hierdoor opgeruimd. Naam bewust ongewijzigd (cron,
runbooks en logs verwijzen ernaar).

``start_pin_sale`` maakt de counter-order VOOR de betaling; gaat de pin niet rond en
helpt de kassier gewoon de volgende klant (geen expliciet afbreken), dan blijft een
lege ``counter``-order op ``pending`` hangen met een verweesde pending POS-``Payment``.
Deze opschoning annuleert per tenant de kassa-counter-orders die:

- ``fulfilment_type='counter'`` en ``created_via='kassa'`` zijn,
- nog op ``status='pending'`` staan,
- ouder zijn dan de drempel (default 120 min; de terminal-betaling is dan allang
  verlopen), en
- GEEN betaalde ``Payment`` hebben (fail-closed: nooit een order met geld erin
  cancellen), en
- GEEN lopende pin hebben die "niet bevestigd" is (``pos_needs_human_at``): daar kan
  geld afgeschreven zijn, en alleen de eigenaar sluit hem af. Annuleerde de taak de
  bestelling eerst, dan zette "Het geld is binnen" een betaling op betaald bij een
  geannuleerde bestelling.

Cancelen loopt via ``OrderCancelService`` met ``notify_customer=False`` (geen mail: de
toonbank-klant heeft geen e-mail), wat meteen de verweesde POS-``Payment`` lokaal
opruimt (C1). Idempotent, tenant-gescoopt, ``--dry-run`` toont alleen. Gebruikt GEEN
nieuwe env-var, dus geen cron-whitelist-risico.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.management.base import BaseCommand, CommandParser
from django.db.models import Exists, OuterRef
from django.utils import timezone

from core.logging import get_logger
from orders.models import Order, OrderCreatedVia

logger = get_logger(__name__)

_DEFAULT_OLDER_THAN_MINUTES = 120


class Command(BaseCommand):
    help = "Annuleer verlaten kassa-pin-counter-orders (pending, oud, geen paid payment)."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--older-than-minutes",
            type=int,
            default=_DEFAULT_OLDER_THAN_MINUTES,
            help=f"Alleen orders ouder dan dit annuleren (default {_DEFAULT_OLDER_THAN_MINUTES}).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Toon welke orders geannuleerd zouden worden, zonder te annuleren.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        older_than_minutes: int = options["older_than_minutes"]
        dry_run: bool = options["dry_run"]
        cutoff = timezone.now() - timedelta(minutes=older_than_minutes)

        from core.utils import get_non_demo_tenants
        from orders.services.order_cancel import OrderCancelService
        from payments.models import Payment

        service = OrderCancelService()
        # Eén rij moet aan beide voorwaarden voldoen, dus een subquery en geen dubbele exclude.
        niet_bevestigd = Payment.objects.filter(
            order_id=OuterRef("pk"), status="pending", pos_needs_human_at__isnull=False
        )
        totaal = 0
        for tenant in get_non_demo_tenants():
            verlaten = (
                Order.objects.for_tenant(tenant)
                .filter(
                    fulfilment_type="counter",
                    created_via=OrderCreatedVia.KASSA,
                    status="pending",
                    created_at__lt=cutoff,
                )
                .exclude(payments__status="paid")
                .exclude(Exists(niet_bevestigd))
            )
            count = verlaten.count()
            if count == 0:
                continue
            totaal += count

            if dry_run:
                self.stdout.write(
                    f"[DRY RUN] [{tenant.name}] {count} verlaten pin-order(s) zouden worden geannuleerd."
                )
                for order in verlaten:
                    self.stdout.write(f"  - {order.order_number} (aangemaakt {order.created_at})")
                continue

            geannuleerd = 0
            for order in verlaten:
                try:
                    service.cancel(
                        order,
                        reason="Automatisch geannuleerd: verlaten kassa-pinbetaling",
                        notify_customer=False,
                    )
                    geannuleerd += 1
                except Exception:
                    logger.exception(
                        "verlaten_pin_order_cancel_failed", order_number=order.order_number
                    )
            self.stdout.write(
                self.style.SUCCESS(
                    f"[{tenant.name}] {geannuleerd}/{count} verlaten pin-order(s) geannuleerd."
                )
            )

        logger.info("verlaten_pin_orders_opgeschoond", total=totaal, dry_run=dry_run)

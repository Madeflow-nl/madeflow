from __future__ import annotations

from argparse import ArgumentParser
from decimal import Decimal
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from orders.models import Order


class Command(BaseCommand):
    help = "Debug helper: inspect OrderLine totals and tax for a single order."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--order-id",
            type=int,
            required=True,
            help="Local Order.id to inspect.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        order_id = options["order_id"]

        try:
            order = Order.objects.prefetch_related("lines__product").get(id=order_id)
        except Order.DoesNotExist as err:
            raise CommandError(f"Order with id={order_id} does not exist.") from err

        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Inspecting Order #{order.order_number} (local id={order.id})"
            )
        )

        if not order.lines.exists():
            self.stdout.write("No lines found for this order.")
            return

        for line in order.lines.all():
            total_excl = line.total_price or Decimal("0.00")
            total_tax = line.total_tax or Decimal("0.00")
            total_incl = line.line_total_incl_vat

            self.stdout.write(
                f"- Line id={line.id}, "
                f"product='{line.product.name if line.product else '(geen product)'}', "
                f"qty={line.quantity}, "
                f"total_excl={total_excl}, total_tax={total_tax}, total_incl={total_incl}"
            )

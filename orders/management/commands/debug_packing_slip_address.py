"""
Management command to inspect the resolved packing slip (pakbon) address
for a single order.

Usage:

    python manage.py debug_packing_slip_address --order-id 123
"""

from __future__ import annotations

from argparse import ArgumentParser
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from orders.models import Order
from orders.services.address_resolver import debug_resolved_packbon_address


class Command(BaseCommand):
    help = "Debug helper: print the resolved packing slip address for an order."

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
            order = Order.objects.get(id=order_id)
        except Order.DoesNotExist as err:
            raise CommandError(f"Order with id={order_id} does not exist.") from err

        data = debug_resolved_packbon_address(order)

        source = data.pop("__source__", "unknown")
        self.stdout.write(
            self.style.MIGRATE_HEADING(f"Resolved packing slip address (source={source})")
        )

        if not any(v for v in data.values()):
            self.stdout.write("No usable address resolved (all fields empty).")
            return

        for key, value in data.items():
            self.stdout.write(f"- {key}: {value or '—'}")

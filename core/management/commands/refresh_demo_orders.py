"""Management command to refresh demo tenant data daily.

Closes old orders, advances pending ones, creates fresh orders for today
+ 14 days ahead, and generates production data for the same horizon.
Designed to run as a daily cron job so the demo environment always looks alive.
"""

from __future__ import annotations

import random
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.demo_utils import (
    build_demo_order_context,
    filter_seasonal_products,
    generate_demo_order,
    get_next_demo_sequence,
)
from core.models import Tenant
from orders.models import Order, OrderLine, OrderStatusLog, PickupLocation
from production.models import ProductionBatch, StockProduction

if TYPE_CHECKING:
    from django.core.management.base import CommandParser

# Re-use the same config constants as seed_demo_data
from core.management.commands.seed_demo_data import (
    _CATEGORY_WEIGHTS,
    _OPTIONS,
    _PRODUCTS,
    _SEASONAL_MONTHS,
)


class Command(BaseCommand):
    help = "Refresh demo tenant data: close old orders, create fresh ones, update production."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report what would happen without writing to the database.",
        )

    def handle(self, *args: object, **options: Any) -> None:
        dry_run: bool = options["dry_run"]

        tenants = Tenant.objects.filter(is_demo=True, demo_dataset="")
        if not tenants.exists():
            self.stdout.write("No demo tenants found, nothing to do.")
            return

        for tenant in tenants:
            self.stdout.write(f"\n{'[DRY RUN] ' if dry_run else ''}Refreshing: {tenant.name}")
            self._refresh_tenant(tenant, dry_run)

        self.stdout.write(self.style.SUCCESS("\nDone."))

    def _refresh_tenant(self, tenant: Tenant, dry_run: bool) -> None:
        with transaction.atomic():
            tenant = Tenant.objects.select_for_update().get(pk=tenant.pk)
            if tenant.demo_dataset:
                return
            self._close_old_orders(tenant, dry_run)
            self._advance_pending_orders(tenant, dry_run)
            self._create_upcoming_orders(tenant, dry_run)
            self._refresh_production(tenant, dry_run)
            if not dry_run:
                self._ensure_tour_orders(tenant)

    # ── A. Close old orders ────────────────────────────────────────

    def _close_old_orders(self, tenant: Tenant, dry_run: bool) -> None:
        """Complete DEMO orders older than 2 days that are still active."""
        cutoff = date.today() - timedelta(days=2)
        old_orders = Order.objects.filter(
            tenant=tenant,
            order_number__startswith="DEMO-",
            status__in=["processing", "ready_pickup", "ready_shipping"],
            pickup_date__lt=cutoff,
        )

        count = old_orders.count()
        self.stdout.write(f"  Close old orders: {count}")

        if dry_run or count == 0:
            return

        # Build status logs before updating
        logs = [
            OrderStatusLog(
                order=order,
                old_status=order.status,
                new_status="completed",
                via="system",
                reason="Demo auto-afgerond",
            )
            for order in old_orders
        ]
        OrderStatusLog.objects.bulk_create(logs, batch_size=500)
        old_orders.update(status="completed")

    # ── B. Advance pending orders ──────────────────────────────────

    def _advance_pending_orders(self, tenant: Tenant, dry_run: bool) -> None:
        """Move yesterday's pending DEMO orders to processing."""
        today = date.today()
        pending = Order.objects.filter(
            tenant=tenant,
            order_number__startswith="DEMO-",
            status="pending",
            pickup_date__lt=today,
        )

        count = pending.count()
        self.stdout.write(f"  Advance pending: {count}")

        if dry_run or count == 0:
            return

        logs = [
            OrderStatusLog(
                order=order,
                old_status="pending",
                new_status="processing",
                via="system",
                reason="Demo auto-opgeschoven",
            )
            for order in pending
        ]
        OrderStatusLog.objects.bulk_create(logs, batch_size=500)
        pending.update(status="processing")

    # ── C. Create upcoming orders (today + 14 days) ────────────────

    # Orders per weekday: (mon=0 … sat=5, sun=6 is skipped)
    _DAY_VOLUME: dict[int, tuple[int, int]] = {
        0: (4, 7),  # Monday — quiet
        1: (6, 10),  # Tuesday — busy
        2: (4, 7),  # Wednesday — quiet
        3: (6, 10),  # Thursday — busy
        4: (6, 10),  # Friday — busy
        5: (8, 12),  # Saturday — market day
    }

    def _create_upcoming_orders(self, tenant: Tenant, dry_run: bool) -> None:
        """Generate orders for today + 14 days ahead (skip Sundays)."""
        today = date.today()

        # Pre-load context once for the whole batch
        ctx = build_demo_order_context(
            tenant, _PRODUCTS, _OPTIONS, _CATEGORY_WEIGHTS, _SEASONAL_MONTHS
        )
        seq = get_next_demo_sequence(tenant)

        all_orders: list[Order] = []
        all_lines_data: list[list[OrderLine]] = []
        orders_created = 0

        for day_offset in range(15):  # today + 14 days
            target_date = today + timedelta(days=day_offset)
            weekday = target_date.weekday()  # 0=mon … 6=sun

            # Skip Sunday
            if weekday == 6:
                continue

            # Idempotency: skip days that already have DEMO orders
            if Order.objects.filter(
                tenant=tenant,
                order_number__startswith="DEMO-",
                pickup_date=target_date,
            ).exists():
                continue

            lo, hi = self._DAY_VOLUME[weekday]
            num_orders = random.randint(lo, hi)

            if dry_run:
                self.stdout.write(
                    f"  {target_date} ({target_date.strftime('%a')}): {num_orders} orders"
                )
                orders_created += num_orders
                continue

            available_pool, available_weights = filter_seasonal_products(
                ctx.product_pool, ctx.pool_weights, target_date.month, ctx.seasonal_months
            )

            for i in range(num_orders):
                # Status mix differs by time horizon
                r = random.random()
                if target_date == today:
                    # Today: 60% pending, 30% processing, 10% ready
                    if r < 0.60:
                        status = "pending"
                    elif r < 0.90:
                        status = "processing"
                    else:
                        status = "ready"
                else:
                    # Future: 75% pending, 20% processing, 5% ready
                    if r < 0.75:
                        status = "pending"
                    elif r < 0.95:
                        status = "processing"
                    else:
                        status = "ready"

                result = generate_demo_order(
                    ctx, target_date, seq, status, available_pool, available_weights
                )
                if result is None:
                    continue
                seq += 1

                order, lines = result

                # First 2 orders per day: unseen for inbox "Nieuw"
                if i < 2:
                    order.is_seen = False

                all_orders.append(order)
                all_lines_data.append(lines)

        if dry_run:
            self.stdout.write(f"  Upcoming orders total: {orders_created}")
            return

        if not all_orders:
            self.stdout.write("  Upcoming orders: 0 (all days already filled)")
            return

        Order.objects.bulk_create(all_orders, batch_size=100)

        # Set FK on lines after orders have PKs
        all_lines: list[OrderLine] = []
        for order, lines in zip(all_orders, all_lines_data, strict=False):
            for line in lines:
                line.order = order
                all_lines.append(line)
        OrderLine.objects.bulk_create(all_lines, batch_size=500)

        # Status logs
        logs: list[OrderStatusLog] = []
        for order in all_orders:
            logs.append(
                OrderStatusLog(
                    order=order,
                    old_status="",
                    new_status="pending",
                    via="webshop",
                )
            )
            if order.status != "pending":
                logs.append(
                    OrderStatusLog(
                        order=order,
                        old_status="pending",
                        new_status=order.status,
                        via="backoffice",
                    )
                )
        OrderStatusLog.objects.bulk_create(logs, batch_size=500)

        self.stdout.write(f"  Upcoming orders: {len(all_orders)} created")

    # ── D. Refresh production data ─────────────────────────────────

    def _refresh_production(self, tenant: Tenant, dry_run: bool) -> None:
        """Create ProductionBatch and StockProduction for the coming 16 days."""
        today = date.today()
        locations = list(PickupLocation.objects.filter(tenant=tenant, is_active=True))
        if not locations:
            self.stdout.write("  Production: no active locations")
            return

        batch_count = 0
        stock_records: list[StockProduction] = []

        # Collect ordered quantities for the coming 16 days
        end_date = today + timedelta(days=16)
        upcoming_orders = Order.objects.filter(
            tenant=tenant,
            order_number__startswith="DEMO-",
            pickup_date__gte=today,
            pickup_date__lt=end_date,
        )
        ordered_qty: dict[tuple[date, int], int] = {}
        for line in OrderLine.objects.filter(order__in=upcoming_orders).select_related("order"):
            if line.order.pickup_date is None:
                continue
            if line.product_id is None:
                continue  # vrije regel: geen product om per (datum, product) te aggregeren
            key = (line.order.pickup_date, line.product_id)
            ordered_qty[key] = ordered_qty.get(key, 0) + line.quantity

        for day_offset in range(16):  # today + 15 days ahead
            current_date = today + timedelta(days=day_offset)
            is_past_or_today = current_date <= today

            for location in locations:
                if dry_run:
                    if not ProductionBatch.objects.filter(
                        tenant=tenant, pickup_date=current_date, pickup_location=location
                    ).exists():
                        batch_count += 1
                    continue

                batch, created = ProductionBatch.objects.get_or_create(
                    tenant=tenant,
                    pickup_date=current_date,
                    pickup_location=location,
                    defaults={
                        "is_locked": is_past_or_today,
                        "locked_at": timezone.now() if is_past_or_today else None,
                    },
                )
                if created:
                    batch_count += 1

            # StockProduction for this date
            day_products: dict[int, int] = {}
            for (d, pid), qty in ordered_qty.items():
                if d == current_date:
                    day_products[pid] = qty

            for product_id, qty in day_products.items():
                buffer = random.uniform(0.10, 0.30)
                stock_qty = max(1, round(qty * (1 + buffer)))
                stock_records.append(
                    StockProduction(
                        tenant=tenant,
                        product_id=product_id,
                        production_date=current_date,
                        quantity=stock_qty,
                    )
                )

        if dry_run:
            self.stdout.write(f"  Production: {batch_count} batches, {len(stock_records)} stock")
            return

        # Deduplicate stock records
        seen_stock: set[str] = set()
        unique: list[StockProduction] = []
        for rec in stock_records:
            dedup_key = f"{rec.product_id}:{rec.production_date}"
            if dedup_key not in seen_stock:
                seen_stock.add(dedup_key)
                unique.append(rec)

        StockProduction.objects.bulk_create(unique, batch_size=500, ignore_conflicts=True)

        self.stdout.write(f"  Production: {batch_count} batches, {len(unique)} stock records")

    # ── E. Ensure tour orders have remarks ───────────────────────

    def _ensure_tour_orders(self, tenant: Tenant) -> None:
        """Ensure demo orders with remarks exist for TOMORROW (needed for the tour)."""
        tomorrow = date.today() + timedelta(days=1)

        # Check if remarks already exist on tomorrow's orders
        has_remarks_tomorrow = (
            Order.objects.filter(
                tenant=tenant,
                order_number__startswith="DEMO-",
                pickup_date=tomorrow,
                status__in=["pending", "processing", "confirmed"],
            )
            .exclude(notes="")
            .exists()
        )

        if has_remarks_tomorrow:
            self.stdout.write("  Tour: orders with remarks on tomorrow already exist")
            return

        # Get tomorrow's orders (or move recent ones to tomorrow)
        tomorrow_orders = list(
            Order.objects.filter(
                tenant=tenant,
                order_number__startswith="DEMO-",
                pickup_date=tomorrow,
                status__in=["pending", "processing", "confirmed"],
            ).order_by("-created_at")[:2]
        )

        if not tomorrow_orders:
            # No orders on tomorrow — move recent ones
            recent = list(
                Order.objects.filter(
                    tenant=tenant,
                    order_number__startswith="DEMO-",
                    status__in=["pending", "processing", "confirmed"],
                ).order_by("-created_at")[:2]
            )
            for o in recent:
                o.pickup_date = tomorrow
                o.save(update_fields=["pickup_date"])
                self.stdout.write(f"  Tour: moved {o.order_number} to tomorrow ({tomorrow})")
            tomorrow_orders = recent

        tour_remarks = [
            "Brood NIET snijden alstublieft",
            "Notenallergie! Geen walnoten a.u.b.",
        ]

        for i, order in enumerate(tomorrow_orders):
            if i < len(tour_remarks) and not order.notes:
                order.notes = tour_remarks[i]
                order.save(update_fields=["notes"])
                self.stdout.write(f"  Tour: remark added to {order.order_number} (tomorrow)")

        # Ensure all tomorrow orders are visible (pending gets filtered out)
        pending_count = Order.objects.filter(
            tenant=tenant,
            pickup_date=tomorrow,
            status="pending",
        ).update(status="processing")
        if pending_count:
            self.stdout.write(f"  Tour: {pending_count} orders pending -> processing")

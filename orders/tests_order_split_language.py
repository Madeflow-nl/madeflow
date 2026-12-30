"""Splitsen bewaart ordertaal en getoonde namen als historisch bewijs (COMMIT_52)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from core.translation_content import object_source_hash
from orders.models import Order, OrderLine, PickupLocation
from orders.models.language_snapshot import SNAPSHOT_LEGACY_NL, SNAPSHOT_RECORDED
from orders.services.line_text_snapshot import build_line_text_snapshot
from orders.services.order_split import OrderSplitService
from products.models import Product, ProductOption, ProductOptionTranslation

_today = timezone.localdate()
MONDAY = _today + timedelta(days=(8 - _today.isoweekday()) % 7 or 7)


class SplitLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desem", sku="DE-1", is_active=True, vat_category=self.vat_laag
        )
        self.option = ProductOption.objects.create(product=self.product, name="Gesneden")
        self.vertaling = ProductOptionTranslation.objects.create(
            tenant=self.tenant,
            option=self.option,
            field="name",
            language="fr",
            text="Tranché",
            translation_version=1,
            source_hash=object_source_hash(self.option, "option", "name"),
        )
        self.parent = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=MONDAY,
            pickup_location=location,
            total=Decimal("26.00"),
            total_tax=Decimal("0.00"),
            payment_method="mollie",
            language="fr",
        )
        self.snapshot = build_line_text_snapshot(
            tenant=self.tenant, order_language="fr", product=self.product, options=[self.option]
        )
        self.recorded = self.line(4, "20.00", self.snapshot, SNAPSHOT_RECORDED)
        self.oud = Product.objects.create(
            tenant=self.tenant, name="Spelt", sku="SP-1", is_active=True, vat_category=self.vat_laag
        )
        self.legacy = self.line(2, "6.00", {}, SNAPSHOT_LEGACY_NL, product=self.oud)

    def line(
        self,
        qty: int,
        total: str,
        snapshot: dict[str, Any],
        status: str,
        product: Product | None = None,
    ) -> OrderLine:
        return OrderLine.objects.create(
            order=self.parent,
            product=product or self.product,
            quantity=qty,
            unit_price=Decimal(total) / qty,
            total_price=Decimal(total),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.0900"),
            text_snapshot=snapshot,
            text_snapshot_status=status,
        )

    def split(self) -> list[Order]:
        result = OrderSplitService().execute_split(
            order=self.parent,
            child_count=2,
            allocations={
                self.recorded.id: {"1": 3, "2": 1},
                self.legacy.id: {"1": 1, "2": 1},
            },
            child_pickup_dates={"1": MONDAY.isoformat(), "2": MONDAY.isoformat()},
            actor=self.user,
        )
        assert result["split_ok"], f"Split faalde: {result}"
        return list(Order.objects.filter(split_parent=self.parent).order_by("pk"))

    def test_children_keep_language_and_exact_snapshot_even_after_source_change(self) -> None:
        # Na de bestelling verandert de vertaling: het kind mag niet hervertalen.
        ProductOptionTranslation.objects.filter(pk=self.vertaling.pk).update(
            text="Coupé", translation_version=2
        )
        children = self.split()
        self.assertEqual([child.language for child in children], ["fr", "fr"])
        for child in children:
            copy = child.lines.get(text_snapshot_status=SNAPSHOT_RECORDED)
            self.assertEqual(copy.text_snapshot, self.snapshot)
            self.assertEqual(copy.text_snapshot["options"][0]["text"], "Tranché")

    def test_legacy_stays_legacy_and_amounts_add_up(self) -> None:
        children = self.split()
        lines = OrderLine.objects.filter(order__in=children)
        legacy = lines.exclude(text_snapshot_status=SNAPSHOT_RECORDED)
        self.assertEqual(legacy.count(), 2)
        self.assertTrue(all(line.text_snapshot_status == SNAPSHOT_LEGACY_NL for line in legacy))
        self.assertEqual(sum(line.quantity for line in lines), 6)
        self.assertEqual(sum(line.total_price for line in lines), Decimal("26.00"))

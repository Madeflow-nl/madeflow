"""Tests for the fix_woo_import_data management command."""

from __future__ import annotations

from decimal import Decimal

from django.core.management import call_command
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from products.models import Product


class FixWooImportDataTests(MadeFlowTestCase):
    """Tests for the fix_woo_import_data management command."""

    def setUp(self) -> None:
        super().setUp()

        # Actief product dat de bakker zelf heeft aangemaakt
        self.active_product = Product.objects.create(
            tenant=self.tenant,
            name="Zondagsbrood",
            sku="SKU-0019",
            is_active=True,
            is_archived=False,
            vat_category=self.vat_laag,
        )
        # Archived product uit een eerdere buggy import (zelfde naam)
        self.archived_product = Product.objects.create(
            tenant=self.tenant,
            name="Zondagsbrood",
            sku="0001",
            is_active=False,
            is_archived=True,
        )

        # Woo-imported order met OrderLine die naar archived wijst +
        # tax_rate als percentage (~9.0) opgeslagen
        self.imported_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="WOO-1001",
            import_reference="woo:1001",
            status="completed",
            order_date=timezone.now(),
            total=Decimal("8.26"),
            total_tax=Decimal("0.74"),
        )
        self.imported_line = OrderLine.objects.create(
            order=self.imported_order,
            product=self.archived_product,
            quantity=2,
            unit_price=Decimal("4.13"),
            total_price=Decimal("8.26"),
            total_tax=Decimal("0.74"),
            tax_rate=Decimal("8.9588"),  # buggy percentage waarde
        )

        # Eigen order met correct tax_rate — moet NIET aangeraakt worden
        self.own_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="2001",
            status="completed",
            order_date=timezone.now(),
            total=Decimal("4.13"),
            total_tax=Decimal("0.37"),
        )
        self.own_line = OrderLine.objects.create(
            order=self.own_order,
            product=self.active_product,
            quantity=1,
            unit_price=Decimal("4.13"),
            total_price=Decimal("4.13"),
            total_tax=Decimal("0.37"),
            tax_rate=Decimal("0.0900"),
        )

    def _run(self, apply: bool = False) -> None:
        call_command(
            "fix_woo_import_data",
            tenant=self.tenant.slug,
            apply=apply,
            verbosity=0,
        )

    def test_dry_run_makes_no_changes(self) -> None:
        """Dry-run rapporteert maar wijzigt niets aan de database."""
        self._run(apply=False)

        self.imported_line.refresh_from_db()
        # Nog steeds op archived product en buggy tax_rate
        self.assertEqual(self.imported_line.product_id, self.archived_product.pk)
        self.assertEqual(self.imported_line.tax_rate, Decimal("8.9588"))

    def test_apply_moves_imported_line_to_active_product(self) -> None:
        """--apply verplaatst imported OrderLine van archived naar actief product."""
        self._run(apply=True)

        self.imported_line.refresh_from_db()
        self.assertEqual(self.imported_line.product_id, self.active_product.pk)

    def test_apply_normalizes_tax_rate_from_vat_category(self) -> None:
        """--apply zet buggy tax_rate terug naar decimal via product.vat_category.rate."""
        self._run(apply=True)

        self.imported_line.refresh_from_db()
        # Na remap wijst line naar active_product met vat_laag (0.0900)
        self.assertEqual(self.imported_line.tax_rate, Decimal("0.0900"))

    def test_apply_does_not_touch_own_orders(self) -> None:
        """Eigen orders (zonder woo: import_reference) blijven onaangeroerd."""
        self._run(apply=True)

        self.own_line.refresh_from_db()
        self.assertEqual(self.own_line.tax_rate, Decimal("0.0900"))
        self.assertEqual(self.own_line.product_id, self.active_product.pk)

    def test_archived_product_is_not_deleted(self) -> None:
        """Archived Products blijven bestaan na migratie (andere FKs kunnen nog refereren)."""
        self._run(apply=True)

        self.assertTrue(Product.objects.filter(pk=self.archived_product.pk).exists())

    def test_idempotent_second_run_does_nothing(self) -> None:
        """Tweede run van --apply verandert niks extra."""
        self._run(apply=True)
        self.imported_line.refresh_from_db()
        first_run_rate = self.imported_line.tax_rate
        first_run_product = self.imported_line.product_id

        self._run(apply=True)
        self.imported_line.refresh_from_db()
        self.assertEqual(self.imported_line.tax_rate, first_run_rate)
        self.assertEqual(self.imported_line.product_id, first_run_product)

    def test_fallback_division_when_no_vat_category(self) -> None:
        """Als product geen vat_category heeft, valt tax_rate terug op oude / 100."""
        # Maak een tweede archived product zonder actieve twin en zonder vat_category
        orphan_archived = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="0002",
            is_active=False,
            is_archived=True,
        )
        orphan_order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="WOO-1002",
            import_reference="woo:1002",
            status="completed",
            order_date=timezone.now(),
            total=Decimal("6.00"),
            total_tax=Decimal("0.54"),
        )
        orphan_line = OrderLine.objects.create(
            order=orphan_order,
            product=orphan_archived,
            quantity=3,
            unit_price=Decimal("2.00"),
            total_price=Decimal("6.00"),
            total_tax=Decimal("0.54"),
            tax_rate=Decimal("9.0000"),
        )

        self._run(apply=True)

        orphan_line.refresh_from_db()
        # 9.0000 / 100 = 0.0900
        self.assertEqual(orphan_line.tax_rate, Decimal("0.0900"))
        # Geen actieve twin, dus product blijft archived
        self.assertEqual(orphan_line.product_id, orphan_archived.pk)

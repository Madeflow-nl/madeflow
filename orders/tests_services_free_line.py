"""Tests voor de vrije-regel-service (COMMIT_5): server-tarief, fail-closed,
ledger-snapshot, audit, en order-totaal == factuur.

De testnamen spreken de regel uit (schrijfnormen service-functies).
"""

from __future__ import annotations

from decimal import Decimal

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import FreeLinePreset, Order
from orders.services.free_line import create_free_line, resolve_free_line
from orders.services.order_create import OrderLineInput, create_order
from products.models import Product


class ResolveFreeLineTests(TwoTenantTestCase):
    """resolve_free_line: tarief server-side, fail-closed, prijs via het product-rekenpad."""

    def setUp(self) -> None:
        super().setUp()
        self.preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Diversen 9%",
            vat_category=self.vat_laag,
            ledger_category="8001",
        )

    def test_incl_amount_splits_btw_so_total_equals_entered(self) -> None:
        fields = resolve_free_line(
            tenant=self.tenant, free_amount=Decimal("2.50"), incl_vat=True, preset_id=self.preset.pk
        )
        self.assertEqual(fields.total_price + fields.total_tax, Decimal("2.50"))
        self.assertEqual(fields.tax_rate, Decimal("0.09"))
        self.assertEqual(fields.unit_price_incl, Decimal("2.50"))

    def test_quantity_multiplies_per_stuk_amount(self) -> None:
        """4x EUR 2,50 (incl) -> regeltotaal EUR 10,00; incl-snapshot blijft per stuk."""
        fields = resolve_free_line(
            tenant=self.tenant,
            free_amount=Decimal("2.50"),
            incl_vat=True,
            quantity=4,
            preset_id=self.preset.pk,
        )
        self.assertEqual(fields.total_price + fields.total_tax, Decimal("10.00"))
        self.assertEqual(fields.unit_price_incl, Decimal("2.50"))

    def test_quantity_below_one_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            resolve_free_line(
                tenant=self.tenant,
                free_amount=Decimal("2.50"),
                incl_vat=True,
                quantity=0,
                preset_id=self.preset.pk,
            )

    def test_excl_amount_adds_btw_and_leaves_incl_snapshot_null(self) -> None:
        fields = resolve_free_line(
            tenant=self.tenant,
            free_amount=Decimal("2.29"),
            incl_vat=False,
            preset_id=self.preset.pk,
        )
        self.assertEqual(fields.total_price, Decimal("2.29"))
        self.assertEqual(fields.total_tax, Decimal("0.21"))
        self.assertIsNone(fields.unit_price_incl)

    def test_ledger_category_snapshot_comes_from_preset(self) -> None:
        fields = resolve_free_line(
            tenant=self.tenant, free_amount=Decimal("5.00"), incl_vat=True, preset_id=self.preset.pk
        )
        self.assertEqual(fields.ledger_category, "8001")

    def test_description_falls_back_to_preset_name(self) -> None:
        fields = resolve_free_line(
            tenant=self.tenant, free_amount=Decimal("5.00"), incl_vat=True, preset_id=self.preset.pk
        )
        self.assertEqual(fields.line_description, "Diversen 9%")

    def test_overig_uses_vat_category_rate_and_default_ledger(self) -> None:
        """'Overig' (geen preset): tarief uit de VatCategory, grootboek = None (read-side default)."""
        fields = resolve_free_line(
            tenant=self.tenant,
            free_amount=Decimal("3.00"),
            incl_vat=True,
            vat_category_id=self.vat_laag.pk,
        )
        self.assertEqual(fields.tax_rate, Decimal("0.09"))
        self.assertIsNone(fields.ledger_category)
        self.assertEqual(fields.line_description, "Diversen 9%")

    def test_unknown_preset_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            resolve_free_line(
                tenant=self.tenant, free_amount=Decimal("2.50"), incl_vat=True, preset_id=999999
            )

    def test_inactive_preset_is_rejected(self) -> None:
        self.preset.is_active = False
        self.preset.save(update_fields=["is_active"])
        with self.assertRaises(ValueError):
            resolve_free_line(
                tenant=self.tenant,
                free_amount=Decimal("2.50"),
                incl_vat=True,
                preset_id=self.preset.pk,
            )

    def test_vat_category_of_other_tenant_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            resolve_free_line(
                tenant=self.tenant,
                free_amount=Decimal("2.50"),
                incl_vat=True,
                vat_category_id=self.other_vat_laag.pk,
            )

    def test_zero_amount_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            resolve_free_line(
                tenant=self.tenant,
                free_amount=Decimal("0.00"),
                incl_vat=True,
                preset_id=self.preset.pk,
            )

    def test_negative_amount_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            resolve_free_line(
                tenant=self.tenant,
                free_amount=Decimal("-1.00"),
                incl_vat=True,
                preset_id=self.preset.pk,
            )

    def test_amount_over_cap_is_rejected_when_cap_given(self) -> None:
        """Kassa-plafond: bedrag boven de cap wordt geweigerd."""
        with self.assertRaises(ValueError):
            resolve_free_line(
                tenant=self.tenant,
                free_amount=Decimal("50.00"),
                incl_vat=True,
                preset_id=self.preset.pk,
                amount_cap=Decimal("10.00"),
            )

    def test_no_cap_means_unbounded_backoffice(self) -> None:
        """Backoffice (geen plafond): een groot bedrag is toegestaan."""
        fields = resolve_free_line(
            tenant=self.tenant,
            free_amount=Decimal("9999.00"),
            incl_vat=True,
            preset_id=self.preset.pk,
            amount_cap=None,
        )
        self.assertEqual(fields.total_price + fields.total_tax, Decimal("9999.00"))


class CreateFreeLineViaOrderCreateTests(TwoTenantTestCase):
    """create_order met een vrije regel: product-loze OrderLine, audit, totaal == regels."""

    def setUp(self) -> None:
        super().setUp()
        self.preset = FreeLinePreset.objects.create(
            tenant=self.tenant,
            name="Statiegeld",
            vat_category=self.vat_laag,
            ledger_category="8001",
        )
        self.product = Product.objects.create(
            name="Brood", tenant=self.tenant, vat_category=self.vat_laag
        )

    def _create_with_free_line(self) -> Order:
        order, _ = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(free_amount=Decimal("2.50"), incl_vat=True, preset_id=self.preset.pk)
            ],
            fulfilment_type="counter",
            payment_method="cod",
            tenant=self.tenant,
            price_category_slug="retail",
            actor=self.user,
        )
        return order

    def test_free_line_order_total_equals_line_incl(self) -> None:
        order = self._create_with_free_line()
        line = order.lines.get()
        self.assertIsNone(line.product)
        self.assertEqual(line.line_description, "Statiegeld")
        self.assertEqual(line.line_total_incl_vat, Decimal("2.50"))
        self.assertEqual(order.total_incl_vat, Decimal("2.50"))

    def test_free_line_logs_activity(self) -> None:
        self._create_with_free_line()
        self.assertTrue(
            ActivityLog.objects.filter(tenant=self.tenant, action="free_line_sold").exists()
        )

    def test_line_with_both_product_and_free_amount_is_rejected(self) -> None:
        """XOR: een regel met zowel product_id als free_amount wordt geweigerd."""
        with self.assertRaises(ValueError):
            create_order(
                customer=self.customer,
                lines=[
                    OrderLineInput(
                        product_id=self.product.pk,
                        quantity=1,
                        free_amount=Decimal("2.50"),
                        preset_id=self.preset.pk,
                    )
                ],
                fulfilment_type="counter",
                payment_method="cod",
                tenant=self.tenant,
                price_category_slug="retail",
            )

    def test_create_free_line_directly_sets_product_none_and_snapshot(self) -> None:
        """create_free_line maakt direct een product-loze regel met de snapshots."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date="2026-06-15",
            total=Decimal("0.00"),
        )
        line = create_free_line(
            order,
            OrderLineInput(free_amount=Decimal("2.50"), incl_vat=True, preset_id=self.preset.pk),
            actor=self.user,
        )
        self.assertIsNone(line.product)
        self.assertEqual(line.line_description, "Statiegeld")
        self.assertEqual(line.ledger_category, "8001")
        self.assertEqual(line.line_total_incl_vat, Decimal("2.50"))

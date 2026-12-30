"""
Tests for OrderEditService — add_order_line pricing, VAT, and category awareness.

Verifies that add_order_line:
- Uses the order's customer price_category (not hardcoded retail)
- Calculates VAT from product.vat_category.rate
- Falls back to default category when customer has no category
- Blocks edits on non-editable statuses
- Supports price_override
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_edit import OrderEditService
from products.models import PriceCategory, Product, ProductPrice


class AddOrderLinePriceTests(MadeFlowTestCase):
    """Tests for add_order_line — category-aware pricing with VAT."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            name="Winkel",
            type="shop",
            is_active=True,
            tenant=self.tenant,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,  # 9% BTW
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,  # retail
            price=Decimal("3.50"),
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

    def test_add_order_line_uses_customer_category_price(self) -> None:
        """add_order_line uses order.customer.price_category for pricing."""
        service = OrderEditService()
        result = service.add_order_line(
            order=self.order,
            product_id=self.product.id,
            quantity=2,
        )
        self.assertTrue(result["success"])
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.unit_price, Decimal("3.50"))
        # B2C: unit_incl = round(3.50 * 1.09) = 3.82, total_incl = 7.64
        # total_excl = 7.64 - 0.63 = 7.01
        self.assertEqual(line.total_price, Decimal("7.01"))

    def test_add_order_line_applies_customer_discount(self) -> None:
        """add_order_line kort de basisprijs met de persoonlijke klantkorting."""
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount

        user = User.objects.create(username="edit-disc@klant.nl", email="edit-disc@klant.nl")
        CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            discount_percentage=Decimal("10"),
        )
        service = OrderEditService()
        result = service.add_order_line(order=self.order, product_id=self.product.id, quantity=1)
        line = OrderLine.objects.get(id=result["line"]["id"])
        # 3.50 - 10% = 3.15 bevroren in unit_price
        self.assertEqual(line.unit_price, Decimal("3.15"))

    def test_add_order_line_no_account_keeps_full_price(self) -> None:
        """Klant zonder account: geen crash (account_for_customer=None), vol tarief."""
        service = OrderEditService()
        result = service.add_order_line(order=self.order, product_id=self.product.id, quantity=1)
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.unit_price, Decimal("3.50"))

    def test_discount_does_not_leak_from_another_tenant(self) -> None:
        """Korting van een account in tenant B raakt een order in tenant A niet."""
        from django.contrib.auth.models import User

        from accounts.models import CustomerAccount
        from core.models import Tenant
        from customers.models import Customer

        other = Tenant.objects.create(name="Andere", slug="andere-edit-disc")
        PriceCategory.objects.get_or_create(
            tenant=other,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )
        b_user = User.objects.create(username="b-edit@klant.nl", email="b-edit@klant.nl")
        b_customer = Customer.objects.create(tenant=other, name="B", email="b-edit@klant.nl")
        CustomerAccount.objects.create(
            user=b_user, customer=b_customer, tenant=other, discount_percentage=Decimal("50")
        )
        # self.order hoort bij self.customer (tenant A, geen account): vol tarief.
        service = OrderEditService()
        result = service.add_order_line(order=self.order, product_id=self.product.id, quantity=1)
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.unit_price, Decimal("3.50"))

    def test_add_order_line_calculates_vat(self) -> None:
        """add_order_line must calculate VAT from product.vat_category.rate."""
        service = OrderEditService()
        result = service.add_order_line(
            order=self.order,
            product_id=self.product.id,
            quantity=1,
        )
        line = OrderLine.objects.get(id=result["line"]["id"])
        # 3.50 * 0.09 = 0.315 → 0.32 (rounded)
        self.assertEqual(line.tax_rate, Decimal("0.0900"))
        self.assertEqual(line.total_tax, Decimal("0.32"))

    def test_add_order_line_vat_in_order_total(self) -> None:
        """After adding a line, order total must include VAT."""
        service = OrderEditService()
        service.add_order_line(
            order=self.order,
            product_id=self.product.id,
            quantity=1,
        )
        self.order.refresh_from_db()
        # total = 3.50 + 0.32 = 3.82
        self.assertEqual(self.order.total, Decimal("3.82"))
        self.assertEqual(self.order.total_tax, Decimal("0.32"))

    def test_add_order_line_fallback_when_no_price(self) -> None:
        """When product has no ProductPrice for category, fall back to 0.00."""
        ProductPrice.objects.filter(product=self.product).delete()
        service = OrderEditService()
        result = service.add_order_line(
            order=self.order,
            product_id=self.product.id,
            quantity=1,
        )
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.unit_price, Decimal("0.00"))
        self.assertEqual(line.total_price, Decimal("0.00"))
        self.assertEqual(line.total_tax, Decimal("0.00"))

    def test_add_order_line_uses_local_price(self) -> None:
        """add_order_line uses local ProductPrice, no external API calls."""
        service = OrderEditService()
        result = service.add_order_line(
            order=self.order,
            product_id=self.product.id,
            quantity=1,
        )
        self.assertTrue(result["success"])

    def test_add_order_line_price_override(self) -> None:
        """price_override bypasses category lookup."""
        service = OrderEditService()
        result = service.add_order_line(
            order=self.order,
            product_id=self.product.id,
            quantity=1,
            price_override=Decimal("5.00"),
        )
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.unit_price, Decimal("5.00"))
        # VAT still calculated: 5.00 * 0.09 = 0.45
        self.assertEqual(line.total_tax, Decimal("0.45"))

    def test_add_order_line_status_guard(self) -> None:
        """Cannot add products to completed/cancelled/refunded orders."""
        for status in ("completed", "cancelled", "refunded"):
            self.order.status = status
            self.order.save(update_fields=["status"])

            service = OrderEditService()
            with self.assertRaises(ValueError, msg=f"Should block status={status}"):
                service.add_order_line(
                    order=self.order,
                    product_id=self.product.id,
                    quantity=1,
                )


class AddOrderLineHorecaCategoryTests(MadeFlowTestCase):
    """Test that a non-retail customer gets the correct category price."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        # Horeca category: 15% korting op retail
        self.horeca_category = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            is_active=True,
            source_category=self.price_category,
            discount_percentage=Decimal("15.00"),
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        # Retail prijs: €10.00
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("10.00"),
        )
        # Horeca prijs: €8.50 (direct set, niet via derived)
        ProductPrice.objects.create(
            product=self.product,
            category=self.horeca_category,
            price=Decimal("8.50"),
        )
        # Klant met horeca-categorie
        self.customer.price_category = self.horeca_category
        self.customer.save(update_fields=["price_category"])

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

    def test_horeca_customer_gets_horeca_price(self) -> None:
        """Horeca customer must get €8.50, not retail €10.00."""
        service = OrderEditService()
        result = service.add_order_line(
            order=self.order,
            product_id=self.product.id,
            quantity=1,
        )
        line = OrderLine.objects.get(id=result["line"]["id"])
        self.assertEqual(line.unit_price, Decimal("8.50"))
        # B2C: unit_incl = round(8.50 * 1.09) = 9.27
        # tax = round(9.27 * 0.09 / 1.09) = 0.77
        self.assertEqual(line.total_tax, Decimal("0.77"))


class CanEditGuardrailTests(MadeFlowTestCase):
    """`OrderEditService.can_edit()` plus `OrderEditNotAllowed` guardrail."""

    def setUp(self) -> None:
        super().setUp()
        from datetime import time

        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        # Standaard tenant-config: cutoff 18:00, 1 dag van tevoren
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])

    def _make_order(self, *, pickup_offset_days: int, status: str = "processing") -> Order:
        from datetime import timedelta

        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate() + timedelta(days=pickup_offset_days),
            pickup_location=self.location,
            status=status,
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )

    def test_can_edit_returns_true_when_editable_and_within_cutoff(self) -> None:
        """Pickup ver in toekomst + status processing = mag bewerken."""
        from datetime import datetime

        order = self._make_order(pickup_offset_days=30)
        now = datetime(2026, 5, 15, 10, 0)
        self.assertTrue(OrderEditService.can_edit(order, now))

    def test_can_edit_returns_false_when_status_non_editable(self) -> None:
        """Status delivered = mag niet bewerken, ook als pickup nog ver weg is."""
        from datetime import datetime

        order = self._make_order(pickup_offset_days=30, status="delivered")
        now = datetime(2026, 5, 15, 10, 0)
        self.assertFalse(OrderEditService.can_edit(order, now))

    def test_can_edit_returns_false_when_cutoff_passed(self) -> None:
        """Pickup morgen + nu na 18:00 = cutoff verstreken."""
        from datetime import datetime, timedelta

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate() + timedelta(days=1),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        now = datetime(
            timezone.localdate().year, timezone.localdate().month, timezone.localdate().day, 20, 0
        )
        self.assertFalse(OrderEditService.can_edit(order, now))

    def test_add_order_line_succeeds_when_cutoff_passed_backoffice_exempt(self) -> None:
        """Balie-pad is cutoff-exempt: add_order_line lukt ook na cutoff.

        De cutoff is een rem op klant-self-service; baliepersoneel mag aan de
        balie nog toevoegen. Het cutoff-guardrail zelf blijft intact voor de
        `can_edit`-paden: update_pickup_date blokkeert hieronder nog wel.
        """
        from datetime import time as dtime
        from datetime import timedelta

        from orders.services.order_edit import OrderEditNotAllowed, update_pickup_date

        # Zet pickup-datum op vandaag + cutoff op 00:01 zodat we NU al voorbij zijn
        self.tenant.cutoff_time = dtime(0, 1)
        self.tenant.order_cutoff_days = 1
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate(),  # vandaag = al verstreken
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        service = OrderEditService()
        # Balie-pad: GEEN exception meer op cutoff, de regel wordt toegevoegd.
        result = service.add_order_line(order=order, product_id=self.product.id, quantity=1)
        self.assertTrue(result["success"])

        # Vangnet: de cutoff-guardrail zelf is intact. Het `can_edit`-pad
        # (datum-wijziging) blijft wel hard blokkeren na cutoff.
        with self.assertRaises(OrderEditNotAllowed):
            update_pickup_date(order, timezone.localdate() + timedelta(days=1), tenant=self.tenant)


class UpdateOrderLinesVatTests(MadeFlowTestCase):
    """update_order_lines: btw canoniek uit de incl-prijs, ordertotaal per tarief."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-EDIT",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,  # retail/B2C
            pickup_date=timezone.localdate(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.00"),
            unit_price_incl=Decimal("3.27"),
            total_price=Decimal("3.00"),
            total_tax=Decimal("0.27"),
            tax_rate=Decimal("0.09"),
        )

    def test_edit_uses_canonical_vat_not_ratio(self) -> None:
        """Prijs naar 5,45 incl x 2 = 10,90: btw = 10,90 * 9/109 = 0,90, totaal per tarief 10,90."""
        service = OrderEditService()
        service.update_order_lines(
            self.order,
            [{"line_id": self.line.id, "quantity": 2, "price": Decimal("5.45")}],
        )
        self.line.refresh_from_db()
        self.order.refresh_from_db()
        self.assertEqual(self.line.total_tax, Decimal("0.90"))
        self.assertEqual(self.line.total_price, Decimal("10.00"))
        self.assertEqual(self.order.total, Decimal("10.90"))
        self.assertEqual(self.order.total_tax, Decimal("0.90"))

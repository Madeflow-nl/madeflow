"""Service-unit tests voor apply_custom_text (fail-closed vangnet).

COMMIT_5 van PLAN_TEKST_OP_PRODUCT. Strikte regel: lege of None tekst geeft
geen fee en geen opslag. Tekst op product zonder `allows_custom_text=True`
raised `CustomTextPricingError`. Snapshot-patroon: fee op moment van
toepassing wordt vastgelegd; latere wijzigingen aan Product raken
bestaande OrderLines niet.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from orders.services.custom_text_pricing import (
    CustomTextPricingError,
    apply_custom_text,
)
from products.models import Product


class ApplyCustomTextServiceTests(MadeFlowTestCase):
    """Unit tests voor `orders.services.custom_text_pricing.apply_custom_text`."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Chocoladetaart",
            tenant=self.tenant,
            allows_custom_text=True,
            custom_text_fee=Decimal("2.50"),
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("0.00"),
        )
        self.line = OrderLine(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("24.50"),
            total_price=Decimal("24.50"),
        )

    def test_non_empty_text_snapshots_fee(self) -> None:
        """Tekst wordt opgeslagen, fee wordt gesnapshot."""
        apply_custom_text(self.line, self.product, "Voor opa")
        self.assertEqual(self.line.custom_text, "Voor opa")
        self.assertEqual(self.line.custom_text_fee, Decimal("2.50"))

    def test_text_trimmed_before_save(self) -> None:
        """Whitespace rondom tekst wordt afgekapt."""
        apply_custom_text(self.line, self.product, "  Voor opa  ")
        self.assertEqual(self.line.custom_text, "Voor opa")

    def test_empty_text_no_fee(self) -> None:
        """Lege string = geen tekst opgeslagen, fee=0."""
        apply_custom_text(self.line, self.product, "")
        self.assertIsNone(self.line.custom_text)
        self.assertEqual(self.line.custom_text_fee, Decimal("0.00"))

    def test_whitespace_only_text_no_fee(self) -> None:
        """Alleen-spaties = geen tekst opgeslagen (strikte regel)."""
        apply_custom_text(self.line, self.product, "   ")
        self.assertIsNone(self.line.custom_text)
        self.assertEqual(self.line.custom_text_fee, Decimal("0.00"))

    def test_none_text_no_fee(self) -> None:
        """None = geen tekst, fee=0."""
        apply_custom_text(self.line, self.product, None)
        self.assertIsNone(self.line.custom_text)
        self.assertEqual(self.line.custom_text_fee, Decimal("0.00"))

    def test_text_on_product_without_allows_raises(self) -> None:
        """Tekst op product zonder allows = CustomTextPricingError (fail-closed)."""
        self.product.allows_custom_text = False
        self.product.save()
        with self.assertRaises(CustomTextPricingError):
            apply_custom_text(self.line, self.product, "Voor opa")

    def test_empty_text_on_product_without_allows_no_error(self) -> None:
        """Lege tekst op product zonder allows = OK (geen overtreding)."""
        self.product.allows_custom_text = False
        self.product.save()
        apply_custom_text(self.line, self.product, "")  # geen exception
        self.assertIsNone(self.line.custom_text)

    def test_fee_snapshot_not_live(self) -> None:
        """Fee wordt gesnapshot: latere wijziging op Product raakt OrderLine niet."""
        apply_custom_text(self.line, self.product, "Sarah")
        self.line.save()
        # Verhoog fee op Product na creatie.
        self.product.custom_text_fee = Decimal("5.00")
        self.product.save()
        # Bestaande OrderLine houdt oude snapshot.
        self.line.refresh_from_db()
        self.assertEqual(self.line.custom_text_fee, Decimal("2.50"))

    def test_no_fee_on_product_zero_fee(self) -> None:
        """Product met allows maar custom_text_fee=None = 0 fee."""
        self.product.custom_text_fee = None
        self.product.save()
        apply_custom_text(self.line, self.product, "Sarah")
        self.assertEqual(self.line.custom_text_fee, Decimal("0.00"))

    def test_text_over_cap_raises(self) -> None:
        """Tekst langer dan de effectieve cap = CustomTextPricingError (fail-closed)."""
        # Tenant-default = 30; geen product-override -> cap is 30.
        over = "x" * 31
        with self.assertRaises(CustomTextPricingError):
            apply_custom_text(self.line, self.product, over)

    def test_text_exactly_at_cap_ok(self) -> None:
        """Tekst precies op de cap (30) wordt opgeslagen, geen error."""
        at_cap = "x" * 30
        apply_custom_text(self.line, self.product, at_cap)
        self.assertEqual(self.line.custom_text, at_cap)
        self.assertEqual(self.line.custom_text_fee, Decimal("2.50"))

    def test_cap_follows_product_override(self) -> None:
        """Per-product-override wint van de tenant-default voor de cap."""
        self.product.custom_text_max_chars = 5
        self.product.save()
        # 6 tekens > override 5 -> error, ook al is de tenant-default 30.
        with self.assertRaises(CustomTextPricingError):
            apply_custom_text(self.line, self.product, "x" * 6)
        # 5 tekens = precies op de override -> ok.
        apply_custom_text(self.line, self.product, "x" * 5)
        self.assertEqual(self.line.custom_text, "x" * 5)

    def test_cap_follows_tenant_default(self) -> None:
        """Zonder product-override volgt de cap de (gewijzigde) tenant-default."""
        self.tenant.default_custom_text_max_chars = 10
        self.tenant.save()
        self.product.custom_text_max_chars = None  # geen override -> tenant-default
        self.product.save()
        with self.assertRaises(CustomTextPricingError):
            apply_custom_text(self.line, self.product, "x" * 11)
        apply_custom_text(self.line, self.product, "x" * 10)  # precies op tenant-cap
        self.assertEqual(self.line.custom_text, "x" * 10)

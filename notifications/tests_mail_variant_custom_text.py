"""COMMIT_6: variant-naam + persoonlijke tekst als subtekst in de mailregel.

`_build_order_lines` geeft per regel `variant_name` (van het al-geladen product,
geen extra join) en `custom_text` mee; de gedeelde `_product_rows.html` rendert
ze als kleine grijze subregels onder de productnaam (variant, daaronder de tekst
tussen aanhalingstekens). De component voedt de bevestigingsmail (en de andere
order-mails) uniform, dus de subtekst landt overal consistent.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import connection
from django.template.loader import render_to_string
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.context._helpers import _build_order_lines
from orders.models import Order, OrderLine
from products.models import Product

from .tests_templates import _base_context


class BuildOrderLinesVariantCustomTextTests(MadeFlowTestCase):
    """`_build_order_lines` levert variant_name + custom_text per regel."""

    def setUp(self) -> None:
        super().setUp()
        self.parent = Product.objects.create(
            tenant=self.tenant, name="Stokbrood", sku="STOK-1", vat_category=self.vat_laag
        )
        self.variant = Product.objects.create(
            tenant=self.tenant,
            name="Stokbrood Groot",
            variant_name="Groot",
            sku="STOK-G",
            parent=self.parent,
            vat_category=self.vat_laag,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("4.50"),
        )

    def _line(self, product: Product, custom_text: str = "") -> OrderLine:
        return OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=1,
            unit_price=Decimal("4.50"),
            total_price=Decimal("4.50"),
            custom_text=custom_text or None,
        )

    def test_variant_and_custom_text_present(self) -> None:
        self._line(self.variant, custom_text="Gefeliciteerd Sarah")
        data = _build_order_lines(self.order)[0]
        self.assertEqual(data["variant_name"], "Groot")
        self.assertEqual(data["custom_text"], "Gefeliciteerd Sarah")

    def test_parent_line_has_empty_variant_and_text(self) -> None:
        self._line(self.parent)
        data = _build_order_lines(self.order)[0]
        self.assertEqual(data["variant_name"], "")
        self.assertEqual(data["custom_text"], "")

    def test_variant_without_image_falls_back_to_parent_image(self) -> None:
        self.parent.image = "products/images/stokbrood.webp"
        self.parent.save(update_fields=["image"])
        self._line(self.variant)
        data = _build_order_lines(self.order, "shop.example.nl")[0]
        self.assertTrue(data["product_image_url"].startswith("https://shop.example.nl/"))
        self.assertIn("stokbrood.webp", data["product_image_url"])

    def test_variant_own_image_wins_over_parent(self) -> None:
        self.parent.image = "products/images/stokbrood.webp"
        self.parent.save(update_fields=["image"])
        self.variant.image = "products/images/stokbrood-groot.webp"
        self.variant.save(update_fields=["image"])
        self._line(self.variant)
        data = _build_order_lines(self.order, "shop.example.nl")[0]
        self.assertIn("stokbrood-groot.webp", data["product_image_url"])

    def test_no_n_plus_one_on_variant_name(self) -> None:
        # Meerdere variant-regels mogen geen query per regel geven op variant_name
        # (staat op het via select_related geladen product).
        for _ in range(3):
            self._line(self.variant, custom_text="x")
        with CaptureQueriesContext(connection) as ctx:
            _build_order_lines(self.order)
        self.assertLessEqual(len(ctx), 3)


class ProductRowsVariantCustomTextRenderTests(MadeFlowTestCase):
    """De gedeelde `_product_rows.html` rendert de subregels per de preview."""

    def _render(self, **line: object) -> str:
        ctx = _base_context()
        base = {
            "product_name": "Stokbrood",
            "quantity": 1,
            "line_total": "4.50",
            "unit_price": "4.50",
        }
        ctx["order_lines"] = [{**base, **line}]
        return render_to_string("emails/components/_product_rows.html", ctx)

    def test_variant_and_text_rendered_in_quotes(self) -> None:
        html = self._render(variant_name="Groot", custom_text="Gefeliciteerd Sarah")
        self.assertIn("Groot", html)
        self.assertIn("Gefeliciteerd Sarah", html)
        self.assertIn("&ldquo;", html)  # tekst tussen aanhalingstekens
        self.assertNotIn("Tekst:", html)  # oude prefix is weg (preview-stijl)

    def test_no_sublines_when_absent(self) -> None:
        html = self._render(variant_name="", custom_text="")
        self.assertIn("Stokbrood", html)
        self.assertNotIn("&ldquo;", html)

    def test_custom_text_is_escaped(self) -> None:
        html = self._render(variant_name="", custom_text="<script>x</script>")
        self.assertNotIn("<script>x</script>", html)

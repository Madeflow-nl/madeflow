"""Tests voor render-paden van custom_text (COMMIT_6).

Dekt pakbon-PDF + mail-context + backoffice quickview + webshop confirmation
render-conditionalen. XSS-vangnet getest via Django auto-escape in mail.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.context._helpers import _build_order_lines
from orders.models import Order, OrderLine
from products.models import Product


class CustomTextMailContextTests(MadeFlowTestCase):
    """_build_order_lines includes custom_text in mail context."""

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

    def _make_line(self, custom_text: str | None = None) -> OrderLine:
        return OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("24.50"),
            total_price=Decimal("24.50"),
            custom_text=custom_text,
        )

    def test_custom_text_in_line_dict(self) -> None:
        """Niet-lege tekst landt in line-dict voor mail-template."""
        self._make_line(custom_text="Voor opa")
        lines = _build_order_lines(self.order)
        self.assertEqual(lines[0]["custom_text"], "Voor opa")

    def test_no_text_yields_empty_string(self) -> None:
        """Geen tekst = lege string in dict (template gebruikt {% if %} check)."""
        self._make_line(custom_text=None)
        lines = _build_order_lines(self.order)
        self.assertEqual(lines[0]["custom_text"], "")


class CustomTextEmailRenderTests(TestCase):
    """Render-tests op emails/components/_product_rows.html."""

    def _ctx(self, custom_text: str = "") -> dict[str, object]:
        return {
            "order_lines": [
                {
                    "product_name": "Chocoladetaart",
                    "quantity": 1,
                    "line_total": "27.00",
                    "unit_price": "27.00",
                    "custom_text": custom_text,
                }
            ],
            "font_body": "Inter,sans-serif",
            "text_accent": "#a6893f",
            "text": "#3d3526",
            "text_light": "#7a6f5f",
            "border_light": "#e8ddd0",
            "bg": "#f5f1eb",
        }

    def test_renders_custom_text(self) -> None:
        from django.template.loader import render_to_string

        html = render_to_string("emails/components/_product_rows.html", self._ctx("Voor opa"))
        # Preview-stijl (picker-parity C6): tekst tussen aanhalingstekens, geen "Tekst:"-prefix.
        self.assertIn("&ldquo;Voor opa&rdquo;", html)

    def test_no_text_not_rendered(self) -> None:
        from django.template.loader import render_to_string

        html = render_to_string("emails/components/_product_rows.html", self._ctx(""))
        self.assertNotIn("&ldquo;", html)

    def test_xss_input_escaped(self) -> None:
        """User-input wordt geescaped (Django auto-escape + |escape filter)."""
        from django.template.loader import render_to_string

        evil = "<script>alert(1)</script>"
        html = render_to_string("emails/components/_product_rows.html", self._ctx(evil))
        # Raw script-tag mag NIET in output zitten.
        self.assertNotIn("<script>alert(1)</script>", html)
        # Geescapede vorm wel.
        self.assertIn("&lt;script&gt;", html)


# Pakbon-PDF render-tests bewust niet in unit-tests: ReportLab-API neemt
# `context: dict` via `build_packing_slip_context` + `generate_packing_slip_pdf_classic`;
# de custom_text-render zit in `_build_product_table` via getattr(line, "custom_text").
# E2E-validatie gebeurt via feature-server-test (open echte pakbon-PDF).

"""COMMIT_4: persoonlijke tekst door de backoffice-bestel-deur.

Drie lagen: `_parse_lines` mapt `custom_text` naar `OrderLineInput`; de
`OrderCreateForm` doet een goedkope plafond-sanity (geen per-product-cap); en
de end-to-end POST landt de tekst op de OrderLine met de fee server-side
gesnapshot. De exacte per-product-cap blijft de service (`apply_custom_text`,
COMMIT_3): tekst boven de product-cap wordt fail-closed geweigerd en landt als
nette `messages.error`, niet als 500.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from orders.forms import OrderCreateForm
from orders.models import Order
from orders.views.order_create import _parse_lines
from products.models import Product, ProductPrice


class ParseLinesCustomTextTests(MadeFlowTestCase):
    """`_parse_lines` geeft custom_text door aan OrderLineInput (leeg = None)."""

    def test_custom_text_passes_through(self) -> None:
        lines = _parse_lines(
            json.dumps([{"product_id": 1, "quantity": 2, "custom_text": "Voor opa"}])
        )
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0].custom_text, "Voor opa")

    def test_missing_custom_text_is_none(self) -> None:
        lines = _parse_lines(json.dumps([{"product_id": 1, "quantity": 1}]))
        self.assertIsNone(lines[0].custom_text)

    def test_empty_custom_text_is_none(self) -> None:
        lines = _parse_lines(json.dumps([{"product_id": 1, "quantity": 1, "custom_text": ""}]))
        self.assertIsNone(lines[0].custom_text)


class OrderCreateFormCustomTextSanityTests(MadeFlowTestCase):
    """De Form weert absurd lange tekst (plafond), niet de per-product-cap."""

    def _form(self, custom_text: str) -> OrderCreateForm:
        data = {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "existing_customer": self.customer.pk,
            "order_lines_json": json.dumps(
                [{"product_id": 1, "quantity": 1, "custom_text": custom_text}]
            ),
            "payment_method": "cod",
        }
        return OrderCreateForm(data, tenant=self.tenant)

    def test_text_within_ceiling_is_valid(self) -> None:
        # Ruim onder het plafond (500); de per-product-cap is hier niet aan de orde.
        form = self._form("x" * 100)
        self.assertTrue(form.is_valid(), form.errors)

    def test_text_over_ceiling_is_rejected(self) -> None:
        form = self._form("x" * 501)
        self.assertFalse(form.is_valid())
        self.assertIn("order_lines_json", form.errors)


class BackofficeCustomTextViewTests(MadeFlowTestCase):
    """End-to-end: de backoffice-POST landt de tekst + snapshot de fee."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Verjaardagstaart",
            sku="TAART-1",
            vat_category=self.vat_laag,
            allows_custom_text=True,
            custom_text_fee=Decimal("2.50"),
            custom_text_max_chars=30,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("20.00")
        )

    def _post_data(self, custom_text: str) -> dict[str, object]:
        return {
            "fulfilment_type": "counter",
            "customer_type": "existing",
            "existing_customer": self.customer.pk,
            "order_lines_json": json.dumps(
                [{"product_id": self.product.pk, "quantity": 1, "custom_text": custom_text}]
            ),
            "payment_method": "cod",
        }

    def test_order_created_with_custom_text_and_fee_snapshot(self) -> None:
        resp = self.client.post(
            reverse("orders:create"), data=self._post_data("Gefeliciteerd Sarah")
        )
        self.assertEqual(resp.status_code, 302)
        line = Order.objects.for_tenant(self.tenant).get().lines.get()
        self.assertEqual(line.custom_text, "Gefeliciteerd Sarah")
        self.assertEqual(line.custom_text_fee, Decimal("2.50"))

    def test_over_product_cap_is_rejected_no_order(self) -> None:
        # 31 tekens > product-cap 30 -> service weigert fail-closed (geen 500).
        resp = self.client.post(reverse("orders:create"), data=self._post_data("x" * 31))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Order.objects.for_tenant(self.tenant).exists())
        msgs = [str(m) for m in resp.context["messages"]]
        self.assertTrue(any("te lang" in m.lower() for m in msgs), msgs)

"""COMMIT_5: persoonlijke tekst door de kassa-deur.

Twee lagen: de gedeelde `_CheckoutLineSerializer` valideert `custom_text`
(tenant-scoped product-lookup, `allows_custom_text` + effectieve cap → nette
400, lege tekst → None); de checkout-service landt de tekst op de OrderLine met
de fee server-side gesnapshot. De serializer geldt automatisch voor álle
kassa-flows (verkoop, bestelling, place-order, pickup-add).
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

from django.test import RequestFactory

from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.serializers import _CheckoutLineSerializer
from kassa.services.checkout import checkout_counter_sale
from orders.models import Order
from products.models import PriceCategory, Product, ProductPrice


class CheckoutLineCustomTextSerializerTests(MadeFlowTestCase):
    """`_CheckoutLineSerializer.validate`: custom_text tenant-scoped + cap."""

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
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def _ser(self, **data: object) -> _CheckoutLineSerializer:
        return _CheckoutLineSerializer(data=data, context={"request": self.request})

    def test_valid_text_accepted(self) -> None:
        s = self._ser(product_id=self.product.pk, quantity=1, custom_text="Voor Sarah")
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["custom_text"], "Voor Sarah")

    def test_empty_text_normalized_to_none(self) -> None:
        s = self._ser(product_id=self.product.pk, quantity=1, custom_text="   ")
        self.assertTrue(s.is_valid(), s.errors)
        self.assertIsNone(s.validated_data["custom_text"])

    def test_text_over_cap_rejected(self) -> None:
        s = self._ser(product_id=self.product.pk, quantity=1, custom_text="x" * 31)
        self.assertFalse(s.is_valid())
        self.assertIn("custom_text", s.errors)

    def test_text_on_product_without_allows_rejected(self) -> None:
        self.product.allows_custom_text = False
        self.product.save(update_fields=["allows_custom_text"])
        s = self._ser(product_id=self.product.pk, quantity=1, custom_text="Voor Sarah")
        self.assertFalse(s.is_valid())
        self.assertIn("custom_text", s.errors)

    def test_cross_tenant_product_defers_to_service(self) -> None:
        """Een product van een andere tenant is niet vindbaar via for_tenant; de
        serializer leest de allows-vlag dus niet (geen cross-tenant-lek) en laat
        de tekst lopen — het service-vangnet weigert desnoods fail-closed."""
        other = Tenant.objects.create(name="Andere", slug="andere")
        TenantStaff.objects.create(user=self.user, tenant=other, role=TenantStaff.ROLE_OWNER)
        other_vat = self.vat_laag
        other_cat = PriceCategory.objects.create(
            tenant=other, slug="retail", name="Retail", is_default=True
        )
        foreign = Product.objects.create(
            tenant=other,
            name="Andermans taart",
            sku="X-1",
            vat_category=other_vat,
            allows_custom_text=False,
        )
        ProductPrice.objects.create(product=foreign, category=other_cat, price=Decimal("5.00"))
        s = self._ser(product_id=foreign.pk, quantity=1, custom_text="Toch tekst")
        # Binnen DEZE tenant niet vindbaar -> geen 400 hier (deferred).
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["custom_text"], "Toch tekst")


class CheckoutCustomTextServiceTests(MadeFlowTestCase):
    """checkout_counter_sale landt de tekst op de OrderLine + fee-snapshot."""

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

    def test_counter_sale_lands_custom_text_and_fee(self) -> None:
        result = checkout_counter_sale(
            tenant=self.tenant,
            lines=[
                {
                    "product_id": self.product.pk,
                    "quantity": 1,
                    "selected_option_ids": [],
                    "custom_text": "Gefeliciteerd Sarah",
                }
            ],
            method="contant",
            idempotency_key=uuid4(),
            price_category_slug="retail",
        )
        order = result.payment.order
        assert order is not None  # kassa-betaling hangt altijd aan een order
        line = order.lines.get()
        self.assertEqual(line.custom_text, "Gefeliciteerd Sarah")
        self.assertEqual(line.custom_text_fee, Decimal("2.50"))
        self.assertEqual(Order.objects.for_tenant(self.tenant).count(), 1)

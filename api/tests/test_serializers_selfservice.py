"""Tests voor SelfServiceOrderSerializer (COMMIT_3, ophaalpunt-QR buitendeur).

Borgt de buitendeur-validatie (ADR-0002): geldige regels door, en geweigerd bij
kassa-only, cross-tenant, quantity < 1, lege lines en een ongeldig e-mailadres.
De prijs komt server-side - de client kan geen bedrag sturen.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from django.contrib.auth.models import AnonymousUser
from django.test import SimpleTestCase
from rest_framework.test import APIRequestFactory

from api.serializers.selfservice_order import (
    SelfServiceLineSerializer,
    SelfServiceOrderSerializer,
)
from core.test_base import TwoTenantTestCase
from products.models import Product, ProductCategory


class SelfServiceLineSerializerTests(SimpleTestCase):
    """Regel-niveau validatie (geen DB nodig: product-bestaan checkt de order-serializer)."""

    def test_geldige_regel(self) -> None:
        s = SelfServiceLineSerializer(
            data={"product_id": 1, "quantity": 3, "selected_option_ids": [7]}
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["quantity"], 3)

    def test_selected_option_ids_optioneel(self) -> None:
        s = SelfServiceLineSerializer(data={"product_id": 1, "quantity": 1})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["selected_option_ids"], [])

    def test_quantity_onder_een_geweigerd(self) -> None:
        s = SelfServiceLineSerializer(data={"product_id": 1, "quantity": 0})
        self.assertFalse(s.is_valid())
        self.assertIn("quantity", s.errors)


class SelfServiceOrderSerializerTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )

    def _request(self, tenant: Any = None) -> Any:
        request = APIRequestFactory().post("/ophaalpunt/afrekenen/")
        request.user = AnonymousUser()
        request.tenant = tenant or self.tenant
        return request

    def _payload(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {"lines": [{"product_id": self.product.pk, "quantity": 2}]}
        data.update(overrides)
        return data

    def _serializer(self, data: dict[str, Any], tenant: Any = None) -> SelfServiceOrderSerializer:
        return SelfServiceOrderSerializer(data=data, context={"request": self._request(tenant)})

    def test_geldige_payload(self) -> None:
        s = self._serializer(
            self._payload(receipt_email="klant@example.com", idempotency_key=str(uuid4()))
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["lines"][0]["product_id"], self.product.pk)
        self.assertEqual(s.validated_data["lines"][0]["quantity"], 2)

    def test_geen_bedrag_uit_client(self) -> None:
        """Een meegestuurd prijs/bedrag-veld wordt genegeerd (server bepaalt prijs)."""
        s = self._serializer(self._payload(total="0.01", price="0.01"))
        self.assertTrue(s.is_valid(), s.errors)
        self.assertNotIn("total", s.validated_data)
        self.assertNotIn("price", s.validated_data)

    def test_kassa_only_product_geweigerd(self) -> None:
        kassa = Product.objects.create(
            tenant=self.tenant,
            name="Kassa-only",
            is_active=True,
            vat_category=self.vat_laag,
            hide_from_webshop=True,
        )
        s = self._serializer(self._payload(lines=[{"product_id": kassa.pk, "quantity": 1}]))
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_categorie_alleen_ophaalpunt_bestelbaar(self) -> None:
        """Webshop uit, Ophaalpunt aan: bestelbaar op het ophaalpunt (getoond == bestelbaar)."""
        balie = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        self.product.categories.add(balie)
        s = self._serializer(self._payload())
        self.assertTrue(s.is_valid(), s.errors)

    def test_variant_uit_geweerde_categorie_geweigerd(self) -> None:
        """Een categorie die de bakker van het ophaalpunt weert: ook de variant (die de
        checkout per regel stuurt) wordt geweigerd, via de categorie van zijn hoofdproduct."""
        koffie = ProductCategory.objects.create(
            tenant=self.tenant, name="Koffie", hide_products_from_ophaalpunt=True
        )
        parent = Product.objects.create(
            tenant=self.tenant, name="Colombia", is_active=True, vat_category=self.vat_laag
        )
        parent.categories.add(koffie)
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Bonen 250 g",
            is_active=True,
            vat_category=self.vat_laag,
            parent=parent,
        )
        for product in (parent, variant):
            with self.subTest(product=product.name):
                s = self._serializer(
                    self._payload(lines=[{"product_id": product.pk, "quantity": 1}])
                )
                self.assertFalse(s.is_valid())
                self.assertIn("lines", s.errors)

    def test_cross_tenant_product_geweigerd(self) -> None:
        other = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            is_active=True,
            vat_category=self.other_vat_laag,
        )
        s = self._serializer(self._payload(lines=[{"product_id": other.pk, "quantity": 1}]))
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_inactief_product_geweigerd(self) -> None:
        inactief = Product.objects.create(
            tenant=self.tenant, name="Uit assortiment", is_active=False, vat_category=self.vat_laag
        )
        s = self._serializer(self._payload(lines=[{"product_id": inactief.pk, "quantity": 1}]))
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_quantity_nul_of_negatief_geweigerd(self) -> None:
        for qty in (0, -1):
            with self.subTest(qty=qty):
                s = self._serializer(
                    self._payload(lines=[{"product_id": self.product.pk, "quantity": qty}])
                )
                self.assertFalse(s.is_valid())
                self.assertIn("lines", s.errors)

    def test_lege_lines_geweigerd(self) -> None:
        s = self._serializer(self._payload(lines=[]))
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_ongeldig_emailadres_geweigerd(self) -> None:
        s = self._serializer(self._payload(receipt_email="geen-email"))
        self.assertFalse(s.is_valid())
        self.assertIn("receipt_email", s.errors)

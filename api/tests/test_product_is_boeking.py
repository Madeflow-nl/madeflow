"""Product.is_boeking: opslaan via het productformulier en tonen in de webshop-API.

Zie docs/features/boeking-product.md. Nog geen checkout-gedrag; alleen de vlag.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase
from rest_framework.test import APIClient

from api.serializers.product_mgmt import ProductManagementSerializer
from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from products.models import (
    PriceCategory,
    Product,
    ProductChangeLog,
    ProductPrice,
    VatCategory,
)


class IsBoekingSerializerTests(MadeFlowTestCase):
    """Buitendeur: ProductManagementSerializer accepteert en valideert is_boeking."""

    def setUp(self) -> None:
        super().setUp()
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Workshop", sku="WS-1", tenant=self.tenant, vat_category=self.vat_laag
        )

    def _serializer(self, data: dict[str, object]) -> ProductManagementSerializer:
        return ProductManagementSerializer(
            instance=self.product,
            data=data,
            partial=True,
            context={"request": SimpleNamespace(tenant=self.tenant)},
        )

    def test_default_is_false(self) -> None:
        self.assertFalse(self.product.is_boeking)

    def test_valid_true(self) -> None:
        serializer = self._serializer({"is_boeking": True})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertTrue(serializer.validated_data["is_boeking"])

    def test_invalid_type_rejected(self) -> None:
        serializer = self._serializer({"is_boeking": "banaan"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("is_boeking", serializer.errors)

    def test_representation_contains_flag(self) -> None:
        self.product.is_boeking = True
        self.product.save(update_fields=["is_boeking"])
        data = ProductManagementSerializer(
            self.product, context={"request": SimpleNamespace(tenant=self.tenant)}
        ).data
        self.assertTrue(data["is_boeking"])


class IsBoekingApiTests(ProductAPITestBase):
    """Roundtrip via de beheer-API: aan, uit, partial update en changelog."""

    def test_patch_zet_aan_en_uit(self) -> None:
        product = Product.objects.create(name="Workshop", sku="WS-2", tenant=self.tenant)
        resp = self.api.patch(_url(product.pk), {"is_boeking": True}, format="json")
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertTrue(product.is_boeking)
        self.assertTrue(self.api.get(_url(product.pk)).json()["is_boeking"])

        resp = self.api.patch(_url(product.pk), {"is_boeking": False}, format="json")
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertFalse(product.is_boeking)

    def test_partial_update_zonder_veld_behoudt_stand(self) -> None:
        product = Product.objects.create(
            name="Workshop", sku="WS-3", tenant=self.tenant, is_boeking=True
        )
        resp = self.api.patch(_url(product.pk), {"name": "Workshop desem"}, format="json")
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertTrue(product.is_boeking)

    def test_wijziging_komt_in_changelog(self) -> None:
        product = Product.objects.create(name="Workshop", sku="WS-4", tenant=self.tenant)
        self.api.patch(_url(product.pk), {"is_boeking": True}, format="json")
        log = ProductChangeLog.objects.filter(product=product, action="updated").latest("id")
        self.assertIn("is_boeking", log.changes)

    def test_product_van_andere_tenant_niet_te_wijzigen(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="andere-boeking")
        product = Product.objects.create(name="Vreemd", sku="VR-1", tenant=other)
        resp = self.api.patch(_url(product.pk), {"is_boeking": True}, format="json")
        self.assertEqual(resp.status_code, 404)
        product.refresh_from_db()
        self.assertFalse(product.is_boeking)


class IsBoekingWebshopCatalogTests(TestCase):
    """Webshop-API /api/products/ geeft is_boeking read-only mee."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        retail = PriceCategory.objects.get(slug="retail")
        self.workshop = Product.objects.create(
            name="Workshop", tenant=self.tenant, is_active=True, is_boeking=True
        )
        self.brood = Product.objects.create(name="Brood", tenant=self.tenant, is_active=True)
        for product in (self.workshop, self.brood):
            ProductPrice.objects.create(
                product=product, category=retail, price=Decimal("3.50"), is_available=True
            )

    def test_lijst_bevat_is_boeking(self) -> None:
        resp = self.client.get("/api/products/")
        self.assertEqual(resp.status_code, 200)
        flags = {p["id"]: p["is_boeking"] for p in resp.json()}
        self.assertTrue(flags[self.workshop.id])
        self.assertFalse(flags[self.brood.id])

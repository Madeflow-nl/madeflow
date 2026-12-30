"""Bio-vermelding via de product-API: biologisch en de herkomst van de landbouw.

Wat hier vastligt: de vlag en de herkomst zijn te lezen en te schrijven, biologisch aan zonder
herkomst wordt geweigerd (het EU-biologo mag niet zonder), en de publieke catalogus geeft beide
mee voor de kaart en het productvenster.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from products.models import PriceCategory, Product, ProductPrice


class ProductBiologischTests(ProductAPITestBase):
    def setUp(self) -> None:
        super().setUp()
        self.meel = Product.objects.create(
            tenant=self.tenant, name="Speltbloem", is_active=True, vat_category=self.vat_laag
        )

    def test_lezen_en_schrijven(self) -> None:
        data = self.api.get(_url(self.meel.pk)).json()
        self.assertFalse(data["biologisch"])
        self.assertEqual(data["bio_landbouw"], "")

        response = self.api.patch(
            _url(self.meel.pk), {"biologisch": True, "bio_landbouw": "eu"}, format="json"
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.meel.refresh_from_db()
        self.assertTrue(self.meel.biologisch)
        self.assertEqual(self.meel.bio_landbouw, "eu")

    def test_biologisch_zonder_herkomst_geweigerd(self) -> None:
        response = self.api.patch(_url(self.meel.pk), {"biologisch": True}, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("bio_landbouw", response.json())
        self.meel.refresh_from_db()
        self.assertFalse(self.meel.biologisch)

    def test_onbekende_herkomst_geweigerd(self) -> None:
        response = self.api.patch(
            _url(self.meel.pk), {"biologisch": True, "bio_landbouw": "friesland"}, format="json"
        )

        self.assertEqual(response.status_code, 400)

    def test_nl_landbouw_toegestaan(self) -> None:
        """Verordening (EU) 2018/848, art. 32 lid 2: "EU" mag "NL" worden als alles hier geteeld is."""
        response = self.api.patch(
            _url(self.meel.pk), {"biologisch": True, "bio_landbouw": "nl"}, format="json"
        )

        self.assertEqual(response.status_code, 200, response.content)
        self.meel.refresh_from_db()
        self.assertEqual(self.meel.bio_landbouw, "nl")

    def test_herkomst_blijft_staan_bij_alleen_de_vlag(self) -> None:
        Product.objects.filter(pk=self.meel.pk).update(bio_landbouw="niet_eu")

        response = self.api.patch(_url(self.meel.pk), {"biologisch": True}, format="json")

        self.assertEqual(response.status_code, 200, response.content)


class BiologischWebshopCatalogTests(TestCase):
    """De webshop-API /api/products/ geeft biologisch en de herkomst mee, alleen lezen."""

    def setUp(self) -> None:
        self.client = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        retail = PriceCategory.objects.get(slug="retail")
        self.meel = Product.objects.create(
            name="Speltbloem",
            tenant=self.tenant,
            is_active=True,
            biologisch=True,
            bio_landbouw="eu",
        )
        ProductPrice.objects.create(
            product=self.meel, category=retail, price=Decimal("4.75"), is_available=True
        )

    def test_lijst_bevat_bio_en_herkomst(self) -> None:
        resp = self.client.get("/api/products/")

        self.assertEqual(resp.status_code, 200)
        meel = next(p for p in resp.json() if p["id"] == self.meel.id)
        self.assertTrue(meel["biologisch"])
        self.assertEqual(meel["bio_landbouw"], "eu")
        self.assertEqual(meel["bio_landbouw_label"], "EU-landbouw")

    def test_label_nl_landbouw_komt_uit_het_model(self) -> None:
        Product.objects.filter(pk=self.meel.pk).update(bio_landbouw="nl")

        resp = self.client.get("/api/products/")

        meel = next(p for p in resp.json() if p["id"] == self.meel.id)
        self.assertEqual(meel["bio_landbouw_label"], "NL-landbouw")

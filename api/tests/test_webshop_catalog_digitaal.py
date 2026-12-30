"""Recepten per mail in de webshop-catalogus (COMMIT_11, docs/features/digitale-download.md).

Een recept is gratis en heeft daardoor vaak geen prijsrij (het productformulier slaat
een prijs van 0 niet op). Met een pdf staat het toch in de winkel, met prijs 0 en de
vlag ``is_digitaal``; zonder pdf niet. De pdf zelf gaat nooit mee in de payload.
"""

from __future__ import annotations

import shutil
import tempfile
from typing import Any

from django.core.files.base import ContentFile
from django.test import override_settings
from rest_framework.test import APIClient

from api.tests.test_webshop_order_digitaal import PDF
from core.test_base import MadeFlowTestCase
from products.models import Product, ProductCategory

SHOP_DOMAIN = "testbakkerij.nl"


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class CatalogusDigitaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        self._media = tempfile.mkdtemp()
        self._override = override_settings(MEDIA_ROOT=self._media)
        self._override.enable()
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])
        self.api = APIClient()
        self.rij = ProductCategory.objects.create(
            tenant=self.tenant, name="Recepten en uitleg", is_active=True, show_in_webshop=True
        )
        self.recept = Product.objects.create(
            tenant=self.tenant,
            name="Speltbrood, recept",
            is_active=True,
            is_digitaal=True,
            vat_category=self.vat_laag,
        )
        self.recept.download_bestand.save("r.pdf", ContentFile(PDF))
        self.recept.categories.add(self.rij)

    def tearDown(self) -> None:
        super().tearDown()
        self._override.disable()
        shutil.rmtree(self._media, ignore_errors=True)

    def _get(self, pad: str) -> Any:
        resp = self.api.get(pad, HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        return resp.json()

    def test_recept_zonder_prijsrij_staat_erin_gratis(self) -> None:
        rij = next(p for p in self._get("/api/products/") if p["id"] == self.recept.pk)
        self.assertEqual(rij["price"], "0.00")
        self.assertTrue(rij["is_digitaal"])

    def test_de_pdf_gaat_nooit_mee(self) -> None:
        rij = next(p for p in self._get("/api/products/") if p["id"] == self.recept.pk)
        self.assertNotIn("download_bestand", rij)
        self.assertNotIn("products/downloads", str(rij))

    def test_recept_zonder_pdf_staat_er_niet_in(self) -> None:
        Product.objects.filter(pk=self.recept.pk).update(download_bestand="")
        ids = [p["id"] for p in self._get("/api/products/")]
        self.assertNotIn(self.recept.pk, ids)

    def test_rij_met_alleen_recepten_is_zichtbaar(self) -> None:
        namen = [c["name"] for c in self._get("/api/categories/")["categories"]]
        self.assertIn("Recepten en uitleg", namen)

    def test_rij_zonder_pdf_niet(self) -> None:
        Product.objects.filter(pk=self.recept.pk).update(download_bestand="")
        namen = [c["name"] for c in self._get("/api/categories/")["categories"]]
        self.assertNotIn("Recepten en uitleg", namen)

"""Voorbeeld van een receptblad voor de recept-mail (docs/features/digitale-download.md)."""

from __future__ import annotations

import io

import pypdfium2 as pdfium
from django.core.files.base import ContentFile
from PIL import Image
from rest_framework.test import APIClient

from core.test_base import MadeFlowTestCase
from products.models import Product
from products.services.download_voorbeeld import (
    download_voorbeeld_url,
    maak_download_voorbeeld,
    ruim_oude_download_op,
    voorbeeld_naam,
)
from products.tests.test_product_digitaal import PDF, _MediaTmpMixin, _pdf


def _echte_pdf() -> bytes:
    """Een A4-pdf met één (lege) pagina die pdfium kan renderen."""
    pdf = pdfium.PdfDocument.new()
    pdf.new_page(595, 842)
    uit = io.BytesIO()
    pdf.save(uit)
    pdf.close()
    return uit.getvalue()


class DownloadVoorbeeldTests(_MediaTmpMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Speltbrood, recept", tenant=self.tenant, is_digitaal=True
        )

    def _met_pdf(self, data: bytes) -> None:
        self.product.download_bestand.save("x.pdf", ContentFile(data), save=True)

    def test_voorbeeld_naast_de_pdf(self) -> None:
        self.assertEqual(
            voorbeeld_naam("tenants/1/products/downloads/download-ab.pdf"),
            "tenants/1/products/downloads/download-ab-voorbeeld.jpg",
        )

    def test_bovenste_helft_van_pagina_een(self) -> None:
        self._met_pdf(_echte_pdf())
        self.assertTrue(maak_download_voorbeeld(self.product))
        url = download_voorbeeld_url(self.product)
        self.assertTrue(url.endswith("-voorbeeld.jpg"))
        storage = self.product.download_bestand.storage
        with storage.open(voorbeeld_naam(self.product.download_bestand.name)) as f:
            beeld = Image.open(f)
            beeld.load()
        self.assertEqual(beeld.size[0], 1000)
        self.assertAlmostEqual(beeld.size[1], 707, delta=2)  # helft van A4 op 1000 breed

    def test_kapotte_pdf_geeft_geen_voorbeeld_en_geen_fout(self) -> None:
        self._met_pdf(PDF)
        self.assertFalse(maak_download_voorbeeld(self.product))
        self.assertEqual(download_voorbeeld_url(self.product), "")

    def test_zonder_pdf_niets(self) -> None:
        self.assertFalse(maak_download_voorbeeld(self.product))
        self.assertEqual(download_voorbeeld_url(self.product), "")

    def test_upload_via_het_productformulier_maakt_het_voorbeeld(self) -> None:
        api = APIClient()
        api.force_authenticate(user=self.user)
        resp = api.patch(
            f"/api/products/manage/{self.product.pk}/",
            {"download_bestand": _pdf("speltbrood.pdf", _echte_pdf())},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.product.refresh_from_db()
        self.assertNotEqual(download_voorbeeld_url(self.product), "")


class OudeDownloadOpruimenTests(_MediaTmpMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Speltbrood, recept", tenant=self.tenant, is_digitaal=True
        )
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

    def _upload(self) -> str:
        resp = self.api.patch(
            f"/api/products/manage/{self.product.pk}/",
            {"download_bestand": _pdf("speltbrood.pdf", _echte_pdf())},
            format="multipart",
        )
        self.assertEqual(resp.status_code, 200, resp.data)
        self.product.refresh_from_db()
        return str(self.product.download_bestand.name)

    def test_nieuwe_pdf_haalt_oude_pdf_en_voorbeeld_weg(self) -> None:
        oud = self._upload()
        storage = self.product.download_bestand.storage
        self.assertTrue(storage.exists(voorbeeld_naam(oud)))
        nieuw = self._upload()
        self.assertNotEqual(oud, nieuw)
        self.assertFalse(storage.exists(oud))
        self.assertFalse(storage.exists(voorbeeld_naam(oud)))
        self.assertTrue(storage.exists(nieuw))
        self.assertTrue(storage.exists(voorbeeld_naam(nieuw)))

    def test_bestand_van_een_ander_product_blijft_staan(self) -> None:
        oud = self._upload()
        Product.objects.create(
            name="Kopie", tenant=self.tenant, is_digitaal=True, download_bestand=oud
        )
        self._upload()
        self.assertTrue(self.product.download_bestand.storage.exists(oud))

    def test_zelfde_naam_doet_niets(self) -> None:
        naam = self._upload()
        ruim_oude_download_op(self.product, naam)
        self.assertTrue(self.product.download_bestand.storage.exists(naam))

"""Digitaal product in het productformulier: vlag, pdf-upload en de vangnetten.

Buitendeur = ``ProductManagementSerializer`` (PATCH via de product-API); vangnet =
``Product.save`` (digitaal gaat nooit de productie in) en de veld-validator op
``download_bestand``. Plan: ``docs/plans/PLAN_DIGITALE_DOWNLOADS.md`` COMMIT_03.
"""

from __future__ import annotations

import shutil
import tempfile

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.response import Response
from rest_framework.test import APIClient

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from core.validators import MAX_DOWNLOAD_BYTES, validate_download_pdf
from orders.services.picker_query import _filter_products
from products.models import Product

BASE_URL = "/api/products/manage/"
PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _pdf(naam: str = "recept.pdf", inhoud: bytes = PDF) -> SimpleUploadedFile:
    return SimpleUploadedFile(naam, inhoud, content_type="application/pdf")


class _MediaTmpMixin:
    def setUp(self) -> None:
        self._media = tempfile.mkdtemp()
        self._override = override_settings(MEDIA_ROOT=self._media)
        self._override.enable()
        super().setUp()  # type: ignore[misc]

    def tearDown(self) -> None:
        super().tearDown()  # type: ignore[misc]
        self._override.disable()
        shutil.rmtree(self._media, ignore_errors=True)


class DownloadPdfValidatorTests(MadeFlowTestCase):
    def test_echte_pdf_mag(self) -> None:
        validate_download_pdf(_pdf())

    def test_exe_met_pdf_naam_mag_niet(self) -> None:
        with self.assertRaises(ValidationError):
            validate_download_pdf(_pdf("recept.pdf", b"MZ\x90\x00" + b"\x00" * 100))

    def test_te_grote_pdf_mag_niet(self) -> None:
        groot = _pdf(inhoud=PDF + b"0" * (MAX_DOWNLOAD_BYTES + 1))
        with self.assertRaisesMessage(ValidationError, "groter dan 7 MB"):
            validate_download_pdf(groot)


class DigitaalProductApiTests(_MediaTmpMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Speltbrood, recept", tenant=self.tenant)
        self.api = APIClient()
        self.api.force_authenticate(user=self.user)

    def _patch(self, data: dict[str, object], fmt: str = "json") -> Response:
        resp: Response = self.api.patch(f"{BASE_URL}{self.product.pk}/", data, format=fmt)
        return resp

    def test_vlag_aan_zet_productie_uit(self) -> None:
        resp = self._patch({"is_digitaal": True})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.product.refresh_from_db()
        self.assertTrue(self.product.is_digitaal)
        self.assertTrue(self.product.exclude_from_production)

    def test_pdf_upload_landt_onraadbaar_en_wordt_gelogd(self) -> None:
        resp = self._patch({"download_bestand": _pdf("speltbrood.pdf")}, fmt="multipart")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.product.refresh_from_db()
        self.assertRegex(
            self.product.download_bestand.name,
            rf"^tenants/{self.tenant.pk}/products/downloads/download-[0-9a-f]{{32}}\.pdf$",
        )
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="download_bestand_gewijzigd", target_id=self.product.pk
            ).exists()
        )

    def test_geen_pdf_wordt_geweigerd(self) -> None:
        nep = _pdf("recept.pdf", b"MZ\x90\x00" + b"\x00" * 100)
        resp = self._patch({"download_bestand": nep}, fmt="multipart")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("download_bestand", resp.data)

    def test_digitaal_met_varianten_wordt_geweigerd(self) -> None:
        Product.objects.create(name="Variant", tenant=self.tenant, parent=self.product)
        resp = self._patch({"is_digitaal": True})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("is_digitaal", resp.data)

    def test_digitale_variant_wordt_geweigerd(self) -> None:
        variant = Product.objects.create(name="Variant", tenant=self.tenant, parent=self.product)
        resp = self.api.patch(f"{BASE_URL}{variant.pk}/", {"is_digitaal": True}, format="json")
        self.assertEqual(resp.status_code, 400)


class DigitaalVangnetTests(MadeFlowTestCase):
    def test_save_zet_productie_uit_ook_buiten_de_api(self) -> None:
        product = Product.objects.create(name="Recept", tenant=self.tenant, is_digitaal=True)
        self.assertTrue(product.exclude_from_production)

    def test_save_met_update_fields_neemt_productie_mee(self) -> None:
        product = Product.objects.create(name="Recept", tenant=self.tenant)
        product.is_digitaal = True
        product.save(update_fields=["is_digitaal"])
        product.refresh_from_db()
        self.assertTrue(product.exclude_from_production)

    def test_digitaal_niet_in_de_kassa_picker(self) -> None:
        Product.objects.create(name="Recept", tenant=self.tenant, is_digitaal=True)
        brood = Product.objects.create(name="Brood", tenant=self.tenant)
        namen = list(_filter_products(self.tenant, "").values_list("name", flat=True))
        self.assertEqual(namen, [brood.name])


class DigitaalTenantTests(TwoTenantTestCase):
    def test_product_van_andere_tenant_niet_te_wijzigen(self) -> None:
        ander = Product.objects.create(name="Recept B", tenant=self.other_tenant)
        api = APIClient()
        api.force_authenticate(user=self.user)
        resp = api.patch(f"{BASE_URL}{ander.pk}/", {"is_digitaal": True}, format="json")
        self.assertEqual(resp.status_code, 404)
        ander.refresh_from_db()
        self.assertFalse(ander.is_digitaal)

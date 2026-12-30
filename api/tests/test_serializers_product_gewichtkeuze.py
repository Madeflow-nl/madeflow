"""Tests voor ``GewichtKeuzeMixin`` op ``ProductManagementSerializer`` (keuze batch/product)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.serializers.product_gewichtkeuze import GewichtKeuzeMixin
from api.serializers.product_mgmt import ProductManagementSerializer


class GewichtKeuzeVeldTests(SimpleTestCase):
    def test_het_veld_staat_op_het_productformulier_en_is_alleen_schrijven(self) -> None:
        veld = ProductManagementSerializer().fields["gewicht_keuze"]
        self.assertTrue(veld.write_only)
        self.assertFalse(veld.required)
        self.assertEqual(list(veld.choices), ["batch", "stuk"])
        self.assertTrue(issubclass(ProductManagementSerializer, GewichtKeuzeMixin))

    def test_een_onbekende_keuze_wordt_geweigerd(self) -> None:
        veld = ProductManagementSerializer().fields["gewicht_keuze"]
        for geldig in ("batch", "stuk"):
            self.assertEqual(veld.run_validation(geldig), geldig)
        with self.assertRaises(Exception):  # noqa: B017, PT027 - ValidationError van DRF
            veld.run_validation("anders")

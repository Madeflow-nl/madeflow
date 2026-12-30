"""Formulieren van de backoffice-tab Cadeaubonnen."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from vouchers.forms import (
    VoucherActionForm,
    VoucherImportForm,
    VoucherPageForm,
    VoucherSettingsForm,
)


class VoucherSettingsFormTests(MadeFlowTestCase):
    def test_aan_met_geldigheid_van_twee_jaar(self) -> None:
        form = VoucherSettingsForm({"enabled": "on", "valid_months": "24"}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            (form.cleaned_data["enabled"], form.cleaned_data["valid_months"]), (True, 24)
        )
        self.assertEqual(list(form.cleaned_data["single_purpose"]), [])

    def test_leeg_veld_is_onbeperkt_geldig_en_geen_vinkje_is_uit(self) -> None:
        form = VoucherSettingsForm({"valid_months": ""}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            (form.cleaned_data["enabled"], form.cleaned_data["valid_months"]), (False, None)
        )

    def test_korter_dan_twee_jaar_of_langer_dan_tien_jaar_kan_niet(self) -> None:
        for maanden in ("23", "0", "121", "-5"):
            with self.subTest(maanden=maanden):
                form = VoucherSettingsForm({"valid_months": maanden}, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn("valid_months", form.errors)


class VoucherImportFormTests(MadeFlowTestCase):
    def test_bedrag_met_komma_en_zonder_einddatum(self) -> None:
        form = VoucherImportForm({"amount": "12,50", "valid_until": ""}, tenant=self.tenant)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["amount"], Decimal("12.50"))
        self.assertIsNone(form.cleaned_data["valid_until"])

    def test_nul_negatief_of_boven_het_maximum_kan_niet(self) -> None:
        for bedrag in ("0", "-5", "1000,01", ""):
            with self.subTest(bedrag=bedrag):
                form = VoucherImportForm({"amount": bedrag}, tenant=self.tenant)
                self.assertFalse(form.is_valid())
                self.assertIn("amount", form.errors)

    def test_einddatum_in_het_verleden_kan_niet(self) -> None:
        with patch("vouchers.forms.timezone.localdate", return_value=date(2026, 12, 5)):
            oud = VoucherImportForm(
                {"amount": "10", "valid_until": "2026-12-04"}, tenant=self.tenant
            )
            vandaag = VoucherImportForm(
                {"amount": "10", "valid_until": "2026-12-05"}, tenant=self.tenant
            )
            self.assertFalse(oud.is_valid())
            self.assertIn("valid_until", oud.errors)
            self.assertTrue(vandaag.is_valid(), vandaag.errors)


class VoucherActionFormTests(MadeFlowTestCase):
    def test_vraagt_een_bon(self) -> None:
        self.assertTrue(VoucherActionForm({"item_id": "3"}, tenant=self.tenant).is_valid())
        self.assertFalse(VoucherActionForm({}, tenant=self.tenant).is_valid())
        self.assertFalse(VoucherActionForm({"item_id": "0"}, tenant=self.tenant).is_valid())


class VoucherPageFormTests(MadeFlowTestCase):
    def test_geldig_nummer_is_de_pagina(self) -> None:
        self.assertEqual(VoucherPageForm({"pagina": "3"}, tenant=self.tenant).page(), 3)

    def test_leeg_of_onzin_is_pagina_een(self) -> None:
        for waarde in ({}, {"pagina": ""}, {"pagina": "abc"}, {"pagina": "0"}, {"pagina": "-2"}):
            with self.subTest(waarde=waarde):
                self.assertEqual(VoucherPageForm(waarde, tenant=self.tenant).page(), 1)

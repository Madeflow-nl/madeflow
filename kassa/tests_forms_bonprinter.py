"""Invoercontrole van het instellingenscherm Bonprinters (PLAN_BONPRINTERS C6)."""

from __future__ import annotations

from django.test import SimpleTestCase

from kassa.forms_bonprinter import ActieForm, BonPrinterForm, PrintInstellingenForm


class BonprinterFormTests(SimpleTestCase):
    def test_printer_kent_alleen_de_profielkeuzes(self) -> None:
        goed = {
            "naam": "Bar",
            "adres": "192.168.2.222",
            "poort": "9100",
            "tekens_per_regel": "42",
            "codepage": "pc437",
            "la_pin": "1",
        }
        form = BonPrinterForm(goed)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["tekens_per_regel"], 42)
        self.assertFalse(form.cleaned_data["heeft_kassalade"])
        for veld, waarde in (("tekens_per_regel", "50"), ("codepage", "utf8"), ("la_pin", "3")):
            self.assertFalse(BonPrinterForm({**goed, veld: waarde}).is_valid(), veld)
        self.assertNotIn("tenant", BonPrinterForm().fields)

    def test_printinstellingen_en_id(self) -> None:
        form = PrintInstellingenForm({"klantbon_printen": "nooit"})
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["la_bij_contant"])
        self.assertFalse(PrintInstellingenForm({"klantbon_printen": "soms"}).is_valid())
        actie = ActieForm({"action": "printer_opslaan", "printer_id": "x", "soort_id": "0"})
        self.assertEqual(actie.waarde("action"), "printer_opslaan")
        self.assertIsNone(actie.waarde("printer_id"))
        self.assertIsNone(actie.waarde("soort_id"))
        self.assertEqual(ActieForm({"printer_id": "7"}).waarde("printer_id"), 7)

"""Tests voor de formulieren van de recipes-app."""

from __future__ import annotations

from django.test import SimpleTestCase

from recipes.forms import GewichtKeuzeVraagForm, ReceptZoekForm


class ReceptZoekFormTests(SimpleTestCase):
    def test_id_is_een_positief_getal_of_leeg(self) -> None:
        form = ReceptZoekForm({"id": "660"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["id"], 660)

    def test_rommel_en_nul_zijn_ongeldig(self) -> None:
        for waarde in ("abc", "0", "-3", "1.5"):
            self.assertFalse(ReceptZoekForm({"id": waarde}).is_valid(), waarde)

    def test_zonder_id_is_geldig_en_leeg(self) -> None:
        form = ReceptZoekForm({})
        self.assertTrue(form.is_valid())
        self.assertIsNone(form.cleaned_data["id"])


class GewichtKeuzeVraagFormTests(SimpleTestCase):
    def test_getallen_of_leeg(self) -> None:
        form = GewichtKeuzeVraagForm({"product": "7", "gewicht": "1000", "stuks": ""})
        self.assertTrue(form.is_valid())
        self.assertEqual(
            (
                form.cleaned_data["product"],
                form.cleaned_data["gewicht"],
                form.cleaned_data["stuks"],
            ),
            (7, 1000, None),
        )

    def test_rommel_en_nul_zijn_ongeldig(self) -> None:
        for veld in ("product", "gewicht", "stuks"):
            for waarde in ("abc", "0", "-1"):
                self.assertFalse(GewichtKeuzeVraagForm({veld: waarde}).is_valid(), (veld, waarde))

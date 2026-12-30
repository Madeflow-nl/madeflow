"""Tests voor UitstralingForm (PLAN_KEUZELIJSTEN COMMIT_21): alleen vaste keuzes."""

from __future__ import annotations

from django.test import SimpleTestCase

from kassa.forms_uitstraling import UitstralingForm


class UitstralingFormTests(SimpleTestCase):
    def test_geldige_keuze(self) -> None:
        form = UitstralingForm({"kleurset": "kers", "logo_tonen": "on", "tegels": "tekst"})

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.cleaned_data, {"kleurset": "kers", "logo_tonen": True, "tegels": "tekst"}
        )

    def test_vrije_hex_wordt_geweigerd(self) -> None:
        form = UitstralingForm({"kleurset": "#ff0000", "tegels": "foto"})

        self.assertFalse(form.is_valid())
        self.assertIn("kleurset", form.errors)

    def test_script_in_kleurveld_wordt_geweigerd(self) -> None:
        form = UitstralingForm({"kleurset": "<script>x</script>", "tegels": "foto"})

        self.assertFalse(form.is_valid())

    def test_onbekende_tegels_worden_geweigerd(self) -> None:
        self.assertFalse(UitstralingForm({"kleurset": "kers", "tegels": "groot"}).is_valid())

    def test_logo_uit_als_vinkje_ontbreekt(self) -> None:
        form = UitstralingForm({"kleurset": "zee", "tegels": "foto"})

        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["logo_tonen"])

"""ReserveerForm en lees_keuze: vorm en grenzen van de invoer (reserveer direct)."""

from __future__ import annotations

import uuid

from django.test import SimpleTestCase

from production.forms_reserveer import ReserveerForm, lees_keuze


class LeesKeuzeTests(SimpleTestCase):
    def test_geldige_keuze(self) -> None:
        self.assertEqual(lees_keuze("12:1,15:2"), {12: 1, 15: 2})

    def test_ongeldige_vormen_worden_geweigerd(self) -> None:
        for tekst in ("", "12", "12:0", "12:-1", "a:1", "12:1,12:2", "12:100", "12:1;15:2"):
            with self.subTest(tekst=tekst), self.assertRaises(ValueError):
                lees_keuze(tekst)

    def test_te_veel_producten_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            lees_keuze(",".join(f"{i}:1" for i in range(1, 22)))


class ReserveerFormTests(SimpleTestCase):
    def _data(self, **extra: str) -> dict[str, str]:
        data = {
            "keuze": "12:1",
            "sleutel": str(uuid.uuid4()),
            "naam": "Test Klant",
            "telefoon": "06 12 34 56 78",
            "email": "klant@voorbeeld.nl",
        }
        data.update(extra)
        return data

    def test_geldig_formulier_geeft_keuze_als_dict(self) -> None:
        form = ReserveerForm(self._data())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["keuze"], {12: 1})
        self.assertFalse(form.is_bot())

    def test_lege_keuze_kort_telefoonnummer_en_fout_mailadres(self) -> None:
        form = ReserveerForm(self._data(keuze="", telefoon="123", email="geen-mail"))
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), {"keuze", "telefoon", "email"})

    def test_honeypot_markeert_bot(self) -> None:
        self.assertTrue(ReserveerForm(self._data(website="http://spam")).is_bot())

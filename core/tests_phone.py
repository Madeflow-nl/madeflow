from __future__ import annotations

from django.test import SimpleTestCase

from core.phone import normalize_phone


class NormalizePhoneTests(SimpleTestCase):
    """normalize_phone reduceert elk NL-format tot hetzelfde kale abonnee-nummer."""

    def test_nationaal_nummer_verliest_leidende_nul(self) -> None:
        self.assertEqual(normalize_phone("0612345678"), "612345678")

    def test_plus31_wordt_kale_kern(self) -> None:
        self.assertEqual(normalize_phone("+31612345678"), "612345678")

    def test_0031_wordt_kale_kern(self) -> None:
        self.assertEqual(normalize_phone("0031612345678"), "612345678")

    def test_scheidingstekens_worden_genegeerd(self) -> None:
        self.assertEqual(normalize_phone("06-12 34 56 78"), "612345678")

    def test_alle_varianten_zijn_gelijk(self) -> None:
        kern = normalize_phone("0612345678")
        for variant in ("+31612345678", "0031612345678", "06-12345678", "(06) 12345678"):
            self.assertEqual(normalize_phone(variant), kern)

    def test_lege_of_cijferloze_invoer_geeft_leeg(self) -> None:
        self.assertEqual(normalize_phone(""), "")
        self.assertEqual(normalize_phone("geen nummer"), "")

    def test_al_kale_kern_blijft_gelijk(self) -> None:
        self.assertEqual(normalize_phone("612345678"), "612345678")

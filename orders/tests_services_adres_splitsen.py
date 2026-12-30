"""Tabeltest voor orders.services.adres_splitsen (pure functie, geen DB).

Straatnamen zijn verzonnen; de vormen komen uit echte adressen (prod, 5 okt 2026)
en uit gangbare NL-schrijfwijzen.
"""

from __future__ import annotations

import time

from django.test import SimpleTestCase

from orders.services.adres_splitsen import AdresDelen, splits_adres_nl, voorstel_tekst

# (regel, straat, nummer, toevoeging, zeker)
ZEKER: list[tuple[str, str, str, str]] = [
    ("Dorpsstraat 12", "Dorpsstraat", "12", ""),
    ("Dorpsstraat 12a", "Dorpsstraat", "12", "a"),
    ("Dorpsstraat 12 a", "Dorpsstraat", "12", "a"),
    ("Dorpsstraat 12-A", "Dorpsstraat", "12", "A"),
    ("2e Kade 4-II", "2e Kade", "4", "II"),
    ("Hoofdweg 12 bis", "Hoofdweg", "12", "bis"),
    ("Laan 1940-1945 3", "Laan 1940-1945", "3", ""),
    ("Kerkstraat 5 hs", "Kerkstraat", "5", "hs"),
    ("Kerkstraat 5-bg", "Kerkstraat", "5", "bg"),
    ("Plein 1 huis", "Plein", "1", "huis"),
    ("Weg van de Molen 15", "Weg van de Molen", "15", ""),
    ("Oude Gracht 60", "Oude Gracht", "60", ""),
    ("Dorpsstraat 12-3", "Dorpsstraat", "12", "3"),
    ("Dorpsstraat, 12", "Dorpsstraat", "12", ""),
    ("  dorpsstraat    12   A ", "dorpsstraat", "12", "A"),
    ("Rijksweg 1234a", "Rijksweg", "1234", "a"),
    ("Rijksweg 1234 hs", "Rijksweg", "1234", "hs"),
]

TWIJFEL: list[tuple[str, str, str, str]] = [
    ("Dorpsstraat", "Dorpsstraat", "", ""),
    ("Dorpsstraat 12 3", "Dorpsstraat", "12", "3"),
    ("12 Dorpsstraat", "Dorpsstraat", "12", ""),
    ("Dorpsstraat 12 achterom", "Dorpsstraat", "12", "achterom"),
    ("", "", "", ""),
    ("    ", "", "", ""),
    ("12345", "12345", "", ""),
    ("Straat 12 / 3", "Straat 12 /", "3", ""),
    # Postcode in het straatvak (order 186 op postproef, 7 okt 2026): nooit zeker.
    ("Mariënhoven 6721SV", "Mariënhoven", "6721", "SV"),
    ("Mariënhoven 6721 SV", "Mariënhoven", "6721", "SV"),
]


class SplitsAdresNlTests(SimpleTestCase):
    def test_zekere_vormen(self) -> None:
        for regel, straat, nummer, toevoeging in ZEKER:
            with self.subTest(regel=regel):
                self.assertEqual(
                    splits_adres_nl(regel), AdresDelen(straat, nummer, toevoeging, True)
                )

    def test_twijfel_is_nooit_zeker(self) -> None:
        for regel, straat, nummer, toevoeging in TWIJFEL:
            with self.subTest(regel=regel):
                self.assertEqual(
                    splits_adres_nl(regel), AdresDelen(straat, nummer, toevoeging, False)
                )

    def test_lange_regel_is_snel_en_crasht_niet(self) -> None:
        regel = ("12 3a " * 43)[:255]
        start = time.perf_counter()
        delen = splits_adres_nl(regel)
        self.assertLess(time.perf_counter() - start, 0.5)
        self.assertFalse(delen.zeker)

    def test_voorstel_tekst_is_hele_zin(self) -> None:
        delen = AdresDelen("Dorpsstraat", "12", "a", False)
        self.assertEqual(voorstel_tekst(delen), "Klopt dit: Dorpsstraat 12 a?")
        self.assertEqual(
            voorstel_tekst(AdresDelen("Dorpsstraat", "12", "", False)),
            "Klopt dit: Dorpsstraat 12?",
        )

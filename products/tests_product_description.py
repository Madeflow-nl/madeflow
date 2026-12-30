"""Tests voor short_description, properties en truncate-helper."""

from __future__ import annotations

from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from products.models import Product
from products.utils import truncate_chars_word_boundary


class TruncateCharsWordBoundaryTests(SimpleTestCase):
    """Pure helper-tests, geen DB nodig."""

    def test_lege_input_geeft_lege_string(self) -> None:
        self.assertEqual(truncate_chars_word_boundary("", 200), "")

    def test_none_input_geeft_lege_string(self) -> None:
        self.assertEqual(truncate_chars_word_boundary(None, 200), "")  # type: ignore[arg-type]

    def test_korter_dan_n_geeft_volledige_tekst(self) -> None:
        text = "Vers gebakken croissant met roomboter."
        self.assertEqual(truncate_chars_word_boundary(text, 200), text)

    def test_langer_dan_n_kort_af_op_woordgrens(self) -> None:
        text = "Vers gebakken croissant met roomboter en een vleugje vanille uit Madagaskar."
        result = truncate_chars_word_boundary(text, 30)
        self.assertTrue(result.endswith(" ..."))
        self.assertFalse(result.startswith("Vers gebakken croissant met roomboterX"))
        # Truncator kapt op woordgrens; resultaat bevat geen halverwege-woord.
        kern = result.removesuffix(" ...")
        self.assertEqual(kern, kern.rstrip())
        self.assertTrue(text.startswith(kern))

    def test_exact_n_geeft_tekst_zonder_suffix(self) -> None:
        text = "abc"  # 3 tekens
        self.assertEqual(truncate_chars_word_boundary(text, 3), "abc")

    def test_lang_woord_boven_n_wordt_afgehakt(self) -> None:
        text = "Pompoenpittenmuesliontbijtkoek"  # 30 tekens, één woord
        result = truncate_chars_word_boundary(text, 10)
        self.assertTrue(result.endswith("..."))
        self.assertLessEqual(len(result), 14)  # 10 + " ..." suffix


class ProductDescriptionPropertyTests(MadeFlowTestCase):
    """Property-tests via Product-instance zonder save."""

    def _product(self, *, short: str = "", long: str = "") -> Product:
        return Product(
            tenant=self.tenant,
            name="Testproduct",
            short_description=short,
            description=long,
        )

    def test_beide_leeg_levert_lege_strings(self) -> None:
        product = self._product()
        self.assertEqual(product.effective_short_description, "")
        self.assertEqual(product.effective_long_description, "")

    def test_alleen_short_invuld_propageert_naar_long(self) -> None:
        product = self._product(short="Krokante korst, zachte binnenkant.")
        self.assertEqual(product.effective_short_description, "Krokante korst, zachte binnenkant.")
        self.assertEqual(product.effective_long_description, "Krokante korst, zachte binnenkant.")

    def test_alleen_long_invuld_truncate_korter_dan_cap(self) -> None:
        long = "Vers gebakken vandaag, met biologisch meel uit de regio."
        product = self._product(long=long)
        self.assertEqual(product.effective_short_description, long)
        self.assertEqual(product.effective_long_description, long)

    def test_alleen_long_invuld_truncate_langer_dan_cap_met_suffix(self) -> None:
        long = (
            "Ons huisgemaakte volkorenbrood wordt elke ochtend vers gebakken met biologisch "
            "tarwemeel uit de regio. We voegen geen suikers of bewaarmiddelen toe en gebruiken "
            "een lange rijstijd voor een vollere smaak. Lekker bij ontbijt, lunch en avondeten."
        )
        product = self._product(long=long)
        short = product.effective_short_description
        self.assertTrue(short.endswith(" ..."))
        self.assertLessEqual(len(short), 164)  # 160 cap + " ..." suffix
        self.assertEqual(product.effective_long_description, long)

    def test_beide_invuld_houdt_bronnen_gescheiden(self) -> None:
        product = self._product(
            short="Korte tile-tekst.", long="Uitgebreide detail-tekst over het product."
        )
        self.assertEqual(product.effective_short_description, "Korte tile-tekst.")
        self.assertEqual(
            product.effective_long_description, "Uitgebreide detail-tekst over het product."
        )

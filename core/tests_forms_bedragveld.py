"""BedragField: geldinvoer met punt of komma (NL-14a).

De regel: een komma is altijd de decimaal; een punt gevolgd door precies drie cijfers is een
duizendtal. Wat niet eenduidig te lezen is wordt geweigerd, nooit stil omgerekend of afgerond.
"""

from __future__ import annotations

from decimal import Decimal

from django import forms

from core.bedrag_invoer import bedrag_als_invoer
from core.forms import BedragField, DutchDecimalField
from core.test_base import MadeFlowTestCase


class _BedragForm(forms.Form):
    bedrag = BedragField(min_value=0)


class _OptioneelForm(forms.Form):
    bedrag = BedragField(required=False, min_value=0)


class _DrieDecimalenForm(forms.Form):
    bedrag = BedragField(decimal_places=3)


class _DutchForm(forms.Form):
    bedrag = DutchDecimalField(max_digits=8, decimal_places=3)


class BedragFieldTests(MadeFlowTestCase):
    def _lees(self, invoer: str) -> Decimal:
        form = _BedragForm({"bedrag": invoer})
        self.assertTrue(form.is_valid(), f"{invoer!r}: {form.errors}")
        waarde: Decimal = form.cleaned_data["bedrag"]
        return waarde

    def _assert_ongeldig(self, invoer: str, form_class: type[forms.Form] = _BedragForm) -> None:
        form = form_class({"bedrag": invoer})
        self.assertFalse(form.is_valid(), f"{invoer!r} had geweigerd moeten worden")
        self.assertIn("bedrag", form.errors)

    def test_punt_en_komma_als_decimaal(self) -> None:
        for invoer in ("50,00", "50.00", "50"):
            with self.subTest(invoer=invoer):
                self.assertEqual(self._lees(invoer), Decimal("50"))
        self.assertEqual(self._lees("1.5"), Decimal("1.5"))
        self.assertEqual(self._lees("1,5"), Decimal("1.5"))
        self.assertEqual(self._lees("1.12"), Decimal("1.12"))
        self.assertEqual(self._lees("12,50"), Decimal("12.50"))
        self.assertEqual(self._lees("12.50"), Decimal("12.50"))
        self.assertEqual(self._lees("1234.5"), Decimal("1234.5"))

    def test_punt_met_drie_cijfers_is_duizendtal(self) -> None:
        self.assertEqual(self._lees("1.128"), Decimal("1128"))
        self.assertEqual(self._lees("1.128,55"), Decimal("1128.55"))
        self.assertEqual(self._lees("1.234,50"), Decimal("1234.50"))
        self.assertEqual(self._lees("12.345.678,90"), Decimal("12345678.90"))
        self.assertEqual(self._lees("12.345.678"), Decimal("12345678"))

    def test_komma_is_altijd_de_decimaal(self) -> None:
        # "1,128" is 1,128 en heeft dus drie decimalen: geweigerd bij twee, nooit 1128.
        self._assert_ongeldig("1,128")
        form = _DrieDecimalenForm({"bedrag": "1,128"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["bedrag"], Decimal("1.128"))

    def test_nul_voor_de_punt_is_geen_duizendtal(self) -> None:
        # "0.999" is 0,999: te veel decimalen bij twee, en nooit 999.
        self._assert_ongeldig("0.999")
        form = _DrieDecimalenForm({"bedrag": "0.999"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["bedrag"], Decimal("0.999"))

    def test_te_veel_decimalen_wordt_geweigerd_niet_afgerond(self) -> None:
        for invoer in ("12,345", "0,005", "1.1234", "12,3456"):
            with self.subTest(invoer=invoer):
                self._assert_ongeldig(invoer)

    def test_kapotte_of_dubbelzinnige_invoer_geweigerd(self) -> None:
        kapot = (
            "1.128.55",
            "12,34,56",
            "abc",
            "1.12,50",
            "1234.567",
            "1..128",
            ",",
            ".",
            "1,2.3",
            "12 50",
            "1e3",
            "NaN",
        )
        for invoer in kapot:
            with self.subTest(invoer=invoer):
                self._assert_ongeldig(invoer)

    def test_ongeldig_geeft_de_bestaande_melding(self) -> None:
        verwacht = forms.DecimalField().error_messages["invalid"]
        for invoer in ("1.128.55", "12,34,56", "abc"):
            with self.subTest(invoer=invoer):
                form = _BedragForm({"bedrag": invoer})
                self.assertFalse(form.is_valid())
                self.assertEqual(form.errors["bedrag"], [verwacht])

    def test_leeg(self) -> None:
        form = _BedragForm({"bedrag": ""})
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors["bedrag"], [forms.Field().error_messages["required"]])
        optioneel = _OptioneelForm({"bedrag": "  "})
        self.assertTrue(optioneel.is_valid(), optioneel.errors)
        self.assertIsNone(optioneel.cleaned_data["bedrag"])

    def test_spaties_en_euroteken_eraf(self) -> None:
        for invoer in (" 50,00 ", "€ 50,00", "€50.00", " 50,00"):
            with self.subTest(invoer=invoer):
                self.assertEqual(self._lees(invoer), Decimal("50"))

    def test_negatief_geweigerd_bij_min_value_nul(self) -> None:
        for invoer in ("-1", "-0,01", "-1.128"):
            with self.subTest(invoer=invoer):
                self._assert_ongeldig(invoer)

    def test_standaard_twee_decimalen(self) -> None:
        self.assertEqual(BedragField().decimal_places, 2)
        self.assertEqual(BedragField(decimal_places=3).decimal_places, 3)

    def test_decimal_gaat_ongewijzigd_door(self) -> None:
        self.assertEqual(BedragField().clean(Decimal("1128.55")), Decimal("1128.55"))

    def test_dutch_decimal_field_leest_punt_nog_als_decimaal(self) -> None:
        form = _DutchForm({"bedrag": "1.128"})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["bedrag"], Decimal("1.128"))


class BedragAlsInvoerTests(MadeFlowTestCase):
    def test_komma_zonder_duizendpunt(self) -> None:
        self.assertEqual(bedrag_als_invoer(Decimal("50.00")), "50,00")
        self.assertEqual(bedrag_als_invoer(Decimal("1128.50")), "1128,50")
        self.assertEqual(bedrag_als_invoer(Decimal("0.00")), "0,00")
        self.assertEqual(bedrag_als_invoer(None), "")

    def test_rondreis_tonen_en_lezen_geeft_exact_hetzelfde_bedrag(self) -> None:
        veld = BedragField(required=False)
        bedragen = ("0.00", "0.01", "0.99", "6.95", "50.00", "999.99", "1000.00", "1128.00")
        for tekst in (*bedragen, "1234.50", "12345678.90", "100", "1128"):
            with self.subTest(bedrag=tekst):
                bedrag = Decimal(tekst)
                gelezen = veld.clean(bedrag_als_invoer(bedrag))
                self.assertEqual(gelezen, bedrag)
                self.assertEqual(bedrag_als_invoer(gelezen), bedrag_als_invoer(bedrag))

"""Dedicated tests voor shop/forms.py.

Conform CLAUDE.md "Form/Serializer tests: verplicht in dezelfde commit":
elke Form class heeft minimaal 1 valid + 1 invalid assertion. Hier ook de
honeypot-afwijzing, want dat is anti-spam-gedrag dat stil kan breken.
"""

from __future__ import annotations

from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from shop.forms import (
    BoekLinkForm,
    ContactBerichtForm,
    GuestActivationConfirmForm,
    HerroepenPrefillForm,
    InvoicePayFocusForm,
    InvoicePayMethodForm,
    MandateConfirmForm,
    OrderRetryMethodForm,
)


class InvoicePayMethodFormTests(MadeFlowTestCase):
    """De keuzelijst is precies wat er nu openstaat; al het andere wordt geweigerd."""

    def test_valid_met_beschikbare_methode(self) -> None:
        form = InvoicePayMethodForm({"method": "bitcoin"}, available_methods=["mollie", "bitcoin"])
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["method"], "bitcoin")

    def test_invalid_bij_methode_die_niet_openstaat(self) -> None:
        """Verzonnen POST-veld: bitcoin staat niet in de lijst, dus geweigerd."""
        form = InvoicePayMethodForm({"method": "bitcoin"}, available_methods=["mollie"])
        self.assertFalse(form.is_valid())

    def test_invalid_zonder_beschikbare_methodes(self) -> None:
        """Betaalde factuur: lege lijst, dus elke keuze is ongeldig (fail-closed)."""
        form = InvoicePayMethodForm({"method": "mollie"}, available_methods=[])
        self.assertFalse(form.is_valid())


class InvoicePayFocusFormTests(SimpleTestCase):
    """``?methode=`` van de factuur-QR: alleen ideal of bitcoin is geldig."""

    def test_bekende_methode_is_geldig(self) -> None:
        form = InvoicePayFocusForm({"methode": "ideal"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["methode"], "ideal")

    def test_onbekende_methode_is_ongeldig(self) -> None:
        self.assertFalse(InvoicePayFocusForm({"methode": "paypal"}).is_valid())

    def test_leeg_is_ongeldig(self) -> None:
        self.assertFalse(InvoicePayFocusForm({}).is_valid())


class OrderRetryMethodFormTests(MadeFlowTestCase):
    """Buitendeur van "Opnieuw betalen": alleen wat nu openstaat."""

    def test_geldige_keuze_uit_de_lijst(self) -> None:
        form = OrderRetryMethodForm({"method": "bitcoin"}, available_methods=["mollie", "bitcoin"])
        self.assertTrue(form.is_valid(), form.errors)

    def test_methode_buiten_de_lijst_geweigerd(self) -> None:
        """Bitcoin staat uit: een verzonnen POST-veld komt er niet doorheen."""
        form = OrderRetryMethodForm({"method": "bitcoin"}, available_methods=["mollie"])
        self.assertFalse(form.is_valid())

    def test_lege_methode_is_geldig_en_valt_terug_op_mollie(self) -> None:
        """Een oudere knop stuurt geen methode mee; die mag niet stukgaan."""
        form = OrderRetryMethodForm({}, available_methods=["mollie", "bitcoin"])
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data["method"])

    def test_onzin_methode_geweigerd(self) -> None:
        form = OrderRetryMethodForm({"method": "gratis"}, available_methods=["mollie", "bitcoin"])
        self.assertFalse(form.is_valid())


class ContactBerichtFormTest(MadeFlowTestCase):
    """De buitendeur: verplichte velden en de honeypot."""

    def _data(self, **extra: str) -> dict[str, str]:
        gegevens = {"naam": "Marieke", "email": "marieke@voorbeeld.nl", "bericht": "Hallo"}
        gegevens.update(extra)
        return gegevens

    def test_geldig_bericht(self) -> None:
        form = ContactBerichtForm(self._data(), tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)

    def test_zonder_bericht_ongeldig(self) -> None:
        form = ContactBerichtForm(self._data(bericht=""), tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("bericht", form.errors)

    def test_ongeldig_mailadres_wordt_geweigerd(self) -> None:
        form = ContactBerichtForm(self._data(email="geen adres"), tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_gevulde_honeypot_is_spam(self) -> None:
        """Een mens ziet dit veld niet; een bot vult het in."""
        form = ContactBerichtForm(self._data(website="http://spam.nl"), tenant=self.tenant)

        self.assertFalse(form.is_valid())


class MandateConfirmFormTests(MadeFlowTestCase):
    """De buitendeur van de bevestigpagina (PLAN_HERHALING_INCASSO COMMIT_6).

    Zonder vinkje geen machtiging; een gevulde honeypot komt er niet door.
    """

    def test_zonder_vinkje_ongeldig(self) -> None:
        form = MandateConfirmForm(data={})
        self.assertFalse(form.is_valid())
        self.assertIn("akkoord", form.errors)
        self.assertIn("Vink het vakje aan", str(form.errors["akkoord"]))

    def test_met_vinkje_geldig(self) -> None:
        form = MandateConfirmForm(data={"akkoord": "on"})
        self.assertTrue(form.is_valid())

    def test_gevulde_honeypot_ongeldig(self) -> None:
        """Een bot vult het verborgen veld; een echte bezoeker nooit."""
        form = MandateConfirmForm(data={"akkoord": "on", "website": "spam"})
        self.assertFalse(form.is_valid())
        self.assertIn("website", form.errors)


class GuestActivationConfirmFormTests(MadeFlowTestCase):
    """Bevestigknop op de activatiepagina (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_13)."""

    def test_zonder_invoer_geldig(self) -> None:
        self.assertTrue(GuestActivationConfirmForm(data={}).is_valid())

    def test_gevulde_honeypot_ongeldig(self) -> None:
        form = GuestActivationConfirmForm(data={"website": "spam"})
        self.assertFalse(form.is_valid())
        self.assertIn("website", form.errors)


class BoekLinkFormTests(MadeFlowTestCase):
    def _opties(self, raw: str) -> list[int]:
        form = BoekLinkForm({"opties": raw})
        self.assertTrue(form.is_valid(), form.errors)
        return form.cleaned_data["opties"]  # type: ignore[no-any-return]

    def test_lijst_van_ints(self) -> None:
        self.assertEqual(self._opties("146,12"), [12, 146])

    def test_ongeldig_valt_weg(self) -> None:
        self.assertEqual(self._opties("abc,,-3,146"), [146])

    def test_leeg(self) -> None:
        self.assertEqual(self._opties(""), [])

    def test_dubbel_telt_een_keer(self) -> None:
        self.assertEqual(self._opties("5,5"), [5])

    def test_te_lang_is_ongeldig(self) -> None:
        self.assertFalse(BoekLinkForm({"opties": "1," * 150}).is_valid())


class HerroepenPrefillFormTests(SimpleTestCase):
    def test_nummer_of_leeg(self) -> None:
        self.assertEqual(HerroepenPrefillForm({"bestelling": " KRS-1 "}).bestelnummer(), "KRS-1")
        self.assertEqual(HerroepenPrefillForm({}).bestelnummer(), "")
        self.assertEqual(HerroepenPrefillForm({"bestelling": "9" * 31}).bestelnummer(), "")

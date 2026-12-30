"""Forms van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W7)."""

from __future__ import annotations

from typing import Any, cast

from django import forms
from django.test import SimpleTestCase

from orders.forms_setup_wizard import (
    AccountantActionForm,
    AccountantInviteForm,
    MoneySwitchForm,
    PackageForm,
    StepForm,
    StepQueryForm,
    _label,
)
from orders.services.setup_wizard.contract import Field, Option, SetupPlug, Step, Suggestion


class PackageFormTests(SimpleTestCase):
    def test_pakket_met_stekker_mag(self) -> None:
        form = PackageForm({"package": "snelstart"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["package"], "snelstart")

    def test_onbekend_of_leeg_pakket_geweigerd(self) -> None:
        for value in ("bestaatniet", ""):
            with self.subTest(value=value):
                self.assertFalse(PackageForm({"package": value}).is_valid())
        self.assertEqual(PackageForm({}).errors["package"], ["Kies je boekhoudpakket."])


class StepQueryFormTests(SimpleTestCase):
    def test_stapnummer(self) -> None:
        form = StepQueryForm({"step": "3"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["step"], 3)

    def test_ongeldig_stapnummer(self) -> None:
        for value in ("0", "abc", "-1"):
            with self.subTest(value=value):
                self.assertFalse(StepQueryForm({"step": value}).is_valid())


class _Plug:
    """Nepstekker: twee rekeningen, voorstel 8010, 4000 past niet."""

    OPTIONS = [Option("a1", "8010", "Omzet laag"), Option("a2", "4000", "Kosten")]

    def options(self, config: Any, field: Field) -> list[Option]:
        return list(self.OPTIONS)

    def suggest(self, config: Any, field: Field) -> Suggestion | None:
        return Suggestion("a1", "Standaard rekeningschema") if field.key == "revenue" else None

    def fits(self, config: Any, field: Field, option: Option) -> bool:
        return option.id != "a2"


_STEP = Step(
    "revenue_vat",
    (Field("revenue", "Omzetrekening"), Field("extra", "Extra", required=False)),
)


def _form(data: dict[str, str] | None = None, answers: dict[str, str] | None = None) -> StepForm:
    plug = cast(SetupPlug, _Plug())
    return StepForm(data, plug=plug, config=None, step=_STEP, answers=answers or {})


class StepFormTests(SimpleTestCase):
    def test_velden_en_keuzes_van_de_stekker(self) -> None:
        form = _form()
        self.assertEqual(list(form.fields), ["revenue", "extra"])
        field = form.fields["revenue"]
        assert isinstance(field, forms.ChoiceField)
        self.assertEqual(
            list(cast(Any, field.choices)),
            [("", "Kies…"), ("a1", "8010 Omzet laag"), ("a2", "4000 Kosten")],
        )
        self.assertTrue(field.required)
        self.assertFalse(form.fields["extra"].required)

    def test_voorstel_zonder_antwoord(self) -> None:
        row = _form().rows()[0]
        self.assertEqual(row["field"].value(), "a1")
        self.assertEqual(row["suggestion"].reason, "Standaard rekeningschema")
        self.assertFalse(row["misfit"])

    def test_antwoord_gaat_voor_voorstel_en_past_niet(self) -> None:
        row = _form(answers={"revenue": "a2"}).rows()[0]
        self.assertEqual(row["field"].value(), "a2")
        self.assertIsNone(row["suggestion"])
        self.assertTrue(row["misfit"])

    def test_past_niet_weigert_niet(self) -> None:
        form = _form({"revenue": "a2"})
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data, {"revenue": "a2", "extra": ""})

    def test_onbekende_of_lege_keuze_geweigerd(self) -> None:
        self.assertEqual(_form({"revenue": "zz"}).errors["revenue"], ["Kies uit de lijst."])
        self.assertEqual(_form({"revenue": ""}).errors["revenue"], ["Maak een keuze."])

    def test_label_zonder_eigen_nummer(self) -> None:
        self.assertEqual(_label(Option("2026-11-01", "2026-11-01", "11-2026")), "11-2026")
        self.assertEqual(_label(Option("7", "7", "")), "7")


class AccountantInviteFormTests(SimpleTestCase):
    _CHOICES = [("revenue_vat", "Omzet en btw"), ("money", "Geld")]

    def test_alle_stappen_standaard_aangevinkt(self) -> None:
        form = AccountantInviteForm(choices=self._CHOICES)
        self.assertEqual(form.initial["steps"], ["revenue_vat", "money"])

    def test_geldig(self) -> None:
        form = AccountantInviteForm(
            {"email": "b@example.com", "steps": ["money"]}, choices=self._CHOICES
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["steps"], ["money"])

    def test_geen_stap_of_een_stap_buiten_de_lijst(self) -> None:
        for steps in ([], ["connect"]):
            with self.subTest(steps=steps):
                form = AccountantInviteForm(
                    {"email": "b@example.com", "steps": steps}, choices=self._CHOICES
                )
                self.assertFalse(form.is_valid())

    def test_ongeldig_adres(self) -> None:
        form = AccountantInviteForm(
            {"email": "geen-adres", "steps": ["money"]}, choices=self._CHOICES
        )
        self.assertFalse(form.is_valid())


class AccountantActionFormTests(SimpleTestCase):
    def test_bewaren_of_klaar_en_niets_anders(self) -> None:
        for action, ok in (("save", True), ("finish", True), ("start", False), ("", False)):
            with self.subTest(action=action):
                self.assertEqual(AccountantActionForm({"action": action}).is_valid(), ok)


class MoneySwitchFormTests(SimpleTestCase):
    def test_aanzetten_zonder_vinkje(self) -> None:
        self.assertTrue(MoneySwitchForm({"switch": "tip_on"}).is_valid())

    def test_uitzetten_vraagt_een_vinkje(self) -> None:
        self.assertFalse(MoneySwitchForm({"switch": "bitcoin_off"}).is_valid())
        self.assertTrue(MoneySwitchForm({"switch": "bitcoin_off", "confirm": "on"}).is_valid())

    def test_onbekende_keuze(self) -> None:
        self.assertFalse(MoneySwitchForm({"switch": "alles_aan"}).is_valid())


class AccountantChoiceFormTests(SimpleTestCase):
    """V6d: alleen een administratie uit de lijst die deze browser kreeg."""

    def _form(self, code: str) -> Any:
        from orders.forms_setup_wizard import AccountantChoiceForm

        choices = [{"code": "111", "name": "Proef"}, {"code": "222", "name": ""}]
        return AccountantChoiceForm({"division": code}, choices=choices)

    def test_code_uit_de_lijst(self) -> None:
        form = self._form("111")
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["division"], "111")
        self.assertIn(("222", "222 (222)"), form.fields["division"].choices)

    def test_andere_code_geweigerd(self) -> None:
        self.assertFalse(self._form("999").is_valid())
        self.assertFalse(self._form("").is_valid())


class ApproveAdministrationFormTests(SimpleTestCase):
    def test_vinkje_verplicht(self) -> None:
        from orders.forms_setup_wizard import ApproveAdministrationForm

        seen = {"administration": "Proef (111)"}
        self.assertFalse(ApproveAdministrationForm(seen).is_valid())
        self.assertFalse(ApproveAdministrationForm({"mine": "on"}).is_valid())
        self.assertTrue(ApproveAdministrationForm({**seen, "mine": "on"}).is_valid())

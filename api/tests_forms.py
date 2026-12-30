"""Formulieren van de kaart Agent-toegang (ADR-0002)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.forms import (
    AgentInstellingForm,
    AgentIntrekForm,
    AgentLogFilterForm,
    AgentSleutelForm,
    AgentTerugzetForm,
    AgentToegangForm,
    AgentVrijgevenForm,
)


class AgentSleutelFormTests(SimpleTestCase):
    def _data(self, **kwargs: object) -> dict[str, object]:
        data: dict[str, object] = {
            "label": "Claude op laptop",
            "scopes": ["bestellingen.lezen"],
            "dagen": "90",
            "code": "123456",
        }
        data.update(kwargs)
        return data

    def test_geldig(self) -> None:
        form = AgentSleutelForm(self._data())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["dagen"], 90)

    def test_looptijd_buiten_30_60_90_ongeldig(self) -> None:
        self.assertFalse(AgentSleutelForm(self._data(dagen="365")).is_valid())

    def test_regels_zonder_lezen_ongeldig(self) -> None:
        self.assertFalse(AgentSleutelForm(self._data(scopes=["bestellingen.regels"])).is_valid())

    def test_overrulen_zonder_regels_ongeldig(self) -> None:
        data = self._data(scopes=["bestellingen.lezen", "capaciteit.overrulen"])
        self.assertFalse(AgentSleutelForm(data).is_valid())

    def test_onbekend_recht_ongeldig(self) -> None:
        self.assertFalse(AgentSleutelForm(self._data(scopes=["admin"])).is_valid())

    def test_code_moet_zes_tekens_zijn(self) -> None:
        self.assertFalse(AgentSleutelForm(self._data(code="123")).is_valid())

    def test_inkoopsleutel_van_30_dagen_is_geldig(self) -> None:
        form = AgentSleutelForm(self._data(scopes=["inkoop.lezen", "inkoop.schrijven"], dagen="30"))
        self.assertTrue(form.is_valid(), form.errors)

    def test_inkoop_met_bestellingen_is_ongeldig(self) -> None:
        form = AgentSleutelForm(
            self._data(scopes=["inkoop.lezen", "bestellingen.lezen"], dagen="30")
        )
        self.assertFalse(form.is_valid())
        self.assertIn("aparte sleutel", str(form.errors))

    def test_inkoop_schrijven_zonder_lezen_is_ongeldig(self) -> None:
        form = AgentSleutelForm(self._data(scopes=["inkoop.schrijven"], dagen="30"))
        self.assertFalse(form.is_valid())

    def test_inkoopsleutel_van_90_dagen_is_ongeldig(self) -> None:
        form = AgentSleutelForm(self._data(scopes=["inkoop.lezen"], dagen="90"))
        self.assertFalse(form.is_valid())
        self.assertIn("30 dagen", str(form.errors))


class AgentKleineFormsTests(SimpleTestCase):
    def test_intrekken_vraagt_een_positief_id(self) -> None:
        self.assertTrue(AgentIntrekForm({"agent_intrekken": "3"}).is_valid())
        self.assertFalse(AgentIntrekForm({"agent_intrekken": "0"}).is_valid())

    def test_toegang_leeg_is_uit(self) -> None:
        form = AgentToegangForm({})
        self.assertTrue(form.is_valid())
        self.assertFalse(form.cleaned_data["agent_aan"])


class AgentLogFilterFormTests(SimpleTestCase):
    def test_geldige_filters(self) -> None:
        data = AgentLogFilterForm(
            {
                "sleutel": "3",
                "actie": "ping",
                "uitkomst": "gelukt",
                "van": "2026-11-01",
                "pagina": "2",
            }
        ).bruikbaar()
        self.assertEqual(data["sleutel"], 3)
        self.assertEqual(data["actie"], "ping")
        self.assertEqual(data["pagina"], 2)
        self.assertEqual(str(data["van"]), "2026-11-01")

    def test_ongeldig_veld_valt_weg_en_de_rest_blijft(self) -> None:
        data = AgentLogFilterForm(
            {"actie": "rm -rf", "uitkomst": "gelukt", "pagina": "0"}
        ).bruikbaar()
        self.assertEqual(data, {"uitkomst": "gelukt"})

    def test_leeg_is_geen_filter(self) -> None:
        self.assertEqual(AgentLogFilterForm({}).bruikbaar(), {})


class AgentLogboekFormTests(SimpleTestCase):
    def test_terugzet_form(self) -> None:
        self.assertTrue(AgentTerugzetForm({"agent_terugzetten": "3"}).is_valid())
        self.assertFalse(AgentTerugzetForm({"agent_terugzetten": "0"}).is_valid())

    def test_vrijgeven_form(self) -> None:
        self.assertTrue(AgentVrijgevenForm({"agent_vrijgeven": "on"}).is_valid())
        self.assertFalse(AgentVrijgevenForm({}).is_valid())


class AgentInstellingFormTests(SimpleTestCase):
    def test_leeg_mag_en_fout_adres_niet(self) -> None:
        self.assertTrue(AgentInstellingForm({"agent_instelling": "1"}).is_valid())
        self.assertTrue(
            AgentInstellingForm(
                {"anker_ontvanger": "jij@voorbeeld.test", "mail_groet": "Groet"}
            ).is_valid()
        )
        self.assertFalse(AgentInstellingForm({"anker_ontvanger": "geen-adres"}).is_valid())

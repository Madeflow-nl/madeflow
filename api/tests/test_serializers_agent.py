"""Buitendeur van de agent-ingang: query-serializers (ADR-0002)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.serializers.agent import (
    AgentBeheerActieSerializer,
    AgentBeheerLeesSerializer,
    AgentOntgrendelSerializer,
    AgentZoekBestellingenSerializer,
    AgentZoekProductenSerializer,
)


class AgentZoekBestellingenSerializerTests(SimpleTestCase):
    def test_tekst_alleen_is_geldig(self) -> None:
        s = AgentZoekBestellingenSerializer(data={"tekst": "Proef"})
        self.assertTrue(s.is_valid(), s.errors)

    def test_zonder_tekst_en_datum_ongeldig(self) -> None:
        self.assertFalse(AgentZoekBestellingenSerializer(data={}).is_valid())

    def test_van_na_tot_ongeldig(self) -> None:
        s = AgentZoekBestellingenSerializer(data={"van": "2026-11-20", "tot": "2026-11-19"})
        self.assertFalse(s.is_valid())

    def test_venster_langer_dan_62_dagen_ongeldig(self) -> None:
        s = AgentZoekBestellingenSerializer(data={"van": "2026-01-01", "tot": "2026-04-01"})
        self.assertFalse(s.is_valid())

    def test_te_lange_tekst_ongeldig(self) -> None:
        self.assertFalse(AgentZoekBestellingenSerializer(data={"tekst": "x" * 81}).is_valid())


class AgentZoekProductenSerializerTests(SimpleTestCase):
    def test_leeg_is_geldig_met_defaults(self) -> None:
        s = AgentZoekProductenSerializer(data={})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data, {"tekst": "", "bestelnummer": ""})

    def test_te_lang_bestelnummer_ongeldig(self) -> None:
        self.assertFalse(AgentZoekProductenSerializer(data={"bestelnummer": "x" * 41}).is_valid())


class AgentVoorstelSerializerTests(SimpleTestCase):
    def test_product_of_regel_niet_allebei(self) -> None:
        from api.serializers.agent import AgentVoorstelSerializer

        geldig = AgentVoorstelSerializer(data={"bestelnummer": "X-1", "product_id": 3, "aantal": 1})
        self.assertTrue(geldig.is_valid(), geldig.errors)
        beide = {"bestelnummer": "X-1", "product_id": 3, "regel_id": 4, "aantal": 1}
        self.assertFalse(AgentVoorstelSerializer(data=beide).is_valid())
        self.assertFalse(
            AgentVoorstelSerializer(data={"bestelnummer": "X-1", "aantal": 1}).is_valid()
        )

    def test_aantal_tussen_1_en_99(self) -> None:
        from api.serializers.agent import AgentVoorstelSerializer

        for aantal in (0, 100):
            data = {"bestelnummer": "X-1", "product_id": 3, "aantal": aantal}
            self.assertFalse(AgentVoorstelSerializer(data=data).is_valid())


class AgentVoorstelOverrulenSerializerTests(SimpleTestCase):
    def test_overrulen_vraagt_een_reden(self) -> None:
        from api.serializers.agent import AgentVoorstelSerializer

        basis = {"bestelnummer": "X-1", "product_id": 3, "aantal": 1, "overrulen": True}
        self.assertFalse(AgentVoorstelSerializer(data=basis).is_valid())
        met_reden = {**basis, "reden": "Extra deeg gemaakt"}
        self.assertTrue(AgentVoorstelSerializer(data=met_reden).is_valid())


class AgentOntgrendelSerializerTests(SimpleTestCase):
    def test_zes_cijfers_geldig(self) -> None:
        s = AgentOntgrendelSerializer(data={"code": "012345"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["code"], "012345")

    def test_geen_cijfers_te_kort_of_te_lang_ongeldig(self) -> None:
        for code in ("12ab56", "12345", "1234567", "", "12 456"):
            with self.subTest(code=code):
                self.assertFalse(AgentOntgrendelSerializer(data={"code": code}).is_valid())


class AgentBeheerSerializerTests(SimpleTestCase):
    def test_tool_en_params(self) -> None:
        s = AgentBeheerActieSerializer(data={"tool": "recept_wijzigen", "params": {"id": 1}})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["params"], {"id": 1})

    def test_params_mag_ontbreken_bij_lezen(self) -> None:
        s = AgentBeheerLeesSerializer(data={"tool": "recepten_zoeken"})
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["params"], {})

    def test_vreemde_toolnaam_ongeldig(self) -> None:
        for tool in ("Recept", "a/b", "x", "recept wijzigen"):
            with self.subTest(tool=tool):
                self.assertFalse(AgentBeheerActieSerializer(data={"tool": tool}).is_valid())

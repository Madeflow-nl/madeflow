"""Buitendeur van de inkoop-tools."""

from __future__ import annotations

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from api.serializers.agent_inkoop import (
    AgentBevestigSerializer,
    AgentBonSerializer,
    AgentHandmatigeRegelSerializer,
    AgentHandmatigSerializer,
    AgentRegelKoppelSerializer,
    AgentVerwachtNettoSerializer,
    AgentZoekIngredientenSerializer,
    AgentZoekLeveringenSerializer,
)
from core.tests_upload_fixtures import upload_jpeg


class AgentZoekLeveringenSerializerTests(SimpleTestCase):
    def test_leeg_is_geldig(self) -> None:
        self.assertTrue(AgentZoekLeveringenSerializer(data={}).is_valid())

    def test_onbekende_status_is_ongeldig(self) -> None:
        self.assertFalse(AgentZoekLeveringenSerializer(data={"status": "weg"}).is_valid())

    def test_van_na_tot_is_ongeldig(self) -> None:
        data = {"van": "2026-11-20", "tot": "2026-11-01"}
        self.assertFalse(AgentZoekLeveringenSerializer(data=data).is_valid())


class AgentZoekIngredientenSerializerTests(SimpleTestCase):
    def test_minstens_twee_tekens(self) -> None:
        self.assertFalse(AgentZoekIngredientenSerializer(data={"tekst": "a"}).is_valid())
        self.assertTrue(AgentZoekIngredientenSerializer(data={"tekst": "ta"}).is_valid())


class AgentBonSerializerTests(SimpleTestCase):
    def test_pdf_is_geldig(self) -> None:
        pdf = SimpleUploadedFile("bon.pdf", b"%PDF-1.4\n%%EOF\n", content_type="application/pdf")
        self.assertTrue(AgentBonSerializer(data={"foto": pdf}).is_valid())

    def test_foto_is_ongeldig_via_de_agent(self) -> None:
        self.assertFalse(AgentBonSerializer(data={"foto": upload_jpeg("bon.jpg")}).is_valid())

    def test_pdf_naam_met_andere_inhoud_is_ongeldig(self) -> None:
        nep = SimpleUploadedFile("bon.pdf", b"#!/bin/sh\n", content_type="application/pdf")
        self.assertFalse(AgentBonSerializer(data={"foto": nep}).is_valid())


class AgentSchrijfSerializerTests(SimpleTestCase):
    def test_koppelen_vraagt_ingredient_en_positieve_inhoud(self) -> None:
        self.assertTrue(AgentRegelKoppelSerializer(data={"ingredient_id": 3}).is_valid())
        data = {"ingredient_id": 3, "inhoud_per_stuk": "0"}
        self.assertFalse(AgentRegelKoppelSerializer(data=data).is_valid())

    def test_handmatige_regel_vraagt_positieve_hoeveelheid(self) -> None:
        regel = {"ingredient_id": 1, "hoeveelheid": "0"}
        self.assertFalse(AgentHandmatigeRegelSerializer(data=regel).is_valid())

    def test_handmatig_vraagt_minstens_een_regel(self) -> None:
        leeg = {"leverancier": "Molen", "leveringsdatum": "2026-11-20", "regels": []}
        self.assertFalse(AgentHandmatigSerializer(data=leeg).is_valid())
        regels = [{"ingredient_id": 1, "hoeveelheid": "4", "eenheid": "zak"}]
        invoer = AgentHandmatigSerializer(data={**leeg, "regels": regels})
        self.assertTrue(invoer.is_valid())
        self.assertEqual(invoer.regels_als_invoer()[0].eenheid, "zak")

    def test_bevestigen_weigert_toch_en_dubbele_regel(self) -> None:
        regel = {"regel_id": 1, "netto_g": "250000"}
        self.assertFalse(
            AgentBevestigSerializer(data={"verwacht": [regel], "toch": True}).is_valid()
        )
        self.assertFalse(AgentBevestigSerializer(data={"verwacht": [regel, regel]}).is_valid())
        invoer = AgentBevestigSerializer(data={"verwacht": [regel]})
        self.assertTrue(invoer.is_valid())
        self.assertEqual(str(invoer.als_dict()[1]), "250000.000")

    def test_verwacht_netto_mag_niet_negatief(self) -> None:
        data = {"regel_id": 1, "netto_g": "-1"}
        self.assertFalse(AgentVerwachtNettoSerializer(data=data).is_valid())

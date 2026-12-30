"""Buitendeur van de websitesleutel (ADR-0002)."""

from __future__ import annotations

from django.test import SimpleTestCase

from api.serializers.agent_boekingsdag import (
    AgentBoekingsdagDichtSerializer,
    AgentBoekingsdagenSerializer,
)


class AgentBoekingsdagenSerializerTests(SimpleTestCase):
    def test_geldig_venster(self) -> None:
        s = AgentBoekingsdagenSerializer(
            data={"product_id": "2785", "van": "2027-02-01", "tot": "2027-03-01"}
        )

        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["product_id"], 2785)

    def test_tot_voor_van_is_ongeldig(self) -> None:
        s = AgentBoekingsdagenSerializer(
            data={"product_id": 1, "van": "2027-03-01", "tot": "2027-02-01"}
        )

        self.assertFalse(s.is_valid())


class AgentBoekingsdagDichtSerializerTests(SimpleTestCase):
    def test_geldige_reden(self) -> None:
        s = AgentBoekingsdagDichtSerializer(
            data={"product_id": 1, "datum": "2027-02-14", "reden": "Workshopbon KRS-2026-3286"}
        )

        self.assertTrue(s.is_valid(), s.errors)

    def test_reden_met_mailadres_of_te_lang_is_ongeldig(self) -> None:
        for reden in ("iemand@example.org", "x" * 81, "ab"):
            s = AgentBoekingsdagDichtSerializer(
                data={"product_id": 1, "datum": "2027-02-14", "reden": reden}
            )
            self.assertFalse(s.is_valid(), reden)

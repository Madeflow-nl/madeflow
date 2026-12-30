"""Tests voor de levering-acties: annuleren en opnieuw lezen (pakbon-intake hardening C2)."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from sourcing.models import BonControleStatus, Levering, LeveringStatus
from sourcing.services.levering_acties import annuleer_levering, start_herlees_levering


class AnnuleerLeveringTests(MadeFlowTestCase):
    def test_concept_wordt_geannuleerd(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant)

        annuleer_levering(levering)

        self.assertEqual(levering.status, LeveringStatus.GEANNULEERD)

    def test_mislukte_scan_wordt_geannuleerd(self) -> None:
        """Een mislukte scan moet ook weggezet kunnen worden (eigenaar: alles behalve bevestigd)."""
        levering = Levering.objects.create(tenant=self.tenant, status=LeveringStatus.MISLUKT)

        annuleer_levering(levering)

        self.assertEqual(levering.status, LeveringStatus.GEANNULEERD)

    def test_bevestigde_levering_kan_niet_geannuleerd(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant, status=LeveringStatus.BEVESTIGD)

        with self.assertRaises(ValueError):
            annuleer_levering(levering)


class StartHerleesLeveringTests(MadeFlowTestCase):
    def test_mislukte_scan_met_foto_reset_naar_concept(self) -> None:
        levering = Levering.objects.create(
            tenant=self.tenant,
            status=LeveringStatus.MISLUKT,
            leesfout="onleesbaar",
            foto="pakbonnen/fake.jpg",
        )

        start_herlees_levering(levering)

        self.assertEqual(levering.status, LeveringStatus.CONCEPT)
        self.assertEqual(levering.leesfout, "")

    def test_zonder_foto_kan_niet(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant, status=LeveringStatus.MISLUKT)

        with self.assertRaises(ValueError):
            start_herlees_levering(levering)

    def test_bevestigde_levering_kan_niet_herlezen(self) -> None:
        levering = Levering.objects.create(
            tenant=self.tenant, status=LeveringStatus.BEVESTIGD, foto="pakbonnen/fake.jpg"
        )

        with self.assertRaises(ValueError):
            start_herlees_levering(levering)

    def test_herlezen_zet_de_rekencontrole_terug(self) -> None:
        # De oude "rond" hoort niet bij regels die de worker nog gaat vervangen (grens 1).
        levering = Levering.objects.create(
            tenant=self.tenant,
            foto="pakbonnen/fake.pdf",
            controle_status=BonControleStatus.ROND,
        )

        start_herlees_levering(levering)

        levering.refresh_from_db()
        self.assertEqual(levering.controle_status, BonControleStatus.ONBEKEND)

    def test_geannuleerde_levering_kan_niet_herlezen(self) -> None:
        levering = Levering.objects.create(
            tenant=self.tenant, status=LeveringStatus.GEANNULEERD, foto="pakbonnen/fake.pdf"
        )

        with self.assertRaises(ValueError):
            start_herlees_levering(levering)
        levering.refresh_from_db()
        self.assertEqual(levering.status, LeveringStatus.GEANNULEERD)

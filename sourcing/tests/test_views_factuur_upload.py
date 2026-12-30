"""Tests voor de factuur-upload en de lees-worker."""

from __future__ import annotations

import tempfile
from decimal import Decimal
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from core.tests_upload_fixtures import upload_jpeg
from recipes.models import Ingredient
from sourcing.models import (
    FactuurStatus,
    Inkoopfactuur,
    Levering,
    Leveringsregel,
    LeveringStatus,
    Supplier,
    SupplierIngredientAlias,
)
from sourcing.services.factuur_extract import FactuurExtractie, FactuurRegel
from sourcing.services.pakbon_extract import PakbonExtractError


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class FactuurUploadViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("sourcing:factuur_upload")

    def test_upload_maakt_een_concept_factuur_en_kickt_de_worker(self) -> None:
        bestand = upload_jpeg("factuur.jpg")

        with patch("sourcing.views.kick_parse_factuur") as kick:
            resp = self.client.post(self.url, {"bestand": bestand})

        self.assertEqual(resp.status_code, 201, resp.content)
        factuur = Inkoopfactuur.objects.get()
        self.assertEqual(factuur.tenant, self.tenant)
        self.assertEqual(factuur.status, FactuurStatus.CONCEPT)
        self.assertTrue(factuur.bestand)
        kick.assert_called_once_with(factuur.pk)

    def test_ander_bestandstype_wordt_geweigerd(self) -> None:
        bestand = SimpleUploadedFile("x.txt", b"hoi", content_type="text/plain")

        with patch("sourcing.views.kick_parse_factuur"):
            resp = self.client.post(self.url, {"bestand": bestand})

        self.assertEqual(resp.status_code, 400)
        self.assertFalse(Inkoopfactuur.objects.exists())

    def test_login_vereist(self) -> None:
        self.client.logout()

        with patch("sourcing.views.kick_parse_factuur"):
            resp = self.client.post(self.url, {"bestand": upload_jpeg("factuur.jpg")})

        self.assertIn(resp.status_code, (302, 403))


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class ParseFactuurCommandTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.speltbloem = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm="speltbloem",
            ingredient=self.speltbloem,
        )
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            bestand=upload_jpeg("factuur.jpg"),
        )
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.FIXED_NOW.date(),
            status=LeveringStatus.BEVESTIGD,
        )
        self.leveringsregel = Leveringsregel.objects.create(
            levering=levering,
            ingredient=self.speltbloem,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            eenheid="zak",
        )

    def _extractie(self, **overrides: object) -> FactuurExtractie:
        velden: dict[str, object] = {
            "leverancier": "Landgoud",
            "factuurdatum": self.FIXED_NOW.date().isoformat(),
            "factuurnummer": "2026-4471",
            "totaal": 154.0,
            "totaal_incl_btw": True,
            "leesbaar": True,
            "regels": [
                FactuurRegel(
                    ruwe_naam="Speltbloem",
                    hoeveelheid=4.0,
                    eenheid="zak",
                    leverdatum=None,
                    prijs=38.5,
                    prijs_soort="per_stuk",
                    prijs_incl_btw=True,
                    zeker=True,
                )
            ],
        }
        velden.update(overrides)
        return FactuurExtractie(**velden)  # type: ignore[arg-type]

    def test_command_leest_en_koppelt(self) -> None:
        with patch(
            "sourcing.management.commands.parse_factuur.extract_factuur",
            return_value=self._extractie(),
        ):
            call_command("parse_factuur", self.factuur.pk)

        self.factuur.refresh_from_db()
        self.assertEqual(self.factuur.status, FactuurStatus.CONCEPT)
        regel = self.factuur.regels.get()
        self.assertEqual(regel.leveringsregel, self.leveringsregel)

    def test_command_markeert_mislukt_bij_een_leesfout(self) -> None:
        """Fail-closed: het bestand blijft bewijs en de fout staat op het scherm."""
        with patch(
            "sourcing.management.commands.parse_factuur.extract_factuur",
            side_effect=PakbonExtractError("Claude-call mislukt"),
        ):
            call_command("parse_factuur", self.factuur.pk)

        self.factuur.refresh_from_db()
        self.assertEqual(self.factuur.status, FactuurStatus.MISLUKT)
        self.assertIn("mislukt", self.factuur.leesfout)
        self.assertTrue(self.factuur.bestand)

    def test_onleesbare_factuur_levert_geen_regels(self) -> None:
        with patch(
            "sourcing.management.commands.parse_factuur.extract_factuur",
            return_value=self._extractie(leesbaar=False, regels=[]),
        ):
            call_command("parse_factuur", self.factuur.pk)

        self.factuur.refresh_from_db()
        self.assertEqual(self.factuur.status, FactuurStatus.MISLUKT)
        self.assertEqual(self.factuur.regels.count(), 0)

    def test_prijzen_landen_nog_niet_op_de_levering(self) -> None:
        """Lezen is nog geen akkoord: de bakker beslist op het afstemscherm."""
        with patch(
            "sourcing.management.commands.parse_factuur.extract_factuur",
            return_value=self._extractie(),
        ):
            call_command("parse_factuur", self.factuur.pk)

        self.leveringsregel.refresh_from_db()
        self.assertIsNone(self.leveringsregel.inkoopprijs)

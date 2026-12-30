"""Tests voor het commando ``recept_rekenweg`` (plan één rekenweg, R0a)."""

from __future__ import annotations

import importlib.util
from io import StringIO
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings

from core.test_base import TwoTenantTestCase, alleen_intern


class RekenwegCommandoTests(TwoTenantTestCase):
    def test_onbekende_bakkerij_faalt(self) -> None:
        with self.assertRaises(CommandError):
            call_command("recept_rekenweg", "meet", "--tenant", "bestaat-niet")

    def test_json_in_de_repo_geweigerd(self) -> None:
        pad = Path(settings.BASE_DIR) / "meting.json"
        with self.assertRaises(CommandError):
            call_command(
                "recept_rekenweg", "meet", "--tenant", self.tenant.slug, "--json", str(pad)
            )
        self.assertFalse(pad.exists())

    def test_samenvatting_eindigt_met_verschil(self) -> None:
        uit = StringIO()
        call_command("recept_rekenweg", "meet", "--tenant", self.tenant.slug, stdout=uit)
        self.assertRegex(uit.getvalue().strip().splitlines()[-1], r"^verschil: \d+ recepten$")

    def test_samenvatting_noemt_vangnet_en_snapshots(self) -> None:
        uit = StringIO()
        call_command("recept_rekenweg", "meet", "--tenant", self.tenant.slug, stdout=uit)
        tekst = uit.getvalue()
        self.assertRegex(tekst, r"vangnet: \d+ recepten \(")
        self.assertRegex(tekst, r"snapshots oude vorm: \d+ van \d+")

    @override_settings(DEBUG=False)
    def test_snapshots_rekenen_geweigerd_buiten_lokaal(self) -> None:
        with self.assertRaisesMessage(CommandError, "niet op canary of customers"):
            call_command(
                "recept_rekenweg", "meet", "--tenant", self.tenant.slug, "--snapshots-rekenen"
            )

    @override_settings(DEBUG=True)
    def test_snapshots_rekenen_lokaal(self) -> None:
        uit = StringIO()
        call_command(
            "recept_rekenweg",
            "meet",
            "--tenant",
            self.tenant.slug,
            "--snapshots-rekenen",
            stdout=uit,
        )
        self.assertIn("snapshots doorgerekend: 0, fout: []", uit.getvalue())


@alleen_intern
class KopieProductieKolommenTests(SimpleTestCase):
    """De productiekopie neemt de velden mee zonder welke de meting op de kopie verkeerd rekent."""

    def test_rekenvelden_in_de_kolomlijst(self) -> None:
        pad = Path(settings.BASE_DIR) / "scripts" / "kopie_productie.py"
        spec = importlib.util.spec_from_file_location("kopie_productie", pad)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        kolommen = module.KOLOMMEN
        self.assertIn("rekenwijze", kolommen["recipes_recipe"])
        self.assertIn("eenheden", kolommen["recipes_recipe"])
        self.assertIn("stuks_per_batch", kolommen["products_product"])
        versie = kolommen["recipes_recipeversion"]
        self.assertTrue({"snapshot", "status", "nummer", "recipe_id", "tenant_id"} <= set(versie))
        self.assertNotIn("gemaakt_door_id", versie)
        self.assertNotIn("naam", versie)


class OmzettenCommandoTests(TwoTenantTestCase):
    """``recept_rekenweg omzetten`` (R7c deel 1): standaard een droogloop, ``--schrijf`` schrijft."""

    def setUp(self) -> None:
        super().setUp()
        from recipes.tests.harnas.vormen import bouw_vormen

        self.recept = bouw_vormen(self.tenant)["13_koppel_leeg_hoofd"]

    def _rekenwijze(self) -> str:
        from recipes.models import Recipe

        return Recipe.objects.get(pk=self.recept.pk).rekenwijze

    def test_droogloop_meldt_en_schrijft_niets(self) -> None:
        uit = StringIO()
        call_command("recept_rekenweg", "omzetten", "--tenant", self.tenant.slug, stdout=uit)
        self.assertIn(f"  {self.recept.pk} vorm 1 omgezet", uit.getvalue())
        self.assertRegex(
            uit.getvalue(), r"omgezet: vorm 1 \d+, vorm 1b \d+, vorm 2 \d+, vorm 3 \d+"
        )
        self.assertTrue(uit.getvalue().strip().endswith("droogloop: niets geschreven"))
        self.assertEqual(self._rekenwijze(), "")

    def test_schrijf(self) -> None:
        uit = StringIO()
        call_command(
            "recept_rekenweg",
            "omzetten",
            "--tenant",
            self.tenant.slug,
            "--schrijf",
            "--door",
            self.user.username,
            stdout=uit,
        )
        self.assertEqual(self._rekenwijze(), "pct")
        # Koude blik dff5e9997 L3: wie omzette en de getallen van vóór de omzetting staan erin.
        from core.models import ActivityLog

        log = ActivityLog.objects.get(action="recipe_rekenwijze_omgezet", target_id=self.recept.pk)
        self.assertEqual(log.actor, self.user)
        self.assertTrue(log.changes["voor"][0]["koppels"])

    def test_schrijf_zonder_door_geweigerd(self) -> None:
        with self.assertRaisesMessage(CommandError, "--door"):
            call_command("recept_rekenweg", "omzetten", "--tenant", self.tenant.slug, "--schrijf")
        self.assertEqual(self._rekenwijze(), "")

    def test_onbekende_gebruiker(self) -> None:
        with self.assertRaisesMessage(CommandError, "Onbekende gebruiker"):
            call_command(
                "recept_rekenweg",
                "omzetten",
                "--tenant",
                self.tenant.slug,
                "--schrijf",
                "--door",
                "bestaat-niet",
            )

    def test_schrijf_geweigerd_als_het_scherm_verschuift(self) -> None:
        from decimal import Decimal
        from unittest import mock

        with (
            mock.patch("recipes.services.omzetting_per_vorm.GRENS", Decimal("-1")),
            self.assertRaisesMessage(CommandError, "Niets geschreven"),
        ):
            call_command(
                "recept_rekenweg",
                "omzetten",
                "--tenant",
                self.tenant.slug,
                "--schrijf",
                "--door",
                self.user.username,
                stdout=StringIO(),
            )
        self.assertEqual(self._rekenwijze(), "")

    def test_onbekende_bakkerij(self) -> None:
        with self.assertRaises(CommandError):
            call_command("recept_rekenweg", "omzetten", "--tenant", "bestaat-niet")

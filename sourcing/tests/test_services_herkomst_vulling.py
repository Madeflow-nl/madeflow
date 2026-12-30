"""Tests voor het inlezen van onderzochte herkomst (docs/features/winkelpaginas.md, "Vulling")."""

from __future__ import annotations

import json
import tempfile
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import override_settings

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from products.models import Product
from sourcing.models import Supplier
from sourcing.models_analyse import Analyse
from sourcing.models_certificaat import BioCertificaat
from sourcing.models_profiel import LeverancierFeit
from sourcing.services.herkomst_vulling import (
    VullingFout,
    laad,
    maak_plan,
    pas_toe,
    vind_leverancier,
)

TRACES = "https://webgate.ec.europa.eu/tracesnt/directory/publication/organic-operator/synthetisch-test.pdf"


class HerkomstVullingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.leverancier = Supplier.objects.create(tenant=self.tenant, name="Voorbeeld Leverancier")
        self.meel = Product.objects.create(
            tenant=self.tenant, name="Voorbeeldmeel", biologisch=True
        )
        self.spelt = Product.objects.create(tenant=self.tenant, name="Voorbeeldbloem")

    def _regel(self, **extra: Any) -> dict[str, Any]:
        regel: dict[str, Any] = {
            "namen_in_madeflow": ["Voorbeeld Leverancier Voluit", "Voorbeeld Leverancier"],
            "plaats": "Testplaats",
            "korte_tekst": "Zelfgemaakt leveranciersprofiel voor tests.",
            "bron_url": "https://example.com/bedrijf/",
            "feiten": [
                {
                    "sleutel": "Biologisch sinds",
                    "waarde": "2000",
                    "bron_url": "https://example.com/",
                },
                {"sleutel": "Grond", "waarde": "Klei", "bron_url": ""},
            ],
            "certificaat": {
                "nummer": "TEST-CERTIFICAAT",
                "controleorgaan": "Testcontrole",
                "geldig_van": "2026-07-08",
                "geldig_tot": "2029-01-01",
                "traces_url": TRACES,
                "producten": "Granen",
            },
            "producten": [self.meel.pk, self.spelt.pk],
        }
        regel.update(extra)
        return regel

    def test_plan_schrijft_niets(self) -> None:
        plan = maak_plan(self.tenant, self._regel())
        self.assertEqual(plan.supplier, self.leverancier)
        self.assertIn("plaats", plan.profiel)
        self.assertEqual(len(plan.producten), 2)
        self.assertIsNotNone(plan.certificaat_nieuw)
        self.leverancier.refresh_from_db()
        self.assertEqual(self.leverancier.plaats, "")
        self.assertFalse(BioCertificaat.objects.exists())

    def test_toepassen_schrijft_alles_en_houdt_profiel_dicht(self) -> None:
        pas_toe(self.tenant, self._regel())
        self.leverancier.refresh_from_db()
        self.assertEqual(self.leverancier.plaats, "Testplaats")
        self.assertFalse(self.leverancier.openbaar)
        self.assertEqual(
            list(LeverancierFeit.objects.values_list("sleutel", "volgorde")),
            [("Biologisch sinds", 0), ("Grond", 1)],
        )
        cert = BioCertificaat.objects.get()
        self.assertEqual((cert.tenant, cert.supplier), (self.tenant, self.leverancier))
        self.meel.refresh_from_db()
        self.assertEqual(self.meel.supplier, self.leverancier)

    def test_tweede_keer_is_niets_te_doen(self) -> None:
        pas_toe(self.tenant, self._regel())
        plan = maak_plan(self.tenant, self._regel())
        self.assertTrue(plan.leeg)
        pas_toe(self.tenant, self._regel())
        self.assertEqual(BioCertificaat.objects.count(), 1)
        self.assertEqual(LeverancierFeit.objects.count(), 2)

    def test_product_van_andere_tenant_stopt_alles(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Geheim")
        regel = self._regel(producten=[self.meel.pk, vreemd.pk])
        with self.assertRaises(VullingFout):
            pas_toe(self.tenant, regel)
        self.meel.refresh_from_db()
        self.assertIsNone(self.meel.supplier)
        self.assertFalse(BioCertificaat.objects.exists())

    def test_vind_leverancier_valt_terug_op_een_bestaande_alias(self) -> None:
        self.assertEqual(vind_leverancier(self.tenant, self._regel()), self.leverancier)
        with self.assertRaises(VullingFout):
            vind_leverancier(self.tenant, self._regel(namen_in_madeflow=["Niemand"]))

    def test_onbekende_of_inactieve_leverancier_stopt(self) -> None:
        self.leverancier.is_active = False
        self.leverancier.save()
        with self.assertRaises(VullingFout):
            maak_plan(self.tenant, self._regel())

    def test_leverancier_van_andere_tenant_wordt_niet_gevonden(self) -> None:
        Supplier.objects.create(tenant=self.other_tenant, name="Andere Voorbeeldleverancier")
        with self.assertRaises(VullingFout):
            maak_plan(self.tenant, self._regel(namen_in_madeflow=["Andere Voorbeeldleverancier"]))

    def test_traces_link_buiten_het_register_stopt(self) -> None:
        regel = self._regel()
        regel["certificaat"]["traces_url"] = "https://evil.example/x.pdf"
        with self.assertRaises(VullingFout):
            maak_plan(self.tenant, regel)

    def test_analyse_wordt_eenmalig_ingelezen(self) -> None:
        analyse = {
            "product": self.meel.pk,
            "oogstjaar": 2026,
            "partij": "TEST-PARTIJ",
            "lab": "Testlaboratorium",
            "rapportdatum": "2026-09-04",
            "waarden": [{"sleutel": "Eiwit", "waarde": "13,3", "eenheid": "%"}],
        }
        pas_toe(self.tenant, self._regel(analyses=[analyse]))
        self.assertEqual(Analyse.objects.count(), 1)
        self.assertEqual(Analyse.objects.get().product, self.meel)
        plan = maak_plan(self.tenant, self._regel(analyses=[analyse]))
        self.assertEqual(plan.analyses_nieuw, [])
        self.assertTrue(plan.leeg)

    def test_analyse_met_vreemd_product_stopt(self) -> None:
        vreemd = Product.objects.create(tenant=self.other_tenant, name="Geheim")
        analyse = {
            "product": vreemd.pk,
            "oogstjaar": 2026,
            "rapportdatum": "2026-09-04",
            "waarden": [],
        }
        with self.assertRaises(VullingFout):
            maak_plan(self.tenant, self._regel(analyses=[analyse]))

    def test_zonder_certificaat_mag(self) -> None:
        plan = pas_toe(self.tenant, self._regel(certificaat=None))
        self.assertIsNone(plan.certificaat_nieuw)
        self.assertFalse(BioCertificaat.objects.exists())

    def test_loader_leest_zelfgemaakte_data_met_uitleg(self) -> None:
        regels = [self._regel(), self._regel(certificaat=None, producten=[])]
        with tempfile.TemporaryDirectory() as directory:
            pad = Path(directory) / "synthetisch.json"
            pad.write_text(json.dumps({"_uitleg": "Uitsluitend testdata", "leveranciers": regels}))
            self.assertEqual(laad(pad), regels)

    def test_bestaand_openbaar_profiel_blijft_openbaar(self) -> None:
        self.leverancier.openbaar = True
        self.leverancier.save(update_fields=["openbaar"])
        pas_toe(self.tenant, self._regel())
        self.leverancier.refresh_from_db()
        self.assertTrue(self.leverancier.openbaar)


class VulHerkomstCommandoTests(TwoTenantTestCase):
    def test_tenant_en_bestand_zijn_verplicht_voor_de_handler(self) -> None:
        for options, missing in (
            ({"tenant": self.tenant.slug}, "--bestand"),
            ({"bestand": "test.json"}, "--tenant"),
        ):
            with self.subTest(missing=missing):
                with patch(
                    "sourcing.management.commands.vul_herkomst.Command.handle", return_value=None
                ) as handler:
                    with self.assertNumQueries(0), self.assertRaisesMessage(CommandError, missing):
                        call_command("vul_herkomst", **options)
                    handler.assert_not_called()

    def setUp(self) -> None:
        super().setUp()
        self.leverancier = Supplier.objects.create(tenant=self.tenant, name="Voorbeeld Leverancier")
        self.meel = Product.objects.create(tenant=self.tenant, name="Voorbeeldmeel")
        regel = {
            "namen_in_madeflow": ["Voorbeeld Leverancier"],
            "plaats": "Testplaats",
            "feiten": [],
            "certificaat": None,
            "producten": [self.meel.pk],
        }
        self.map = tempfile.TemporaryDirectory()
        self.bestand = Path(self.map.name) / "vulling.json"
        self.bestand.write_text(json.dumps({"leveranciers": [regel]}), encoding="utf-8")

    def tearDown(self) -> None:
        self.map.cleanup()
        super().tearDown()

    def _run(self, *args: str) -> str:
        uit = StringIO()
        call_command(
            "vul_herkomst",
            "--tenant",
            self.tenant.slug,
            "--bestand",
            str(self.bestand),
            *args,
            stdout=uit,
        )
        return uit.getvalue()

    def test_standaard_alleen_voorstel(self) -> None:
        uit = self._run()
        self.assertIn("VOORSTEL", uit)
        self.leverancier.refresh_from_db()
        self.assertEqual(self.leverancier.plaats, "")

    def test_schrijven_alleen_per_leverancier(self) -> None:
        with self.assertRaises(CommandError):
            self._run("--apply")
        uit = self._run("--leverancier", "Voorbeeld Leverancier", "--apply")
        self.assertIn("GESCHREVEN", uit)
        self.meel.refresh_from_db()
        self.assertEqual(self.meel.supplier, self.leverancier)
        self.assertTrue(ActivityLog.objects.filter(action="herkomst_ingelezen").exists())

    def test_onbekende_leverancier_in_keuze(self) -> None:
        with self.assertRaises(CommandError):
            self._run("--leverancier", "Niemand")

    def test_relatief_bestand_wordt_vanaf_base_dir_gelezen(self) -> None:
        output = StringIO()
        with override_settings(BASE_DIR=Path(self.map.name)):
            call_command(
                "vul_herkomst", tenant=self.tenant.slug, bestand=self.bestand.name, stdout=output
            )
        self.assertIn("Testplaats", output.getvalue())
        self.leverancier.refresh_from_db()
        self.assertEqual(self.leverancier.plaats, "")
        self.assertFalse(ActivityLog.objects.filter(action="herkomst_ingelezen").exists())

    def test_selectie_laat_andere_bestandsregel_ongemoeid(self) -> None:
        data = json.loads(self.bestand.read_text())
        other = Supplier.objects.create(tenant=self.tenant, name="Tweede Voorbeeldleverancier")
        data["leveranciers"].append(
            {
                "namen_in_madeflow": [other.name],
                "plaats": "Andere testplaats",
                "feiten": [],
                "certificaat": None,
                "producten": [],
            }
        )
        self.bestand.write_text(json.dumps(data))
        self._run("--leverancier", self.leverancier.name, "--apply")
        other.refresh_from_db()
        self.assertEqual(other.plaats, "")
        self.assertEqual(ActivityLog.objects.filter(action="herkomst_ingelezen").count(), 1)

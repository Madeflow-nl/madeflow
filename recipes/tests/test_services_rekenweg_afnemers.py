"""Tests voor de meting per afnemer en ``vergelijk_metingen`` (plan één rekenweg, R0c)."""

from __future__ import annotations

import copy
import json
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from api.agent_domeinen.recepten import lees
from api.services.agent_lezen_beheer import LeesFout
from core.test_base import TwoTenantTestCase
from products.models import Product
from recipes.models import Recipe
from recipes.services.rekenweg_afnemers import vergelijk_metingen, vingerafdruk_afnemers
from recipes.services.rekenweg_meting import meet_rekenweg
from recipes.tests.harnas.vormen import koppel, regels

D = Decimal
AFNEMERS = {
    "receptscherm",
    "sync_voeding",
    "sync_declaratie",
    "zoeken_hydratatie_declaratie",
    "gewicht_voorstel",
    "geneste_weergave",
    "allergenen",
    "declaratie_procent",
    "berekening_per_stuk",
    "agent_lezen",
    "per_product",
}


class RekenwegAfnemersTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.voordeeg = Recipe.objects.create(tenant=self.tenant, name="Voordeeg", rekenwijze="pct")
        regels(self.voordeeg, self.tenant, [("Tarwebloem", "100", None), ("Water", "100", None)])
        self.recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Wit",
            final_weight=D("500"),
            default_quantity=10,
            production_loss=D("2"),
            bake_loss=D("10"),
            rekenwijze="pct",
        )
        regels(
            self.recept,
            self.tenant,
            [("Tarwebloem", "100", None), ("Water", "65", None), ("Zout", "2", None)],
        )
        koppel(self.recept, self.voordeeg, pct="30")
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Wit brood",
            sku="AFN-1",
            vat_category=self.vat_laag,
            recipe=self.recept,
            weight_grams=500,
            is_active=True,
        )

    def test_vingerafdruk_is_deterministisch_en_volledig(self) -> None:
        een = vingerafdruk_afnemers(self.recept)
        twee = vingerafdruk_afnemers(Recipe.objects.get(pk=self.recept.pk))
        self.assertEqual(json.dumps(een, sort_keys=True), json.dumps(twee, sort_keys=True))
        self.assertEqual(set(een), AFNEMERS)
        fouten = {k for k, v in een.items() if isinstance(v, dict) and "fout" in v}
        self.assertEqual(fouten, set())
        self.assertIn(str(self.product.pk), een["per_product"])

    def test_per_product_trace_rekent_zonder_fout(self) -> None:
        """R10-meting 9 dec: de trace-aanroep had de oude signatuur en gaf altijd een TypeError."""
        trace = vingerafdruk_afnemers(self.recept)["per_product"][str(self.product.pk)]["trace"]
        self.assertNotIn("fout", trace)
        self.assertTrue(trace)
        self.assertGreater(sum(D(g) for g in trace.values()), D("500"))

    def test_agent_lezen_weigert_recept_van_andere_bakkerij(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd")
        with self.assertRaises(LeesFout) as ctx:
            lees(self.tenant, {"recept_id": vreemd.pk})
        self.assertEqual(ctx.exception.status, 404)

    def test_meting_met_afnemers_schrijft_niets(self) -> None:
        with CaptureQueriesContext(connection) as ctx:
            meting = meet_rekenweg(self.tenant, afnemers=True)
        schrijvend = [
            q["sql"]
            for q in ctx.captured_queries
            if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        ]
        self.assertEqual(schrijvend, [])
        rij = next(r for r in meting["recepten"] if r["id"] == self.recept.pk)
        self.assertEqual(set(rij["afnemers"]), AFNEMERS)

    def _meting(self) -> dict[str, Any]:
        meting: dict[str, Any] = json.loads(json.dumps(meet_rekenweg(self.tenant, afnemers=True)))
        return meting

    def test_vergelijk_gelijk_is_leeg(self) -> None:
        meting = self._meting()
        self.assertEqual(vergelijk_metingen(meting, copy.deepcopy(meting)), [])

    def test_vergelijk_noemt_recept_soort_en_regel(self) -> None:
        voor = self._meting()
        na = copy.deepcopy(voor)
        rij = next(r for r in na["recepten"] if r["id"] == self.recept.pk)
        sleutel = sorted(rij["scherm"])[0]
        rij["scherm"][sleutel] = str(D(rij["scherm"][sleutel]) + D("0.5"))
        verschillen = vergelijk_metingen(voor, na)
        self.assertEqual(len(verschillen), 1)
        self.assertTrue(verschillen[0].recept.startswith(f"{self.recept.pk} "))
        self.assertEqual(verschillen[0].veld, f"scherm {sleutel}")

    def test_vergelijk_tolerantie_gram(self) -> None:
        voor = self._meting()
        na = copy.deepcopy(voor)
        rij = next(r for r in na["recepten"] if r["id"] == self.recept.pk)
        sleutel = sorted(rij["scherm"])[0]
        rij["scherm"][sleutel] = str(D(rij["scherm"][sleutel]) + D("0.01"))
        self.assertEqual(vergelijk_metingen(voor, na), [])

    def test_vergelijk_afnemer_exact(self) -> None:
        voor = self._meting()
        na = copy.deepcopy(voor)
        rij = next(r for r in na["recepten"] if r["id"] == self.recept.pk)
        rij["afnemers"]["sync_declaratie"] = "anders"
        verschillen = vergelijk_metingen(voor, na)
        self.assertEqual([v.veld for v in verschillen], ["afnemer sync_declaratie"])

    def test_vergelijk_verdwenen_recept_apart(self) -> None:
        voor = self._meting()
        na = copy.deepcopy(voor)
        na["recepten"] = [r for r in na["recepten"] if r["id"] != self.recept.pk]
        verschillen = vergelijk_metingen(voor, na)
        self.assertEqual(
            [(v.veld, v.oud, v.nieuw) for v in verschillen], [("recept", "aanwezig", "-")]
        )

    def test_vergelijk_twee_bakkerijen_geweigerd(self) -> None:
        voor = self._meting()
        with self.assertRaises(ValidationError):
            vergelijk_metingen(voor, {**voor, "tenant": "other"})

    def test_commando_vergelijk(self) -> None:
        voor = self._meting()
        na = copy.deepcopy(voor)
        next(r for r in na["recepten"] if r["id"] == self.recept.pk)["afnemers"]["allergenen"] = {}
        with TemporaryDirectory() as map_:
            a, b = Path(map_) / "voor.json", Path(map_) / "na.json"
            a.write_text(json.dumps(voor))
            b.write_text(json.dumps(voor))
            uit = StringIO()
            call_command("recept_rekenweg", "vergelijk", str(a), str(b), stdout=uit)
            self.assertEqual(
                uit.getvalue().strip().splitlines()[-1], "verschil: 0 recepten, 0 afnemerwaarden"
            )
            b.write_text(json.dumps(na))
            uit = StringIO()
            with self.assertRaises(CommandError) as ctx:
                call_command("recept_rekenweg", "vergelijk", str(a), str(b), stdout=uit)
            self.assertEqual(ctx.exception.returncode, 1)
            self.assertEqual(
                uit.getvalue().strip().splitlines()[-1], "verschil: 1 recepten, 1 afnemerwaarden"
            )

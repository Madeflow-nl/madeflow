"""Tests voor ``recept_rekenweg meet``: scherm, standaardbatch en het echte werkvel (plan R0a).

Verzonnen recepten; de vorm van de echte gevallen (een "1 stuk van 800 g" met grammen voor een
grote batch) is nagebouwd met andere namen en getallen.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from products.models import Product
from recipes.constants import ComponentRole
from recipes.models import Recipe, RecipeComposition
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.productgewicht import kies_hele_batches
from recipes.services.recept_versie import bouw_snapshot
from recipes.services.rekenweg_meting import (
    blad,
    grootste_afwijking,
    heeft_verschil,
    meet_rekenweg,
    reken_snapshots,
    tel_snapshots,
    tel_vangnet,
    vorm_labels,
    werkvel_voor,
)
from recipes.tests.harnas.vormen import koppel, regels

D = Decimal


class RekenwegMetingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.n = 0

    def _recept(self, naam: str, rijen: list[tuple[object, ...]], **velden: object) -> Recipe:
        basis: dict[str, object] = {
            "final_weight": D("500"),
            "default_quantity": 10,
            "production_loss": D("2"),
            "bake_loss": D("10"),
            "rekenwijze": "pct",
        }
        recept = Recipe.objects.create(tenant=self.tenant, name=naam, **{**basis, **velden})
        regels(recept, self.tenant, rijen)
        return recept

    def _product(self, recept: Recipe | None, gewicht: int = 500, **velden: Any) -> Product:
        self.n += 1
        product = Product.objects.create(
            tenant=velden.pop("tenant", self.tenant),
            name=f"Product {self.n}",
            sku=f"MEET-{self.n}",
            vat_category=self.vat_laag,
            recipe=recept,
            weight_grams=gewicht,
            is_active=True,
            **velden,
        )
        kies_hele_batches(product)  # zoals koppelen (R14a)
        return product

    def _rij(self, meting: dict[str, Any], recept: Recipe) -> dict[str, Any]:
        rijen = meting["recepten"]
        assert isinstance(rijen, list)
        return next(r for r in rijen if r["id"] == recept.pk)

    def _deeg(self) -> list[tuple[object, ...]]:
        return [("Tarwebloem", "100", None), ("Water", "65", None), ("Zout", "2", None)]

    def test_gewoon_recept_scherm_standaard_en_werkvel_gelijk(self) -> None:
        recept = self._recept("Wit", self._deeg())
        self._product(recept)
        meting = meet_rekenweg(self.tenant)
        rij = self._rij(meting, recept)
        self.assertEqual(D(rij["scherm_max_g"]), 0)
        self.assertEqual(len(rij["producten"]), 1)
        self.assertLessEqual(D(rij["producten"][0]["naar_rato_max_g"]), D("0.01"))
        self.assertNotIn(recept.pk, meting["verschil"])

    def test_grote_batch_bij_een_ander_stuk_is_sinds_R16g_geen_verschil(self) -> None:
        # Het werkvel-vooruit rekent één stuk van de batch, niet het stuksgewicht van het recept:
        # een opgeslagen stuk dat niet bij de batch past, maakt geen verschil meer (R16f/R16g).
        recept = self._recept(
            "Groot brood",
            [("Tarwebloem", "100", "10000"), ("Water", "70", "7000"), ("Zout", "2", "200")],
            final_weight=D("800"),
            default_quantity=1,
        )
        meting = meet_rekenweg(self.tenant)
        rij = self._rij(meting, recept)
        self.assertNotIn(recept.pk, meting["verschil"])
        self.assertLessEqual(D(rij["scherm_max_g"]), D("0.01"))
        self.assertNotIn("stuk", rij)
        self.assertIn("gramanker", rij["vorm"])

    def test_zonder_product_alleen_scherm_tegen_standaard(self) -> None:
        recept = self._recept("Los", self._deeg())
        rij = self._rij(meet_rekenweg(self.tenant), recept)
        self.assertEqual(rij["producten"], [])
        self.assertIn("standaardbatch", rij)

    def test_zonder_batch_apart_en_geen_verschil(self) -> None:
        recept = self._recept(
            "Vulling", [("Suiker", "100", None, False)], final_weight=None, rekenwijze="pct"
        )
        meting = meet_rekenweg(self.tenant)
        self.assertIn(recept.pk, meting["zonder_batch"])
        self.assertNotIn(recept.pk, meting["verschil"])

    def test_variant_product_rekent_onder_het_recept_van_de_ouder(self) -> None:
        recept = self._recept("Ouder", self._deeg())
        ouder = self._product(recept)
        variant = self._product(None, gewicht=250, parent=ouder, variant_name="Klein")
        rij = self._rij(meet_rekenweg(self.tenant), recept)
        ids = [p["product"] for p in rij["producten"]]
        self.assertEqual(ids, [ouder.pk, variant.pk])
        rij_variant = rij["producten"][1]
        self.assertTrue(rij_variant["variant"])
        self.assertIsNotNone(rij_variant["werkvel"])
        self.assertLessEqual(D(rij_variant["naar_rato_max_g"]), D("0.01"))

    def test_batchrecept_werkvel_in_hele_batches(self) -> None:
        recept = self._recept(
            "Koek", self._deeg(), batch_invoer=True, default_quantity=40, final_weight=D("50")
        )
        product = self._product(recept, gewicht=50, stuks_per_batch=40)
        werkvel = werkvel_voor(product, 41)
        assert werkvel is not None
        self.assertEqual(werkvel.quantity, 80)  # twee hele batches
        rij = self._rij(meet_rekenweg(self.tenant), recept)
        self.assertLessEqual(D(rij["producten"][0]["naar_rato_max_g"]), D("0.01"))

    def test_subrecept_regels_in_het_blad(self) -> None:
        voordeeg = self._recept(
            "Voordeeg", [("Tarwebloem", "100", None), ("Water", "100", None)], final_weight=None
        )
        recept = self._recept("Met voordeeg", self._deeg())
        koppel(recept, voordeeg, pct="30")
        self._product(recept)
        rij = self._rij(meet_rekenweg(self.tenant), recept)
        self.assertIn("subrecept", rij["vorm"])
        self.assertTrue(any(k.startswith(f"{recept.pk}/{voordeeg.pk}/") for k in rij["scherm"]))
        self.assertLessEqual(D(rij["producten"][0]["naar_rato_max_g"]), D("0.01"))

    def test_meting_schrijft_niets(self) -> None:
        recept = self._recept("Wit", self._deeg())
        product = self._product(recept)
        voor_r, voor_p = recept.updated_at, Product.objects.get(pk=product.pk).updated_at
        versies = RecipeVersion.objects.count()
        with CaptureQueriesContext(connection) as ctx:
            meet_rekenweg(self.tenant)
        schrijvend = [
            q["sql"]
            for q in ctx.captured_queries
            if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
        ]
        self.assertEqual(schrijvend, [])
        recept.refresh_from_db()
        self.assertEqual(recept.updated_at, voor_r)
        self.assertEqual(Product.objects.get(pk=product.pk).updated_at, voor_p)
        self.assertEqual(RecipeVersion.objects.count(), versies)

    def test_tenant_isolatie(self) -> None:
        eigen = self._recept("Eigen", self._deeg())
        vreemd = Recipe.objects.create(
            tenant=self.other_tenant, name="Vreemd", final_weight=D("500"), default_quantity=1
        )
        meting = meet_rekenweg(self.tenant)
        ids = [r["id"] for r in meting["recepten"]]
        self.assertIn(eigen.pk, ids)
        self.assertNotIn(vreemd.pk, ids)

    def test_blad_telt_dubbel_ingredient_per_regel(self) -> None:
        recept = self._recept(
            "Dubbel", [("Tarwebloem", "100", None), ("Water", "50", None), ("Water", "20", None)]
        )
        product = self._product(recept)
        werkvel = werkvel_voor(product, 10)
        assert werkvel is not None
        water = [k for k in blad(werkvel) if k.startswith(f"-/{recept.pk}/r")]
        self.assertEqual(len(water), 3)

    def test_werkvel_voor_per_stuk_weegt_stuks_maal_gewicht_maal_verlies(self) -> None:
        recept = self._recept("Stuk", self._deeg(), production_loss=D("0"), bake_loss=D("0"))
        product = self._product(recept, gewicht=400)
        werkvel = werkvel_voor(product, 3, hele_batches=False)
        assert werkvel is not None
        self.assertEqual(werkvel.total_dough_weight.quantize(D("0.01")), D("1200.00"))

    def test_werkvel_voor_zonder_recept_geeft_niets(self) -> None:
        self.assertIsNone(werkvel_voor(self._product(None), 3))

    def test_grootste_afwijking_naar_rato(self) -> None:
        links = {"a": D("10"), "b": D("20")}
        rechts = {"a": D("20"), "b": D("40.5"), "c": D("1")}
        self.assertEqual(grootste_afwijking(links, rechts, D("2")), ("c", D("1")))
        self.assertEqual(grootste_afwijking(links, links), ("", D("0")))

    def test_vorm_labels(self) -> None:
        kind = self._recept(
            "Kind", [("Suiker", None, "100", False)], final_weight=None, rekenwijze="gram"
        )
        recept = self._recept("Ouder", self._deeg(), batch_invoer=True)
        koppel(recept, kind, gram="50")
        self.assertEqual(
            vorm_labels(recept), ["subrecept", "koppel-gram", "per-batch", "rekenwijze=pct"]
        )
        # Een gramdeeg zonder stuk heeft een batch (de som van zijn grammen, R16g).
        self.assertEqual(vorm_labels(kind), ["zonder-meel", "rekenwijze=gram"])

    def test_heeft_verschil(self) -> None:
        gelijk = {"vorm": [], "scherm_max_g": "0.000", "producten": [{"naar_rato_max_g": "0.004"}]}
        self.assertFalse(heeft_verschil(gelijk))
        self.assertTrue(heeft_verschil({**gelijk, "scherm_max_g": "0.020"}))
        self.assertTrue(heeft_verschil({**gelijk, "producten": [{"naar_rato_max_g": "0.5"}]}))
        self.assertTrue(heeft_verschil({**gelijk, "producten": [{"fout": "x"}]}))
        self.assertTrue(heeft_verschil({"vorm": [], "fout": "kring"}))
        self.assertFalse(heeft_verschil({**gelijk, "vorm": ["zonder-batch"], "scherm_max_g": "9"}))


class VangnetEnSnapshotTests(TwoTenantTestCase):
    """R0b: hoe vaak de motor raadt, en welke snapshots nog in de oude vorm staan."""

    def _recept(self, naam: str, rijen: list[tuple[Any, ...]], **velden: Any) -> Recipe:
        basis: dict[str, Any] = {
            "final_weight": D("500"),
            "default_quantity": 10,
            "rekenwijze": "pct",
        }
        recept = Recipe.objects.create(tenant=self.tenant, name=naam, **{**basis, **velden})
        regels(recept, self.tenant, rijen)
        return recept

    def _koppel(self, ouder: Recipe, kind: Recipe, rekenwijze: str, **velden: Any) -> None:
        koppel(ouder, kind, **velden)
        RecipeComposition.objects.filter(parent_recipe=ouder, child_recipe=kind).update(
            rekenwijze=rekenwijze
        )

    def _deeg(self) -> list[tuple[Any, ...]]:
        return [("Tarwebloem", "100", None), ("Water", "65", None), ("Zout", "2", None)]

    def test_gewoon_pct_en_gramrecept_tellen_nul(self) -> None:
        voordeeg = self._recept("Voordeeg", [("Tarwebloem", "100", None), ("Water", "100", None)])
        pct = self._recept("Pct", self._deeg())
        self._koppel(pct, voordeeg, "pct", pct="30")
        gram = self._recept(
            "Gram",
            [("Suiker", None, "300", False), ("Boter", None, "200", False)],
            rekenwijze="gram",
        )
        self.assertEqual(tel_vangnet(pct), {})
        self.assertEqual(tel_vangnet(gram), {})

    def test_rekenwijze_leeg(self) -> None:
        self.assertEqual(
            tel_vangnet(self._recept("Leeg", self._deeg(), rekenwijze="")), {"rekenwijze_leeg": 1}
        )

    def test_rekenwijze_past_niet(self) -> None:
        recept = self._recept(
            "Gram half", [("Tarwebloem", "100", "500"), ("Water", "65", None)], rekenwijze="gram"
        )
        self.assertEqual(tel_vangnet(recept), {"rekenwijze_past_niet": 1})

    def test_gram_in_pct(self) -> None:
        recept = self._recept("Rozijn", [*self._deeg(), ("Rozijnen", None, "50", False)])
        self.assertEqual(tel_vangnet(recept), {"gram_in_pct": 1})

    def test_koppel_zonder_getal(self) -> None:
        kind = self._recept("Kind", [("Suiker", None, "100", False)], rekenwijze="gram")
        recept = self._recept("Ouder", self._deeg())
        self._koppel(recept, kind, "")
        self.assertEqual(
            tel_vangnet(recept),
            {"koppel_zonder_getal": 1, "koppel_rekenwijze_leeg": 1},
        )

    def test_basisdeeg_zonder_meel_is_geen_vangnet_meer(self) -> None:
        basis = self._recept(
            "Beslag",
            [("Suiker", None, "300", False), ("Ei", None, "200", False)],
            rekenwijze="gram",
        )
        variant = self._recept("Variant", [("Rozijnen", "10", None, False)])
        self._koppel(variant, basis, "rest", rol=ComponentRole.BASISDEEG)
        # R7a: het basisdeeg leent zijn hele gewicht (V-variant-zm), de motor raadt niet.
        self.assertEqual(tel_vangnet(variant), {})

    def test_koppel_rekenwijze_leeg(self) -> None:
        kind = self._recept("Voordeeg", [("Tarwebloem", "100", None), ("Water", "100", None)])
        recept = self._recept("Ouder", self._deeg())
        self._koppel(recept, kind, "", pct="30")
        self.assertEqual(tel_vangnet(recept), {"koppel_rekenwijze_leeg": 1})

    def _versie(self, recept: Recipe, status: str, snapshot: Any, nummer: int) -> RecipeVersion:
        return RecipeVersion.objects.create(
            tenant=recept.tenant, recipe=recept, nummer=nummer, status=status, snapshot=snapshot
        )

    def test_snapshots_per_status_en_oude_vorm(self) -> None:
        recept = self._recept("Wit", self._deeg())
        live = bouw_snapshot(recept)
        self._versie(recept, RecipeVersionStatus.IN_GEBRUIK, live, 1)
        oud = {**live, "regels": [{**live["regels"][0], "amount_grams": "500.00"}]}
        self._versie(recept, RecipeVersionStatus.EERDER, oud, 2)
        kuip = {**live, "recept": {**live["recept"], "batch_gewicht": "5000"}}
        self._versie(recept, RecipeVersionStatus.PROEF, kuip, 3)
        self._versie(recept, RecipeVersionStatus.GEPLAND, {"kapot": True}, 4)
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd")
        self._versie(vreemd, RecipeVersionStatus.PROEF, live, 1)

        telling = tel_snapshots(self.tenant)
        self.assertEqual(telling["totaal"], 4)
        self.assertEqual(
            telling["per_status"], {"eerder": 1, "gepland": 1, "in_gebruik": 1, "proef": 1}
        )
        # Sinds R6g draagt een nieuwe snapshot de rekenwijze; de oude vorm is dan gram naast %,
        # de kuip en de onleesbare.
        self.assertEqual(telling["oude_vorm"], 2)
        self.assertEqual(
            telling["labels"],
            {"gram_en_pct": 1, "kuip": 1, "onleesbaar": 1},
        )

    def test_in_gebruik_afwijkend_van_live(self) -> None:
        recept = self._recept("Wit", self._deeg())
        live = bouw_snapshot(recept)
        ander = {**live, "regels": [{**live["regels"][1], "percentage": "70.00"}]}
        self._versie(recept, RecipeVersionStatus.IN_GEBRUIK, ander, 1)
        self.assertEqual(tel_snapshots(self.tenant)["labels"].get("afwijkend_van_live"), 1)

    def test_snapshot_met_twee_decimalen_laadt(self) -> None:
        recept = self._recept("Wit", self._deeg())
        live = bouw_snapshot(recept)
        twee = {
            **live,
            "regels": [{**r, "percentage": f"{D(r['percentage']):.2f}"} for r in live["regels"]],
        }
        versie = self._versie(recept, RecipeVersionStatus.PROEF, twee, 1)
        uitkomst = reken_snapshots(self.tenant)
        self.assertEqual(uitkomst, {"doorgerekend": 1, "fout": []})
        self.assertEqual(RecipeVersion.objects.get(pk=versie.pk).snapshot, twee)

    def test_meting_neemt_vangnet_en_snapshots_op(self) -> None:
        leeg = self._recept("Leeg", self._deeg(), rekenwijze="")
        meting = meet_rekenweg(self.tenant)
        self.assertIn(leeg.pk, meting["vangnet"])
        self.assertEqual(meting["snapshots"]["totaal"], 0)

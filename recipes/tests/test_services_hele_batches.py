"""Hele batches als vastgelegde keuze per product (COMMIT_R14a).

Of een product in hele batches van zijn recept rekent, staat op ``Product.hele_batches``. De regel
(``batch_yield.regel_hele_batches``) wordt één keer toegepast door ``kies_hele_batches``: bij
koppelen, bij stuks per batch en bij per batch zetten. Werkvel, het blok "Wat maak je per keer"
en het productgewicht lezen alleen het veld; geen telling van de dag of van de gekoppelde
producten meer.
"""

from __future__ import annotations

import copy
import importlib
from datetime import date
from decimal import Decimal
from typing import Any

from django.apps import apps

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.batch_preparation import build_product_calculation_bundle
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.batch_yield import plant_hele_batches
from recipes.services.productgewicht import (
    kies_bij_per_batch,
    kies_hele_batches,
    rekent_per_stuk,
    zet_productgetallen,
)
from recipes.services.recept_versie import bouw_snapshot, herstel_snapshot
from recipes.services.rekenblad_producten import rekenblad_producten

migratie: Any = importlib.import_module("products.migrations.0097_product_hele_batches")


class HeleBatchesBasis(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.dag = date(2026, 12, 9)
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="R14a bloem")
        self.n = 0

    def _recept(self, naam: str, *, batch: bool = True) -> Recipe:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name=naam,
            final_weight=Decimal("142.86"),
            default_quantity=42,
            batch_invoer=batch,
            production_loss=0,
            bake_loss=0,
        )
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=self.bloem,
            percentage=100,
            amount_grams=Decimal("6000.12"),
            input_mode="gram",
            is_flour=True,
        )
        return recept

    def _los(self, recept: Recipe | None, gewicht: int = 143, **velden: Any) -> Product:
        """Een product zoals het in de database staat, zonder de schrijver."""
        self.n += 1
        if velden.get("parent") is not None:
            velden.setdefault("variant_name", "Variant")
        return Product.objects.create(
            tenant=self.tenant,
            name=f"R14a {self.n}",
            sku=f"R14A-{self.n}",
            vat_category=self.vat_laag,
            recipe=recept,
            weight_grams=gewicht,
            **{"is_active": True, **velden},
        )

    def _koppel(self, recept: Recipe | None, gewicht: int = 143, **velden: Any) -> Product:
        product = self._los(recept, gewicht, **velden)
        kies_hele_batches(product)
        return product

    def _velden(self, *producten: Product) -> list[bool]:
        return [Product.objects.get(pk=p.pk).hele_batches for p in producten]

    def _werkvel(self, *items: tuple[Product, int]) -> Any:
        rijen = [
            ProductData(
                product_id=p.id,
                product_name=p.name,
                has_recipe=True,
                weight_grams=p.weight_grams,
                per_day={self.dag: DayQuantities(order_qty=n, total=n)},
                grand_total=TotalData(order=n, total=n),
                parent_id=p.parent_id,
                is_variant=p.parent_id is not None,
            )
            for p, n in items
        ]
        ctx = ProductionContext(
            days=[self.dag],
            categories=[CategoryData("Koek", 0, rijen, {self.dag: TotalData()}, TotalData())],
            day_totals={self.dag: TotalData()},
            grand_total=TotalData(),
        )
        return build_product_calculation_bundle(ctx, complete_batches=True)


class KeuzeBlijftStaanTests(HeleBatchesBasis):
    def test_koppelen_legt_de_regel_een_keer_vast(self) -> None:
        recept = self._recept("Boterkoek")
        enig = self._koppel(recept)
        tweede = self._koppel(recept, gewicht=51)
        eigen = self._koppel(recept, gewicht=900, stuks_per_batch=4)
        variant = self._koppel(None, gewicht=70, parent=enig)
        self.assertEqual(self._velden(enig, tweede, eigen, variant), [True, False, True, False])
        log = ActivityLog.objects.filter(action="product_hele_batches", target_id=enig.pk)
        self.assertEqual(log.get().changes["hele_batches"], [False, True])

    def test_tweede_product_archiveren_kopie_of_variant_wisselt_de_andere_niet(self) -> None:
        recept = self._recept("Kokos")
        enig = self._koppel(recept)
        tweede = self._koppel(recept, gewicht=12)
        self._koppel(None, gewicht=70, parent=enig)
        self._koppel(recept, gewicht=12)  # een kopie met recept
        Product.objects.filter(pk=tweede.pk).update(is_active=False)  # archiveren
        self.assertEqual(self._velden(enig, tweede), [True, False])
        # Geen telling meer: het blok en het productgewicht lezen het veld.
        regels = {r["id"]: r for r in rekenblad_producten(recept)}
        self.assertFalse(regels[enig.pk]["per_stuk"])
        self.assertTrue(rekent_per_stuk(recept, Product.objects.get(pk=tweede.pk)))

    def test_stuks_per_batch_zetten_en_leegmaken_past_de_regel_toe(self) -> None:
        recept = self._recept("Rond")
        self._koppel(recept)
        rond = self._koppel(recept, gewicht=900)
        zet_productgetallen(rond, stuks_per_batch=4)
        self.assertEqual(self._velden(rond), [True])
        zet_productgetallen(rond, stuks_per_batch=None)
        self.assertEqual(self._velden(rond), [False])  # naast een ander product

    def test_per_batch_zetten_kiest_voor_elk_gekoppeld_product(self) -> None:
        recept = self._recept("Later per batch", batch=False)
        alleen = self._koppel(recept)
        self.assertEqual(self._velden(alleen), [False])
        recept.batch_invoer = True
        recept.save(update_fields=["batch_invoer"])
        kies_bij_per_batch(recept)
        self.assertEqual(self._velden(alleen), [True])

    def test_recept_per_stuk_rekent_nooit_in_hele_batches(self) -> None:
        recept = self._recept("Per stuk", batch=False)
        product = self._los(recept, hele_batches=True)
        self.assertFalse(plant_hele_batches(recept, product))
        bundel = self._werkvel((product, 43))
        self.assertEqual(bundel.batch_plans, {})
        self.assertEqual(bundel.results[product.id].quantity, 43)

    def test_recept_van_een_andere_bakkerij_weigert(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd", batch_invoer=True)
        product = self._los(None)
        with self.assertRaises(ValueError):
            kies_hele_batches(product, vreemd)
        self.assertEqual(self._velden(product), [False])


class KoppelenInEenKeerTests(HeleBatchesBasis):
    """Koude blik 9 dec 2026: het klaar-scherm van de import koppelt meer producten in één
    verzoek (``link_recipe_to_products``); ze tellen elkaar mee, zoals migratie 0097."""

    def test_twee_tegelijk_geen_van_beide_hele_batches(self) -> None:
        from recipes.services.recipe_import.product_link import link_recipe_to_products

        recept = self._recept("Kokos tegelijk")
        klein, groot = self._los(None, gewicht=12), self._los(None, gewicht=51)
        link_recipe_to_products(self.tenant, recept.pk, [klein.pk, groot.pk], sync_content=False)
        self.assertEqual(self._velden(klein, groot), [False, False])
        recept.refresh_from_db()
        self.assertTrue(rekent_per_stuk(recept, Product.objects.get(pk=klein.pk)))
        # Zoals de migratie het voor twee gekoppelde producten zou vullen.
        self.assertEqual(
            [migratie.regel_van_nu(True, None, False, andere=1) for _ in (klein, groot)],
            [False, False],
        )

    def test_na_elkaar_houdt_het_eerste_zijn_keuze(self) -> None:
        """Besluit productowner 3a: later een tweede product erbij, het eerste blijft hele batches."""
        from recipes.services.recipe_import.product_link import link_recipe_to_products

        recept = self._recept("Kokos na elkaar")
        eerst, later = self._los(None, gewicht=143), self._los(None, gewicht=51)
        link_recipe_to_products(self.tenant, recept.pk, [eerst.pk], sync_content=False)
        link_recipe_to_products(self.tenant, recept.pk, [eerst.pk, later.pk], sync_content=False)
        self.assertEqual(self._velden(eerst, later), [True, False])


class DrieLezersTests(HeleBatchesBasis):
    def test_werkvel_blok_en_productgewicht_lezen_het_veld(self) -> None:
        recept = self._recept("Lezers")
        aan = self._los(recept, hele_batches=True)
        uit = self._los(recept, gewicht=150)
        bundel = self._werkvel((aan, 43), (uit, 5))
        self.assertEqual(bundel.batch_plans[aan.id].planned_quantity, 84)
        self.assertNotIn(uit.id, bundel.batch_plans)
        self.assertEqual(bundel.results[uit.id].piece_weight, Decimal("150"))
        regels = {r["id"]: r for r in rekenblad_producten(recept)}
        self.assertEqual((regels[aan.pk]["per_stuk"], regels[uit.pk]["per_stuk"]), (False, True))
        self.assertEqual(
            (rekent_per_stuk(recept, aan), rekent_per_stuk(recept, uit)), (False, True)
        )

    def test_een_dag_met_een_van_twee_producten_rekent_zoals_het_veld(self) -> None:
        """Vóór R14a rekende het werkvel op zo'n dag in hele batches (telling van de dag 1)."""
        recept = self._recept("Kokosmakroon")
        klein = self._los(recept, gewicht=12)
        self._los(recept, gewicht=102)
        bundel = self._werkvel((klein, 100))
        self.assertEqual(bundel.batch_plans, {})
        self.assertEqual(bundel.results[klein.id].piece_weight, Decimal("12"))


class SnapshotTests(HeleBatchesBasis):
    def test_herstel_zet_het_veld_terug_en_een_oude_snapshot_laat_het_staan(self) -> None:
        recept = self._recept("Versie")
        product = self._koppel(recept)
        snapshot = bouw_snapshot(recept)
        self.assertTrue(snapshot["producten"][0]["hele_batches"])
        Product.objects.filter(pk=product.pk).update(hele_batches=False)
        herstel_snapshot(recept, snapshot)
        self.assertEqual(self._velden(product), [True])

        oud = copy.deepcopy(snapshot)
        for rij in oud["producten"]:
            rij.pop("hele_batches")
        Product.objects.filter(pk=product.pk).update(hele_batches=False)
        herstel_snapshot(recept, oud)
        self.assertEqual(self._velden(product), [False])


class MigratieTests(HeleBatchesBasis):
    def test_vult_zoals_het_scherm_van_voor_r14a(self) -> None:
        recept = self._recept("Migratie")
        twee_a = self._los(recept)
        twee_b = self._los(recept, gewicht=51)
        eigen = self._los(recept, stuks_per_batch=4)
        variant = self._los(None, parent=twee_a)
        variant_eigen = self._los(None, parent=twee_a, stuks_per_batch=21)
        enig = self._los(self._recept("Enig"))
        enig_naast_oud = self._los(self._recept("Enig naast oud"))
        self._los(enig_naast_oud.recipe, is_active=False)
        per_stuk = self._los(self._recept("Per stuk", batch=False), stuks_per_batch=4)
        vreemd_recept = Recipe.objects.create(
            tenant=self.other_tenant, name="Vreemd", batch_invoer=True
        )
        vreemd = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            sku="R14A-V",
            vat_category=self.other_vat_laag,
            recipe=vreemd_recept,
        )

        migratie.vul_hele_batches(apps, None)

        self.assertEqual(
            self._velden(
                twee_a, twee_b, eigen, variant, variant_eigen, enig, enig_naast_oud, per_stuk
            ),
            [False, False, True, False, True, True, True, False],
        )
        self.assertEqual(self._velden(vreemd), [True])  # elke bakkerij zijn eigen recept

    def test_regel_van_nu(self) -> None:
        self.assertFalse(migratie.regel_van_nu(False, 4, False, 0))
        self.assertTrue(migratie.regel_van_nu(True, 4, True, 3))
        self.assertTrue(migratie.regel_van_nu(True, None, False, 0))
        self.assertFalse(migratie.regel_van_nu(True, None, False, 1))
        self.assertFalse(migratie.regel_van_nu(True, None, True, 0))

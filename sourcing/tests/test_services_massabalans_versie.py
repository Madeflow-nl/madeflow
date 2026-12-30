"""Massabalans en trace rekenen met de receptversie die op de dag gold (ADR-0023, R16i deel 4a).

Bevroren "vandaag" = 2026-05-06. Het recept: 100 % bio bloem en 70 % water, brood van 1000 g. De
nieuwe versie heeft 80 % water: minder bloem per brood. Zo is aan de bloem te zien met welke
versie een dag rekende.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from production.services._production import get_production_context
from production.services.preparation import compute_product_calculation_bundle
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.calc.bereken import Bestelling
from recipes.services.recept_in_gebruik import neem_in_gebruik
from recipes.services.recept_proef import maak_proef
from recipes.services.recept_versie import bouw_snapshot
from sourcing.services.massabalans import (
    afgewogen_per_versie,
    compute_massabalans,
    grammen_per_ingredient,
)
from sourcing.tests.test_services_massabalans import MassabalansTestMixin

VANDAAG = date(2026, 5, 6)
INGANG = date(2026, 5, 9)  # de geplande versie
SCHRIJVEN = ("INSERT", "UPDATE", "DELETE", "SAVEPOINT")


class VersieOpzet(MassabalansTestMixin, FrozenTimeMixin, MadeFlowTestCase):
    """Opzet voor massabalans en trace per versie (ook ``test_services_trace_versie.py``)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self._maak_bio_product()
        self.water = Ingredient.objects.create(tenant=self.tenant, name="MV-water")
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            percentage=Decimal("70"),
            input_mode="pct",
            display_order=1,
        )
        self.zaden = Ingredient.objects.create(
            tenant=self.tenant, name="Bio zaden", is_organic=True
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.zaden,
            percentage=Decimal("5"),
            input_mode="pct",
            display_order=2,
        )

    def _nieuwe_versie(self, ingang: date | None = INGANG) -> RecipeVersion:
        """80 % water en zonder zaden; ``ingang`` None = vandaag in gebruik."""
        proef = maak_proef(self.recipe, "meer water")
        proef.snapshot["regels"] = [
            {**r, "percentage": "80"} if r["ingredient_id"] == self.water.pk else r
            for r in proef.snapshot["regels"]
            if r["ingredient_id"] != self.zaden.pk
        ]
        proef.save()
        neem_in_gebruik(proef, ingang)
        proef.refresh_from_db()
        return proef

    def _bestel(self, dag: date, qty: int = 10, product: Product | None = None) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status="processing",
            production_date=dag,
        )
        OrderLine.objects.create(
            order=order,
            product=product or self.product,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
        )

    def _verbruik(self, van: date, tot: date | None = None) -> Decimal:
        regels = compute_massabalans(self.tenant, van, tot or van)
        return next(
            (r.verbruikt_g for r in regels if r.ingredient_id == self.bio_ingredient.id),
            Decimal("0"),
        )

    def _live_bloem(self, qty: int = 10) -> Decimal:
        return grammen_per_ingredient(self.recipe, Bestelling(self.product, qty))[
            self.bio_ingredient.id
        ]


class MassabalansPerVersieTests(VersieOpzet):
    # ── (a) vóór de wissel de oude versie, erna de nieuwe ──────────────────

    def test_geplande_versie_telt_vanaf_de_ingangsdatum(self) -> None:
        oud = self._live_bloem()
        self._nieuwe_versie()
        self._bestel(INGANG - timedelta(days=1))
        self._bestel(INGANG)

        self.assertEqual(self._verbruik(INGANG - timedelta(days=1)), oud)
        nieuw = self._verbruik(INGANG)
        self.assertLess(nieuw, oud)  # 80 % water: minder bloem per brood
        self.assertEqual(self._verbruik(INGANG - timedelta(days=1), INGANG), oud + nieuw)

    def test_versie_die_na_de_dag_ingaat_verandert_die_dag_niet(self) -> None:
        self._bestel(INGANG - timedelta(days=2))
        voor = self._verbruik(INGANG - timedelta(days=2))
        self._nieuwe_versie()
        self.assertEqual(self._verbruik(INGANG - timedelta(days=2)), voor)

    def test_eerdere_dag_rekent_met_de_versie_die_toen_in_gebruik_was(self) -> None:
        """Na de wissel (vandaag in gebruik genomen) rekent gisteren nog met de oude versie."""
        oud = self._live_bloem()
        self._bestel(VANDAAG - timedelta(days=1))
        self._bestel(VANDAAG)
        self._nieuwe_versie(ingang=None)
        # De startversie lag er al eerder (anders is er voor gisteren niets vastgelegd).
        RecipeVersion.objects.filter(recipe=self.recipe, status=RecipeVersionStatus.EERDER).update(
            in_gebruik_van=timezone.make_aware(datetime(2026, 5, 1, 8))
        )
        nieuw = self._live_bloem()
        self.assertLess(nieuw, oud)

        self.assertEqual(self._verbruik(VANDAAG - timedelta(days=1)), oud)
        self.assertEqual(self._verbruik(VANDAAG), nieuw)

    def test_dag_voor_de_eerste_versie_rekent_op_de_tabellen(self) -> None:
        """Niets vastgelegd vóór de startversie: zoals vóór 4a, het live recept."""
        self._bestel(VANDAAG - timedelta(days=1))
        self._nieuwe_versie(ingang=None)  # startversie en wissel allebei vandaag
        self.assertEqual(self._verbruik(VANDAAG - timedelta(days=1)), self._live_bloem())

    def test_schakelaar_uit_rekent_met_het_live_recept(self) -> None:
        oud = self._live_bloem()
        self._nieuwe_versie()
        self._bestel(INGANG)
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        self.assertEqual(self._verbruik(INGANG), oud)

    def test_productgewicht_komt_uit_de_versie(self) -> None:
        versie = self._nieuwe_versie()
        self._bestel(INGANG)
        heel = self._verbruik(INGANG)
        for rij in versie.snapshot["producten"]:
            rij["weight_grams"] = 500
        versie.save(update_fields=["snapshot"])
        self.assertAlmostEqual(self._verbruik(INGANG), heel / 2, delta=Decimal("0.02"))

    def test_afgewogen_per_versie_een_groep_per_versie(self) -> None:
        """Twee dagen met dezelfde versie: één uitkomst (per stuk samen); over de wissel: twee."""
        self._nieuwe_versie()
        producten = {self.product.pk: self.product}
        dag = INGANG + timedelta(days=1)
        samen = afgewogen_per_versie(
            self.tenant, producten, {(self.product.pk, INGANG): 4, (self.product.pk, dag): 6}
        )
        self.assertEqual(len(samen), 1)
        gesplitst = afgewogen_per_versie(
            self.tenant,
            producten,
            {(self.product.pk, INGANG - timedelta(days=1)): 4, (self.product.pk, INGANG): 6},
        )
        self.assertEqual(len(gesplitst), 2)

    # ── (b) één dag = het werkvel van die dag met de geplande versie ─────────

    def test_een_dag_is_de_som_van_het_werkvel_met_geplande_versie(self) -> None:
        variant = Product.objects.create(
            tenant=self.tenant,
            name="Bio Desembrood half",
            sku="BIO001-H",
            is_active=True,
            weight_grams=500,
            parent=self.product,
            variant_name="Half",
            vat_category=self.vat_laag,
        )
        self._nieuwe_versie()
        self._bestel(INGANG, 7)
        self._bestel(INGANG, 3, product=variant)

        bundel = compute_product_calculation_bundle(
            get_production_context(self.tenant, INGANG, INGANG)
        )
        werkvel = sum(
            (
                ing.grams
                for uitkomst in bundel.results.values()
                for comp in uitkomst.components
                for ing in comp.ingredients
                if ing.ingredient_id == self.bio_ingredient.id
            ),
            Decimal("0"),
        )
        self.assertEqual(set(bundel.results), {self.product.id, variant.id})
        self.assertLess(werkvel, self._live_bloem(7) + self._live_bloem(5))  # versie telt
        self.assertEqual(self._verbruik(INGANG), werkvel)

    # ── (c) niets schrijven, (d) querytelling begrensd ──────────────────────

    def test_schrijft_niets(self) -> None:
        self._nieuwe_versie(ingang=None)
        RecipeVersion.objects.filter(recipe=self.recipe, status=RecipeVersionStatus.EERDER).update(
            in_gebruik_van=timezone.make_aware(datetime(2026, 5, 1, 8))
        )
        self._nieuwe_versie()  # en nog een geplande
        for dag in (VANDAAG - timedelta(days=1), VANDAAG, INGANG):
            self._bestel(dag)
        live = bouw_snapshot(self.recipe)

        with CaptureQueriesContext(connection) as ctx:
            compute_massabalans(self.tenant, VANDAAG - timedelta(days=1), INGANG)
        schrijft = [
            q["sql"] for q in ctx.captured_queries if q["sql"].lstrip().startswith(SCHRIJVEN)
        ]
        self.assertEqual(schrijft, [])
        self.assertEqual(bouw_snapshot(self.recipe), live)

    def test_querytelling_groeit_niet_met_de_dagen(self) -> None:
        """Dagen met dezelfde versie rekenen samen: vijf dagen kosten evenveel als één."""
        self._nieuwe_versie()

        def tel(dagen: int) -> int:
            for d in range(dagen):
                self._bestel(INGANG + timedelta(days=d))
            with CaptureQueriesContext(connection) as ctx:
                compute_massabalans(self.tenant, INGANG, INGANG + timedelta(days=dagen - 1))
            Order.objects.filter(tenant=self.tenant).delete()
            return len(ctx.captured_queries)

        een, vijf = tel(1), tel(5)
        self.assertEqual(een, vijf)
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        zonder = tel(1)
        # Met versies: de versies opzoeken en de stand opbouwen, een vast aantal.
        self.assertLessEqual(een - zonder, 20)


class HeleBatchesOverVersiesTests(VersieOpzet):
    """Koude blik 9453906d4, middel 6: de toonbank-rekening van een product in hele batches werkte
    per groep dagen met dezelfde receptversies. Een ander recept dat op dag 9 een nieuwe versie
    kreeg, splitste de periode: 1 plaat Boterkoek op dag 8 en toonbank dag 8 t/m 12 telde 2 platen,
    het werkvel 1."""

    def setUp(self) -> None:
        super().setUp()
        from production.models import StockProduction
        from recipes.models import Recipe
        from recipes.services.productgewicht import kies_hele_batches

        self.suiker = Ingredient.objects.create(
            tenant=self.tenant, name="Bio suiker", is_organic=True
        )
        plaat = Recipe.objects.create(
            tenant=self.tenant,
            name="Bio Boterkoek",
            final_weight=Decimal("100"),
            default_quantity=10,
            batch_invoer=True,
            production_loss=0,
            bake_loss=0,
        )
        RecipeIngredient.objects.create(
            recipe=plaat,
            ingredient=self.suiker,
            percentage=Decimal("100"),
            amount_grams=Decimal("1000"),
            input_mode="gram",
            is_flour=True,
        )
        self.boterkoek = Product.objects.create(
            tenant=self.tenant,
            name="Bio Boterkoek",
            sku="BIOBK",
            is_active=True,
            weight_grams=100,
            recipe=plaat,
            vat_category=self.vat_laag,
        )
        kies_hele_batches(self.boterkoek)
        dag8 = INGANG - timedelta(days=1)
        StockProduction.objects.create(
            tenant=self.tenant, product=self.boterkoek, production_date=dag8, quantity=10
        )
        for i in range(5):
            self._toonbank(dag8 + timedelta(days=i), 2)

    def _toonbank(self, dag: date, qty: int) -> None:
        from zoneinfo import ZoneInfo

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=datetime.combine(
                dag, datetime.min.time().replace(hour=12), tzinfo=ZoneInfo("Europe/Amsterdam")
            ),
            total=Decimal("5.00") * qty,
            status="completed",
            production_date=dag,
            fulfilment_type="counter",
        )
        OrderLine.objects.create(
            order=order,
            product=self.boterkoek,
            quantity=qty,
            unit_price=Decimal("5.00"),
            total_price=Decimal("5.00") * qty,
        )

    def _suiker(self) -> Decimal:
        regels = compute_massabalans(
            self.tenant, INGANG - timedelta(days=1), INGANG + timedelta(days=3)
        )
        return next(
            (r.verbruikt_g for r in regels if r.ingredient_id == self.suiker.id), Decimal("0")
        )

    def test_een_plaat_ook_als_een_ander_recept_halverwege_een_versie_krijgt(self) -> None:
        self._nieuwe_versie()  # brood v2 vanaf dag 9
        self._bestel(INGANG + timedelta(days=1), 1)  # het brood draait in de periode: twee groepen
        self.assertEqual(self._suiker(), Decimal("1000"))

    def test_over_de_periode(self) -> None:
        from sourcing.services.massabalans_productie import Dagdelen, over_de_periode

        d = [date(2026, 5, 8) + timedelta(days=i) for i in range(4)]
        # Voorraad 10 op dag 1, 12 toonbank verdeeld: 2 boven voorraad en restjes -> extra op dag 4.
        uit = over_de_periode(
            [
                (d[0], Dagdelen(voorraad=10, toonbank=3)),
                (d[1], Dagdelen(toonbank=3)),
                (d[2], Dagdelen(toonbank=3)),
                (d[3], Dagdelen(toonbank=3)),
            ],
            10,
        )
        self.assertEqual(uit, [(d[0], Dagdelen(besteld=10)), (d[3], Dagdelen(extra=2))])
        # Alles uit de plaat: geen extra.
        self.assertEqual(
            over_de_periode([(d[0], Dagdelen(voorraad=10)), (d[1], Dagdelen(toonbank=8))], 10),
            [(d[0], Dagdelen(besteld=10))],
        )


class BatchgrootteVanDeDagTests(HeleBatchesOverVersiesTests):
    """Koude blik 9453906d4, herbeoordeling (middel): de toonbank over de periode rekende met de
    huidige plaat, het afwegen met de versie van die dag. Huidige plaat 8, versie van die dagen 10,
    besteld 5 op dag 1 en 1 per dag aan de toonbank op dag 1 t/m 5: 2 platen, goed is 1."""

    def _versie(self, snapshot: dict[str, Any]) -> RecipeVersion:
        return RecipeVersion(recipe=self._recept(), snapshot=snapshot)

    def _recept(self) -> Recipe:
        recept = self.boterkoek.recipe
        assert recept is not None
        return recept

    def _vorm(self, aantal: int, hele: bool = True) -> dict[str, Any]:
        return {
            "recept": {"batch_invoer": True, "default_quantity": aantal},
            "producten": [
                {"product_id": self.boterkoek.pk, "stuks_per_batch": aantal, "hele_batches": hele}
            ],
        }

    def test_batchgrootte_op_dag(self) -> None:
        from sourcing.services.massabalans import batchgrootte_op_dag

        recept = self._recept()
        self.assertEqual(batchgrootte_op_dag(self.boterkoek, recept, ()), 10)
        versie = self._versie(self._vorm(8))
        self.assertEqual(batchgrootte_op_dag(self.boterkoek, recept, (versie,)), 8)
        per_stuk = self._versie(self._vorm(8, hele=False))
        self.assertIsNone(batchgrootte_op_dag(self.boterkoek, recept, (per_stuk,)))

    def test_toonbank_met_de_plaat_van_die_dag(self) -> None:
        from sourcing.services.massabalans import _per_product_over_de_periode
        from sourcing.services.massabalans_productie import Dagdelen

        self.boterkoek.stuks_per_batch = 8
        d = [date(2026, 5, 1) + timedelta(days=i) for i in range(5)]
        per_dag = {(self.boterkoek.pk, d[0]): Dagdelen(besteld=5, toonbank=1)}
        per_dag.update({(self.boterkoek.pk, dag): Dagdelen(toonbank=1) for dag in d[1:]})
        versie = self._versie(self._vorm(10))
        uit = _per_product_over_de_periode(
            {self.boterkoek.pk: self.boterkoek}, per_dag, dict.fromkeys(d, (versie,))
        )
        # Plaat van 10: 5 besteld, 5 over, 5 aan de toonbank: geen extra bestelling.
        self.assertEqual(uit, [(self.boterkoek.pk, d[0], Dagdelen(besteld=5))])

    def test_versie_per_stuk_telt_bestelling_en_toonbank(self) -> None:
        """Nu in hele batches, die dagen per stuk: besteld + max(toonbank, voorraad), geen restjes."""
        from sourcing.services.massabalans import _per_product_over_de_periode
        from sourcing.services.massabalans_productie import Dagdelen

        d = [date(2026, 5, 1) + timedelta(days=i) for i in range(2)]
        per_dag = {
            (self.boterkoek.pk, d[0]): Dagdelen(besteld=7, toonbank=3),
            (self.boterkoek.pk, d[1]): Dagdelen(toonbank=4),
        }
        versie = self._versie(self._vorm(10, hele=False))
        uit = _per_product_over_de_periode(
            {self.boterkoek.pk: self.boterkoek}, per_dag, dict.fromkeys(d, (versie,))
        )
        self.assertEqual(sum(delen.gebakken for _, _, delen in uit), 14)

    def test_massabalans_met_een_eerdere_versie_van_10(self) -> None:
        """Volledig: de dagen vóór vandaag rekenen met v1 (plaat 10), nu is de plaat 8."""
        from production.models import StockProduction

        recept = self._recept()
        StockProduction.objects.filter(product=self.boterkoek).delete()
        Order.objects.filter(lines__product=self.boterkoek).delete()
        proef = maak_proef(recept, "plaat van 8")
        proef.snapshot["recept"]["default_quantity"] = 8
        for rij in proef.snapshot.get("producten", []):
            if rij["product_id"] == self.boterkoek.pk:
                rij["stuks_per_batch"] = 8
        proef.save()
        neem_in_gebruik(proef)
        v1 = RecipeVersion.objects.get(recipe=recept, status=RecipeVersionStatus.EERDER)
        v1.ingangsdatum = date(2026, 4, 1)
        v1.save(update_fields=["ingangsdatum"])
        self.boterkoek.refresh_from_db()
        recept.refresh_from_db()
        self.assertEqual(self.boterkoek.stuks_per_batch or recept.default_quantity, 8)
        d1 = VANDAAG - timedelta(days=5)
        self._bestel(d1, 5, product=self.boterkoek)
        for i in range(5):
            self._toonbank(d1 + timedelta(days=i), 1)
        regels = compute_massabalans(self.tenant, d1, d1 + timedelta(days=4))
        suiker = next(r.verbruikt_g for r in regels if r.ingredient_id == self.suiker.id)
        self.assertEqual(suiker, Decimal("1000"))  # één plaat van 10

"""Bereiding voor een dag rekent met de receptversie die dan geldt (ADR-0023, COMMIT_B6)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from production.dataclasses import (
    CategoryData,
    DayQuantities,
    ProductData,
    ProductionContext,
    TotalData,
)
from production.services.batch_preparation import build_product_calculation_bundle
from production.tests.test_services_batch_preparation import BatchPreparationTests
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.recept_in_gebruik import neem_in_gebruik
from recipes.services.recept_proef import bewaar_proef, gooi_proef_weg, maak_proef
from recipes.services.recept_versie import bouw_snapshot
from recipes.tests.test_services_recept_subrecept import SubreceptBasis


class BereidingPerVersieTests(FrozenTimeMixin, BatchPreparationTests):
    """Erft de bestaande bereidingstests bewust: die draaien hier nog eens met de schakelaar aan en
    een geplande versie in de bakkerij, en moeten precies zo uitkomen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.ingang = timezone.localdate() + timedelta(days=7)
        self.recept = self._recipe("Dagbrood", batch=False, weight=Decimal("500"))
        self.water = Ingredient.objects.create(
            tenant=self.tenant, name="DV-water", category="vocht"
        )
        RecipeIngredient.objects.create(
            recipe=self.recept,
            ingredient=self.water,
            percentage=70,
            input_mode="pct",
            display_order=1,
        )
        self.product = self._product("Dagbrood", self.recept, weight=500)
        proef = maak_proef(self.recept, "meer water")
        for regel in proef.snapshot["regels"]:
            if regel["naam"] == "DV-water":
                regel["percentage"] = "80"
        proef.save()
        neem_in_gebruik(proef, self.ingang)

    def _water_op(self, *dagen_na_ingang: int) -> tuple[Decimal, ProductionContext]:
        ctx = self._context((self.product, 10))
        ctx.days = [self.ingang + timedelta(days=d) for d in dagen_na_ingang]
        uitkomst = build_product_calculation_bundle(ctx).results[self.product.id]
        water = next(
            i.grams
            for c in uitkomst.components
            for i in c.ingredients
            if i.ingredient_id == self.water.pk
        )
        bloem = next(
            i.grams
            for c in uitkomst.components
            for i in c.ingredients
            if i.ingredient_id == self.bloem.pk
        )
        return (water / bloem * 100).quantize(Decimal("1")), ctx

    def test_dag_vanaf_ingangsdatum_rekent_met_de_geplande_versie(self) -> None:
        live = bouw_snapshot(self.recept)
        self.assertEqual(self._water_op(0)[0], Decimal("80"))
        self.assertEqual(self._water_op(3)[0], Decimal("80"))
        self.assertEqual(bouw_snapshot(self.recept), live)  # live onaangeroerd

    def test_dag_voor_ingangsdatum_houdt_de_huidige_versie(self) -> None:
        self.assertEqual(self._water_op(-1)[0], Decimal("70"))

    def test_dagen_over_de_ingangsdatum_heen_rekenen_huidig_met_waarschuwing(self) -> None:
        pct, ctx = self._water_op(-1, 0)
        self.assertEqual(pct, Decimal("70"))
        self.assertEqual([w["reden"] for w in ctx.versiewissels], ["midden"])

    def test_schakelaar_uit_rekent_met_de_huidige_versie(self) -> None:
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        self.assertEqual(self._water_op(0)[0], Decimal("70"))

    def test_live_gewijzigd_na_plannen_rekent_huidig_en_meldt_botsing(self) -> None:
        from recipes.models import Recipe

        Recipe.objects.filter(pk=self.recept.pk).update(notes="buiten het scherm")
        pct, ctx = self._water_op(0)
        self.assertEqual(pct, Decimal("70"))
        self.assertEqual([w["reden"] for w in ctx.versiewissels], ["botsing"])

    def test_niet_te_herstellen_versie_rekent_huidig_in_plaats_van_plat(self) -> None:
        from unittest import mock

        with mock.patch(
            "recipes.services.recept_versie_dag.stand_uit_snapshot",
            side_effect=RuntimeError("stuk"),
        ):
            pct, ctx = self._water_op(0)
        self.assertEqual(pct, Decimal("70"))
        self.assertEqual([w["reden"] for w in ctx.versiewissels], ["fout"])
        # De kaart noemt de versie waarmee echt gerekend is, niet de geplande (koude blik B12).
        huidig = self.recept.versions.get(status="in_gebruik").nummer
        self.assertEqual(ctx.receptversies, {self.product.id: huidig})

    def test_versiewissel_zinnen_noemen_recept_en_datum(self) -> None:
        from production.services.versiewissels import versiewissel_zinnen

        zinnen = versiewissel_zinnen(
            [
                {"recept": "Dagbrood", "datum": "28-11-2026", "reden": r}
                for r in ("midden", "botsing", "fout")
            ]
        )
        self.assertEqual(len(zinnen), 3)
        self.assertTrue(all("Dagbrood" in z and "28-11-2026" in z for z in zinnen))

    def test_bereiding_noemt_het_versienummer_waarmee_ze_rekent(self) -> None:
        """Herleidbaarheid (B12): de bereidingskaart zegt met welke versie hij gerekend is."""
        from production.dataclasses import FamilyProduct
        from production.pdfs.bereiding_v2_werkvel import product_caption
        from recipes.models_versie import RecipeVersionStatus

        gepland = self.recept.versions.get(status=RecipeVersionStatus.GEPLAND).nummer
        huidig = self.recept.versions.get(status=RecipeVersionStatus.IN_GEBRUIK).nummer
        self.assertEqual(self._water_op(0)[1].receptversies, {self.product.id: gepland})
        self.assertEqual(self._water_op(-1)[1].receptversies, {self.product.id: huidig})

        kaart = FamilyProduct(
            product_id=self.product.id,
            product_name="Dagbrood",
            short_name="Dagbrood",
            quantity=10,
            weight_g=500,
            dough_weight_g=5000,
            versie=gepland,
        )
        self.assertTrue(product_caption(kaart).endswith(f" · v{gepland}"))

    def test_zonder_schakelaar_geen_versienummer(self) -> None:
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        self.assertEqual(self._water_op(0)[1].receptversies, {})

    def _plan_gewicht(self, gewicht: int) -> None:
        """Een tweede geplande versie: zelfde recept, het product gaat naar *gewicht* gram."""
        self.rond = self._recipe("Rondbrood", batch=False, weight=Decimal("800"))
        self.rondbrood = self._product("Rondbrood", self.rond, weight=800)
        proef = maak_proef(self.rond, "lichter")
        for product in proef.snapshot["producten"]:
            if product["product_id"] == self.rondbrood.pk:
                product["weight_grams"] = gewicht
        proef.save()
        neem_in_gebruik(proef, self.ingang)

    def test_geplande_versie_rekent_met_haar_eigen_gewicht_per_stuk(self) -> None:
        """Koude blik 6 dec 2026, middel 2: stuks en gewicht komen uit dezelfde versie."""
        self._plan_gewicht(750)
        ctx = self._context((self.rondbrood, 10))
        ctx.days = [self.ingang]
        bundel = build_product_calculation_bundle(ctx)
        self.assertEqual(bundel.results[self.rondbrood.id].piece_weight, Decimal("750"))
        self.assertEqual(bundel.gewichten, {self.rondbrood.id: 750})
        self.rondbrood.refresh_from_db()
        self.assertEqual(self.rondbrood.weight_grams, 800)  # live onaangeroerd

    def test_dag_voor_de_ingangsdatum_houdt_het_live_gewicht(self) -> None:
        self._plan_gewicht(750)
        ctx = self._context((self.rondbrood, 10))
        ctx.days = [self.ingang - timedelta(days=1)]
        bundel = build_product_calculation_bundle(ctx)
        self.assertEqual(bundel.results[self.rondbrood.id].piece_weight, Decimal("800"))
        self.assertEqual(bundel.gewichten, {})

    def test_bereidingskaart_toont_het_gewicht_van_de_geplande_versie(self) -> None:
        from production.services.preparation import build_preparation_context

        self._plan_gewicht(750)
        ctx = self._context((self.rondbrood, 10))
        ctx.days = [self.ingang]
        kaart = build_preparation_context(ctx, self.ingang, self.ingang, "Bakkerij")
        self.assertEqual([p.weight_g for p in kaart.products], [750])

    # --- R14c: rekenen zonder te schrijven ---------------------------------------------------

    def test_oude_weg_bij_niet_eenduidig_deeg_rekent_ook_met_de_versie(self) -> None:
        """Tot R7c: een deeg dat niet eenduidig is, herstelt en draait terug, zoals vóór R14c."""
        with _oude_weg():
            pct, ctx = self._water_op(0)
        self.assertEqual(pct, Decimal("80"))
        self.assertEqual(ctx.versiewissels, [])

    def test_kapotte_versie_op_de_oude_weg_rekent_huidig_en_meldt_het(self) -> None:
        from unittest import mock

        with (
            _oude_weg(),
            mock.patch(
                "recipes.services.recept_subrecept.herstel_snapshot",
                side_effect=RuntimeError("stuk"),
            ),
        ):
            pct, ctx = self._water_op(0)
        self.assertEqual(pct, Decimal("70"))
        self.assertEqual([w["reden"] for w in ctx.versiewissels], ["fout"])

    def test_zelfde_bundel_als_de_oude_weg_ook_met_gewicht_uit_de_versie(self) -> None:
        self._plan_gewicht(750)
        ctx = self._context((self.product, 10), (self.rondbrood, 7))
        ctx.days = [self.ingang]
        with CaptureQueriesContext(connection) as queries:
            nieuw = build_product_calculation_bundle(ctx)
        self.assertEqual(_schrijvend(queries), [])
        with _oude_weg():
            oud = build_product_calculation_bundle(ctx)
        self.assertEqual(_grammen(nieuw), _grammen(oud))
        self.assertEqual(nieuw.gewichten, oud.gewichten)
        self.assertEqual(nieuw.gewichten, {self.rondbrood.id: 750})

    def test_query_telling_werkvel_met_geplande_versie(self) -> None:
        """Baseline vóór R14c: 48 query's (herstellen en terugdraaien); nu 22
        (``docs/reference/query-baselines.md``)."""
        ctx = self._context((self.product, 10))
        ctx.days = [self.ingang]
        with self.assertNumQueries(22):
            build_product_calculation_bundle(ctx)

    def test_k21_versie_van_voor_de_ombouw_rekent_al_zoals_de_nacht_hem_zet(self) -> None:
        """K21: een geplande snapshot zonder rekenwijze en batch, met gram én % (van vóór de ombouw). Het werkvel
        van de ingangsdag rekent met precies de stand die de nachttaak live zet."""
        from recipes.models_versie import RecipeVersion, RecipeVersionStatus
        from recipes.services.recept_in_gebruik import activeer_geplande

        gepland = RecipeVersion.objects.get(recipe=self.recept, status=RecipeVersionStatus.GEPLAND)
        for veld in ("rekenwijze", "batch_g"):
            gepland.snapshot["recept"].pop(veld, None)
        for regel in gepland.snapshot["regels"]:  # gram én % (zoals de proefset K21)
            regel["amount_grams"] = str(Decimal(regel["percentage"]) * 210)
        gepland.save(update_fields=["snapshot"])
        ctx = self._context((self.product, 10))
        ctx.days = [self.ingang]
        with CaptureQueriesContext(connection) as queries:
            vooraf = build_product_calculation_bundle(ctx)
        self.assertEqual((ctx.versiewissels, _schrijvend(queries)), ([], []))

        activeer_geplande(vandaag=self.ingang)
        gepland.refresh_from_db()
        self.assertEqual(gepland.status, RecipeVersionStatus.IN_GEBRUIK)
        ctx = self._context((self.product, 10))
        ctx.days = [self.ingang]
        self.assertEqual(_grammen(build_product_calculation_bundle(ctx)), _grammen(vooraf))


def _oude_weg() -> Any:
    """Dwing de oude weg (herstellen en terugdraaien) af, zoals bij een deeg dat niet eenduidig is."""
    from unittest import mock

    from recipes.services.calc.stand import NietEenduidig

    return mock.patch(
        "recipes.services.recept_versie_dag.versiestand_van",
        side_effect=NietEenduidig("niet eenduidig"),
    )


def _schrijvend(queries: CaptureQueriesContext) -> list[str]:
    return [
        q["sql"]
        for q in queries.captured_queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE", "SAVEPOINT"))
    ]


def _grammen(bundel: Any) -> dict[tuple[int, str, int], Decimal]:
    """Per product, onderdeel (op naam: de kopie van "eigen" heeft op de oude weg een ander id) en
    ingrediënt de grammen op 0,01 g."""
    return {
        (pid, c.recipe_name, i.ingredient_id): i.grams.quantize(Decimal("0.01"))
        for pid, r in bundel.results.items()
        for c in r.components
        for i in c.ingredients
    }


class KindproefWerkvelTests(SubreceptBasis, FrozenTimeMixin):  # klok vast, ook voor de scanner
    """Werkvel met een geplande versie met een kindproef "alle" of "eigen" (R14c)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.dag = timezone.localdate() + timedelta(days=3)
        self.brood_p = self._maak_product("V-brood", self.brood, 650)
        self.tweede_p = self._maak_product("V-tweede", self.tweede, 400)

    def _maak_product(self, naam: str, recept: Recipe, gewicht: int) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"KW-{naam}",
            vat_category=self.vat_laag,
            recipe=recept,
            weight_grams=gewicht,
        )

    def _context(self) -> ProductionContext:
        producten = [
            ProductData(
                product_id=p.id,
                product_name=p.name,
                has_recipe=True,
                weight_grams=p.weight_grams,
                per_day={self.dag: DayQuantities(order_qty=10, total=10)},
                grand_total=TotalData(order=10, total=10),
            )
            for p in (self.brood_p, self.tweede_p)
        ]
        return ProductionContext(
            days=[self.dag],
            categories=[CategoryData("Brood", 0, producten, {self.dag: TotalData()}, TotalData())],
            day_totals={self.dag: TotalData()},
            grand_total=TotalData(),
        )

    def _plan(self, keuze: str) -> None:
        proef = maak_proef(self.brood, f"desem {keuze}")
        bewaar_proef(proef, self._structuur("550"), subrecept_keuzes={self.desem.pk: keuze})
        neem_in_gebruik(proef, self.dag)

    def test_alle_en_eigen_geven_dezelfde_bundel_als_de_oude_weg(self) -> None:
        for keuze in ("alle", "eigen"):
            with self.subTest(keuze):
                self._plan(keuze)
                with CaptureQueriesContext(connection) as queries:
                    nieuw = build_product_calculation_bundle(self._context())
                self.assertEqual(_schrijvend(queries), [])
                with _oude_weg():
                    oud = build_product_calculation_bundle(self._context())
                self.assertEqual(_grammen(nieuw), _grammen(oud))
                gooi_proef_weg(self.brood.versions.get(status="gepland"))

    def test_eigen_voordeeg_telt_niet_op_bij_hetzelfde_voordeeg_van_een_ander_recept(self) -> None:
        """Beslissing coördinator R14c: "eigen" rekent onder het echte subrecept-id, maar in de
        bereiding is het een eigen groep (zoals de kopie op de oude weg), niet één gemengd getal."""
        from production.services.preparation_index import build_preparation_index
        from production.services.preparation_sections import build_preparation_sections

        self._plan("eigen")
        bundel = build_product_calculation_bundle(self._context())
        brood = bundel.results[self.brood_p.id]
        tweede = bundel.results[self.tweede_p.id]
        eigen = next(c for c in brood.components if c.recipe_name == "V-desem (V-brood)")
        gedeeld = next(c for c in tweede.components if c.recipe_name == "V-desem")
        self.assertNotEqual(eigen.recipe_id, gedeeld.recipe_id)
        self.assertNotIn(self.desem.pk, {c.recipe_id for c in brood.components})

        def water_op_500(comp: Any) -> Decimal:
            gram: dict[int, Decimal] = {i.ingredient_id: i.grams for i in comp.ingredients}
            return (gram[self.water.pk] / gram[self.bloem.pk] * 500).quantize(Decimal("1"))

        self.assertEqual((water_op_500(eigen), water_op_500(gedeeld)), (550, 500))
        index = build_preparation_index([brood, tweede])
        secties, _ = build_preparation_sections(index, 2)
        desems = {s.label: s for s in secties if s.label.startswith("V-desem")}
        self.assertEqual(set(desems), {"V-desem", "V-desem (V-brood)"})
        # Elke groep heeft alleen de kolom van zijn eigen recept: er telt niets samen op.
        self.assertEqual([c is not None for c in desems["V-desem"].components], [False, True])
        self.assertEqual(
            [c is not None for c in desems["V-desem (V-brood)"].components], [True, False]
        )

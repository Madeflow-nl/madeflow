"""Tests voor recipes.services.recipe_detail_context.

Dekt per veld de happy path (allergenen, used_in, producten, kostprijs),
tenant-isolatie (recept van tenant A toont nooit used_in/producten van
tenant B), None-veiligheid (geen final_weight / geen prijzen) en de
flatness-garantie: de nieuwe velden voegen exact 2 queries toe bovenop de
bestaande aggregaties, onafhankelijk van de nesting-diepte.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import Product
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.batch_vullen import vul_batch_g
from recipes.services.calc.bereken import (
    Bestelling,
    Standaardbatch,
    bereken,
    stuks_van_de_batch,
    verliesfactor,
)
from recipes.services.recipe_calc import (
    aggregate_recipe_allergens,
)
from recipes.services.recipe_detail_context import recipe_detail_context
from recipes.tests.stuk_van_het_recept import per_stuk


class RecipeDetailContextTests(MadeFlowTestCase):
    """Happy paths en None-veiligheid van recipe_detail_context()."""

    def setUp(self) -> None:
        super().setUp()

        self.bloem = Ingredient.objects.create(
            tenant=self.tenant,
            name="Bloem Detail",
            category="meel",
            cost_per_kg=Decimal("2.00"),
            allergens=["gluten"],
        )
        self.water = Ingredient.objects.create(
            tenant=self.tenant,
            name="Water Detail",
            category="vloeistof",
        )

        # 1000g bloem + 650g water = 1650g deeg; 2 stuks van 825g zonder
        # verliezen => schaal 1, dus kostprijs exact 1 kg bloem = EUR 2,00.
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Detail Brood",
            input_mode="gram",
            final_weight=Decimal("825"),
            default_quantity=2,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            amount_grams=Decimal("1000"),
            input_mode="gram",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.water,
            amount_grams=Decimal("650"),
            input_mode="gram",
            display_order=1,
        )

    def _make_parent(self, name: str, *, is_active: bool = True) -> Recipe:
        parent = Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            input_mode="gram",
            is_active=is_active,
        )
        RecipeComposition.objects.create(
            parent_recipe=parent,
            child_recipe=self.recipe,
            role=ComponentRole.VOORBEREIDING,
            amount_grams=Decimal("200"),
            display_order=0,
        )
        return parent

    def test_allergens_match_bestaande_aggregatie(self) -> None:
        context = recipe_detail_context(self.recipe, self.tenant)

        expected = aggregate_recipe_allergens(self.recipe)
        self.assertEqual(context["aggregated_allergens"], expected["allergens"])
        self.assertEqual(context["allergen_missing_ingredients"], expected["missing"])
        codes = [a["code"] for a in context["aggregated_allergens"]]
        self.assertIn("gluten", codes)

    def test_used_in_actieve_parent_recepten(self) -> None:
        parent = self._make_parent("Parent Actief")
        self._make_parent("Parent Gearchiveerd", is_active=False)

        context = recipe_detail_context(self.recipe, self.tenant)

        self.assertEqual(
            context["used_in"]["recipes"],
            [{"id": parent.id, "name": "Parent Actief", "rol": "voorbereiding"}],
        )

    def test_used_in_actieve_producten_en_linked_products(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Detail Product",
            sku="DET-1",
            vat_category=self.vat_laag,
            recipe=self.recipe,
            is_active=True,
        )
        Product.objects.create(
            tenant=self.tenant,
            name="Detail Product Uit",
            sku="DET-2",
            vat_category=self.vat_laag,
            recipe=self.recipe,
            is_active=False,
        )

        context = recipe_detail_context(self.recipe, self.tenant)

        self.assertEqual(
            context["used_in"]["products"],
            [{"id": product.id, "name": "Detail Product"}],
        )
        self.assertEqual(
            context["linked_products"],
            [
                {
                    "id": product.id,
                    "name": "Detail Product",
                    "sku": "DET-1",
                    "weight_grams": product.weight_grams,
                    "parent_id": None,
                }
            ],
        )

    def test_used_in_telt_varianten_mee_zoals_wat_maak_je(self) -> None:
        """Klikproef 9 dec (productowner "4a"): Desembrood toonde drie producten onder "Wat maak je per
        keer" (met half en heel, varianten) en "Gebruikt in: 1 product"."""
        ouder = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DB-1",
            vat_category=self.vat_laag,
            recipe=self.recipe,
        )
        for naam in ("Desembrood (half)", "Desembrood (heel)"):
            Product.objects.create(
                tenant=self.tenant,
                name=naam,
                sku=f"DB-{naam}",
                vat_category=self.vat_laag,
                parent=ouder,
            )
        context = recipe_detail_context(self.recipe, self.tenant)
        self.assertEqual(
            [p["name"] for p in context["used_in"]["products"]],
            ["Desembrood", "Desembrood (half)", "Desembrood (heel)"],
        )

    def _product(self, naam: str, gewicht: int | None) -> Product:
        return Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"KP-{naam}",
            vat_category=self.vat_laag,
            recipe=self.recipe,
            weight_grams=gewicht,
            is_active=True,
        )

    def test_kostprijs_batch_en_per_kilo_zonder_product_geen_per_stuk(self) -> None:
        """R16a (P2): zonder gekoppeld product geen "per stuk" (tot R16a: 1,00 op het
        stuksgewicht van het recept), wel per kilo deeg: 2,00 / 1650 g x 1000."""
        context = recipe_detail_context(self.recipe, self.tenant)

        summary = context["cost_summary"]
        self.assertIsNotNone(summary)
        self.assertEqual(summary["batch_cost"], "2.00")
        self.assertEqual(summary["cost_per_kg"], "1.21")
        self.assertIsNone(summary["cost_per_piece"])
        self.assertEqual(summary["per_product"], [])
        self.assertEqual(summary["quantity"], 2)
        self.assertEqual(summary["missing_ingredients"], ["Water Detail"])
        self.assertFalse(summary["geen_kostprijs"])

    def test_een_product_van_het_oude_stuksgewicht_kost_hetzelfde_als_nu(self) -> None:
        """Eén product van 825 g (= het stuksgewicht van het recept): 1,00 per stuk, zoals het
        zijpaneel en ``GET calculate/<id>/`` (stuk van het recept) het nu tonen."""
        product = self._product("Brood 825", 825)

        summary = recipe_detail_context(self.recipe, self.tenant)["cost_summary"]

        self.assertEqual(summary["cost_per_piece"], "1.00")
        endpoint = stuks_van_de_batch(self.recipe, 1).cost_per_piece
        assert endpoint is not None
        self.assertEqual(Decimal(summary["cost_per_piece"]), endpoint.quantize(Decimal("0.01")))
        self.assertEqual(
            summary["per_product"],
            [
                {
                    "id": product.id,
                    "name": "Brood 825",
                    "weight_grams": 825,
                    "cost_per_piece": "1.00",
                }
            ],
        )

    def test_twee_producten_elk_hun_eigen_kosten_per_stuk(self) -> None:
        """Kosten per stuk = batchkosten x productgewicht x verlies / batch = ``bereken`` per stuk."""
        self.recipe.production_loss = Decimal("2")
        self.recipe.bake_loss = Decimal("10")
        self.recipe.save(update_fields=["production_loss", "bake_loss"])
        groot = self._product("Groot", 800)
        klein = self._product("Klein", 400)

        summary = recipe_detail_context(self.recipe, self.tenant)["cost_summary"]

        per = {p["id"]: Decimal(p["cost_per_piece"]) for p in summary["per_product"]}
        self.assertIsNone(summary["cost_per_piece"])  # twee producten: geen enkel "per stuk"
        batch = bereken(self.recipe, Standaardbatch())
        assert batch.total_cost is not None
        for product in (groot, klein):
            stuk = bereken(self.recipe, Bestelling(product, 1, hele_batches=False))
            assert stuk.total_cost is not None and product.weight_grams is not None
            self.assertAlmostEqual(per[product.id], stuk.total_cost, delta=Decimal("0.01"))
            formule = (
                batch.total_cost
                * product.weight_grams
                * verliesfactor(self.recipe)
                / batch.total_dough_weight
            )
            self.assertEqual(per[product.id], formule.quantize(Decimal("0.01")))
        self.assertNotEqual(per[groot.id], per[klein.id])

    def test_product_zonder_gewicht_geen_kosten_per_stuk(self) -> None:
        self._product("Zonder gewicht", None)

        summary = recipe_detail_context(self.recipe, self.tenant)["cost_summary"]

        self.assertIsNone(summary["per_product"][0]["cost_per_piece"])  # leeg, nooit 0 euro
        self.assertIsNone(summary["cost_per_piece"])

    def test_kostprijs_per_batch_op_de_getypte_grammen_bij_een_stuk(self) -> None:
        """Koude blik ecee1cee7 M3: Basque 5250 g getypt, 1 x 525 g. De batch kost wat 5250 g
        kost, een stuk een tiende daarvan."""
        from decimal import Decimal

        from recipes.models import Ingredient, Recipe, RecipeIngredient

        kaas = Ingredient.objects.create(
            tenant=self.tenant, name="Roomkaas M3", category="zuivel", cost_per_kg=Decimal("8")
        )
        taart = Recipe.objects.create(
            tenant=self.tenant,
            name="Basque M3",
            input_mode="gram",
            final_weight=Decimal("525"),
            default_quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=taart, ingredient=kaas, amount_grams=Decimal("5250"), input_mode="gram"
        )
        Product.objects.create(
            tenant=self.tenant,
            name="Basque 525",
            sku="M3-525",
            vat_category=self.vat_laag,
            recipe=taart,
            weight_grams=525,
            is_active=True,
        )
        summary = recipe_detail_context(taart, self.tenant)["cost_summary"]
        self.assertEqual(summary["batch_cost"], "42.00")
        self.assertEqual(summary["cost_per_piece"], "4.20")
        self.assertEqual(summary["doel_deeg"], "5250.00")

    def test_kostprijs_zonder_stuksgewicht_op_de_batch(self) -> None:
        """R16a: zonder stuksgewicht de kostprijs van de batch (tot R16a: geen kostprijs)."""
        self.recipe.final_weight = None
        self.recipe.save()

        summary = recipe_detail_context(self.recipe, self.tenant)["cost_summary"]

        self.assertEqual(summary["batch_cost"], "2.00")
        self.assertEqual(summary["cost_per_kg"], "1.21")
        self.assertIsNone(summary["cost_per_piece"])

    def test_kostprijs_none_zonder_enig_gewicht(self) -> None:
        kaal = Recipe.objects.create(tenant=self.tenant, name="Kaal", input_mode="pct")
        RecipeIngredient.objects.create(
            recipe=kaal, ingredient=self.bloem, percentage=Decimal("100"), is_flour=True
        )

        self.assertIsNone(recipe_detail_context(kaal, self.tenant)["cost_summary"])

    def test_kostprijs_nul_toont_geen_bedrag_maar_wat_ontbreekt(self) -> None:
        """M3 (proef als Ruben, 6 dec 2026): alle prijzen 0 gaf "€ 0,00" als kostprijs."""
        from decimal import Decimal

        self.bloem.cost_per_kg = Decimal("0")
        self.bloem.save()

        summary = recipe_detail_context(self.recipe, self.tenant)["cost_summary"]

        self.assertIsNotNone(summary)
        self.assertTrue(summary["geen_kostprijs"])
        self.assertNotIn("batch_cost", summary)
        self.assertIn(self.bloem.name, summary["missing_ingredients"])
        self.assertIn("Water Detail", summary["missing_ingredients"])

    def test_kostprijs_none_zonder_prijzen(self) -> None:
        self.bloem.cost_per_kg = None
        self.bloem.save()

        context = recipe_detail_context(self.recipe, self.tenant)

        self.assertIsNone(context["cost_summary"])


class RecipeDetailContextFlatnessTests(MadeFlowTestCase):
    """De nieuwe velden voegen een constant aantal queries toe.

    De bestaande aggregaties (allergenen + engine-payload) doen queries per
    nesting-niveau; dat is bestaand gedrag en valt buiten deze helper. De
    garantie hier: recipe_detail_context() doet daarbovenop exact 2 queries
    (used_in-parents + producten; de weekwater-vlaggen komen sinds R7b uit de
    motor), of het
    recept nu 1 of 5 geneste subrecepten heeft.
    """

    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant,
            name="Bloem Flat",
            category="meel",
            cost_per_kg=Decimal("2.00"),
        )

    def _make_chain(self, name: str, depth: int) -> Recipe:
        """Recept met een keten van `depth` geneste subrecepten eronder."""
        root = self._make_leaf(f"{name} Root", final_weight=Decimal("500"))
        parent = root
        for i in range(depth):
            child = self._make_leaf(f"{name} Sub {i}")
            RecipeComposition.objects.create(
                parent_recipe=parent,
                child_recipe=child,
                role=ComponentRole.VOORBEREIDING,
                amount_grams=Decimal("100"),
                display_order=0,
            )
            parent = child
        # Zoals na R3 en elke opslag via pas_toe: elk recept heeft zijn batch (R5).
        for recept in Recipe.objects.filter(tenant=self.tenant, name__startswith=name):
            vul_batch_g(recept)
        return root

    def _make_leaf(self, name: str, final_weight: Decimal | None = None) -> Recipe:
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            input_mode="gram",
            final_weight=final_weight,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.bloem,
            amount_grams=Decimal("500"),
            input_mode="gram",
            is_flour=True,
            display_order=0,
        )
        return recipe

    def _extra_queries(self, recipe_id: int) -> int:
        """Query-count van de helper minus die van de bestaande aggregaties."""
        recipe = Recipe.objects.get(pk=recipe_id)
        with CaptureQueriesContext(connection) as helper_ctx:
            recipe_detail_context(recipe, self.tenant)

        recipe = Recipe.objects.get(pk=recipe_id)
        with CaptureQueriesContext(connection) as baseline_ctx:
            aggregate_recipe_allergens(recipe)
            per_stuk(recipe, quantity=recipe.default_quantity or 1)
        return len(helper_ctx.captured_queries) - len(baseline_ctx.captured_queries)

    def test_nieuwe_velden_flat_bij_nesting(self) -> None:
        shallow = self._make_chain("Ondiep", depth=1)
        deep = self._make_chain("Diep", depth=5)

        shallow_extra = self._extra_queries(shallow.id)
        deep_extra = self._extra_queries(deep.id)

        self.assertEqual(shallow_extra, deep_extra)
        # Vaste lezingen per recept, niet per niveau (koude blik ecee1cee7 M3). Sinds R5 rekent
        # het scherm op ``batch_g``: 2 in plaats van 4 (de lezingen van de getypte grammen en
        # koppelgewichten van getypt_blijft zijn weg). Sinds 9 dec één meer: "Gebruikt in" telt de
        # varianten mee (gekoppelde_producten, één vaste query; de productowner "4a"). Sinds 10 dec één meer:
        # producten met een eigen declaratietekst die een allergeen mist (declaratie_mist, "1a").
        self.assertEqual(shallow_extra, 4)


class RecipeDetailContextIsolationTests(TwoTenantTestCase):
    """Recept van tenant A toont nooit used_in/producten van tenant B."""

    def setUp(self) -> None:
        super().setUp()
        self.recipe = Recipe.objects.create(
            tenant=self.tenant,
            name="Isolatie Brood",
            input_mode="gram",
        )

    def test_parent_recept_van_andere_tenant_onzichtbaar(self) -> None:
        other_parent = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Vreemde Parent",
            input_mode="gram",
        )
        RecipeComposition.objects.create(
            parent_recipe=other_parent,
            child_recipe=self.recipe,
            role=ComponentRole.VOORBEREIDING,
            display_order=0,
        )

        context = recipe_detail_context(self.recipe, self.tenant)

        self.assertEqual(context["used_in"]["recipes"], [])

    def test_product_van_andere_tenant_onzichtbaar(self) -> None:
        Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd Product",
            sku="VRD-1",
            vat_category=self.vat_laag,
            recipe=self.recipe,
            is_active=True,
        )

        context = recipe_detail_context(self.recipe, self.tenant)

        self.assertEqual(context["used_in"]["products"], [])
        self.assertEqual(context["linked_products"], [])

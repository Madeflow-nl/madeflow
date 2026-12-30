"""Goldens, seeds, demo en de kopie van een bakkerij schrijven via de vorm (COMMIT_R11c).

``zet_rijen_als_vorm`` gaat als herstel: de rijen letterlijk zoals de bron ze geeft, dan per regel
één getal via ``pas_toe(ZetVorm)`` en ``schrijf_vorm``. Getoetst: per regel één getal, de
rekenwijze en ``batch_g`` gezet, scherm = werkvel en de golden-tabel ongewijzigd.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command

from core.management.commands._copy_tenant_export import export_tenant_content
from core.management.commands._copy_tenant_import import import_tenant_content
from core.management.commands.seed_demo_data import Command as SeedDemo
from core.models import Tenant
from core.services._fictieve_demo_catalog import _seed_catalog
from core.test_base import TwoTenantTestCase
from products.models import Product
from recipes.management.commands.load_golden_recipes import GOLDEN_PATH, load_golden_recipes
from recipes.management.commands.seed_recipes import SEED_RECEPTNAMEN
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.bereken import Batch, Standaardbatch, bereken
from recipes.services.calc.pas_toe.herstel import zet_rijen_als_vorm
from recipes.services.calc.pas_toe.lezen import vorm_uit_rijen
from recipes.services.calc.schrijf import GewensteRegel, GewenstKoppel
from recipes.services.rekenweg_meting import meet_rekenweg

D = Decimal
_Q = D("0.01")


def _regel(
    ingredient: Ingredient, pct: str | None, gram: str | None, volgorde: int
) -> GewensteRegel:
    return GewensteRegel(
        ingredient_id=ingredient.pk,
        percentage=D(pct) if pct is not None else None,
        amount_grams=D(gram) if gram is not None else None,
        input_mode="gram",
        is_flour=volgorde == 0,
        display_order=volgorde,
    )


class _Hulp(TwoTenantTestCase):
    def _leeg(self, slug: str) -> Tenant:
        return Tenant.objects.create(name=slug, slug=slug, is_demo=True)

    def _een_getal_per_regel(self, tenant: Tenant) -> None:
        dubbel = RecipeIngredient.objects.filter(
            recipe__tenant=tenant, recipe__rekenwijze__in=("pct", "gram"), percentage__isnull=False
        ).exclude(amount_grams__isnull=True)
        self.assertEqual(list(dubbel.values_list("recipe__name", flat=True)), [])

    def _scherm_is_werkvel(self, tenant: Tenant, *, behalve: tuple[str, ...] = ()) -> None:
        meting = meet_rekenweg(tenant)
        namen = dict(Recipe.objects.filter(tenant=tenant).values_list("pk", "name"))
        self.assertEqual([namen[pk] for pk in meting["verschil"] if namen[pk] not in behalve], [])


class ZetRijenAlsVormTests(_Hulp):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="R11c bloem")
        self.water = Ingredient.objects.create(tenant=self.tenant, name="R11c water")

    def test_oude_regels_gram_en_procent_worden_een_getal(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="R11c oud", final_weight=D("800"))
        regels = [_regel(self.bloem, "100", "500", 0), _regel(self.water, "65", "325", 1)]
        self.assertTrue(zet_rijen_als_vorm(recept, regels, []))
        self.assertEqual(recept.rekenwijze, "pct")
        self.assertIsNotNone(recept.batch_g)
        self.assertEqual(
            list(
                recept.recipe_ingredients.order_by("display_order").values_list(
                    "percentage", "amount_grams"
                )
            ),
            [(D("100"), None), (D("65"), None)],
        )

    def test_gramdeeg_houdt_zijn_grammen_en_batch_is_de_som(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="R11c gram")
        regels = [_regel(self.bloem, None, "500", 0), _regel(self.water, None, "325", 1)]
        zet_rijen_als_vorm(recept, regels, [])
        self.assertEqual((recept.rekenwijze, recept.batch_g), ("gram", D("825")))
        grammen = [
            i.grams for c in bereken(recept, Batch(D("825"))).components for i in c.ingredients
        ]
        self.assertEqual(grammen, [D("500"), D("325")])

    def test_koppel_zonder_hoeveelheid_blijft_letterlijk(self) -> None:
        kind = Recipe.objects.create(tenant=self.tenant, name="R11c kind")
        zet_rijen_als_vorm(kind, [_regel(self.bloem, "100", None, 0)], [])
        ouder = Recipe.objects.create(tenant=self.tenant, name="R11c ouder")
        koppel = GewenstKoppel(child_recipe_id=kind.pk, role="voorbereiding")
        regels = [_regel(self.bloem, "100", "500", 0)]
        self.assertFalse(zet_rijen_als_vorm(ouder, regels, [koppel]))
        self.assertEqual(ouder.rekenwijze, "")
        rij = ouder.recipe_ingredients.get()
        self.assertEqual((rij.percentage, rij.amount_grams), (D("100"), D("500")))

    def test_ingredient_van_een_andere_bakkerij_weigert(self) -> None:
        vreemd = Ingredient.objects.create(tenant=self.other_tenant, name="R11c vreemd")
        recept = Recipe.objects.create(tenant=self.tenant, name="R11c vreemd")
        with self.assertRaises(ValidationError):
            zet_rijen_als_vorm(recept, [_regel(vreemd, None, "500", 0)], [])

    def test_vorm_uit_rijen_leest_zonder_te_schrijven(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="R11c lezen", rekenwijze="gram")
        RecipeIngredient.objects.create(
            recipe=recept,
            ingredient=self.bloem,
            amount_grams=D("400"),
            is_flour=True,
            input_mode="gram",
        )
        vorm = vorm_uit_rijen(recept, batch_van_scherm=True)
        assert vorm is not None
        self.assertEqual(vorm.batch_g, D("400.00"))
        recept.refresh_from_db()
        self.assertIsNone(recept.batch_g)


class GoldensViaDeVormTests(_Hulp):
    def test_golden_tabel_gelijk_en_een_getal_per_regel(self) -> None:
        load_golden_recipes(self.tenant)
        with open(GOLDEN_PATH) as f:
            data = json.load(f)
        for golden in data["recipes"]:
            with self.subTest(recept=golden["name"]):
                recept = Recipe.objects.get(tenant=self.tenant, name=golden["name"])
                self.assertTrue(recept.batch_invoer)
                assert recept.batch_g is not None
                self.assertEqual(recept.default_quantity, golden["settings"]["aantal_stuks"])
                for batch in (Standaardbatch(), Batch(recept.batch_g)):
                    wortel = next(c for c in bereken(recept, batch).components if c.depth == 0)
                    grammen = {i.ingredient_name: i.grams for i in wortel.ingredients}
                    for rij in golden["hoofddeeg_rows"]:
                        if rij["kind"] == "ing":
                            verschil = abs(grammen[rij["name"]] - D(str(rij["grams"])))
                            self.assertLessEqual(verschil, _Q, rij["name"])
        self._een_getal_per_regel(self.tenant)
        self.assertEqual(meet_rekenweg(self.tenant)["verschil"], [])

    def test_opnieuw_laden_schrijft_niets_nieuws(self) -> None:
        load_golden_recipes(self.tenant)
        rijen = RecipeIngredient.objects.filter(recipe__tenant=self.tenant).order_by("pk")
        voor = list(rijen.values())
        load_golden_recipes(self.tenant)
        self.assertEqual(list(rijen.values()), voor)


class SeedsEnDemoViaDeVormTests(_Hulp):
    def test_seed_recipes_alleen_de_doelbakkerij(self) -> None:
        doel = self._leeg("r11c-seed")
        anders = Recipe.objects.filter(tenant=self.other_tenant).count()
        call_command("seed_recipes", tenant=doel.slug, verbosity=0)
        self.assertEqual(Recipe.objects.filter(tenant=self.other_tenant).count(), anders)
        self._een_getal_per_regel(doel)
        # Elk deeg eenduidig (R7c): de broden krijgen het percentage van hun voordeeg (vorm 1),
        # een voordeeg met een desem van 0 g krijgt 0 % (vorm 1b). Scherm = werkvel.
        self._scherm_is_werkvel(doel)
        self.assertEqual(
            list(
                Recipe.objects.filter(
                    tenant=doel, name__in=SEED_RECEPTNAMEN, rekenwijze=""
                ).values_list("name", flat=True)
            ),
            [],
        )
        desem = Recipe.objects.get(tenant=doel, name="Spelt-Desem")
        self.assertEqual((desem.rekenwijze, desem.batch_g), ("pct", D("113.00")))

    def test_seed_demo_recepten_scherm_is_werkvel(self) -> None:
        doel = self._leeg("r11c-demo")
        seed = SeedDemo()
        seed._verbosity = 0
        vat = seed._ensure_vat_categories(doel)
        retail = seed._ensure_price_category(doel)
        seed._seed_products(doel, seed._seed_categories(doel), vat, retail, skip_images=True)
        seed._seed_recipes(doel)
        self._een_getal_per_regel(doel)
        self._scherm_is_werkvel(doel)
        self.assertTrue(Product.objects.filter(tenant=doel, recipe__isnull=False).exists())
        campagne = Recipe.objects.get(tenant=doel, name="Pain de campagne")
        koppel = RecipeComposition.objects.get(parent_recipe=campagne)
        self.assertEqual((koppel.percentage, koppel.rekenwijze), (D("30"), "pct"))

    def test_fictieve_catalogus_scherm_is_werkvel(self) -> None:
        doel = self._leeg("r11c-fictief")
        _seed_catalog(doel)
        self._een_getal_per_regel(doel)
        self._scherm_is_werkvel(doel)
        self.assertFalse(Recipe.objects.filter(tenant=doel, batch_g__isnull=True).exists())


class KopieViaDeVormTests(_Hulp):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="R11c kopie bloem")
        self.water = Ingredient.objects.create(tenant=self.tenant, name="R11c kopie water")
        self.kind = Recipe.objects.create(tenant=self.tenant, name="R11c kopie voordeeg")
        for rij in (_regel(self.bloem, "100", "200", 0), _regel(self.water, "100", "200", 1)):
            RecipeIngredient.objects.create(recipe=self.kind, **_velden(rij))
        self.ouder = Recipe.objects.create(
            tenant=self.tenant, name="R11c kopie brood", final_weight=D("800")
        )
        for rij in (_regel(self.bloem, "100", "500", 0), _regel(self.water, "65", "325", 1)):
            RecipeIngredient.objects.create(recipe=self.ouder, **_velden(rij))
        RecipeComposition.objects.create(
            parent_recipe=self.ouder,
            child_recipe=self.kind,
            role="voorbereiding",
            percentage=D("20"),
            amount_grams=D("100"),
        )

    def test_oude_regels_komen_als_vorm_aan(self) -> None:
        import_tenant_content(export_tenant_content(self.tenant), self.other_tenant)
        ouder = Recipe.objects.get(tenant=self.other_tenant, name="R11c kopie brood")
        self.assertEqual(ouder.rekenwijze, "pct")
        self.assertIsNotNone(ouder.batch_g)
        self._een_getal_per_regel(self.other_tenant)
        koppel = RecipeComposition.objects.get(parent_recipe=ouder)
        self.assertEqual((koppel.percentage, koppel.amount_grams), (D("20"), None))
        self.assertEqual(koppel.child_recipe.tenant_id, self.other_tenant.pk)
        # De bron blijft zoals hij was.
        self.assertEqual(self.ouder.recipe_ingredients.get(display_order=0).amount_grams, D("500"))

    def test_bestaand_recept_met_dezelfde_naam_krijgt_alleen_ontbrekende_regels(self) -> None:
        bestaand = Recipe.objects.create(tenant=self.other_tenant, name="R11c kopie brood")
        eigen = Ingredient.objects.create(tenant=self.other_tenant, name="R11c kopie water")
        RecipeIngredient.objects.create(recipe=bestaand, ingredient=eigen, amount_grams=D("7"))
        import_tenant_content(export_tenant_content(self.tenant), self.other_tenant)
        rijen = list(bestaand.recipe_ingredients.order_by("pk"))
        self.assertEqual(len(rijen), 2)
        self.assertEqual(rijen[0].amount_grams, D("7"))

    def test_subrecept_buiten_de_kopie_wordt_overgeslagen(self) -> None:
        data = export_tenant_content(self.tenant)
        data["recipes"] = [r for r in data["recipes"] if r["name"] != "R11c kopie voordeeg"]
        report = import_tenant_content(data, self.other_tenant)
        ouder = Recipe.objects.get(tenant=self.other_tenant, name="R11c kopie brood")
        self.assertFalse(RecipeComposition.objects.filter(parent_recipe=ouder).exists())
        self.assertTrue(any("RecipeComposition" in w for w in report.warnings))


def _velden(rij: GewensteRegel) -> dict[str, object]:
    return {
        "ingredient_id": rij.ingredient_id,
        "percentage": rij.percentage,
        "amount_grams": rij.amount_grams,
        "is_flour": rij.is_flour,
        "display_order": rij.display_order,
    }
